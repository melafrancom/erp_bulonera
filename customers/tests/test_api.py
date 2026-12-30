from decimal import Decimal
from unittest.mock import patch
from rest_framework.test import APITestCase
from rest_framework import status
from django.urls import reverse

from common.constants import AuditEvent
from common.models import AuditLog
from customers.models import Customer
from sales.models import Sale, SaleItem
from products.models import Product, Category
from core.models import User


class CustomerCreditAPITests(APITestCase):
    """
    Tests para los endpoints REST de cuenta corriente en CustomerViewSet.
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username='apiadmin',
            password='password123',
            role='admin',
            is_staff=True,
            is_superuser=True
        )
        self.client.force_authenticate(user=self.user)

        self.customer = Customer.objects.create(
            business_name='Ferretería Central',
            cuit_cuil='30707070702',
            tax_condition='RI',
            allow_credit=True,
            credit_limit=Decimal('50000.00'),
            account_modality='informal',
            created_by=self.user
        )

        self.category = Category.objects.create(name='Tornillos')
        self.product = Product.objects.create(
            code='TOR-001',
            name='Tornillo Autoperforante',
            price=Decimal('50.00'),
            cost=Decimal('30.00'),
            category=self.category,
            created_by=self.user
        )

    def test_get_credit_endpoint_authorized(self):
        """GET /api/v1/customers/{id}/credit/ debe retornar 200 y la estructura del estado de cuenta."""
        url = f"/api/v1/customers/{self.customer.pk}/credit/"
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        res_json = response.json()
        data = res_json.get('data', res_json) if isinstance(res_json, dict) else res_json
        self.assertEqual(data['customer_id'], self.customer.id)
        self.assertEqual(data['account_modality'], 'informal')
        self.assertEqual(data['credit_limit'], '50000.00')
        self.assertEqual(data['deuda_total'], '0.00')
        self.assertIn('aging', data)

    def test_get_credit_endpoint_unauthenticated(self):
        """GET sin autenticación debe retornar 401 Unauthorized."""
        self.client.logout()
        url = f"/api/v1/customers/{self.customer.pk}/credit/"
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_refacturar_sale_api_action_success(self):
        """POST /api/v1/customers/{id}/refacturar_sale/ refactura la venta a precio vigente."""
        sale = Sale.objects.create(
            number='VEN-API-001',
            customer=self.customer,
            payment_method='account',
            is_credit_sale=True,
            fiscal_status='not_required',
            status='delivered',
            created_by=self.user
        )
        SaleItem.objects.create(
            sale=sale,
            product=self.product,
            quantity=Decimal('10.000'),
            unit_price=Decimal('50.00'),
            unit_cost=Decimal('30.00')
        )

        # Aumentar precio en catálogo
        self.product.price = Decimal('75.00')
        self.product.save()

        url = f"/api/v1/customers/{self.customer.pk}/refacturar_sale/"
        response = self.client.post(url, {'sale_id': sale.id}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(Decimal(data['diferencia_total']), Decimal('250.00'))

    def test_refacturar_sale_api_action_invalid_sale(self):
        """POST con sale_id inexistente debe retornar status 400."""
        url = f"/api/v1/customers/{self.customer.pk}/refacturar_sale/"
        response = self.client.post(url, {'sale_id': 99999}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.json())

    @patch(
        'customers.services.consultar_padron_afip',
        return_value={'success': True, 'condicion_iva': 'RI'},
    )
    def test_create_customer_api_syncs_tax_condition_via_padron_and_records_system_audit(
        self, mock_padron
    ):
        # Act
        response = self.client.post(
            '/api/v1/customers/',
            {
                'business_name': 'API Sync SA',
                'cuit_cuil': '20111111112',
                'tax_condition': 'CF',
            },
            format='json',
        )

        # Assert
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        customer = Customer.objects.get(cuit_cuil='20111111112')
        self.assertEqual(customer.tax_condition, 'RI')
        mock_padron.assert_called_once_with('20111111112')

        self.assertTrue(
            AuditLog.objects.filter(
                event_type=AuditEvent.CLIENTE_CREATED,
                object_id=str(customer.pk),
                user=self.user,
            ).exists()
        )
        updated_log = AuditLog.objects.filter(
            event_type=AuditEvent.CLIENTE_UPDATED,
            object_id=str(customer.pk),
        ).order_by('-id').first()
        self.assertIsNotNone(updated_log)
        self.assertIsNone(updated_log.user)
        self.assertEqual(
            updated_log.changes['tax_condition'],
            {'old': 'CF', 'new': 'RI'},
        )

    @patch(
        'customers.services.consultar_padron_afip',
        side_effect=RuntimeError('padron caido'),
    )
    def test_create_customer_api_succeeds_when_padron_raises_exception(self, mock_padron):
        # Act
        response = self.client.post(
            '/api/v1/customers/',
            {
                'business_name': 'API Fallback SA',
                'cuit_cuil': '20222222223',
                'tax_condition': 'CF',
            },
            format='json',
        )

        # Assert
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        customer = Customer.objects.get(cuit_cuil='20222222223')
        self.assertEqual(customer.tax_condition, 'CF')
