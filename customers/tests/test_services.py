import pytest
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.utils import timezone

from common.constants import AuditEvent
from common.models import AuditLog
from customers.models import Customer
from customers.services import CuentaCorrienteService, sincronizar_condicion_iva
from sales.models import Sale, SaleItem
from products.models import Product, Category
from core.models import User


class CuentaCorrienteServiceTests(TestCase):
    """
    Tests para CuentaCorrienteService (cálculo de deuda, disponibilidad de crédito,
    validaciones y refacturación a precio actualizado).
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username='testuser',
            password='password123',
            role='admin'
        )
        self.customer = Customer.objects.create(
            business_name='Taller Mecánico Chaco',
            cuit_cuil='30707070702',
            tax_condition='RI',
            allow_credit=True,
            credit_limit=Decimal('100000.00'),
            account_modality='informal',
            created_by=self.user
        )
        self.category = Category.objects.create(name='Bulonería')
        self.product = Product.objects.create(
            code='BUL-001',
            name='Bulón Hexagonal 1/2 x 2',
            price=Decimal('100.00'),
            cost=Decimal('60.00'),
            category=self.category,
            created_by=self.user
        )

    def test_calcular_deuda_total_sin_ventas(self):
        deuda = CuentaCorrienteService.calcular_deuda_total(self.customer)
        self.assertEqual(deuda, Decimal('0.00'))

    def test_calcular_deuda_total_con_ventas_a_credito(self):
        sale1 = Sale.objects.create(
            number='VEN-001',
            customer=self.customer,
            payment_method='account',
            is_credit_sale=True,
            status='confirmed',
            created_by=self.user
        )
        SaleItem.objects.create(
            sale=sale1,
            product=self.product,
            quantity=Decimal('10.000'),
            unit_price=Decimal('100.00'),
            unit_cost=Decimal('60.00')
        )
        # Sincronizar totales cacheados
        sale1._cached_total = Decimal('1000.00')
        sale1.save()

        deuda = CuentaCorrienteService.calcular_deuda_total(self.customer)
        self.assertEqual(deuda, Decimal('1000.00'))

    def test_calcular_credito_disponible(self):
        disponible_inicial = CuentaCorrienteService.calcular_credito_disponible(self.customer)
        self.assertEqual(disponible_inicial, Decimal('100000.00'))

        # Crear venta de $30.000
        sale = Sale.objects.create(
            number='VEN-002',
            customer=self.customer,
            payment_method='account',
            is_credit_sale=True,
            status='confirmed',
            created_by=self.user
        )
        sale._cached_total = Decimal('30000.00')
        sale.save()

        disponible_luego = CuentaCorrienteService.calcular_credito_disponible(self.customer)
        self.assertEqual(disponible_luego, Decimal('70000.00'))

    def test_validar_credito_para_venta_aprobado_y_rechazado(self):
        # Caso Aprobado ($50.000 <= $100.000)
        res_ok = CuentaCorrienteService.validar_credito_para_venta(self.customer, Decimal('50000.00'))
        self.assertTrue(res_ok['ok'])

        # Caso Rechazado ($120.000 > $100.000)
        res_fail = CuentaCorrienteService.validar_credito_para_venta(self.customer, Decimal('120000.00'))
        self.assertFalse(res_fail['ok'])
        self.assertIn('Crédito insuficiente', res_fail['mensaje'])

    def test_refacturar_venta_a_precio_actual_modalidad_informal(self):
        # Crear venta informal con precio antiguo ($100.00)
        sale = Sale.objects.create(
            number='VEN-INF-001',
            customer=self.customer,
            payment_method='account',
            is_credit_sale=True,
            fiscal_status='not_required',
            status='delivered',
            created_by=self.user
        )
        item = SaleItem.objects.create(
            sale=sale,
            product=self.product,
            quantity=Decimal('5.000'),
            unit_price=Decimal('100.00'),
            unit_cost=Decimal('60.00')
        )
        sale._cached_total = Decimal('500.00')
        sale.save()

        # El producto aumenta de precio en catálogo a $150.00
        self.product.price = Decimal('150.00')
        self.product.save()

        # Ejecutar refacturación
        result = CuentaCorrienteService.refacturar_venta_a_precio_actual(sale, self.user)
        self.assertEqual(result['diferencia_total'], Decimal('250.00')) # (150 - 100) * 5

        item.refresh_from_db()
        self.assertEqual(item.unit_price, Decimal('150.00'))
        sale.refresh_from_db()
        self.assertEqual(sale.total, Decimal('750.00'))

    def test_get_estado_cuenta(self):
        estado = CuentaCorrienteService.get_estado_cuenta(self.customer)
        self.assertEqual(estado['customer'], self.customer)
        self.assertEqual(estado['deuda_total'], Decimal('0.00'))
        self.assertEqual(estado['credito_disponible'], Decimal('100000.00'))
        self.assertIn('aging', estado)

    def test_validar_credito_cliente_sin_allow_credit_rechaza(self):
        """Edge Case: Cliente sin permitir crédito deber ser rechazado automáticamente."""
        self.customer.allow_credit = False
        self.customer.save()

        res = CuentaCorrienteService.validar_credito_para_venta(self.customer, Decimal('10.00'))
        self.assertFalse(res['ok'])
        self.assertIn('no tiene habilitada la cuenta corriente', res['mensaje'])

    def test_refacturar_venta_informal_falla_si_cliente_es_formal(self):
        """Edge Case: Intento de refacturación en cliente formal debe lanzar ValueError."""
        self.customer.account_modality = 'formal'
        self.customer.save()

        sale = Sale.objects.create(
            number='VEN-FORMAL-001',
            customer=self.customer,
            payment_method='account',
            is_credit_sale=True,
            fiscal_status='not_required',
            status='delivered',
            created_by=self.user
        )

        with self.assertRaises(ValueError) as ctx:
            CuentaCorrienteService.refacturar_venta_a_precio_actual(sale, self.user)
        self.assertIn('modalidad informal', str(ctx.exception))

    def test_refacturar_venta_informal_falla_si_factura_ya_autorizada(self):
        """Edge Case: Intento de refacturación cuando la venta ya está autorizada en AFIP debe fallar."""
        sale = Sale.objects.create(
            number='VEN-AUT-001',
            customer=self.customer,
            payment_method='account',
            is_credit_sale=True,
            fiscal_status='authorized',
            status='delivered',
            created_by=self.user
        )

        with self.assertRaises(ValueError) as ctx:
            CuentaCorrienteService.refacturar_venta_a_precio_actual(sale, self.user)
        self.assertIn('factura autorizada', str(ctx.exception))

    def test_aging_report_clasifica_por_antiguedad(self):
        """Test de Aging: Verifica que las ventas pendientes se clasifiquen según los días de antigüedad."""
        now = timezone.now()

        # Venta reciente (0-30 días)
        s1 = Sale.objects.create(
            number='VEN-AGE-1', customer=self.customer, payment_method='account',
            is_credit_sale=True, status='confirmed', created_by=self.user
        )
        s1._cached_total = Decimal('1000.00')
        s1.save()

        # Venta hace 45 días (31-60 días)
        s2 = Sale.objects.create(
            number='VEN-AGE-2', customer=self.customer, payment_method='account',
            is_credit_sale=True, status='confirmed', created_by=self.user
        )
        s2._cached_total = Decimal('2000.00')
        s2.date = now - timezone.timedelta(days=45)
        s2.save()

        # Venta hace 100 días (>90 días)
        s3 = Sale.objects.create(
            number='VEN-AGE-3', customer=self.customer, payment_method='account',
            is_credit_sale=True, status='confirmed', created_by=self.user
        )
        s3._cached_total = Decimal('5000.00')
        s3.date = now - timezone.timedelta(days=100)
        s3.save()

        estado = CuentaCorrienteService.get_estado_cuenta(self.customer)
        self.assertEqual(estado['deuda_total'], Decimal('8000.00'))
        self.assertEqual(estado['aging']['current'], Decimal('1000.00'))
        self.assertEqual(estado['aging']['days_30_60'], Decimal('2000.00'))
        self.assertEqual(estado['aging']['over_90'], Decimal('5000.00'))


class SincronizarCondicionIvaTests(TestCase):
    """Tests de delegación a consultar_padron_afip, protección IVA, AuditLog y logs sin PII."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='syncadmin',
            password='password123',
            role='admin',
        )
        self.customer = Customer.objects.create(
            business_name='Cliente Fiscal Sensible SA',
            cuit_cuil='30-70707070-2',
            tax_condition='CF',
            created_by=self.user,
            updated_by=self.user,
        )

    @patch('customers.services.consultar_padron_afip')
    def test_skips_padron_call_when_cuit_missing_or_invalid_length_or_non_digit(self, mock_padron):
        for bad_cuit in ('', '20123456', '2012345678A'):
            with self.subTest(cuit=bad_cuit):
                self.customer.cuit_cuil = bad_cuit
                sincronizar_condicion_iva(self.customer)
        mock_padron.assert_not_called()

    @patch('customers.services.consultar_padron_afip')
    def test_delegates_to_consultar_padron_afip_with_normalized_cuit(self, mock_padron):
        # Arrange
        mock_padron.return_value = {'success': True, 'condicion_iva': 'RI'}

        # Act
        sincronizar_condicion_iva(self.customer)

        # Assert
        mock_padron.assert_called_once_with('30707070702')
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.tax_condition, 'RI')

    @patch('customers.services.consultar_padron_afip')
    def test_updates_tax_condition_and_records_system_audit_log_preserving_updated_by(
        self, mock_padron
    ):
        # Arrange
        mock_padron.return_value = {'success': True, 'condicion_iva': 'MONO'}
        before_count = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(self.customer.pk),
        ).count()

        # Act
        sincronizar_condicion_iva(self.customer)

        # Assert: objeto en memoria y BD conservan updated_by; AuditLog queda como sistema (user=None)
        self.assertEqual(self.customer.tax_condition, 'MONO')
        self.assertEqual(self.customer.updated_by, self.user)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.tax_condition, 'MONO')
        self.assertEqual(self.customer.updated_by, self.user)

        logs = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(self.customer.pk),
        ).order_by('-id')
        self.assertEqual(logs.count(), before_count + 1)
        latest = logs.first()
        self.assertIsNone(latest.user)
        self.assertEqual(latest.changes['tax_condition'], {'old': 'CF', 'new': 'MONO'})

    @patch('customers.services.consultar_padron_afip')
    def test_protects_ri_mono_ex_against_degradation_to_cf(self, mock_padron):
        mock_padron.return_value = {'success': True, 'condicion_iva': 'CF'}
        for cond in ('RI', 'MONO', 'EX'):
            with self.subTest(cond=cond):
                self.customer.tax_condition = cond
                self.customer.save(update_fields=['tax_condition'])
                before_logs = AuditLog.objects.filter(
                    event_type=AuditEvent.CLIENTE_UPDATED,
                    object_id=str(self.customer.pk),
                ).count()

                sincronizar_condicion_iva(self.customer)

                self.customer.refresh_from_db()
                self.assertEqual(self.customer.tax_condition, cond)
                after_logs = AuditLog.objects.filter(
                    event_type=AuditEvent.CLIENTE_UPDATED,
                    object_id=str(self.customer.pk),
                ).count()
                self.assertEqual(after_logs, before_logs)

    @patch('customers.services.consultar_padron_afip')
    def test_same_tax_condition_is_noop_and_creates_no_audit_log(self, mock_padron):
        mock_padron.return_value = {'success': True, 'condicion_iva': 'CF'}
        before_logs = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(self.customer.pk),
        ).count()

        sincronizar_condicion_iva(self.customer)

        after_logs = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(self.customer.pk),
        ).count()
        self.assertEqual(after_logs, before_logs)

    @patch('customers.services.consultar_padron_afip')
    def test_logs_use_customer_id_only_and_omit_pii(self, mock_padron):
        # Caso 1: actualización exitosa
        mock_padron.return_value = {
            'success': True,
            'condicion_iva': 'RI',
            'razon_social': 'RAZON PRIVADA SA',
            'domicilio': 'CALLE SECRETA 123',
        }
        with self.assertLogs('customers.services', level='DEBUG') as cm_ok:
            sincronizar_condicion_iva(self.customer)

        # Caso 2: condicion_iva ausente con datos sensibles en payload
        mock_padron.return_value = {
            'success': True,
            'condicion_iva': '',
            'razon_social': 'RAZON PRIVADA SA',
            'domicilio': 'CALLE SECRETA 123',
        }
        with self.assertLogs('customers.services', level='DEBUG') as cm_missing:
            sincronizar_condicion_iva(self.customer)

        all_logs = '\n'.join(cm_ok.output + cm_missing.output)
        self.assertIn(f'customer_id={self.customer.pk}', all_logs)
        for sensitive in ('Cliente Fiscal Sensible SA', '30-70707070-2', '30707070702', 'RAZON PRIVADA SA', 'CALLE SECRETA 123'):
            self.assertNotIn(sensitive, all_logs)

    @patch('customers.services.consultar_padron_afip')
    def test_padron_error_or_exception_does_not_raise_or_modify_customer(self, mock_padron):
        before_logs = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(self.customer.pk),
        ).count()

        for case, kwargs in (
            ('error_dict', {'return_value': {'success': False, 'error': 'No hay config ARCA activa'}}),
            ('exception', {'side_effect': RuntimeError('boom')}),
        ):
            with self.subTest(case=case):
                mock_padron.return_value = None
                mock_padron.side_effect = None
                for attr, val in kwargs.items():
                    setattr(mock_padron, attr, val)

                sincronizar_condicion_iva(self.customer)

                self.customer.refresh_from_db()
                self.assertEqual(self.customer.tax_condition, 'CF')

        after_logs = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(self.customer.pk),
        ).count()
        self.assertEqual(after_logs, before_logs)

