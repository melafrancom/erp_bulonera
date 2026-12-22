import pytest
from rest_framework.throttling import UserRateThrottle

from api.throttling import LoginRateThrottle, SyncThrottle, BurstThrottle
from products.api.views.product_views import ProductViewSet
from reports.api.views.export_views import pnl_export_view, cashflow_export_view
from sales.api.views.quote_views import QuoteViewSet
from sales.api.views.sale_views import SaleViewSet
from sales.api.views.sync_views import SyncViewSet


class TestThrottlingClasses:
    """Tests unitarios para las clases de rate limiting de la API."""

    def test_sync_throttle_scope(self):
        """Verificar scope 'sync' para limitador de sincronizacion PWA."""
        assert SyncThrottle.scope == 'sync'

    def test_burst_throttle_scope(self):
        """Verificar scope 'burst' para limitador de endpoints pesados/reportes."""
        assert BurstThrottle.scope == 'burst'

    def test_safe_get_rate_returns_none_when_scope_missing(self):
        """_SafeRateThrottleMixin evita ImproperlyConfigured cuando faltan rates."""
        for cls in (LoginRateThrottle, SyncThrottle, BurstThrottle):
            instance = cls.__new__(cls)
            instance.THROTTLE_RATES = {}
            assert instance.get_rate() is None

    def test_sync_viewset_reuses_api_sync_throttle(self):
        """SyncViewSet reutiliza api.throttling.SyncThrottle sin duplicar clase."""
        assert SyncViewSet.throttle_classes == [SyncThrottle]
        assert SyncThrottle.__module__ == 'api.throttling'

    def test_heavy_endpoints_stack_user_and_burst_throttles(self):
        """Los 7 endpoints pesados apilan UserRateThrottle y BurstThrottle."""
        heavy_viewsets = [
            (QuoteViewSet, ('pdf', 'stats')),
            (SaleViewSet, ('stats',)),
            (ProductViewSet, ('export_excel', 'export_for_web')),
        ]
        for view_cls, actions in heavy_viewsets:
            for action in actions:
                view = view_cls()
                view.action = action
                throttle_types = [type(t) for t in view.get_throttles()]
                assert throttle_types == [UserRateThrottle, BurstThrottle]

            crud_view = view_cls()
            crud_view.action = 'list'
            crud_types = [type(t) for t in crud_view.get_throttles()]
            assert BurstThrottle not in crud_types

        assert list(pnl_export_view.cls.throttle_classes) == [UserRateThrottle, BurstThrottle]
        assert list(cashflow_export_view.cls.throttle_classes) == [UserRateThrottle, BurstThrottle]
