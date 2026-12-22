from types import SimpleNamespace
from django.contrib import admin

from common.admin import AuditLogAdmin
from common.models import AuditLog


class TestAuditLogAdmin:
    """Tests unitarios para los permisos inmutables de AuditLogAdmin."""

    def test_audit_log_is_registered_with_immutable_admin(self):
        """AuditLog se registra con AuditLogAdmin y sin acciones masivas."""
        registered_admin = admin.site._registry.get(AuditLog)
        assert isinstance(registered_admin, AuditLogAdmin)
        assert registered_admin.actions is None

    def test_view_and_module_permissions_restricted_to_superuser(self):
        """Solo is_superuser puede ver el módulo y los registros AuditLog."""
        registered_admin = admin.site._registry[AuditLog]
        superuser_req = SimpleNamespace(user=SimpleNamespace(is_superuser=True, is_staff=True))
        staff_req = SimpleNamespace(user=SimpleNamespace(is_superuser=False, is_staff=True))

        assert registered_admin.has_module_permission(superuser_req) is True
        assert registered_admin.has_view_permission(superuser_req) is True
        assert registered_admin.has_module_permission(staff_req) is False
        assert registered_admin.has_view_permission(staff_req) is False

    def test_add_change_and_delete_permissions_always_denied(self):
        """AuditLog es append-only: ni siquiera un superuser puede crear, editar o borrar."""
        registered_admin = admin.site._registry[AuditLog]
        superuser_req = SimpleNamespace(user=SimpleNamespace(is_superuser=True, is_staff=True))

        assert registered_admin.has_add_permission(superuser_req) is False
        assert registered_admin.has_change_permission(superuser_req) is False
        assert registered_admin.has_delete_permission(superuser_req) is False
