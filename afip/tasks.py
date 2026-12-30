"""
afip/tasks.py
==============
Tareas Celery para facturación electrónica ARCA/AFIP.

Las tareas asíncronas son fundamentales en producción:
  - La emisión a ARCA puede tardar 5-30 segundos
  - El usuario no debe esperarla de forma síncrona
  - Si ARCA falla, Celery reintenta automáticamente

Configuración requerida en settings.py:
    CELERY_BROKER_URL = 'redis://redis:6379/0'
    CELERY_BEAT_SCHEDULE = {
        'renovar-tokens-afip': {
            'task': 'afip.tasks.renovar_tokens_expirados',
            'schedule': crontab(minute='*/30'),  # cada 30 minutos
        },
    }

Uso:
    from afip.tasks import emitir_comprobante_async
    task = emitir_comprobante_async.delay(comprobante_id=42, empresa_cuit='20180545574')
    # ... más adelante ...
    resultado = task.get()
"""

import logging

from celery import shared_task
from celery.exceptions import MaxRetriesExceededError

logger = logging.getLogger(__name__)

# Tiempo de espera entre reintentos de Celery (en segundos)
# (adicional a los reintentos internos del FacturacionService)
BACKOFF_CELERY = 60  # 1 minuto entre reintentos Celery


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=BACKOFF_CELERY,
    name='afip.emitir_comprobante',
    queue='afip',                   # Cola separada para tareas AFIP
    time_limit=270,                 # Kill si tarda más de 4m30s (> lock 240s)
    soft_time_limit=240,            # Alineado con EMISSION_LOCK_TIMEOUT_SEG
)
def emitir_comprobante_async(self, comprobante_id: int, empresa_cuit: str) -> dict:
    """
    Emite un comprobante a ARCA de forma asíncrona.

    Args:
        comprobante_id: PK del modelo Comprobante
        empresa_cuit:   CUIT sin guiones (ej: '20180545574')

    Returns:
        dict con success, cae, fecha_vto_cae, error

    Uso desde Django:
        from afip.tasks import emitir_comprobante_async
        emitir_comprobante_async.delay(
            comprobante_id=comprobante.pk,
            empresa_cuit='20180545574'
        )
    """
    from afip.services.facturacion_service import FacturacionService
    from afip.utils.exceptions import ConfiguracionARCAFaltanteException

    logger.info(
        f"[Celery/afip] Iniciando emisión – comprobante_id={comprobante_id}, "
        f"empresa={empresa_cuit} (intento {self.request.retries + 1})"
    )

    try:
        service = FacturacionService(empresa_cuit)
        resultado = service.emitir_comprobante(comprobante_id)

        if resultado['success']:
            logger.info(
                f"[Celery/afip] ✅ Comprobante {comprobante_id} autorizado. "
                f"CAE: {resultado['cae']}"
            )
            # ── Propagar estado a Invoice y Sale ──
            try:
                from bills.models import Invoice
                from afip.models import Comprobante
                from sales.models import Sale

                comprobante = Comprobante.objects.get(pk=comprobante_id)
                invoice = Invoice.objects.filter(comprobante_arca=comprobante).first()
                if invoice:
                    invoice.estado_fiscal = 'autorizada'
                    invoice.cae = resultado.get('cae', '')
                    invoice.cae_vencimiento = resultado.get('fecha_vto_cae')
                    # Actualizar número de factura si está disponible
                    if comprobante.numero:
                        invoice.numero_secuencial = comprobante.numero
                        invoice.number = f'{comprobante.punto_venta:04d}-{comprobante.numero:08d}'
                    invoice.observaciones_afip = ''
                    fields = ['estado_fiscal', 'cae', 'cae_vencimiento', 'observaciones_afip', 'number', 'numero_secuencial']
                    invoice.save(update_fields=fields)
                    # Actualizar estado fiscal de la venta
                    if comprobante.sale_id:
                        Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='authorized')
                    logger.info(f"[Celery/afip] ✅ Invoice {invoice.id} → autorizada (CAE: {resultado['cae']})")
                else:
                    logger.warning(f"[Celery/afip] No se encontró Invoice para comprobante {comprobante_id}")
            except Exception as prop_exc:
                logger.exception(f"[Celery/afip] Error propagando estado: {prop_exc}")
        else:
            logger.error(
                f"[Celery/afip] Comprobante {comprobante_id} no autorizado "
                f"(outcome={resultado.get('outcome')}): {resultado['error']}"
            )
            # ── Propagar estado real sin sobrescribir PENDIENTE incierto como RECHAZADO ──
            try:
                from bills.models import Invoice
                from afip.models import Comprobante
                from sales.models import Sale

                comprobante = Comprobante.objects.get(pk=comprobante_id)
                invoice = Invoice.objects.filter(comprobante_arca=comprobante).first()
                if comprobante.estado == 'PENDIENTE':
                    if invoice:
                        invoice.estado_fiscal = 'pendiente'
                        invoice.observaciones_afip = resultado.get(
                            'error',
                            'Respuesta incierta de ARCA — pendiente de verificación.',
                        )
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                    if comprobante.sale_id:
                        Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='pending')
                else:
                    if invoice:
                        invoice.estado_fiscal = 'rechazada'
                        if hasattr(invoice, 'observaciones_afip'):
                            invoice.observaciones_afip = resultado.get('error', 'Rechazado por ARCA')
                        invoice.save(
                            update_fields=['estado_fiscal', 'observaciones_afip']
                            if hasattr(invoice, 'observaciones_afip')
                            else ['estado_fiscal']
                        )
                    if comprobante.sale_id:
                        Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='rejected')
            except Exception as prop_exc:
                logger.exception(f"[Celery/afip] Error propagando estado no autorizado: {prop_exc}")

        return resultado

    except ConfiguracionARCAFaltanteException as exc:
        # No tiene sentido reintentar: falta configuración
        logger.error(f"[Celery/afip] Configuración faltante, no se reintenta: {exc}")
        return {
            'success': False,
            'error': str(exc),
            'cae': None,
            'fecha_vto_cae': None,
        }

    except Exception as exc:
        logger.exception(
            f"[Celery/afip] Error inesperado en intento {self.request.retries + 1}: {exc}"
        )
        try:
            raise self.retry(exc=exc, countdown=BACKOFF_CELERY * (self.request.retries + 1))
        except MaxRetriesExceededError:
            error_msg = f"Agotados reintentos Celery ({self.max_retries}): {exc}"
            logger.error(
                f"[Celery/afip] Agotados {self.max_retries} reintentos para "
                f"comprobante {comprobante_id}: {exc}"
            )
            # Marcar RECHAZADO solo si NO tiene un número en vuelo pendiente de conciliar
            try:
                from bills.models import Invoice
                from afip.models import Comprobante
                from sales.models import Sale

                comprobante = Comprobante.objects.get(pk=comprobante_id)
                invoice = Invoice.objects.filter(comprobante_arca=comprobante).first()
                if comprobante.estado == 'PENDIENTE' and comprobante.numero:
                    if invoice:
                        invoice.estado_fiscal = 'pendiente'
                        invoice.observaciones_afip = (
                            f"{error_msg} — requiere conciliación en ARCA antes de reintentar."
                        )
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                else:
                    comprobante.marcar_como_rechazado(
                        error_msg=error_msg,
                        respuesta_json={'error': error_msg},
                        liberar_numero=True,
                    )
                    if invoice:
                        invoice.estado_fiscal = 'rechazada'
                        invoice.observaciones_afip = error_msg
                        invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                    if comprobante.sale_id:
                        Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='rejected')
            except Exception as mark_exc:
                logger.exception(f"[Celery/afip] Error marcando estado tras MaxRetriesExceeded: {mark_exc}")

            return {
                'success': False,
                'error': error_msg,
                'cae': None,
                'fecha_vto_cae': None,
            }


@shared_task(
    name='afip.renovar_tokens_expirados',
    queue='afip',
    time_limit=60,
)
def renovar_tokens_expirados() -> dict:
    """
    Tarea periódica (Celery Beat) que renueva tokens WSAA próximos a vencer.

    Debe programarse cada 30 minutos en CELERY_BEAT_SCHEDULE.
    Evita que el primer comprobante de cada turno tenga latencia extra
    mientras espera obtener un token nuevo.

    Retorna: dict con tokens renovados y errores
    """
    from django.utils import timezone
    from datetime import timedelta
    from afip.models import WSAAToken, ConfiguracionARCA
    from afip.clients.wsaa_client import WSAAClient

    logger.info("[Celery/afip] Verificando tokens WSAA próximos a vencer...")

    renovados = []
    errores = []

    # Busca tokens que vencen en menos de 2 horas
    limite = timezone.now() + timedelta(hours=2)
    tokens_proximos = WSAAToken.objects.filter(expira_en__lte=limite)

    for token_obj in tokens_proximos:
        try:
            config = ConfiguracionARCA.objects.get(
                empresa_cuit=token_obj.cuit,
                ambiente=token_obj.ambiente,
                activo=True,
            )
        except ConfiguracionARCA.DoesNotExist:
            logger.debug(
                f"[Celery/afip] Sin configuración activa para "
                f"{token_obj.cuit}/{token_obj.ambiente} – skip"
            )
            continue

        client = WSAAClient(
            ambiente=token_obj.ambiente,
            cert_path=config.ruta_certificado,
            cuit=token_obj.cuit,
        )

        resultado = client.obtener_ticket_acceso(
            servicio=token_obj.servicio,
            usar_cache=False,  # fuerza renovación
        )

        if resultado['success']:
            logger.info(
                f"[Celery/afip] ✓ Token renovado: {token_obj.cuit}/{token_obj.servicio}"
            )
            renovados.append(f"{token_obj.cuit}/{token_obj.servicio}")
        else:
            logger.error(
                f"[Celery/afip] ✗ Error renovando {token_obj.cuit}/{token_obj.servicio}: "
                f"{resultado['error']}"
            )
            errores.append(f"{token_obj.cuit}: {resultado['error']}")

    resumen = {'renovados': renovados, 'errores': errores}
    logger.info(f"[Celery/afip] Renovación completada: {resumen}")
    return resumen


@shared_task(
    name='afip.consultar_ultimo_numero',
    queue='afip',
    time_limit=60,
)
def consultar_ultimo_numero_async(empresa_cuit: str, tipo_compr: int) -> dict:
    """
    Tarea auxiliar para consultar el último número autorizado de forma asíncrona.
    Útil al inicio del día o tras reiniciar el servidor.

    Args:
        empresa_cuit: CUIT sin guiones
        tipo_compr:   Tipo de comprobante (1=Factura A, 6=Factura B, etc.)
    """
    from afip.services.facturacion_service import FacturacionService

    try:
        service = FacturacionService(empresa_cuit)
        return service.consultar_ultimo_numero(tipo_compr)
    except Exception as exc:
        logger.exception(f"[Celery/afip] Error consultando último número: {exc}")
        return {'success': False, 'error': str(exc), 'ultimo_numero': None}


@shared_task(
    name='afip.reconciliar_comprobantes_pendientes',
    queue='afip',
    time_limit=300,
)
def reconciliar_comprobantes_pendientes() -> dict:
    """
    Reconcilia comprobantes atascados en estado PENDIENTE (>10 min sin actualizar).

    # REGLA: Si el comprobante tiene número asignado (>=1), jamás se marca como
    # RECHAZADO sin consultar antes FECompConsultar en ARCA.
    """
    from datetime import timedelta
    from django.utils import timezone
    from afip.models import Comprobante
    from afip.services.facturacion_service import FacturacionService
    from afip.utils.exceptions import ComprobantePendienteException
    from bills.models import Invoice
    from sales.models import Sale

    limite = timezone.now() - timedelta(minutes=10)
    atascados = Comprobante.objects.filter(
        estado='PENDIENTE',
        actualizado_en__lt=limite,
    ).order_by('id')

    reconciliados = []
    errores = []

    for comprobante in atascados:
        try:
            # Si nunca tuvo número positivo asignado, no se envió a ARCA: liberar directo
            if not comprobante.numero or comprobante.numero <= 0:
                error_msg = (
                    "Comprobante atascado en PENDIENTE sin número asignado "
                    "(no enviado a ARCA). Liberado automáticamente."
                )
                comprobante.marcar_como_rechazado(
                    error_msg=error_msg,
                    respuesta_json={
                        'reconciliacion': 'automatica_sin_numero',
                        'timestamp': str(timezone.now()),
                    },
                    liberar_numero=True,
                )
                invoice = Invoice.objects.filter(comprobante_arca=comprobante).first()
                if invoice:
                    invoice.estado_fiscal = 'rechazada'
                    invoice.observaciones_afip = error_msg
                    invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                if comprobante.sale_id:
                    Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='rejected')
                reconciliados.append(comprobante.numero_completo)
                logger.warning(
                    f"[Celery/afip] Comprobante sin número {comprobante.id} "
                    f"marcado como RECHAZADO tras >10min en PENDIENTE"
                )
                continue

            service = FacturacionService(comprobante.empresa_cuit_id)
            res = service.conciliar_comprobante_pendiente(comprobante.id)
            comprobante.refresh_from_db()
            invoice = Invoice.objects.filter(comprobante_arca=comprobante).first()

            if res.get('outcome') == 'AUTHORIZED':
                if invoice:
                    invoice.estado_fiscal = 'autorizada'
                    invoice.cae = comprobante.cae
                    invoice.cae_vencimiento = comprobante.fecha_vto_cae
                    invoice.numero_secuencial = comprobante.numero
                    invoice.number = comprobante.numero_completo
                    invoice.observaciones_afip = ''
                    invoice.save(update_fields=[
                        'estado_fiscal', 'cae', 'cae_vencimiento',
                        'numero_secuencial', 'number', 'observaciones_afip',
                    ])
                if comprobante.sale_id:
                    Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='authorized')
                reconciliados.append(comprobante.numero_completo)
            elif res.get('outcome') == 'REJECTED_BY_ARCA':
                if invoice:
                    invoice.estado_fiscal = 'rechazada'
                    invoice.observaciones_afip = res.get('error', '')
                    invoice.save(update_fields=['estado_fiscal', 'observaciones_afip'])
                if comprobante.sale_id:
                    Sale.objects.filter(pk=comprobante.sale_id).update(fiscal_status='rejected')
                reconciliados.append(comprobante.numero_completo)
        except ComprobantePendienteException as exc:
            # Fail-closed: dejar en PENDIENTE hasta revisión o próxima corrida
            errores.append(f"{comprobante.numero_completo}: {exc}")
            logger.warning(
                f"[Celery/afip] Comprobante {comprobante.numero_completo} sigue PENDIENTE: {exc}"
            )
        except Exception as exc:
            errores.append(f"{comprobante.numero_completo}: {exc}")
            logger.error(
                f"[Celery/afip] Error reconciliando {comprobante.numero_completo}: {exc}",
                exc_info=True,
            )

    resumen = {'reconciliados': reconciliados, 'errores': errores}
    logger.info(f"[Celery/afip] Reconciliación completada: {resumen}")
    return resumen


@shared_task(
    name='afip.verificar_certificados_arca',
    queue='afip',
    time_limit=60,
)
def verificar_certificados_arca_task(dias_alerta: int = 30) -> dict:
    """
    Tarea diaria (Celery Beat) que monitorea la vigencia de certificados X.509 ARCA.

    Qué: Ejecuta `verificar_certificados_arca` y envía correo a ADMINS si hay
    certificados próximos a vencer o errores de verificación.
    Por qué: Evita interrupciones silenciosas de facturación por vencimiento del `.pem`.
    """
    from django.core.mail import mail_admins
    from afip.services.certificado_service import verificar_certificados_arca

    resultado = verificar_certificados_arca(dias_alerta=dias_alerta)
    por_vencer = resultado['por_vencer']
    errores = resultado['errores']

    if por_vencer or errores:
        lines = [
            f"Se detectaron {len(por_vencer)} certificado(s) próximos a vencer "
            f"y {len(errores)} error(es) de verificación ARCA.\n",
        ]
        for item in por_vencer:
            lines.append(
                f"• [POR VENCER] CUIT {item['cuit']} ({item['ambiente']}): "
                f"vence el {item['fecha_str']} ({item['dias_restantes']} días)"
            )
        for item in errores:
            lines.append(
                f"• [ERROR] CUIT {item['cuit']} ({item['ambiente']}): {item['error']}"
            )

        subject = "⚠️ ALERTA ARCA: Revisión de Certificados X.509"
        mail_admins(subject=subject, message='\n'.join(lines), fail_silently=True)
        logger.warning(
            "[Celery/afip] Alerta de certificados enviada a admins "
            "(por_vencer=%d, errores=%d)",
            len(por_vencer),
            len(errores),
        )
    else:
        logger.info(
            "[Celery/afip] Verificación de certificados OK (%d activo(s))",
            len(resultado['ok']),
        )

    return resultado
