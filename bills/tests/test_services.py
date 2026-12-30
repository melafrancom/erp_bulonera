from datetime import date
from unittest.mock import patch
from django.test import TestCase
from bills.services import facturar_venta
from sales.models import Sale
from core.models import User
from afip.models import ConfiguracionARCA
from decimal import Decimal
from bills.models import Invoice

class TestFacturarVenta(TestCase):
    """TC-FS001 al TC-FS004: Tests del servicio de facturación"""
    
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='password')
        # Venta básica (sin ítems todavía, pero para este test alcanza el estado)
        self.sale = Sale.objects.create(
            number='V-0001',
            status='draft',
            created_by=self.user,
            payment_method='cash'
        )

    def test_facturar_venta_sin_configuracion_arca_lanza_error(self):
        """TC-FS001: Sin ConfiguracionARCA activa, debe lanzar ValueError"""
        # Arrange: Sale en estado correcto (confirmed) para que no falle por estado
        self.sale.status = 'confirmed'
        self.sale.save()
        
        # Act + Assert
        with self.assertRaises(ValueError) as cm:
            facturar_venta(sale=self.sale, user=self.user)
        
        self.assertIn('No hay configuración ARCA activa', str(cm.exception))

    def test_facturar_venta_ya_facturada_lanza_error(self):
        """TC-FS002: Venta con factura previa debe lanzar ValueError"""
        # Arrange
        self.sale.status = 'confirmed'
        self.sale.save(update_fields=['status'])
        Invoice.objects.create(
            sale=self.sale,
            tipo_comprobante=1,
            punto_venta=1,
            numero_secuencial=1,
            number='0001-00000001',
            estado_fiscal='autorizada',
            total=Decimal('100.00'),
        )

        # Act + Assert
        with self.assertRaises(ValueError) as cm:
            facturar_venta(sale=self.sale, user=self.user)

        self.assertIn('ya tiene factura', str(cm.exception))

    def test_facturar_venta_cuit_emisor_igual_receptor_lanza_error(self):
        """TC-FS003: CUIT emisor == CUIT receptor debe ser rechazado localmente"""
        # Arrange
        config = ConfiguracionARCA.objects.create(
            empresa_cuit='20180545574',
            punto_venta=1,
            activo=True
        )
        self.sale.status = 'confirmed'
        self.sale.customer_cuit = '20180545574' # Mismo que emisor
        self.sale.save()
        
        # Act + Assert
        with self.assertRaises(ValueError) as cm:
            facturar_venta(sale=self.sale, user=self.user)
        
        self.assertIn('No se puede emitir una factura donde el receptor', str(cm.exception))

class TestAnularFacturaNC(TestCase):
    """Pruebas de anulación de factura y propagación de condición IVA en Nota de Crédito"""

    def setUp(self):
        self.user = User.objects.create_user(username='testadmin', password='password')
        self.config = ConfiguracionARCA.objects.create(
            empresa_cuit='20180545574',
            punto_venta=1,
            activo=True
        )

    @patch('afip.services.facturacion_service.FacturacionService.emitir_comprobante')
    def test_anular_factura_propaga_condicion_iva_receptor(self, mock_emitir):
        from bills.services import anular_factura_y_venta
        from afip.models import Comprobante

        def _simular_emision_arca(comp_id):
            comp = Comprobante.objects.get(pk=comp_id)
            self.assertIsNone(comp.numero)  # Borrador nace sin número (B6)
            comp.numero = 1
            comp.marcar_como_autorizado(
                cae='74000000000001',
                fecha_vto_cae=date(2026, 8, 20),
                respuesta_json={'cae': '74000000000001'},
            )
            return {
                'success': True,
                'cae': '74000000000001',
                'fecha_vto_cae': date(2026, 8, 20),
            }

        mock_emitir.side_effect = _simular_emision_arca

        orig_comp = Comprobante.objects.create(
            empresa_cuit=self.config,
            tipo_compr=1, # Factura A
            punto_venta=1,
            numero=10,
            fecha_compr=date.today(),
            condicion_iva_receptor=1, # RI
            doc_cliente_tipo=80,
            doc_cliente='30711111112',
            razon_social_cliente='Cliente RI SA',
            monto_neto=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            monto_total=Decimal('121.00'),
            estado='AUTORIZADO',
            cae='74000000000000'
        )

        invoice = Invoice.objects.create(
            comprobante_arca=orig_comp,
            tipo_comprobante=1,
            punto_venta=1,
            numero_secuencial=10,
            number='0001-00000010',
            estado_fiscal='autorizada',
            total=Decimal('121.00')
        )

        res = anular_factura_y_venta(invoice.id, self.user)
        self.assertTrue(res['success'])

        nc_comp = Comprobante.objects.filter(tipo_compr=3).first() # NC A
        self.assertIsNotNone(nc_comp)
        self.assertEqual(nc_comp.condicion_iva_receptor, 1)
        self.assertGreaterEqual(nc_comp.numero, 1) # No es 0 (MED-02)


class TestReintentarFactura(TestCase):
    """Pruebas para la función reintentar_factura()"""

    def setUp(self):
        self.user = User.objects.create_user(username='retryuser', password='password')
        self.config = ConfiguracionARCA.objects.create(
            empresa_cuit='20180545574',
            punto_venta=1,
            activo=True
        )

    @patch('afip.services.facturacion_service.FacturacionService.emitir_comprobante')
    def test_reintentar_factura_ejecuta_correctamente_sin_nameerror(self, mock_emitir):
        from bills.services import reintentar_factura
        from afip.models import Comprobante

        mock_emitir.return_value = {
            'success': True,
            'cae': '74111111111111',
            'fecha_vto_cae': date(2026, 8, 30),
        }

        comp = Comprobante.objects.create(
            empresa_cuit=self.config,
            tipo_compr=6, # Factura B
            punto_venta=1,
            numero=1,
            fecha_compr=date.today(),
            doc_cliente_tipo=99,
            doc_cliente='0',
            monto_neto=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            monto_total=Decimal('121.00'),
            estado='RECHAZADO'
        )

        invoice = Invoice.objects.create(
            comprobante_arca=comp,
            tipo_comprobante=6,
            punto_venta=1,
            numero_secuencial=1,
            number='0001-00000001',
            estado_fiscal='rechazada',
            total=Decimal('121.00')
        )

        res = reintentar_factura(invoice.id)
        self.assertTrue(res['success'])
        self.assertIn('emitida y autorizada', res['message'])

class TestRegistroManualTicket(TestCase):
    """Pruebas para registro manual de tickets fiscales"""

    def setUp(self):
        from core.models import User
        self.user = User.objects.create_user(username='testuser', password='password')

    def test_get_next_ticket_number_returns_1_if_no_tickets(self):
        from bills.services import get_next_ticket_number
        num = get_next_ticket_number(punto_venta=1, tipo_comprobante=83)
        self.assertEqual(num, 1)

    def test_get_next_ticket_number_increments_from_last(self):
        from bills.services import get_next_ticket_number
        from bills.models import Invoice
        Invoice.objects.create(
            tipo_comprobante=83, punto_venta=1, numero_secuencial=150,
            number='0001-00000150', comprobante_arca=None, total=100
        )
        num = get_next_ticket_number(punto_venta=1, tipo_comprobante=83)
        self.assertEqual(num, 151)

    def test_register_manual_ticket_creates_invoice_authorized(self):
        from bills.services import register_manual_ticket
        from sales.models import Sale, SaleItem, Product
        from decimal import Decimal

        sale = Sale.objects.create(
            number='VTA-TEST-001',
            status='confirmed',
            created_by=self.user,
        )
        product = Product.objects.create(name='Tornillo', sku='T001', price=100)
        SaleItem.objects.create(
            sale=sale, product=product,
            quantity=Decimal('10'), unit_price=Decimal('100'),
            tax_percentage=Decimal('21'),
        )

        invoice = register_manual_ticket(
            sale=sale,
            user=self.user,
            punto_venta=1,
            numero_ticket=1234,
            tipo_comprobante=83,
        )

        self.assertEqual(invoice.estado_fiscal, 'autorizada')
        self.assertIsNone(invoice.comprobante_arca)
        self.assertEqual(invoice.numero_secuencial, 1234)
        self.assertEqual(invoice.tipo_comprobante, 83)
        sale.refresh_from_db()
        self.assertEqual(sale.fiscal_status, 'authorized')

    def test_register_manual_ticket_fails_if_sale_not_confirmed(self):
        from bills.services import register_manual_ticket
        from sales.models import Sale

        sale = Sale.objects.create(
            number='VTA-TEST-002',
            status='draft',
            created_by=self.user,
        )

        with self.assertRaises(ValueError) as cm:
            register_manual_ticket(
                sale=sale, user=self.user, punto_venta=1,
                numero_ticket=1234, tipo_comprobante=83
            )
        self.assertIn('debe estar confirmada', str(cm.exception))

    def test_register_manual_ticket_fails_invalid_tipo(self):
        from bills.services import register_manual_ticket
        from sales.models import Sale

        sale = Sale.objects.create(
            number='VTA-TEST-003',
            status='confirmed',
            created_by=self.user,
        )

        with self.assertRaises(ValueError) as cm:
            register_manual_ticket(
                sale=sale, user=self.user, punto_venta=1,
                numero_ticket=1234, tipo_comprobante=1
            )
        self.assertIn('no es un código de ticket válido', str(cm.exception))

    def test_register_manual_ticket_fails_if_duplicate(self):
        from bills.services import register_manual_ticket
        from bills.models import Invoice
        from sales.models import Sale
        
        sale = Sale.objects.create(
            number='VTA-TEST-004',
            status='confirmed',
            created_by=self.user,
        )
        Invoice.objects.create(
            sale=sale, number='A-0001', tipo_comprobante=1, total=100
        )

        with self.assertRaises(ValueError) as cm:
            register_manual_ticket(
                sale=sale, user=self.user, punto_venta=1,
                numero_ticket=1234, tipo_comprobante=83
            )
        self.assertIn('ya tiene un comprobante registrado', str(cm.exception))


class TestFacturarVentaItemOverrides(TestCase):
    """Pruebas para facturar_venta con sobreescritura de nombres de producto (Feature 1)"""

    def setUp(self):
        from products.models import Product
        from sales.models import SaleItem

        self.user = User.objects.create_user(username='billinguser', password='password')
        self.config = ConfiguracionARCA.objects.create(
            empresa_cuit='20180545574',
            punto_venta=1,
            activo=True
        )
        self.product = Product.objects.create(
            code='BUL-88',
            name='Bulón Cabeza Hexagonal Calidad 8.8',
            price=Decimal('150.00'),
            tax_rate=Decimal('21.00')
        )
        self.sale = Sale.objects.create(
            number='V-0099',
            status='confirmed',
            created_by=self.user,
            payment_method='cash'
        )
        self.sale_item = SaleItem.objects.create(
            sale=self.sale,
            product=self.product,
            quantity=Decimal('10'),
            unit_price=Decimal('150.00'),
            unit_cost=Decimal('100.00'),
            tax_percentage=Decimal('21.00'),
            line_order=1
        )

    def test_facturar_venta_aplica_item_overrides_manteniendo_codigo_inmutable(self):
        from bills.services import facturar_venta
        from bills.models import InvoiceItem
        from afip.models import ComprobRenglon

        overrides = [
            {
                'sale_item_id': self.sale_item.id,
                'producto_nombre': 'Bulón Cabeza Hex. Calidad 8.8 - S/OC #9928'
            }
        ]

        res = facturar_venta(
            sale=self.sale,
            user=self.user,
            async_emission=False,
            item_overrides=overrides
        )
        self.assertTrue(res['success'])

        invoice_item = InvoiceItem.objects.get(invoice_id=res['invoice_id'])
        self.assertEqual(invoice_item.producto_nombre, 'Bulón Cabeza Hex. Calidad 8.8 - S/OC #9928')
        self.assertEqual(invoice_item.producto_codigo, 'BUL-88')

        comprob_renglon = ComprobRenglon.objects.get(comprobante_id=res['comprobante_id'])
        self.assertEqual(comprob_renglon.descripcion, 'Bulón Cabeza Hex. Calidad 8.8 - S/OC #9928')


class TestCrearFacturaDirecta(TestCase):
    """Pruebas para crear_factura_directa (Feature 2)"""

    def setUp(self):
        from products.models import Product
        from customers.models import Customer

        self.user = User.objects.create_user(username='directuser', password='password')
        self.config = ConfiguracionARCA.objects.create(
            empresa_cuit='20180545574',
            punto_venta=1,
            activo=True
        )
        self.product = Product.objects.create(
            code='TUER-12',
            name='Tuerca Autofrenante 1/2',
            price=Decimal('50.00'),
            cost=Decimal('30.00'),
            tax_rate=Decimal('21.00')
        )
        self.customer_ri = Customer.objects.create(
            business_name='Metalúrgica Centro SA',
            cuit_cuil='30711111112',
            tax_condition='RI',
            billing_address='Av. Siempre Viva 123',
            allow_credit=True,
            credit_limit=Decimal('50000.00')
        )

    def test_crear_factura_directa_responsable_inscripto_ok(self):
        from bills.services import crear_factura_directa
        from bills.models import Invoice, InvoiceItem
        from sales.models import Sale
        from payments.models import Payment

        payload = {
            'customer_id': self.customer_ri.id,
            'payment_method': 'cash',
            'is_paid': True,
            'items': [
                {
                    'product_code': 'TUER-12',
                    'producto_nombre': 'Tuerca Autofrenante 1/2 Pulgada Zincada',
                    'quantity': 100,
                    'unit_price': '50.00',
                    'discount_value': '0',
                    'tax_percentage': '21.00'
                }
            ],
            'observaciones': 'Entrega inmediata en mostrador'
        }

        res = crear_factura_directa(data=payload, user=self.user, emitir_arca=False)
        self.assertTrue(res['success'])

        invoice = Invoice.objects.get(id=res['invoice_id'])
        self.assertEqual(invoice.tipo_comprobante, 1)
        self.assertEqual(invoice.total, Decimal('6050.00'))

        item = invoice.items.first()
        self.assertEqual(item.producto_codigo, 'TUER-12')
        self.assertEqual(item.producto_nombre, 'Tuerca Autofrenante 1/2 Pulgada Zincada')

        sale = Sale.objects.get(id=res['sale_id'])
        self.assertEqual(sale.status, 'delivered')
        self.assertEqual(sale.customer, self.customer_ri)

        payment = Payment.objects.filter(customer=self.customer_ri).first()
        self.assertIsNotNone(payment)
        self.assertEqual(payment.amount, Decimal('6050.00'))

    def test_crear_factura_directa_codigo_inexistente_falla(self):
        from bills.services import crear_factura_directa

        payload = {
            'customer_id': self.customer_ri.id,
            'payment_method': 'cash',
            'items': [
                {
                    'product_code': 'CODIGO_FANTASMA_999',
                    'quantity': 1,
                    'unit_price': '10.00'
                }
            ]
        }

        with self.assertRaises(ValueError) as cm:
            crear_factura_directa(data=payload, user=self.user, emitir_arca=False)
        self.assertIn('no existe en el catálogo activo', str(cm.exception))

    def test_crear_factura_directa_cuenta_corriente_valida_credito(self):
        from bills.services import crear_factura_directa
        from sales.models import Sale

        payload = {
            'customer_id': self.customer_ri.id,
            'payment_method': 'account',
            'items': [
                {
                    'product_code': 'TUER-12',
                    'quantity': 10,
                    'unit_price': '50.00',
                    'tax_percentage': '21.00'
                }
            ]
        }

        res = crear_factura_directa(data=payload, user=self.user, emitir_arca=False)
        self.assertTrue(res['success'])

        sale = Sale.objects.get(id=res['sale_id'])
        self.assertTrue(sale.is_credit_sale)
        self.assertEqual(sale.payment_status, 'unpaid')

    def test_crear_factura_directa_rounding_half_up_exact_parity_ok(self):
        """
        Verifica que una factura directa con renglones de redondeo AFIP (ej. caso real prod de $9858.85)
        alinee exactamente Sale.total, Invoice.total y permita el cobro inmediato (PaymentAllocation)
        sin error de excedente de saldo de $0.01.
        """
        from products.models import Product
        from bills.services import crear_factura_directa
        from bills.models import Invoice
        from sales.models import Sale
        from payments.models import Payment, PaymentAllocation

        Product.objects.create(code='PROD-R1', name='Producto R1', price=Decimal('256.90'), cost=Decimal('100.00'), tax_rate=Decimal('21.00'))
        Product.objects.create(code='PROD-R2', name='Producto R2', price=Decimal('573.15'), cost=Decimal('200.00'), tax_rate=Decimal('21.00'))
        Product.objects.create(code='PROD-R3', name='Producto R3', price=Decimal('402.30'), cost=Decimal('150.00'), tax_rate=Decimal('21.00'))

        payload = {
            'customer_id': self.customer_ri.id,
            'payment_method': 'cash',
            'is_paid': True,
            'items': [
                {
                    'product_code': 'PROD-R1',
                    'quantity': 4,
                    'unit_price': '256.90',
                    'tax_percentage': '21.00',
                    'discount_value': '0',
                },
                {
                    'product_code': 'PROD-R2',
                    'quantity': 4,
                    'unit_price': '573.15',
                    'tax_percentage': '21.00',
                    'discount_value': '0',
                },
                {
                    'product_code': 'PROD-R3',
                    'quantity': 12,
                    'unit_price': '402.30',
                    'tax_percentage': '21.00',
                    'discount_value': '0',
                },
            ],
            'observaciones': 'Test caso de producción discrepancia $0.01'
        }

        res = crear_factura_directa(data=payload, user=self.user, emitir_arca=False)
        self.assertTrue(res['success'])

        invoice = Invoice.objects.get(id=res['invoice_id'])
        sale = Sale.objects.get(id=res['sale_id'])

        # Paridad matemática exacta de $9858.85 a favor de AFIP
        self.assertEqual(invoice.neto_gravado, Decimal('8147.80'))
        self.assertEqual(invoice.monto_iva, Decimal('1711.05'))
        self.assertEqual(invoice.total, Decimal('9858.85'))

        self.assertEqual(sale._cached_subtotal, Decimal('8147.80'))
        self.assertEqual(sale._cached_tax, Decimal('1711.05'))
        self.assertEqual(sale.total, Decimal('9858.85'))
        self.assertEqual(sale.payment_status, 'paid')

        # Verificar cobro automático
        payment = Payment.objects.filter(customer=self.customer_ri, amount=Decimal('9858.85')).first()
        self.assertIsNotNone(payment)
        allocation = PaymentAllocation.objects.filter(payment=payment, sale=sale).first()
        self.assertIsNotNone(allocation)
        self.assertEqual(allocation.allocated_amount, Decimal('9858.85'))


class TestEmitirNotaCreditoStandalone(TestCase):
    """Pruebas para emitir_nota_credito_standalone (Feature 3)"""

    def setUp(self):
        from customers.models import Customer

        self.user = User.objects.create_user(username='ncuser', password='password')
        self.config = ConfiguracionARCA.objects.create(
            empresa_cuit='20180545574',
            punto_venta=1,
            activo=True
        )
        self.customer_mono = Customer.objects.create(
            business_name='Taller Don Carlos',
            cuit_cuil='20202020202',
            tax_condition='MONO',
            billing_address='Calle 10 N° 550'
        )
        self.customer_ri = Customer.objects.create(
            business_name='Industrias Metal SA',
            cuit_cuil='30711111112',
            tax_condition='RI',
            billing_address='Ruta 9 Km 200'
        )
        self.factura_ri = Invoice.objects.create(
            customer=self.customer_ri,
            tipo_comprobante=1,
            punto_venta=1,
            numero_secuencial=100,
            number='0001-00000100',
            estado_fiscal='autorizada',
            total=Decimal('50000.00')
        )

    def test_emitir_nc_standalone_tipo_b_sin_referencia_ok(self):
        from bills.services import emitir_nota_credito_standalone
        from bills.models import Invoice
        from customers.models import Customer
        from payments.models import Payment

        # REGLA: Ley 27.618 — Monotributo requiere NC A con factura asociada;
        # NC B sin referencia aplica a Consumidor Final / Exento / NR.
        customer_cf = Customer.objects.create(
            business_name='Consumidor Final Test',
            cuit_cuil='20333333334',
            tax_condition='CF',
            billing_address='Av. Siempre Viva 123'
        )

        payload = {
            'customer_id': customer_cf.id,
            'motivo': 'Descuento por volumen agosto 2026',
            'items': [
                {
                    'descripcion': 'Bonificación 5% sobre compras mensuales',
                    'cantidad': 1,
                    'precio_unitario': '2000.00',
                    'tax_percentage': '21.00'
                }
            ]
        }

        res = emitir_nota_credito_standalone(data=payload, user=self.user, emitir_arca=False)
        self.assertTrue(res['success'])

        nc_invoice = Invoice.objects.get(id=res['invoice_id'])
        self.assertEqual(nc_invoice.tipo_comprobante, 8)  # NC B para CF
        self.assertIsNone(nc_invoice.numero_secuencial)
        self.assertEqual(nc_invoice.number, '')
        self.assertIsNone(nc_invoice.sale)
        self.assertEqual(nc_invoice.total, Decimal('2420.00'))  # 2000 * 1.21
        self.assertEqual(nc_invoice.motivo, 'Descuento por volumen agosto 2026')

        # Verificar renglón descriptivo
        item = nc_invoice.items.first()
        self.assertEqual(item.producto_nombre, 'Bonificación 5% sobre compras mensuales')
        self.assertEqual(item.producto_codigo, '')

        # Verificar Payment de crédito en cuenta
        payment = Payment.objects.filter(customer=customer_cf, method='credit_note').first()
        self.assertIsNotNone(payment)
        self.assertEqual(payment.amount, Decimal('2420.00'))
        self.assertEqual(payment.unallocated_balance, Decimal('2420.00'))

    def test_emitir_nc_standalone_tipo_a_exige_factura_referencia(self):
        from bills.services import emitir_nota_credito_standalone

        payload = {
            'customer_id': self.customer_ri.id,
            'motivo': 'Descuento sin referencia a RI',
            'items': [
                {
                    'descripcion': 'Bonificación',
                    'cantidad': 1,
                    'precio_unitario': '1000.00',
                    'tax_percentage': '21.00'
                }
            ]
        }

        with self.assertRaises(ValueError) as cm:
            emitir_nota_credito_standalone(data=payload, user=self.user, emitir_arca=False)
        self.assertIn('exige indicar una factura de referencia asociada', str(cm.exception))

    def test_emitir_nc_standalone_tipo_a_con_referencia_popula_cbtes_asoc(self):
        from bills.services import emitir_nota_credito_standalone
        from afip.models import Comprobante

        payload = {
            'customer_id': self.customer_ri.id,
            'factura_referencia_id': self.factura_ri.id,
            'motivo': 'Descuento pronto pago factura 100',
            'items': [
                {
                    'descripcion': 'Descuento pronto pago 5%',
                    'cantidad': 1,
                    'precio_unitario': '1000.00',
                    'tax_percentage': '21.00'
                }
            ]
        }

        res = emitir_nota_credito_standalone(data=payload, user=self.user, emitir_arca=False)
        self.assertTrue(res['success'])

        comprobante = Comprobante.objects.get(id=res['comprobante_id'])
        self.assertEqual(comprobante.tipo_compr, 3) # NC A
        self.assertEqual(comprobante.cbte_asoc_tipo, 1) # Factura A
        self.assertEqual(comprobante.cbte_asoc_pto_vta, 1)
        self.assertEqual(comprobante.cbte_asoc_numero, 100)


# ============================================================================
# Fase 1 — Invariantes fiscales, borradores NULL, Ley 27.618 y derivación N1/N2
# ============================================================================

import pytest
from datetime import timedelta
from sales.models import SaleItem


@pytest.mark.django_db(transaction=True)
class TestPhase1FiscalInvariants:
    def _make_confirmed_sale(self, user, product, customer, number):
        sale = Sale.objects.create(
            number=number,
            status='confirmed',
            customer=customer,
            created_by=user,
            payment_method='cash',
        )
        SaleItem.objects.create(
            sale=sale,
            product=product,
            quantity=Decimal('1.000'),
            unit_price=Decimal('100.00'),
            unit_cost=Decimal('50.00'),
            tax_percentage=Decimal('21.00'),
            line_order=1,
        )
        return sale

    def test_draft_creation_assigns_null_numbers_across_all_four_flows(
        self, arca_config, manager_user, customer_ri, customer_cf, product_bulon
    ):
        from afip.models import Comprobante
        from bills.services import (
            anular_factura_y_venta,
            crear_factura_directa,
            emitir_nota_credito_standalone,
        )

        # 1. facturar_venta (async mockeado)
        sale1 = self._make_confirmed_sale(manager_user, product_bulon, customer_ri, 'V-NULL-1')
        with patch('afip.tasks.emitir_comprobante_async.delay'):
            res_fv = facturar_venta(sale=sale1, user=manager_user, async_emission=True)
        inv_fv = Invoice.objects.get(pk=res_fv['invoice_id'])
        assert inv_fv.numero_secuencial is None
        assert inv_fv.number == ''
        assert inv_fv.comprobante_arca.numero is None

        # 2. crear_factura_directa
        res_fd = crear_factura_directa(
            data={
                'customer_id': customer_ri.id,
                'payment_method': 'cash',
                'is_paid': False,
                'items': [{'product_code': product_bulon.code, 'quantity': 1, 'unit_price': '100.00'}],
            },
            user=manager_user,
            emitir_arca=False,
        )
        inv_fd = Invoice.objects.get(pk=res_fd['invoice_id'])
        assert inv_fd.numero_secuencial is None
        assert inv_fd.number == ''
        assert inv_fd.comprobante_arca.numero is None

        # 3. emitir_nota_credito_standalone
        res_nc = emitir_nota_credito_standalone(
            data={
                'customer_id': customer_cf.id,
                'motivo': 'Bonificación test NULL',
                'items': [{'descripcion': 'Ajuste', 'cantidad': 1, 'precio_unitario': '50.00'}],
            },
            user=manager_user,
            emitir_arca=False,
        )
        inv_nc = Invoice.objects.get(pk=res_nc['invoice_id'])
        assert inv_nc.numero_secuencial is None
        assert inv_nc.number == ''
        assert inv_nc.comprobante_arca.numero is None

        # 4. anular_factura_y_venta (TX 1 crea Comprobante NC con numero=None antes de emitir)
        orig_comp = Comprobante.objects.create(
            empresa_cuit=arca_config,
            tipo_compr=1,
            punto_venta=5,
            numero=10,
            fecha_compr=date.today(),
            condicion_iva_receptor=1,
            doc_cliente_tipo=80,
            doc_cliente='30711111112',
            razon_social_cliente=customer_ri.business_name,
            monto_neto=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            monto_total=Decimal('121.00'),
            estado='AUTORIZADO',
            cae='86000000000010',
        )
        orig_inv = Invoice.objects.create(
            comprobante_arca=orig_comp,
            customer=customer_ri,
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=10,
            number='0005-00000010',
            estado_fiscal='autorizada',
            cae='86000000000010',
            total=Decimal('121.00'),
        )
        captured_draft_nums = []

        def _fake_emit(comp_id):
            c = Comprobante.objects.get(pk=comp_id)
            captured_draft_nums.append(c.numero)
            c.numero = 1
            c.marcar_como_autorizado(
                cae='86000000000099',
                fecha_vto_cae=date.today() + timedelta(days=10),
                respuesta_json={'cae': '86000000000099'},
            )
            return {'success': True, 'cae': '86000000000099', 'fecha_vto_cae': date.today()}

        with patch('afip.services.facturacion_service.FacturacionService.emitir_comprobante', side_effect=_fake_emit):
            anular_factura_y_venta(orig_inv.id, manager_user)

        assert captured_draft_nums == [None]

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_facturar_venta_sync_uncertain_marks_invoice_pendiente_and_preserves_comprobante_number(
        self,
        mock_wsaa,
        mock_ult_nro,
        mock_solicitar,
        mock_consultar,
        arca_config,
        manager_user,
        customer_cf,
        product_bulon,
    ):
        sale = self._make_confirmed_sale(manager_user, product_bulon, customer_cf, 'V-UNC-1')
        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 14, 'error': None}
        mock_solicitar.return_value = {
            'success': False,
            'outcome': 'UNCERTAIN',
            'error': 'Timeout',
            'motivos_obs': [],
        }
        mock_consultar.return_value = {
            'success': False,
            'outcome': 'UNCERTAIN',
            'error': 'ARCA unreachable',
            'motivos_obs': [],
        }

        res = facturar_venta(sale=sale, user=manager_user, async_emission=False)

        inv = Invoice.objects.get(pk=res['invoice_id'])
        comp = inv.comprobante_arca
        assert inv.estado_fiscal == 'pendiente'
        assert comp.estado == 'PENDIENTE'
        assert comp.numero == 15

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_reintentar_factura_recovers_pendiente_via_fe_comp_consultar_with_zero_fecae_calls(
        self, mock_wsaa, mock_consultar, mock_solicitar, arca_config, manager_user, customer_ri
    ):
        from afip.models import Comprobante, ComprobRenglon
        from bills.services import reintentar_factura

        comp = Comprobante.objects.create(
            empresa_cuit=arca_config,
            tipo_compr=1,
            punto_venta=5,
            numero=30,
            estado='PENDIENTE',
            fecha_compr=date.today(),
            doc_cliente_tipo=80,
            doc_cliente='30707680098',
            razon_social_cliente=customer_ri.business_name,
            monto_neto=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            monto_total=Decimal('121.00'),
        )
        ComprobRenglon.objects.create(
            comprobante=comp,
            numero_linea=1,
            descripcion='Bulón',
            cantidad=Decimal('1.00'),
            precio_unitario=Decimal('100.00'),
            alicuota_iva=Decimal('21.00'),
            subtotal=Decimal('100.00'),
        )
        inv = Invoice.objects.create(
            comprobante_arca=comp,
            customer=customer_ri,
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=None,
            number='',
            estado_fiscal='pendiente',
            total=Decimal('121.00'),
        )

        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_consultar.return_value = {
            'success': True,
            'outcome': 'AUTHORIZED',
            'cae': '86000000000030',
            'fecha_vto_cae': date.today() + timedelta(days=10),
            'doc_tipo': 80,
            'doc_nro': '30707680098',
            'imp_total': Decimal('121.00'),
            'fecha_cbte': date.today(),
            'respuesta_completa': '<ok/>',
            'error': None,
        }

        res = reintentar_factura(inv.id)

        assert res['success'] is True
        assert mock_solicitar.call_count == 0
        assert mock_consultar.call_count == 1
        inv.refresh_from_db()
        assert inv.estado_fiscal == 'autorizada'
        assert inv.number == '0005-00000030'
        assert inv.cae == '86000000000030'

    def test_ley_27618_mono_customer_emits_factura_a_in_facturar_venta_and_factura_directa(
        self, arca_config, manager_user, customer_mono, product_bulon
    ):
        from bills.services import crear_factura_directa

        sale = self._make_confirmed_sale(manager_user, product_bulon, customer_mono, 'V-MONO-1')
        with patch('afip.tasks.emitir_comprobante_async.delay'):
            res_fv = facturar_venta(sale=sale, user=manager_user, async_emission=True)
        inv_fv = Invoice.objects.get(pk=res_fv['invoice_id'])
        assert inv_fv.tipo_comprobante == 1

        res_fd = crear_factura_directa(
            data={
                'customer_id': customer_mono.id,
                'payment_method': 'cash',
                'is_paid': False,
                'items': [{'product_code': product_bulon.code, 'quantity': 1, 'unit_price': '100.00'}],
            },
            user=manager_user,
            emitir_arca=False,
        )
        inv_fd = Invoice.objects.get(pk=res_fd['invoice_id'])
        assert inv_fd.tipo_comprobante == 1

    def test_pdf_guard_and_ley_27618_legend_exclusivity(self):
        from bills.pdf import generate_invoice_pdf

        draft = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=None,
            number='',
            cliente_condicion_iva='MONO',
            total=Decimal('121.00'),
        )
        with pytest.raises(ValueError):
            generate_invoice_pdf(draft)

        def _capture_texts(inv):
            texts = []
            orig_para = __import__('bills.pdf', fromlist=['Paragraph']).Paragraph

            def _spy(text, *args, **kwargs):
                texts.append(text)
                return orig_para(text, *args, **kwargs)

            with patch('bills.pdf.Paragraph', side_effect=_spy):
                generate_invoice_pdf(inv)
            return texts

        inv_mono = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=1,
            number='0005-00000001',
            cliente_condicion_iva='MONO',
            cliente_razon_social='Mono SA',
            subtotal=Decimal('100.00'),
            neto_gravado=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            total=Decimal('121.00'),
            estado_fiscal='autorizada',
            cae='86000000000001',
        )
        inv_ri = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=2,
            number='0005-00000002',
            cliente_condicion_iva='RI',
            cliente_razon_social='RI SA',
            subtotal=Decimal('100.00'),
            neto_gravado=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            total=Decimal('121.00'),
            estado_fiscal='autorizada',
            cae='86000000000002',
        )
        inv_cf = Invoice.objects.create(
            tipo_comprobante=6,
            punto_venta=5,
            numero_secuencial=3,
            number='0005-00000003',
            cliente_condicion_iva='CF',
            cliente_razon_social='CF Test',
            subtotal=Decimal('100.00'),
            neto_gravado=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            total=Decimal('121.00'),
            estado_fiscal='autorizada',
            cae='86000000000003',
        )

        assert any('27.618' in t for t in _capture_texts(inv_mono))
        assert not any('27.618' in t for t in _capture_texts(inv_ri))
        assert not any('27.618' in t for t in _capture_texts(inv_cf))

    def test_server_side_rejects_tampered_punto_venta_and_mismatched_tipo_comprobante(
        self, arca_config, manager_user, customer_ri, customer_mono, customer_cf, product_bulon
    ):
        from bills.services import crear_factura_directa

        base_item = [{'product_code': product_bulon.code, 'quantity': 1, 'unit_price': '100.00'}]

        with pytest.raises(ValueError):
            crear_factura_directa(
                {'customer_id': customer_cf.id, 'punto_venta': 99, 'items': base_item},
                user=manager_user,
                emitir_arca=False,
            )
        with pytest.raises(ValueError):
            crear_factura_directa(
                {'customer_id': customer_cf.id, 'tipo_comprobante': 1, 'items': base_item},
                user=manager_user,
                emitir_arca=False,
            )
        with pytest.raises(ValueError):
            crear_factura_directa(
                {'customer_id': customer_mono.id, 'tipo_comprobante': 6, 'items': base_item},
                user=manager_user,
                emitir_arca=False,
            )
        with pytest.raises(ValueError):
            crear_factura_directa(
                {'customer_id': customer_ri.id, 'tipo_comprobante': 6, 'items': base_item},
                user=manager_user,
                emitir_arca=False,
            )

    def test_emitir_nc_standalone_reference_validation_and_historical_type_derivation(
        self, arca_config, manager_user, customer_mono, customer_ri
    ):
        from bills.services import emitir_nota_credito_standalone

        item = [{'descripcion': 'Ajuste', 'cantidad': 1, 'precio_unitario': '100.00'}]

        # MONO sin referencia -> ValueError (Ley 27.618)
        with pytest.raises(ValueError):
            emitir_nota_credito_standalone(
                {'customer_id': customer_mono.id, 'motivo': 'Sin ref', 'items': item},
                user=manager_user,
                emitir_arca=False,
            )

        # MONO con Factura B histórica autorizada -> deriva NC B (8)
        hist_b = Invoice.objects.create(
            customer=customer_mono,
            tipo_comprobante=6,
            punto_venta=5,
            numero_secuencial=50,
            number='0005-00000050',
            estado_fiscal='autorizada',
            total=Decimal('1210.00'),
        )
        res_b = emitir_nota_credito_standalone(
            {
                'customer_id': customer_mono.id,
                'factura_referencia_id': hist_b.id,
                'motivo': 'Ajuste sobre B histórica',
                'items': item,
            },
            user=manager_user,
            emitir_arca=False,
        )
        assert Invoice.objects.get(pk=res_b['invoice_id']).tipo_comprobante == 8

        # MONO con Factura A autorizada -> deriva NC A (3)
        fac_a = Invoice.objects.create(
            customer=customer_mono,
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=51,
            number='0005-00000051',
            estado_fiscal='autorizada',
            total=Decimal('1210.00'),
        )
        res_a = emitir_nota_credito_standalone(
            {
                'customer_id': customer_mono.id,
                'factura_referencia_id': fac_a.id,
                'motivo': 'Ajuste sobre A',
                'items': item,
            },
            user=manager_user,
            emitir_arca=False,
        )
        assert Invoice.objects.get(pk=res_a['invoice_id']).tipo_comprobante == 3

        # Referencia en borrador -> ValueError
        draft_ref = Invoice.objects.create(
            customer=customer_mono,
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=None,
            number='',
            estado_fiscal='borrador',
            total=Decimal('1210.00'),
        )
        with pytest.raises(ValueError):
            emitir_nota_credito_standalone(
                {
                    'customer_id': customer_mono.id,
                    'factura_referencia_id': draft_ref.id,
                    'motivo': 'Ref borrador',
                    'items': item,
                },
                user=manager_user,
                emitir_arca=False,
            )

        # Referencia de otro cliente -> ValueError
        other_inv = Invoice.objects.create(
            customer=customer_ri,
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=52,
            number='0005-00000052',
            estado_fiscal='autorizada',
            total=Decimal('1210.00'),
        )
        with pytest.raises(ValueError):
            emitir_nota_credito_standalone(
                {
                    'customer_id': customer_mono.id,
                    'factura_referencia_id': other_inv.id,
                    'motivo': 'Ref otro cliente',
                    'items': item,
                },
                user=manager_user,
                emitir_arca=False,
            )

        # Referencia que es otra NC (tipo 3) -> ValueError
        nc_ref = Invoice.objects.create(
            customer=customer_mono,
            tipo_comprobante=3,
            punto_venta=5,
            numero_secuencial=53,
            number='0005-00000053',
            estado_fiscal='autorizada',
            total=Decimal('1210.00'),
        )
        with pytest.raises(ValueError):
            emitir_nota_credito_standalone(
                {
                    'customer_id': customer_mono.id,
                    'factura_referencia_id': nc_ref.id,
                    'motivo': 'Ref NC',
                    'items': item,
                },
                user=manager_user,
                emitir_arca=False,
            )


@pytest.mark.django_db
class TestPhase2BillsIntegration:
    """Tests de integración Fase 2 entre bills, customers (Padrón/AuditLog) y DocTipo 99."""

    def test_facturar_venta_refreshes_iva_via_consultar_padron_afip_and_emits_factura_a(
        self, arca_config, manager_user, customer_cf, product_bulon
    ):
        from common.constants import AuditEvent
        from common.models import AuditLog
        from sales.models import Sale, SaleItem

        # Arrange
        sale = Sale.objects.create(
            number='V-P2-SYNC-1',
            customer=customer_cf,
            status='confirmed',
            fiscal_status='not_required',
            created_by=manager_user,
            payment_method='cash',
        )
        SaleItem.objects.create(
            sale=sale,
            product=product_bulon,
            quantity=Decimal('1.000'),
            unit_price=Decimal('100.00'),
            unit_cost=Decimal('50.00'),
            tax_percentage=Decimal('21.00'),
        )

        with patch(
            'customers.services.consultar_padron_afip',
            return_value={'success': True, 'condicion_iva': 'RI'},
        ) as mock_padron, patch('afip.tasks.emitir_comprobante_async.delay'):
            # Act
            res = facturar_venta(sale=sale, user=manager_user, async_emission=True)

        # Assert
        mock_padron.assert_called_once_with('20333333334')
        inv = Invoice.objects.get(pk=res['invoice_id'])
        assert inv.tipo_comprobante == 1
        assert inv.comprobante_arca.tipo_compr == 1
        assert AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(customer_cf.pk),
            user=None,
        ).exists()

    def test_crear_factura_directa_walkin_cf_without_cuit_produces_valid_doc_tipo_99(
        self, arca_config, manager_user, product_bulon
    ):
        from bills.services import crear_factura_directa

        # Act
        res = crear_factura_directa(
            data={
                'customer_id': None,
                'customer_cuit': '',
                'customer_name': 'Consumidor Final',
                'customer_tax_condition': 'CF',
                'payment_method': 'cash',
                'is_paid': False,
                'items': [
                    {
                        'product_code': product_bulon.code,
                        'quantity': 1,
                        'unit_price': '100.00',
                    }
                ],
            },
            user=manager_user,
            emitir_arca=False,
        )

        # Assert
        inv = Invoice.objects.get(pk=res['invoice_id'])
        comp = inv.comprobante_arca
        assert comp.doc_cliente_tipo == 99
        assert comp.doc_cliente == '0'
        comp.full_clean()

