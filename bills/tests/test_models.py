"""Tests de capa de modelos para bills (B6: numeración NULL en borradores y migración 0007)."""

import importlib
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.db import IntegrityError, transaction

from bills.models import Invoice


@pytest.mark.django_db
class TestInvoiceNumberingAndMigration:
    def test_multiple_electronic_drafts_with_null_numero_secuencial_coexist(self):
        # Act
        created = [
            Invoice.objects.create(
                tipo_comprobante=1,
                punto_venta=5,
                numero_secuencial=None,
                number='',
                estado_fiscal='borrador',
                cliente_razon_social=f'Borrador {i}',
                total=Decimal('121.00'),
            )
            for i in range(3)
        ]

        # Assert
        assert len(created) == 3
        assert Invoice.objects.filter(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial__isnull=True,
        ).count() == 3

    def test_duplicate_non_null_invoice_number_violates_unique_constraint(self):
        # Arrange
        Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=1,
            number='0005-00000001',
            estado_fiscal='autorizada',
            cae='86000000000001',
            total=Decimal('121.00'),
        )

        # Act / Assert
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Invoice.objects.create(
                    tipo_comprobante=1,
                    punto_venta=5,
                    numero_secuencial=1,
                    number='0005-00000001',
                    estado_fiscal='autorizada',
                    cae='86000000000002',
                    total=Decimal('121.00'),
                )

    def test_draft_invoice_numero_completo_and_str_representation(self):
        # Act
        inv = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=None,
            number='',
            estado_fiscal='borrador',
            total=Decimal('121.00'),
        )

        # Assert
        assert inv.numero_completo == 'BORRADOR'
        assert f'Borrador #{inv.pk}' in str(inv)

    def test_migration_0007_clears_unissued_electronic_invoices_and_preserves_tickets_and_cae(self):
        # Arrange
        inv_borrador = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=1,
            number='0005-00000001',
            estado_fiscal='borrador',
            cae='',
            total=Decimal('100.00'),
        )
        inv_rechazada = Invoice.objects.create(
            tipo_comprobante=6,
            punto_venta=5,
            numero_secuencial=2,
            number='0005-00000002',
            estado_fiscal='rechazada',
            cae='',
            total=Decimal('100.00'),
        )
        inv_autorizada = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=3,
            number='0005-00000003',
            estado_fiscal='autorizada',
            cae='86000000000003',
            total=Decimal('100.00'),
        )
        inv_tique_manual = Invoice.objects.create(
            tipo_comprobante=83,
            punto_venta=5,
            numero_secuencial=4,
            number='0005-00000004',
            estado_fiscal='autorizada',
            cae='',
            total=Decimal('100.00'),
        )

        mig = importlib.import_module(
            'bills.migrations.0007_alter_invoice_number_alter_invoice_numero_secuencial'
        )

        # Act
        mig.liberar_numeros_facturas_sin_cae(django_apps, None)

        # Assert
        inv_borrador.refresh_from_db()
        inv_rechazada.refresh_from_db()
        inv_autorizada.refresh_from_db()
        inv_tique_manual.refresh_from_db()

        assert inv_borrador.numero_secuencial is None
        assert inv_borrador.number == ''

        assert inv_rechazada.numero_secuencial is None
        assert inv_rechazada.number == ''

        assert inv_autorizada.numero_secuencial == 3
        assert inv_autorizada.number == '0005-00000003'

        assert inv_tique_manual.numero_secuencial == 4
        assert inv_tique_manual.number == '0005-00000004'
