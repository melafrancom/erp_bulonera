"""Fixtures locales para afip/tests/, reexportando roles canónicos de tests/conftest.py."""

from datetime import date
from decimal import Decimal

import pytest

# POR QUÉ: Pytest no descubre tests/conftest.py desde carpetas hermanas (afip/tests/);
# reexportamos explícitamente los fixtures compartidos de roles y cliente DRF.
from tests.conftest import (  # noqa: F401
    admin_user,
    api_client,
    manager_user,
    operator_user,
    viewer_user,
)

from afip.models import Comprobante, ComprobRenglon, ConfiguracionARCA


@pytest.fixture
def arca_config(db):
    """Configuración ARCA activa en homologación (PV=5)."""
    return ConfiguracionARCA.objects.create(
        empresa_cuit='20180545574',
        razon_social='Bulonera Test',
        email_contacto='test@example.com',
        ambiente='homologacion',
        punto_venta=5,
        activo=True,
        ruta_certificado='/app/afip/certs/dummy.pem',
    )


@pytest.fixture
def comprobante_factory(db, arca_config):
    """Factory de Comprobante ARCA con 1 renglón y número NULL por defecto (B6)."""
    def _create(**overrides):
        defaults = {
            'empresa_cuit': arca_config,
            'tipo_compr': 1,
            'punto_venta': 5,
            'numero': None,
            'estado': 'BORRADOR',
            'fecha_compr': date.today(),
            'doc_cliente_tipo': 80,
            'doc_cliente': '30707680098',
            'razon_social_cliente': 'Cliente Test SA',
            'monto_neto': Decimal('100.00'),
            'monto_iva': Decimal('21.00'),
            'monto_total': Decimal('121.00'),
        }
        defaults.update(overrides)
        comp = Comprobante.objects.create(**defaults)
        ComprobRenglon.objects.create(
            comprobante=comp,
            numero_linea=1,
            descripcion='Bulón M10',
            cantidad=Decimal('1.00'),
            precio_unitario=defaults['monto_neto'],
            alicuota_iva=Decimal('21.00'),
            subtotal=defaults['monto_neto'],
        )
        return comp

    return _create


@pytest.fixture
def comprobante_borrador(comprobante_factory):
    """Comprobante borrador listo para emisión (numero=None)."""
    return comprobante_factory()
