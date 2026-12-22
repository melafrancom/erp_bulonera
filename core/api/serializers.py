# core/api/serializers.py
"""
JWT authentication serializers.

CustomTokenObtainPairSerializer — Extends SimpleJWT to inject role & permissions
                                  into the access token payload and response body.
UserProfileSerializer           — Full user profile for the /me endpoint.
"""

from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from core.models import User


class CustomTokenObtainSerializer(TokenObtainPairSerializer):
    """
    Extends the default JWT token to include role and permissions in:
    1. The JWT payload
    2. The response body
    """

    @staticmethod
    def _build_permissions_dict(user) -> dict:
        """Devuelve el mapa de los 11 flags RBAC del usuario con claves cortas."""
        return {
            'users': user.can_manage_users,
            'products': user.can_manage_products,
            'customers': user.can_manage_customers,
            'suppliers': user.can_manage_suppliers,
            'expenses': user.can_manage_expenses,
            'sales': user.can_manage_sales,
            'quotes': user.can_manage_quotes,
            'inventory': user.can_manage_inventory,
            'payments': user.can_manage_payments,
            'bills': user.can_manage_bills,
            'reports': user.can_view_reports,
        }

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)

        # Custom claims
        token['role'] = user.role
        token['username'] = user.username
        token['permissions'] = cls._build_permissions_dict(user)
        return token

    def validate(self, attrs):
        data = super().validate(attrs)

        # Update last_access
        from django.utils import timezone
        self.user.last_access = timezone.now()
        self.user.save(update_fields=['last_access'])

        # Extra fields in response
        data['user'] = {
            'id': self.user.id,
            'username': self.user.username,
            'email': self.user.email,
            'first_name': self.user.first_name,
            'last_name': self.user.last_name,
            'role': self.user.role,
            'permissions': self._build_permissions_dict(self.user),
        }

        return data


class UserMeSerializer(serializers.ModelSerializer):
    """
    Serializer para GET /api/v1/auth/me/
    """

    is_admin = serializers.BooleanField(read_only=True)
    is_manager = serializers.BooleanField(read_only=True)

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email',
            'first_name', 'last_name',
            'role', 'is_admin', 'is_manager',
            'can_manage_users', 'can_manage_products',
            'can_manage_customers', 'can_manage_suppliers',
            'can_manage_expenses',
            'can_manage_sales', 'can_manage_quotes',
            'can_manage_inventory', 'can_manage_payments',
            'can_manage_bills', 'can_view_reports',
            'last_access', 'date_joined',
        ]
        read_only_fields = fields
