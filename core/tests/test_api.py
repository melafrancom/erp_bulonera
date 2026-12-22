import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from core.admin import UserAdmin
from core.models import User


@pytest.mark.django_db
class TestCoreAuthAPI:
    """Tests para paridad de los 11 flags RBAC en JWT, /me/ y UserAdmin."""

    def test_jwt_token_obtain_includes_all_11_permission_flags_in_claim_and_body(self):
        """El token JWT y el body incluyen las 11 claves cortas de permisos."""
        # Arrange
        User.objects.create_user(
            username='jwt_operator',
            email='jwt_operator@test.com',
            password='StrongTestPassword123!',
            role='operator',
            can_manage_quotes=True,
            can_manage_payments=True,
            can_manage_bills=True,
        )
        client = APIClient()
        url = reverse('core_api:token_obtain')

        # Act
        response = client.post(
            url,
            {'username': 'jwt_operator', 'password': 'StrongTestPassword123!'},
            format='json',
        )

        # Assert
        assert response.status_code == status.HTTP_200_OK
        expected_permissions = {
            'users': False,
            'products': False,
            'customers': False,
            'suppliers': False,
            'expenses': False,
            'sales': False,
            'quotes': True,
            'inventory': False,
            'payments': True,
            'bills': True,
            'reports': False,
        }
        access_token = AccessToken(response.data['access'])
        assert access_token['permissions'] == expected_permissions
        assert response.data['user']['permissions'] == expected_permissions

    def test_user_me_endpoint_exposes_all_11_permission_flags(self):
        """GET /api/v1/auth/me/ expone los 11 flags RBAC del usuario."""
        # Arrange
        user = User.objects.create_user(
            username='me_operator',
            email='me_operator@test.com',
            password='StrongTestPassword123!',
            role='operator',
            can_manage_quotes=True,
            can_manage_payments=True,
            can_manage_bills=True,
        )
        client = APIClient()
        client.force_authenticate(user=user)
        url = reverse('core_api:me')

        # Act
        response = client.get(url)

        # Assert
        assert response.status_code == status.HTTP_200_OK
        expected_flags = (
            'can_manage_users',
            'can_manage_products',
            'can_manage_customers',
            'can_manage_suppliers',
            'can_manage_expenses',
            'can_manage_sales',
            'can_manage_quotes',
            'can_manage_inventory',
            'can_manage_payments',
            'can_manage_bills',
            'can_view_reports',
        )
        for flag in expected_flags:
            assert flag in response.data
        assert response.data['can_manage_quotes'] is True
        assert response.data['can_manage_payments'] is True
        assert response.data['can_manage_bills'] is True

    def test_user_admin_fieldsets_expose_missing_permission_flags(self):
        """UserAdmin incluye quotes, payments y bills en fieldsets y add_fieldsets."""
        edit_fields = [f for _, opts in UserAdmin.fieldsets for f in opts.get('fields', ())]
        add_fields = [f for _, opts in UserAdmin.add_fieldsets for f in opts.get('fields', ())]

        for flag in ('can_manage_quotes', 'can_manage_payments', 'can_manage_bills'):
            assert flag in edit_fields
            assert flag in add_fields
