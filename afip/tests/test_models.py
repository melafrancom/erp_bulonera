"""Tests de capa de modelos para afip (B6: numeración NULL en borradores y migración 0005)."""

import importlib
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.db import IntegrityError, transaction
from django.utils import timezone

from afip.models import Comprobante, TipoComprob, TipoDocumento, WSAAToken


@pytest.mark.django_db
class TestComprobanteNumberingAndMigration:
    def test_multiple_borradores_with_null_numero_coexist_same_sequence(self, arca_config):
        # Arrange / Act
        created = [
            Comprobante.objects.create(
                empresa_cuit=arca_config,
                tipo_compr=1,
                punto_venta=5,
                numero=None,
                estado='BORRADOR',
                fecha_compr=date.today(),
                doc_cliente_tipo=80,
                doc_cliente='30707680098',
                razon_social_cliente=f'Cliente Borrador {i}',
                monto_neto=Decimal('100.00'),
                monto_iva=Decimal('21.00'),
                monto_total=Decimal('121.00'),
            )
            for i in range(3)
        ]

        # Assert
        assert len(created) == 3
        assert Comprobante.objects.filter(
            empresa_cuit=arca_config,
            tipo_compr=1,
            punto_venta=5,
            numero__isnull=True,
        ).count() == 3

    def test_duplicate_assigned_numero_raises_integrity_error(self, arca_config):
        # Arrange
        Comprobante.objects.create(
            empresa_cuit=arca_config,
            tipo_compr=1,
            punto_venta=5,
            numero=1,
            estado='AUTORIZADO',
            cae='86000000000001',
            fecha_compr=date.today(),
            doc_cliente_tipo=80,
            doc_cliente='30707680098',
            razon_social_cliente='Cliente Original',
            monto_neto=Decimal('100.00'),
            monto_iva=Decimal('21.00'),
            monto_total=Decimal('121.00'),
        )

        # Act / Assert
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                Comprobante.objects.create(
                    empresa_cuit=arca_config,
                    tipo_compr=1,
                    punto_venta=5,
                    numero=1,
                    estado='AUTORIZADO',
                    cae='86000000000002',
                    fecha_compr=date.today(),
                    doc_cliente_tipo=80,
                    doc_cliente='30707680098',
                    razon_social_cliente='Cliente Duplicado',
                    monto_neto=Decimal('100.00'),
                    monto_iva=Decimal('21.00'),
                    monto_total=Decimal('121.00'),
                )

    def test_numero_completo_and_str_render_borrador_when_numero_is_null(self, comprobante_borrador):
        # Assert
        assert comprobante_borrador.numero_completo == '0005-BORRADOR'
        assert '0005-BORRADOR' in str(comprobante_borrador)

    def test_marcar_como_rechazado_with_liberar_numero_persists_null(self, comprobante_factory):
        # Arrange
        comp = comprobante_factory(estado='PENDIENTE', numero=8)

        # Act
        comp.marcar_como_rechazado(
            error_msg='Rechazo de negocio',
            respuesta_json={'obs': ['[10015] error']},
            liberar_numero=True,
        )

        # Assert
        comp.refresh_from_db()
        assert comp.estado == 'RECHAZADO'
        assert comp.numero is None

    def test_migration_0005_data_cleanup_preserves_legacy_number_and_authorized_rows(
        self, comprobante_factory
    ):
        # Arrange
        comp_borrador = comprobante_factory(estado='BORRADOR', numero=1, cae='')
        comp_rechazado = comprobante_factory(estado='RECHAZADO', numero=2, cae='')
        comp_autorizado = comprobante_factory(
            estado='AUTORIZADO', numero=3, cae='86000000000003'
        )
        comp_pendiente = comprobante_factory(estado='PENDIENTE', numero=4, cae='')

        mig = importlib.import_module('afip.migrations.0005_alter_comprobante_numero')

        # Act
        mig.liberar_numeros_borradores_y_rechazados(django_apps, None)

        # Assert
        comp_borrador.refresh_from_db()
        comp_rechazado.refresh_from_db()
        comp_autorizado.refresh_from_db()
        comp_pendiente.refresh_from_db()

        assert comp_borrador.numero is None
        assert comp_borrador.respuesta_arca_json.get('legacy_draft_number') == 1

        assert comp_rechazado.numero is None
        assert comp_rechazado.respuesta_arca_json.get('legacy_draft_number') == 2

        assert comp_autorizado.numero == 3
        assert comp_pendiente.numero == 4


@pytest.mark.django_db
class TestWSAATokenCacheContract:
    def test_obtener_o_generar_removed(self):
        assert not hasattr(WSAAToken, 'obtener_o_generar')

    def test_guardar_token_updates_expired_row_without_integrity_error(self):
        # Arrange
        expired = WSAAToken.objects.create(
            cuit='20180545574',
            servicio='wsfe',
            ambiente='homologacion',
            token='OLD_TOKEN',
            sign='OLD_SIGN',
            expira_en=timezone.now() - timedelta(hours=1),
        )
        new_expiry = timezone.now() + timedelta(hours=12)

        # Act
        updated = WSAAToken.guardar_token(
            cuit='20180545574',
            servicio='wsfe',
            ambiente='homologacion',
            token='NEW_TOKEN',
            sign='NEW_SIGN',
            expira_en=new_expiry,
        )

        # Assert
        assert updated.pk == expired.pk
        assert WSAAToken.objects.count() == 1
        expired.refresh_from_db()
        assert expired.token == 'NEW_TOKEN'
        assert expired.sign == 'NEW_SIGN'
        assert expired.expira_en == new_expiry

    def test_obtener_token_vigente_respects_5_min_safety_margin(self):
        # Arrange / Act / Assert: vigente (> 5 min)
        token_ok = WSAAToken.guardar_token(
            cuit='20180545574',
            servicio='wsfe',
            ambiente='homologacion',
            token='TOK_OK',
            sign='SIG_OK',
            expira_en=timezone.now() + timedelta(minutes=10),
        )
        result_ok = WSAAToken.obtener_token_vigente('20180545574', 'wsfe', 'homologacion')
        assert result_ok is not None
        assert result_ok.pk == token_ok.pk

        # Dentro del margen de seguridad (2 min < 5 min)
        WSAAToken.guardar_token(
            cuit='20180545574',
            servicio='wsfe',
            ambiente='homologacion',
            token='TOK_MARGIN',
            sign='SIG_MARGIN',
            expira_en=timezone.now() + timedelta(minutes=2),
        )
        assert WSAAToken.obtener_token_vigente('20180545574', 'wsfe', 'homologacion') is None

        # Expirado (-1 h)
        WSAAToken.guardar_token(
            cuit='20180545574',
            servicio='wsfe',
            ambiente='homologacion',
            token='TOK_EXP',
            sign='SIG_EXP',
            expira_en=timezone.now() - timedelta(hours=1),
        )
        assert WSAAToken.obtener_token_vigente('20180545574', 'wsfe', 'homologacion') is None


@pytest.mark.django_db
class TestTipoDocumentoSinIdentificar:
    def test_tipo_documento_includes_sin_identificar_99(self):
        assert TipoDocumento.SIN_IDENTIFICAR == 99
        assert (99, 'SIN IDENTIFICAR') in TipoDocumento.choices()

    def test_tipo_comprob_excludes_physical_fiscal_credit_notes_85_to_87(self):
        assert {85, 86, 87}.isdisjoint({e.value for e in TipoComprob})

    def test_comprobante_full_clean_accepts_doc_tipo_99_for_consumidor_final(
        self, comprobante_factory
    ):
        # Arrange
        comp = comprobante_factory(
            tipo_compr=6,
            doc_cliente_tipo=99,
            doc_cliente='0',
            condicion_iva_receptor=5,
        )

        # Act / Assert
        comp.full_clean()
