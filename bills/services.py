# bills/services.py
"""
Servicio de facturación: puente entre Sales → Bills → AFIP.

Flujo:
  1. Recibe una Sale confirmada
  2. Determina tipo de comprobante (A/B) según condición IVA
  3. Crea Invoice + InvoiceItems (snapshot de la venta)
  4. Crea Comprobante ARCA + ComprobRenglones
  5. Envía a ARCA (sync o async via Celery)
  6. Actualiza estados en Invoice y Sale
"""

import logging
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Max
from django.core.exceptions import ValidationError
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

MAPA_CONDICION_IVA_AFIP = {
    'RI':   1,  # Responsable Inscripto
    'EX':   4,  # Exento
    'CF':   5,  # Consumidor Final
    'MONO': 6,  # Monotributista
    'NR':   7,  # No Responsable
}


def facturar_venta(sale, user, tipo_comprobante=None, async_emission=True, item_overrides=None):
    """
    Factura una venta: crea Invoice (bills), Comprobante (afip), y envía a ARCA.

    # POR QUÉ: Sin @transaction.atomic envolvente porque las llamadas de red a
    # Padrón y WSFEv1 deben ejecutarse fuera de transacciones BD para no retener
    # locks ni revertir un CAE/PENDIENTE ya enviado ante errores posteriores.

    Args:
        sale: Instancia de sales.Sale confirmada
        user: Usuario que solicita la facturación
        tipo_comprobante: Opcional; si se informa, debe coincidir con el derivado server-side.
        async_emission: Si True, envía a ARCA via Celery. Si False, sincrónico.
        item_overrides: Lista opcional de dicts [{'sale_item_id': X, 'producto_nombre': '...'}, ...]
                        para personalizar la descripción fiscal del producto.

    Returns:
        dict con {success, invoice_id, comprobante_id, message}

    Raises:
        ValueError: Si la venta no puede facturarse o el tipo no corresponde al receptor.
    """
    from sales.models import Sale
    from bills.models import Invoice, InvoiceItem
    from afip.models import Comprobante, ComprobRenglon, ConfiguracionARCA
    from afip.utils.fiscal_utils import (
        determinar_tipo_comprobante,
        mapear_tipo_documento,
        mapear_alicuota_iva,
    )

    # Sincronización IVA con Padrón (red) fuera de cualquier transacción BD
    customer = sale.customer
    if customer and customer.cuit_cuil:
        try:
            from customers.services import sincronizar_condicion_iva
            sincronizar_condicion_iva(customer)
            customer.refresh_from_db()
            logger.info(f"[BILLS] Post-sync IVA: customer {customer} (CUIT: {customer.cuit_cuil}) → tax_condition={customer.tax_condition}")
        except Exception as e:
            logger.warning(f"[BILLS] No se pudo sincronizar IVA de cliente {customer}: {e}")

    # ── Transacción local corta (validaciones + creación de borradores sin número) ──
    with transaction.atomic():
        # Lock pesimista de la venta para serializar emisiones concurrentes y refrescar estado
        sale = Sale.objects.select_for_update().get(pk=sale.pk)

        if not sale.can_be_invoiced():
            raise ValueError(
                f'Venta {sale.number} no puede facturarse. '
                f'Estado: {sale.status}, '
                f'Fiscal: {sale.fiscal_status}'
            )

        if not sale.payment_method:
            raise ValueError(
                f'Debe seleccionar un medio de pago para la venta {sale.number} antes de facturar.'
            )

        factura_previa = sale.facturas.filter(tipo_comprobante__in=[1, 6]).first()
        if factura_previa:
            raise ValueError(
                f'Venta {sale.number} ya tiene factura: {factura_previa.number or f"Borrador #{factura_previa.id}"}'
            )

        customer = sale.customer
        if customer:
            cliente_cuit = customer.cuit_cuil.replace('-', '')
            cliente_razon_social = customer.business_name
            condicion_iva = customer.tax_condition
            cliente_domicilio = customer.billing_address or ''
        else:
            cliente_cuit = getattr(sale, 'customer_cuit', '') or ''
            cliente_cuit = cliente_cuit.replace('-', '')
            cliente_razon_social = getattr(sale, 'customer_name', '') or 'Consumidor Final'
            condicion_iva = 'CF'
            cliente_domicilio = ''

        # REGLA: N1 + N2 (Ley 27.618) — derivar siempre en servidor (RI y MONO -> A; otros -> B)
        tipo_esperado = determinar_tipo_comprobante('RI', condicion_iva)
        if tipo_comprobante is not None and int(tipo_comprobante) != tipo_esperado:
            raise ValueError(
                f'Tipo de comprobante {tipo_comprobante} no corresponde para receptor '
                f'{condicion_iva}. Corresponde tipo {tipo_esperado}.'
            )
        tipo_comprobante = tipo_esperado

        doc_tipo, doc_nro = mapear_tipo_documento(condicion_iva, cliente_cuit)

        try:
            config = ConfiguracionARCA.objects.get(activo=True)
        except ConfiguracionARCA.DoesNotExist:
            raise ValueError(
                'No hay configuración ARCA activa. '
                'Crear en Admin: /admin/afip/configuracionarca/add/'
            )
        except ConfiguracionARCA.MultipleObjectsReturned:
            config = ConfiguracionARCA.objects.filter(activo=True).first()

        punto_venta = config.punto_venta

        if cliente_cuit == str(config.empresa_cuit):
            raise ValueError(
                f'No se puede emitir una factura donde el receptor ({cliente_cuit}) '
                f'es el mismo que el emisor ({config.empresa_cuit}). '
                f'Cambiá el cliente de la venta.'
            )

        items = sale.items.all().order_by('line_order')
        if not items.exists():
            raise ValueError(f'Venta {sale.number} no tiene items')

        overrides_dict = {}
        if item_overrides:
            for ov in item_overrides:
                if isinstance(ov, dict) and ov.get('sale_item_id') and ov.get('producto_nombre'):
                    overrides_dict[ov['sale_item_id']] = str(ov['producto_nombre']).strip()

        lineas = []
        total_neto = Decimal('0')
        total_iva = Decimal('0')
        total_descuento = Decimal('0')

        for idx, item in enumerate(items, start=1):
            subtotal_con_desc = item.subtotal_with_discount
            iva_monto = item.tax_amount
            alicuota = item.tax_percentage

            original_nombre = getattr(item, 'display_name', None) or (item.product.name if hasattr(item.product, 'name') else str(item.product))
            nombre_final = overrides_dict.get(item.id) or original_nombre

            lineas.append({
                'numero_linea': idx,
                'producto_nombre': nombre_final,
                'producto_codigo': getattr(item.product, 'code', getattr(item.product, 'sku', '')),
                'cantidad': item.quantity,
                'precio_unitario': item.unit_price,
                'descuento': item.discount_amount,
                'subtotal': subtotal_con_desc,
                'alicuota_iva': alicuota,
                'monto_iva': iva_monto,
                'total': item.total,
            })

            total_neto += subtotal_con_desc
            total_iva += iva_monto
            total_descuento += item.discount_amount

        monto_total = total_neto + total_iva

        # Borrador sin número secuencial (se asigna únicamente al enviar/autorizar en ARCA)
        invoice = Invoice.objects.create(
            sale=sale,
            customer=customer,
            emitida_por=user,
            tipo_comprobante=tipo_comprobante,
            punto_venta=punto_venta,
            numero_secuencial=None,
            number='',
            cliente_cuit=cliente_cuit,
            cliente_razon_social=cliente_razon_social,
            cliente_condicion_iva=condicion_iva,
            cliente_domicilio=cliente_domicilio,
            subtotal=total_neto + total_descuento,
            descuento_total=total_descuento,
            neto_gravado=total_neto,
            monto_iva=total_iva,
            total=monto_total,
            estado_fiscal='borrador',
            fecha_emision=date.today(),
        )

        for linea in lineas:
            InvoiceItem.objects.create(
                invoice=invoice,
                producto_nombre=linea['producto_nombre'],
                producto_codigo=linea['producto_codigo'],
                cantidad=linea['cantidad'],
                precio_unitario=linea['precio_unitario'],
                descuento=linea['descuento'],
                subtotal=linea['subtotal'],
                alicuota_iva=linea['alicuota_iva'],
                monto_iva=linea['monto_iva'],
                total=linea['total'],
                numero_linea=linea['numero_linea'],
            )

        comprobante = Comprobante.objects.create(
            empresa_cuit=config,
            sale=sale,
            tipo_compr=tipo_comprobante,
            punto_venta=punto_venta,
            numero=None,
            fecha_compr=date.today(),
            condicion_iva_receptor=MAPA_CONDICION_IVA_AFIP.get(condicion_iva, 5),
            doc_cliente_tipo=doc_tipo,
            doc_cliente=doc_nro,
            razon_social_cliente=cliente_razon_social,
            monto_neto=total_neto,
            monto_iva=total_iva,
            monto_total=monto_total,
            estado='BORRADOR',
            usuario_creacion=user.get_full_name() or user.username,
        )

        for linea in lineas:
            ComprobRenglon.objects.create(
                comprobante=comprobante,
                numero_linea=linea['numero_linea'],
                descripcion=linea['producto_nombre'],
                cantidad=linea['cantidad'],
                precio_unitario=linea['precio_unitario'],
                subtotal=linea['subtotal'],
                alicuota_iva=linea['alicuota_iva'],
            )

        invoice.comprobante_arca = comprobante
        invoice.save(update_fields=['comprobante_arca'])

        Sale.objects.filter(pk=sale.pk).update(fiscal_status='pending')

    # ── Enviar a ARCA (fuera de transaction.atomic) ───────────
    if async_emission:
        try:
            from afip.tasks import emitir_comprobante_async
            emitir_comprobante_async.delay(
                empresa_cuit=config.empresa_cuit,
                comprobante_id=comprobante.id
            )
            logger.info(
                f'[BILLS] Factura {invoice.id} enviada a cola ARCA (async) '
                f'para venta {sale.number}'
            )
        except Exception as exc:
            logger.error(f'[BILLS] Error encolando tarea Celery: {exc}')
    else:
        try:
            from afip.services.facturacion_service import FacturacionService
            service = FacturacionService(config.empresa_cuit)
            resultado = service.emitir_comprobante(comprobante.id)

            if resultado.get('success'):
                _actualizar_post_autorizacion(invoice, comprobante, resultado)
            else:
                comprobante.refresh_from_db()
                if comprobante.estado == 'PENDIENTE':
                    logger.warning(
                        f'[BILLS] Comprobante {comprobante.id} quedó PENDIENTE (incierto): '
                        f'{resultado.get("error")}'
                    )
                    invoice.estado_fiscal = 'pendiente'
                    invoice.observaciones_afip = resultado.get(
                        'error',
                        'Emisión incierta en ARCA — pendiente de verificación.',
                    )
                    invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                else:
                    logger.warning(
                        f'[BILLS] ARCA rechazó comprobante {comprobante.id}: '
                        f'{resultado.get("error")}'
                    )
                    invoice.estado_fiscal = 'rechazada'
                    invoice.observaciones_afip = resultado.get('error', 'Rechazado por ARCA')
                    invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                    Sale.objects.filter(pk=sale.pk).update(fiscal_status='rejected')

        except Exception as exc:
            logger.error(f'[BILLS] Error emitiendo sync: {exc}')
            comprobante.refresh_from_db()
            if comprobante.estado == 'PENDIENTE':
                invoice.estado_fiscal = 'pendiente'
                invoice.observaciones_afip = 'Error interno tras envío — verificar en ARCA antes de reintentar.'
                invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
            else:
                invoice.estado_fiscal = 'rechazada'
                invoice.save(update_fields=['estado_fiscal'])

    return {
        'success': True,
        'invoice_id': invoice.id,
        'comprobante_id': comprobante.id,
        'message': f'Factura creada para venta {sale.number}',
    }


def _actualizar_post_autorizacion(invoice, comprobante, resultado_arca):
    """
    Actualiza Invoice y Sale después de que ARCA autoriza el comprobante.
    Llamado por el signal de Comprobante o por emisión sincrónica.
    """
    from sales.models import Sale

    # Refrescar comprobante desde BD si fue actualizado por facturacion_service
    comprobante.refresh_from_db()

    cae = comprobante.cae or resultado_arca.get('cae')
    fecha_vto = comprobante.fecha_vto_cae or resultado_arca.get('fecha_vto_cae')
    numero = comprobante.numero or resultado_arca.get('numero_comprobante')

    if comprobante.estado == 'AUTORIZADO' or (resultado_arca.get('success') and cae):
        if comprobante.estado != 'AUTORIZADO':
            comprobante.estado = 'AUTORIZADO'
            comprobante.cae = cae
            comprobante.fecha_vto_cae = fecha_vto
            if numero:
                comprobante.numero = numero
            comprobante.save(update_fields=['estado', 'cae', 'fecha_vto_cae', 'numero'])

        # Actualizar Invoice
        invoice.cae = cae
        invoice.cae_vencimiento = fecha_vto
        if numero:
            invoice.numero_secuencial = numero
        invoice.number = comprobante.numero_completo
        invoice.estado_fiscal = 'autorizada'
        invoice.save(update_fields=[
            'cae', 'cae_vencimiento', 'numero_secuencial',
            'number', 'estado_fiscal'
        ])

        # Actualizar Sale
        if comprobante.sale_id:
            Sale.objects.filter(pk=comprobante.sale_id).update(
                fiscal_status='authorized'
            )

        logger.info(
            f'[BILLS] Invoice {invoice.id} autorizada — '
            f'CAE: {cae}'
        )

def reintentar_factura(invoice_id):
    """
    Reintenta la emisión en ARCA de una factura borrador/rechazada o concilia
    una que quedó PENDIENTE (vía FECompConsultar dentro de FacturacionService).
    """
    from afip.services.facturacion_service import FacturacionService
    from bills.models import Invoice

    invoice = Invoice.objects.select_related('comprobante_arca').get(id=invoice_id)
    comprobante = invoice.comprobante_arca

    if not comprobante:
        return {'success': False, 'error': 'La factura no tiene un comprobante ARCA asociado.'}

    if invoice.estado_fiscal == 'autorizada':
        return {'success': False, 'error': 'La factura ya se encuentra autorizada.'}

    try:
        service = FacturacionService(comprobante.empresa_cuit_id)
        resultado = service.emitir_comprobante(comprobante.id)

        if resultado.get('success'):
            _actualizar_post_autorizacion(invoice, comprobante, resultado)
            return {'success': True, 'message': 'Factura emitida y autorizada correctamente con ARCA.'}

        comprobante.refresh_from_db()
        if comprobante.estado == 'PENDIENTE':
            logger.warning(
                f"[BILLS] Factura {invoice.id} permanece PENDIENTE (incierto): {resultado.get('error')}"
            )
            invoice.estado_fiscal = 'pendiente'
            invoice.observaciones_afip = resultado.get(
                'error',
                'Respuesta incierta de ARCA — pendiente de verificación.',
            )
            invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
            return {'success': False, 'error': invoice.observaciones_afip}

        logger.warning(f"[BILLS] Reintento fallido para factura {invoice.id}: {resultado.get('error')}")
        invoice.estado_fiscal = 'rechazada'
        invoice.observaciones_afip = resultado.get('error', 'Rechazado por ARCA')
        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
        return {'success': False, 'error': resultado.get('error')}
    except Exception as exc:
        logger.exception(f"[BILLS] Excepción reintentando factura {invoice.id}: {exc}")
        return {'success': False, 'error': str(exc)}


def anular_factura_y_venta(invoice_id, user):
    """
    Anula una factura.

    # POR QUÉ: Sin @transaction.atomic envolvente porque la emisión de la Nota
    # de Crédito contra ARCA es una llamada SOAP que no puede ejecutarse dentro
    # de una transacción abierta (ver FacturacionService.emitir_comprobante).

    1. Si está autorizada en AFIP, crea borrador NC sin número en TX 1 y emite fuera de TX.
    2. En TX 2 crea el Invoice NC, marca la factura original como anulada,
       cancela la Venta asociada y libera alocaciones de pago.
    """
    from afip.models import Comprobante, ComprobRenglon
    from afip.services.facturacion_service import FacturacionService
    from sales.services import cancel_sale
    from bills.models import Invoice

    MAPA_NC = {
        1: 3,    # Factura A -> NC A
        6: 8,    # Factura B -> NC B
        81: 85,  # Tique Factura A -> NC Tique A
        82: 86,  # Tique Factura B -> NC Tique B
        83: 87,  # Tique C a Consumidor Final -> NC Tique C
    }

    nc_comp = None
    nc_tipo = None
    nc_invoice = None

    # TX 1: Validar y crear borrador de Comprobante NC (numero=None)
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().select_related('comprobante_arca', 'sale').get(id=invoice_id)

        if invoice.estado_fiscal == 'anulada':
            return {'success': False, 'error': 'La factura ya está anulada.'}

        nc_tipo = MAPA_NC.get(invoice.tipo_comprobante)

        if invoice.estado_fiscal == 'autorizada':
            if not nc_tipo:
                return {'success': False, 'error': f'Tipo de comprobante {invoice.tipo_comprobante} no soportado para Nota de Crédito.'}

            orig_comp = invoice.comprobante_arca

            nc_comp = Comprobante.objects.create(
                empresa_cuit=orig_comp.empresa_cuit,
                sale=orig_comp.sale,
                tipo_compr=nc_tipo,
                punto_venta=orig_comp.punto_venta,
                numero=None,
                fecha_compr=date.today(),
                condicion_iva_receptor=orig_comp.condicion_iva_receptor,
                doc_cliente_tipo=orig_comp.doc_cliente_tipo,
                doc_cliente=orig_comp.doc_cliente,
                razon_social_cliente=orig_comp.razon_social_cliente,
                monto_neto=orig_comp.monto_neto,
                monto_iva=orig_comp.monto_iva,
                monto_total=orig_comp.monto_total,
                estado='BORRADOR',
                usuario_creacion=user.get_full_name() or user.username,
                cbte_asoc_tipo=orig_comp.tipo_compr,
                cbte_asoc_pto_vta=orig_comp.punto_venta,
                cbte_asoc_numero=orig_comp.numero,
            )

            for renglon in orig_comp.renglones.all():
                ComprobRenglon.objects.create(
                    comprobante=nc_comp,
                    numero_linea=renglon.numero_linea,
                    descripcion=renglon.descripcion,
                    cantidad=renglon.cantidad,
                    precio_unitario=renglon.precio_unitario,
                    subtotal=renglon.subtotal,
                    alicuota_iva=renglon.alicuota_iva,
                )

    # Emisión en ARCA fuera de toda transacción BD
    if nc_comp is not None:
        service = FacturacionService(nc_comp.empresa_cuit_id)
        resultado = service.emitir_comprobante(nc_comp.id)

        if not resultado.get('success'):
            logger.error(f"[BILLS] Error emitiendo NC para org_id {invoice_id}: {resultado.get('error')}")
            raise Exception(f"ARCA rechazó la Nota de Crédito: {resultado.get('error')}")

        nc_comp.refresh_from_db()

    # TX 2: Persistir Invoice NC, anular original, cancelar venta y liberar alocaciones
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().select_related('comprobante_arca', 'sale').get(id=invoice_id)

        if nc_comp is not None:
            nc_invoice = Invoice.objects.create(
                sale=invoice.sale,
                comprobante_arca=nc_comp,
                customer=invoice.customer,
                emitida_por=user,
                number=nc_comp.numero_completo,
                tipo_comprobante=nc_tipo,
                punto_venta=nc_comp.punto_venta,
                numero_secuencial=nc_comp.numero,
                cliente_cuit=invoice.cliente_cuit,
                cliente_razon_social=invoice.cliente_razon_social,
                cliente_condicion_iva=invoice.cliente_condicion_iva,
                cliente_domicilio=invoice.cliente_domicilio,
                subtotal=-invoice.subtotal,
                descuento_total=-invoice.descuento_total,
                neto_gravado=-invoice.neto_gravado,
                monto_iva=-invoice.monto_iva,
                total=-invoice.total,
                estado_fiscal='autorizada',
                fecha_emision=date.today(),
                cae=nc_comp.cae,
                cae_vencimiento=nc_comp.fecha_vto_cae,
            )

        invoice.estado_fiscal = 'anulada'
        invoice.save(update_fields=['estado_fiscal'])

        if invoice.sale and invoice.sale.status not in ['cancelled']:
            try:
                cancel_sale(invoice.sale, user, reason=f"Factura {invoice.number} anulada fiscalmente.")
            except Exception as e:
                logger.error(f"Error cancelando venta {invoice.sale.number}: {e}")

        try:
            from payments.services import PaymentService
            PaymentService.handle_credit_note_impact(
                original_invoice=invoice,
                credit_note_invoice=nc_invoice,
                user=user,
            )
        except Exception as e:
            logger.error(f"Error liberando alocaciones de pago para factura {invoice.number}: {e}")

    return {'success': True, 'message': 'Factura y Venta anuladas correctamente (Nota de Crédito emitida si correspondía).'}

def get_next_ticket_number(punto_venta: int, tipo_comprobante: int) -> int:
    """
    Consulta el último Invoice de tipo ticket registrado manualmente
    para ese punto de venta y retorna el número siguiente.

    Retorna 1 si no hay tickets previos.

    Args:
        punto_venta: Número de punto de venta (ej: 1, 2)
        tipo_comprobante: 81, 82 o 83

    Returns:
        int: Número sugerido para el próximo ticket
    """
    from bills.models import Invoice
    TIPOS_TICKET = [81, 82, 83]

    ultimo = Invoice.objects.filter(
        punto_venta=punto_venta,
        tipo_comprobante__in=TIPOS_TICKET,
        # Solo tickets manuales (sin comprobante ARCA asociado)
        comprobante_arca__isnull=True,
    ).aggregate(Max('numero_secuencial'))['numero_secuencial__max']

    return (ultimo or 0) + 1

def register_manual_ticket(
    sale,
    user,
    punto_venta: int,
    numero_ticket: int,
    tipo_comprobante: int,
):
    """
    Registra un ticket de controlador fiscal manualmente.
    NO llama a WSFEv1 ni a ARCA. El hardware ya hizo ese trabajo.

    Args:
        sale: Instancia de sales.Sale (debe estar confirmada)
        user: Usuario que registra
        punto_venta: Número del punto de venta del controlador
        numero_ticket: Número que imprimió la máquina fiscal
        tipo_comprobante: 81 (Tique A), 82 (Tique B), 83 (CF)

    Returns:
        Invoice: La factura creada con estado 'autorizada'

    Raises:
        ValueError: Si la venta no está confirmada, si ya tiene factura,
                    o si el tipo no es un código de ticket válido.
    """
    from bills.models import Invoice
    from sales.models import Sale
    
    TIPOS_TICKET_VALIDOS = [81, 82, 83]

    # --- Validaciones ---
    if tipo_comprobante not in TIPOS_TICKET_VALIDOS:
        raise ValueError(
            f"Tipo {tipo_comprobante} no es un código de ticket válido. "
            f"Usar: {TIPOS_TICKET_VALIDOS}"
        )

    if sale.status not in ['confirmed', 'in_preparation', 'ready', 'delivered']:
        raise ValueError(
            f"La venta {sale.number} debe estar confirmada para registrar un ticket. "
            f"Estado actual: {sale.status}"
        )

    factura_previa = sale.facturas.filter(
        tipo_comprobante__in=[1, 6, 81, 82, 83]
    ).first()
    if factura_previa:
        raise ValueError(
            f"La venta {sale.number} ya tiene un comprobante registrado: "
            f"{factura_previa.number}"
        )

    if numero_ticket < 1:
        raise ValueError("El número de ticket debe ser mayor a 0.")

    # --- Obtener datos del cliente (mismo patrón que facturar_venta) ---
    customer = sale.customer
    if customer:
        cliente_cuit         = customer.cuit_cuil.replace('-', '')
        cliente_razon_social = customer.business_name
        cliente_condicion_iva = customer.tax_condition
        cliente_domicilio    = customer.billing_address or ''
    else:
        cliente_cuit          = getattr(sale, 'customer_cuit', '') or ''
        cliente_cuit          = cliente_cuit.replace('-', '')
        cliente_razon_social  = getattr(sale, 'customer_name', '') or 'Consumidor Final'
        cliente_condicion_iva = 'CF'
        cliente_domicilio     = ''

    # --- Calcular montos desde SaleItems ---
    items = sale.items.all().order_by('line_order')
    if not items.exists():
        raise ValueError(f"La venta {sale.number} no tiene items.")

    total_neto      = Decimal('0')
    total_iva       = Decimal('0')
    total_descuento = Decimal('0')

    for item in items:
        total_neto      += item.subtotal_with_discount
        total_iva       += item.tax_amount
        total_descuento += item.discount_amount

    monto_total = total_neto + total_iva

    # --- Crear Invoice con estado 'autorizada' directamente ---
    with transaction.atomic():
        invoice = Invoice.objects.create(
            sale=sale,
            customer=customer,
            emitida_por=user,
            comprobante_arca=None,          # SIN comprobante ARCA (es manual)
            tipo_comprobante=tipo_comprobante,
            punto_venta=punto_venta,
            numero_secuencial=numero_ticket,
            number=f'{punto_venta:04d}-{numero_ticket:08d}',
            cliente_cuit=cliente_cuit,
            cliente_razon_social=cliente_razon_social,
            cliente_condicion_iva=cliente_condicion_iva,
            cliente_domicilio=cliente_domicilio,
            subtotal=total_neto + total_descuento,
            descuento_total=total_descuento,
            neto_gravado=total_neto,
            monto_iva=total_iva,
            total=monto_total,
            estado_fiscal='autorizada',     # DIRECTO: el hardware ya lo hizo
            fecha_emision=date.today(),
            observaciones='Registrado manualmente desde controlador fiscal.',
        )

        # Actualizar fiscal_status de la venta
        Sale.objects.filter(pk=sale.pk).update(fiscal_status='authorized')

    logger.info(
        f'[BILLS] Ticket manual registrado: {invoice.number} '
        f'(tipo={tipo_comprobante}) para venta {sale.number} '
        f'por {user.username}'
    )

    return invoice


def crear_factura_directa(data: dict, user, emitir_arca: bool = True, async_emission: bool = True) -> dict:
    """
    Crea y emite una factura directa (desde 0) orquestando la Venta comercial subyacente,
    la deducción de inventario, el cobro (Payment) y la autorización fiscal en ARCA.

    Args:
        data: Dict con la información de cliente, items, medios de pago, etc.
        user: Usuario del sistema que emite la factura
        emitir_arca: Si True, gestiona la autorización en ARCA (Celery o sync)
        async_emission: Si True, emite vía Celery. Si False, sync.

    Returns:
        dict con {success, invoice_id, sale_id, comprobante_id, number, message}
    """
    from sales.models import Sale, SaleItem
    from bills.models import Invoice, InvoiceItem
    from products.models import Product
    from afip.models import Comprobante, ComprobRenglon, ConfiguracionARCA
    from afip.utils.fiscal_utils import (
        determinar_tipo_comprobante,
        mapear_tipo_documento,
    )
    from inventory.services import InventoryService
    from payments.services import PaymentService
    from customers.models import Customer
    from customers.services import CuentaCorrienteService

    # 1. Validar items
    items_raw = data.get('items', [])
    if not items_raw or len(items_raw) == 0:
        raise ValueError("Debe incluir al menos un renglón de producto.")

    # 2. Obtener datos del cliente
    customer_id = data.get('customer_id')
    customer = None
    if customer_id:
        try:
            customer = Customer.objects.get(id=customer_id)
        except Customer.DoesNotExist:
            raise ValueError(f"El cliente #{customer_id} no existe.")

        if customer.cuit_cuil:
            try:
                from customers.services import sincronizar_condicion_iva
                sincronizar_condicion_iva(customer)
                customer.refresh_from_db()
            except Exception as e:
                logger.warning(f"[BILLS] No se pudo sincronizar IVA de cliente {customer}: {e}")

        cliente_cuit = customer.cuit_cuil.replace('-', '') if customer.cuit_cuil else ''
        cliente_razon_social = customer.business_name
        condicion_iva = customer.tax_condition
        cliente_domicilio = customer.billing_address or ''
    else:
        # Walk-in
        cliente_cuit = (data.get('customer_cuit') or '').replace('-', '')
        cliente_razon_social = (data.get('customer_name') or '').strip() or 'Consumidor Final'
        condicion_iva = data.get('customer_tax_condition') or 'CF'
        cliente_domicilio = (data.get('customer_address') or '').strip()

    # 3. Determinar y validar tipo de comprobante en servidor (N1 + N2 Ley 27.618)
    tipo_esperado = determinar_tipo_comprobante('RI', condicion_iva)
    tipo_solicitado = data.get('tipo_comprobante')
    if tipo_solicitado is not None and int(tipo_solicitado) != tipo_esperado:
        raise ValueError(
            f'Tipo de comprobante {tipo_solicitado} no corresponde para receptor '
            f'{condicion_iva}. Corresponde tipo {tipo_esperado}.'
        )
    tipo_comprobante = tipo_esperado

    doc_tipo, doc_nro = mapear_tipo_documento(condicion_iva, cliente_cuit)

    # 4. Configuración ARCA (autoridad exclusiva sobre punto_venta)
    try:
        config = ConfiguracionARCA.objects.get(activo=True)
    except ConfiguracionARCA.DoesNotExist:
        raise ValueError(
            'No hay configuración ARCA activa. '
            'Crear en Admin: /admin/afip/configuracionarca/add/'
        )
    except ConfiguracionARCA.MultipleObjectsReturned:
        config = ConfiguracionARCA.objects.filter(activo=True).first()

    pv_solicitado = data.get('punto_venta')
    if pv_solicitado is not None and int(pv_solicitado) != config.punto_venta:
        raise ValueError(
            f'Punto de venta {pv_solicitado} no habilitado. '
            f'Punto de venta activo: {config.punto_venta}.'
        )
    punto_venta = config.punto_venta

    if cliente_cuit == str(config.empresa_cuit):
        raise ValueError(
            f'No se puede emitir una factura donde el receptor ({cliente_cuit}) '
            f'es el mismo que el emisor ({config.empresa_cuit}).'
        )

    # 5. Validar y procesar renglones contra el Catálogo de Productos
    lineas = []
    total_neto = Decimal('0.00')
    total_iva = Decimal('0.00')
    total_descuento = Decimal('0.00')

    for idx, item in enumerate(items_raw, start=1):
        prod_code = (item.get('product_code') or '').strip()
        if not prod_code:
            raise ValueError(f"Línea {idx}: El código de producto es obligatorio.")

        product = Product.objects.filter(code=prod_code, is_active=True).first()
        if not product:
            raise ValueError(f"Línea {idx}: El producto con código '{prod_code}' no existe en el catálogo activo.")

        cantidad = Decimal(str(item.get('quantity', 1)))
        if cantidad <= 0:
            raise ValueError(f"Línea {idx}: La cantidad debe ser mayor a 0.")

        unit_price = Decimal(str(item.get('unit_price', product.price)))
        if unit_price < 0:
            raise ValueError(f"Línea {idx}: El precio unitario no puede ser negativo.")

        desc_val = Decimal(str(item.get('discount_value', 0)))
        if desc_val < 0:
            raise ValueError(f"Línea {idx}: El descuento no puede ser negativo.")

        tax_pct = Decimal(str(item.get('tax_percentage', getattr(product, 'tax_rate', 21.00))))

        # Nombre editable: toma el provisto por el usuario o el del catálogo
        prod_nombre = (item.get('producto_nombre') or '').strip() or product.name

        raw_cost = item.get('unit_cost')
        if raw_cost is not None and str(raw_cost).strip() != '':
            unit_cost = Decimal(str(raw_cost))
        else:
            unit_cost = product.current_cost or Decimal('0.00')

        subtotal_base = (cantidad * unit_price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        subtotal_con_desc = max(Decimal('0.00'), subtotal_base - desc_val)
        iva_monto = (subtotal_con_desc * (tax_pct / Decimal('100'))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        total_linea = subtotal_con_desc + iva_monto

        lineas.append({
            'numero_linea': idx,
            'product': product,
            'producto_codigo': product.code,  # Inmutable
            'producto_nombre': prod_nombre,  # Editable
            'quantity': cantidad,
            'unit_price': unit_price,
            'unit_cost': unit_cost,
            'discount_value': desc_val,
            'subtotal': subtotal_con_desc,
            'alicuota_iva': tax_pct,
            'monto_iva': iva_monto,
            'total': total_linea
        })

        total_neto += subtotal_con_desc
        total_iva += iva_monto
        total_descuento += desc_val

    monto_total = total_neto + total_iva

    # 6. Medio de pago y validación de crédito
    payment_method = data.get('payment_method') or 'cash'
    is_credit = (payment_method == 'account')
    is_paid = data.get('is_paid', not is_credit)

    if is_credit and not customer:
        raise ValueError("Las ventas a cuenta corriente requieren un cliente registrado.")

    # 7. Ejecutar transacción atómica
    with transaction.atomic():
        if is_credit:
            # Lock pesimista sobre el cliente para serializar validaciones de crédito concurrentes
            customer = Customer.objects.select_for_update().get(pk=customer.pk)
            check = CuentaCorrienteService.validar_credito_para_venta(customer, monto_total)
            if not check['ok']:
                raise ValueError(check['mensaje'])

        # A) Crear Venta (Sale)
        sale = Sale.objects.create(
            customer=customer,
            customer_name=cliente_razon_social,
            customer_cuit=cliente_cuit,
            created_by=user,
            status='delivered',
            payment_method=payment_method,
            is_credit_sale=is_credit,
            notes=data.get('observaciones', ''),
            internal_notes='Facturación directa de 0 desde módulo bills',
            confirmed_at=timezone.now()
        )

        # B) Crear SaleItems
        for linea in lineas:
            SaleItem.objects.create(
                sale=sale,
                product=linea['product'],
                producto_nombre_override=linea['producto_nombre'],
                quantity=linea['quantity'],
                unit_price=linea['unit_price'],
                unit_cost=linea['unit_cost'],
                discount_type='fixed' if linea['discount_value'] > 0 else 'none',
                discount_value=linea['discount_value'],
                tax_percentage=linea['alicuota_iva'],
                line_order=linea['numero_linea']
            )

        # Sincronizar explícitamente totales cacheados de Sale con los calculados de la Factura (Fiscal AFIP/ARCA)
        Sale.objects.filter(pk=sale.pk).update(
            _cached_subtotal=total_neto + total_descuento,
            _cached_discount=total_descuento,
            _cached_tax=total_iva,
            _cached_total=monto_total
        )
        sale.refresh_from_db()

        # C) Deducir stock real en depósito
        InventoryService().decrease_stock_from_sale(sale)

        # D) Crear Invoice borrador sin número secuencial
        invoice = Invoice.objects.create(
            sale=sale,
            customer=customer,
            emitida_por=user,
            tipo_comprobante=tipo_comprobante,
            punto_venta=punto_venta,
            numero_secuencial=None,
            number='',
            cliente_cuit=cliente_cuit,
            cliente_razon_social=cliente_razon_social,
            cliente_condicion_iva=condicion_iva,
            cliente_domicilio=cliente_domicilio,
            subtotal=total_neto + total_descuento,
            descuento_total=total_descuento,
            neto_gravado=total_neto,
            monto_iva=total_iva,
            total=monto_total,
            estado_fiscal='borrador',
            fecha_emision=date.today(),
            motivo=data.get('motivo', ''),
            observaciones=data.get('observaciones', '')
        )

        # E) Crear InvoiceItems
        for linea in lineas:
            InvoiceItem.objects.create(
                invoice=invoice,
                producto_nombre=linea['producto_nombre'],
                producto_codigo=linea['producto_codigo'],
                cantidad=linea['quantity'],
                precio_unitario=linea['unit_price'],
                descuento=linea['discount_value'],
                subtotal=linea['subtotal'],
                alicuota_iva=linea['alicuota_iva'],
                monto_iva=linea['monto_iva'],
                total=linea['total'],
                numero_linea=linea['numero_linea']
            )

        # F) Crear Comprobante ARCA borrador sin número
        comprobante = Comprobante.objects.create(
            empresa_cuit=config,
            sale=sale,
            tipo_compr=tipo_comprobante,
            punto_venta=punto_venta,
            numero=None,
            fecha_compr=date.today(),
            condicion_iva_receptor=MAPA_CONDICION_IVA_AFIP.get(condicion_iva, 5),
            doc_cliente_tipo=doc_tipo,
            doc_cliente=doc_nro,
            razon_social_cliente=cliente_razon_social,
            monto_neto=total_neto,
            monto_iva=total_iva,
            monto_total=monto_total,
            estado='BORRADOR',
            usuario_creacion=user.get_full_name() or user.username,
        )

        for linea in lineas:
            ComprobRenglon.objects.create(
                comprobante=comprobante,
                numero_linea=linea['numero_linea'],
                descripcion=linea['producto_nombre'],
                cantidad=linea['quantity'],
                precio_unitario=linea['unit_price'],
                subtotal=linea['subtotal'],
                alicuota_iva=linea['alicuota_iva'],
            )

        invoice.comprobante_arca = comprobante
        invoice.save(update_fields=['comprobante_arca'])
        Sale.objects.filter(pk=sale.pk).update(fiscal_status='pending')

        # G) Si se marca como pagado inmediatamente y no es cuenta corriente
        if is_paid and not is_credit:
            alloc_dict = {'sale_id': sale.id, 'amount': monto_total}
            if invoice.estado_fiscal == 'autorizada':
                alloc_dict['invoice_id'] = invoice.id
            inv_label = invoice.number or f'Borrador #{invoice.id}'
            PaymentService.create_payment_with_allocations(
                amount=monto_total,
                user=user,
                allocations=[alloc_dict],
                customer=customer,
                method=payment_method,
                reference=data.get('payment_reference', ''),
                date=date.today(),
                notes=f"Cobro inmediato por Factura Directa {inv_label}"
            )

    # 8. Emisión en ARCA
    if emitir_arca:
        if async_emission:
            try:
                from afip.tasks import emitir_comprobante_async
                emitir_comprobante_async.delay(
                    empresa_cuit=config.empresa_cuit,
                    comprobante_id=comprobante.id
                )
            except Exception as exc:
                logger.error(f'[BILLS] Error encolando tarea Celery para factura directa {invoice.id}: {exc}')
        else:
            try:
                from afip.services.facturacion_service import FacturacionService
                service = FacturacionService(config.empresa_cuit)
                resultado = service.emitir_comprobante(comprobante.id)
                if resultado.get('success'):
                    _actualizar_post_autorizacion(invoice, comprobante, resultado)
                else:
                    comprobante.refresh_from_db()
                    if comprobante.estado == 'PENDIENTE':
                        invoice.estado_fiscal = 'pendiente'
                        invoice.observaciones_afip = resultado.get(
                            'error',
                            'Emisión incierta en ARCA — pendiente de verificación.',
                        )
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                    else:
                        invoice.estado_fiscal = 'rechazada'
                        invoice.observaciones_afip = resultado.get('error', 'Rechazado por ARCA')
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
            except Exception as exc:
                logger.error(f'[BILLS] Error emitiendo sync factura directa: {exc}')
                comprobante.refresh_from_db()
                invoice.estado_fiscal = 'pendiente' if comprobante.estado == 'PENDIENTE' else 'rechazada'
                invoice.save(update_fields=['estado_fiscal'])

    inv_label = invoice.number or f'Borrador #{invoice.id}'
    return {
        'success': True,
        'invoice_id': invoice.id,
        'sale_id': sale.id,
        'comprobante_id': comprobante.id,
        'number': invoice.number,
        'message': f'Factura directa {inv_label} creada correctamente.',
    }


def emitir_nota_credito_standalone(data: dict, user, emitir_arca: bool = True, async_emission: bool = True) -> dict:
    """
    Emite una Nota de Crédito standalone (no vinculada a una anulación de venta).
    Utilizada para descuentos comerciales, bonificaciones por volumen de fin de mes,
    ajustes fiscales, etc.
    
    Regla AFIP para CbtesAsoc:
      - NC A (código 3): AFIP exige obligatoriamente referenciar una factura previa.
      - NC B (código 8): CbtesAsoc es opcional.
      
    No devuelve stock ni cancela ventas.
    Acredita el saldo a favor en la cuenta del cliente como un Payment confirmado.
    """
    from bills.models import Invoice, InvoiceItem
    from afip.models import Comprobante, ComprobRenglon, ConfiguracionARCA
    from afip.utils.fiscal_utils import mapear_tipo_documento
    from payments.services import PaymentService
    from customers.models import Customer

    customer_id = data.get('customer_id')
    if not customer_id:
        raise ValueError("Se requiere seleccionar un cliente registrado para emitir una Nota de Crédito.")

    try:
        customer = Customer.objects.get(id=customer_id)
    except Customer.DoesNotExist:
        raise ValueError(f"El cliente #{customer_id} no existe.")

    motivo = (data.get('motivo') or '').strip()
    if not motivo:
        raise ValueError("Debe ingresar un motivo para la Nota de Crédito (ej: Descuento por volumen).")

    items_raw = data.get('items', [])
    if not items_raw or len(items_raw) == 0:
        raise ValueError("Debe incluir al menos un renglón descriptivo.")

    # 1. Determinar tipo de NC y validar comprobante asociado (N2 Ley 27.618)
    condicion_iva = customer.tax_condition
    factura_ref_id = data.get('factura_referencia_id')
    factura_ref = None
    cbte_asoc_tipo = None
    cbte_asoc_pto_vta = None
    cbte_asoc_numero = None

    if factura_ref_id:
        try:
            factura_ref = Invoice.objects.select_related('comprobante_arca').get(id=factura_ref_id)
        except Invoice.DoesNotExist:
            raise ValueError(f"La factura de referencia #{factura_ref_id} no existe.")

        if factura_ref.customer_id != customer.id:
            raise ValueError(f"La factura {factura_ref.number} no pertenece al cliente {customer.business_name}.")
        if factura_ref.estado_fiscal != 'autorizada':
            raise ValueError(f"La factura de referencia {factura_ref.number} no está autorizada en AFIP.")
        if factura_ref.tipo_comprobante not in (1, 6, 81, 82, 83):
            raise ValueError(
                f"El comprobante {factura_ref.number} (tipo {factura_ref.tipo_comprobante}) "
                f"no es una factura válida para asociar a una Nota de Crédito."
            )

        # REGLA: Cuando existe factura asociada, la clase de NC deriva de esa factura
        # (WSFEv1 rechaza asociar NC A a una Factura B histórica).
        nc_tipo = 3 if factura_ref.tipo_comprobante in (1, 81) else 8
        cbte_asoc_tipo = factura_ref.tipo_comprobante
        cbte_asoc_pto_vta = factura_ref.punto_venta
        cbte_asoc_numero = factura_ref.numero_secuencial
    else:
        if condicion_iva in ('RI', 'MONO'):
            raise ValueError(
                "Para emitir una Nota de Crédito A (RI o Monotributo Ley 27.618), "
                "ARCA exige indicar una factura de referencia asociada."
            )
        nc_tipo = 8  # Nota de Crédito B (CF / EX / NR)

    # 3. Configuración ARCA (autoridad exclusiva sobre punto_venta)
    try:
        config = ConfiguracionARCA.objects.get(activo=True)
    except ConfiguracionARCA.DoesNotExist:
        raise ValueError('No hay configuración ARCA activa.')
    except ConfiguracionARCA.MultipleObjectsReturned:
        config = ConfiguracionARCA.objects.filter(activo=True).first()

    pv_solicitado = data.get('punto_venta')
    if pv_solicitado is not None and int(pv_solicitado) != config.punto_venta:
        raise ValueError(
            f'Punto de venta {pv_solicitado} no habilitado. '
            f'Punto de venta activo: {config.punto_venta}.'
        )
    punto_venta = config.punto_venta
    cliente_cuit = customer.cuit_cuil.replace('-', '') if customer.cuit_cuil else ''
    cliente_razon_social = customer.business_name
    cliente_domicilio = customer.billing_address or ''

    doc_tipo, doc_nro = mapear_tipo_documento(condicion_iva, cliente_cuit)

    # 4. Calcular renglones descriptivos libres
    lineas = []
    total_neto = Decimal('0.00')
    total_iva = Decimal('0.00')

    for idx, item in enumerate(items_raw, start=1):
        desc = (item.get('descripcion') or '').strip()
        if not desc:
            raise ValueError(f"Línea {idx}: La descripción del renglón es obligatoria.")

        cantidad = Decimal(str(item.get('cantidad', 1)))
        if cantidad <= 0:
            raise ValueError(f"Línea {idx}: La cantidad debe ser mayor a 0.")

        unit_price = Decimal(str(item.get('precio_unitario', 0)))
        if unit_price <= 0:
            raise ValueError(f"Línea {idx}: El precio/monto unitario debe ser mayor a 0.")

        tax_pct = Decimal(str(item.get('tax_percentage', 21.00)))

        subtotal_linea = (cantidad * unit_price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        iva_monto = (subtotal_linea * (tax_pct / Decimal('100'))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        total_linea = subtotal_linea + iva_monto

        lineas.append({
            'numero_linea': idx,
            'descripcion': desc,
            'cantidad': cantidad,
            'precio_unitario': unit_price,
            'subtotal': subtotal_linea,
            'alicuota_iva': tax_pct,
            'monto_iva': iva_monto,
            'total': total_linea
        })

        total_neto += subtotal_linea
        total_iva += iva_monto

    monto_total = total_neto + total_iva

    # 5. Transacción atómica
    with transaction.atomic():
        # A) Invoice de NC en borrador sin número secuencial
        invoice = Invoice.objects.create(
            sale=None,
            customer=customer,
            emitida_por=user,
            tipo_comprobante=nc_tipo,
            punto_venta=punto_venta,
            numero_secuencial=None,
            number='',
            cliente_cuit=cliente_cuit,
            cliente_razon_social=cliente_razon_social,
            cliente_condicion_iva=condicion_iva,
            cliente_domicilio=cliente_domicilio,
            subtotal=total_neto,
            descuento_total=Decimal('0.00'),
            neto_gravado=total_neto,
            monto_iva=total_iva,
            total=monto_total,
            estado_fiscal='borrador',
            fecha_emision=date.today(),
            motivo=motivo,
            observaciones=data.get('observaciones', '')
        )

        # B) InvoiceItems
        for linea in lineas:
            InvoiceItem.objects.create(
                invoice=invoice,
                producto_nombre=linea['descripcion'],
                producto_codigo='',  # Descriptivo libre
                cantidad=linea['cantidad'],
                precio_unitario=linea['precio_unitario'],
                descuento=Decimal('0.00'),
                subtotal=linea['subtotal'],
                alicuota_iva=linea['alicuota_iva'],
                monto_iva=linea['monto_iva'],
                total=linea['total'],
                numero_linea=linea['numero_linea']
            )

        # C) Comprobante ARCA borrador sin número
        comprobante = Comprobante.objects.create(
            empresa_cuit=config,
            sale=None,
            tipo_compr=nc_tipo,
            punto_venta=punto_venta,
            numero=None,
            fecha_compr=date.today(),
            condicion_iva_receptor=MAPA_CONDICION_IVA_AFIP.get(condicion_iva, 5),
            doc_cliente_tipo=doc_tipo,
            doc_cliente=doc_nro,
            razon_social_cliente=cliente_razon_social,
            monto_neto=total_neto,
            monto_iva=total_iva,
            monto_total=monto_total,
            estado='BORRADOR',
            usuario_creacion=user.get_full_name() or user.username,
            cbte_asoc_tipo=cbte_asoc_tipo,
            cbte_asoc_pto_vta=cbte_asoc_pto_vta,
            cbte_asoc_numero=cbte_asoc_numero,
        )

        for linea in lineas:
            ComprobRenglon.objects.create(
                comprobante=comprobante,
                numero_linea=linea['numero_linea'],
                descripcion=linea['descripcion'],
                cantidad=linea['cantidad'],
                precio_unitario=linea['precio_unitario'],
                subtotal=linea['subtotal'],
                alicuota_iva=linea['alicuota_iva'],
            )

        invoice.comprobante_arca = comprobante
        invoice.save(update_fields=['comprobante_arca'])

        # D) Acreditar saldo a favor en cuenta corriente del cliente (Payment confirmado)
        PaymentService.registrar_credito_nc_standalone(
            customer=customer,
            nc_invoice=invoice,
            user=user,
            motivo=motivo
        )

    # 6. Emisión en ARCA
    if emitir_arca:
        if async_emission:
            try:
                from afip.tasks import emitir_comprobante_async
                emitir_comprobante_async.delay(
                    empresa_cuit=config.empresa_cuit,
                    comprobante_id=comprobante.id
                )
            except Exception as exc:
                logger.error(f'[BILLS] Error encolando tarea Celery para NC {invoice.id}: {exc}')
        else:
            try:
                from afip.services.facturacion_service import FacturacionService
                service = FacturacionService(config.empresa_cuit)
                resultado = service.emitir_comprobante(comprobante.id)
                if resultado.get('success'):
                    _actualizar_post_autorizacion(invoice, comprobante, resultado)
                else:
                    comprobante.refresh_from_db()
                    if comprobante.estado == 'PENDIENTE':
                        invoice.estado_fiscal = 'pendiente'
                        invoice.observaciones_afip = resultado.get(
                            'error',
                            'Emisión incierta en ARCA — pendiente de verificación.',
                        )
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                    else:
                        invoice.estado_fiscal = 'rechazada'
                        invoice.observaciones_afip = resultado.get('error', 'Rechazado por ARCA')
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
            except Exception as exc:
                logger.error(f'[BILLS] Error emitiendo sync NC standalone: {exc}')
                comprobante.refresh_from_db()
                invoice.estado_fiscal = 'pendiente' if comprobante.estado == 'PENDIENTE' else 'rechazada'
                invoice.save(update_fields=['estado_fiscal'])

    inv_label = invoice.number or f'Borrador #{invoice.id}'
    return {
        'success': True,
        'invoice_id': invoice.id,
        'comprobante_id': comprobante.id,
        'number': invoice.number,
        'message': f'Nota de Crédito {inv_label} creada correctamente.',
    }


