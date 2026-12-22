from django.contrib import admin

from common.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Vista administrativa inmutable y de solo lectura para AuditLog."""

    list_display = ('timestamp', 'event_type', 'user', 'object_repr', 'ip_address')
    list_filter = ('event_type', 'timestamp')
    search_fields = (
        'event_type',
        'object_repr',
        'user__username',
        'ip_address',
        'object_id',
    )
    readonly_fields = (
        'timestamp',
        'event_type',
        'user',
        'content_type',
        'object_id',
        'object_repr',
        'changes',
        'ip_address',
    )
    list_select_related = ('user', 'content_type')
    ordering = ('-timestamp',)
    actions = None

    def has_module_permission(self, request):
        return bool(request.user and request.user.is_superuser)

    def has_view_permission(self, request, obj=None):
        return bool(request.user and request.user.is_superuser)

    def has_add_permission(self, request):
        # REGLA: AuditLog es append-only; no se permiten altas manuales desde Admin.
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
