"""Fixtures locales para bills/tests/, reexportando roles canónicos de tests/conftest.py."""

from decimal import Decimal

import pytest

# POR QUÉ: Pytest no descubre tests/conftest.py desde carpetas hermanas (bills/tests/);
# reexportamos explícitamente los fixtures compartidos de roles y cliente DRF.
from tests.conftest import (  # noqa: F401
    admin_user,
    api_client,
    manager_user,
    operator_user,
    viewer_user,
)

from afip.models import ConfiguracionARCA
from customers.models import Customer
from products.models import Product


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
def customer_ri(db):
    """Cliente Responsable Inscripto."""
    return Customer.objects.create(
        business_name='Industrias Metal SA',
        cuit_cuil='30711111112',
        tax_condition='RI',
        billing_address='Ruta 9 Km 200',
    )


@pytest.fixture
def customer_mono(db):
    """Cliente Monotributista (Ley 27.618 -> Factura A con leyenda)."""
    return Customer.objects.create(
        business_name='Taller Monotributo',
        cuit_cuil='20222222223',
        tax_condition='MONO',
        billing_address='Calle 1 Nro 100',
    )


@pytest.fixture
def customer_cf(db):
    """Cliente Consumidor Final."""
    return Customer.objects.create(
        business_name='Juan Consumidor',
        cuit_cuil='20333333334',
        tax_condition='CF',
        billing_address='Av. Siempre Viva 123',
    )


@pytest.fixture
def product_bulon(db):
    """Producto activo estándar para facturación directa."""
    return Product.objects.create(
        code='BUL-P1-10',
        name='Bulón Hexagonal 10mm',
        price=Decimal('100.00'),
        cost=Decimal('50.00'),
        tax_rate=Decimal('21.00'),
        stock_quantity=Decimal('100.00'),
    )
