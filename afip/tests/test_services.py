"""Tests de FacturacionService (Fase 1: guardas transaccionales, Redis fail-closed, write-ahead y recovery)."""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.db import transaction
from django.test import override_settings

from afip.models import Comprobante, LogARCA
from afip.services.facturacion_service import FacturacionService
from afip.utils.exceptions import ComprobantePendienteException, WSAAException


# POR QUÉ: transaction=True porque FacturacionService prohíbe ejecutarse dentro
# de una transacción BD abierta (connection.in_atomic_block).
@pytest.mark.django_db(transaction=True)
class TestFacturacionServiceHardening:
    def test_emitir_inside_transaction_atomic_raises_runtime_error(self, comprobante_borrador):
        service = FacturacionService('20180545574')

        with pytest.raises(RuntimeError):
            with transaction.atomic():
                service.emitir_comprobante(comprobante_borrador.id)

    def test_conciliar_pendiente_inside_transaction_atomic_raises_runtime_error(
        self, comprobante_factory
    ):
        comp = comprobante_factory(estado='PENDIENTE', numero=5)
        service = FacturacionService('20180545574')

        with pytest.raises(RuntimeError):
            with transaction.atomic():
                service.conciliar_comprobante_pendiente(comp.id)

    @override_settings(AFIP_REQUIRE_REDIS_LOCK=True)
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.services.facturacion_service.cache')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_redis_lock_exception_aborts_fail_closed_without_calling_wsfe(
        self, mock_wsaa, mock_cache, mock_solicitar, comprobante_borrador
    ):
        mock_wsaa.return_value = {'success': True, 'token': 'tok', 'sign': 'sig'}
        mock_cache.lock.side_effect = ConnectionError('Redis down')

        service = FacturacionService('20180545574')
        res = service.emitir_comprobante(comprobante_borrador.id)

        assert res['success'] is False
        assert res['outcome'] == 'UNCERTAIN'
        assert 'Lock distribuido' in res['error']
        assert mock_solicitar.call_count == 0

    @override_settings(AFIP_REQUIRE_REDIS_LOCK=True)
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.services.facturacion_service.cache')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_redis_lock_not_acquired_aborts_fail_closed_with_pendiente_message(
        self, mock_wsaa, mock_cache, mock_solicitar, comprobante_borrador
    ):
        mock_wsaa.return_value = {'success': True, 'token': 'tok', 'sign': 'sig'}
        fake_lock = MagicMock()
        fake_lock.acquire.return_value = False
        mock_cache.lock.return_value = fake_lock

        service = FacturacionService('20180545574')
        res = service.emitir_comprobante(comprobante_borrador.id)

        assert res['success'] is False
        assert res['outcome'] == 'UNCERTAIN'
        assert 'otra emisión en curso' in res['error']
        assert mock_solicitar.call_count == 0

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.services.facturacion_service.FacturacionService.obtener_token_acceso')
    def test_wsaa_token_expired_renews_once_before_soap_send(
        self, mock_token, mock_ult_nro, mock_solicitar, comprobante_borrador
    ):
        mock_token.side_effect = [WSAAException('Token expirado'), ('NEW_TOK', 'NEW_SIGN')]
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 0, 'error': None}
        mock_solicitar.return_value = {
            'success': True,
            'outcome': 'AUTHORIZED',
            'cae': '86000000000099',
            'fecha_vto_cae': date.today() + timedelta(days=10),
            'motivos_obs': [],
            'advertencias': [],
            'respuesta_completa': '<ok/>',
            'error': None,
        }

        service = FacturacionService('20180545574')
        res = service.emitir_comprobante(comprobante_borrador.id)

        assert res['success'] is True
        assert mock_token.call_count == 2
        assert mock_token.call_args_list[1].kwargs.get('forzar_nuevo') is True
        assert mock_solicitar.call_count == 1

    @patch('afip.services.facturacion_service.FacturacionService._emitir_una_vez')
    def test_emitir_no_blind_retry_on_uncertain_network_error(
        self, mock_emitir, comprobante_borrador
    ):
        mock_emitir.return_value = {
            'success': False,
            'outcome': 'UNCERTAIN',
            'error': 'Error de red con ARCA',
            'cae': None,
            'fecha_vto_cae': None,
            'motivos_obs': [],
        }

        service = FacturacionService('20180545574')
        resultado = service.emitir_comprobante(comprobante_borrador.id)

        assert resultado['success'] is False
        assert resultado['outcome'] == 'UNCERTAIN'
        # REGLA N4: sin loop de reintentos post-envío (exactamente 1 invocación)
        assert mock_emitir.call_count == 1
        comprobante_borrador.refresh_from_db()
        assert comprobante_borrador.estado != 'RECHAZADO'

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_write_ahead_log_persists_redacted_cae_when_marcar_autorizado_fails(
        self, mock_wsaa, mock_ult_nro, mock_solicitar, comprobante_borrador
    ):
        mock_wsaa.return_value = {'success': True, 'token': 'SECRET_T', 'sign': 'SECRET_S'}
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 0, 'error': None}
        mock_solicitar.return_value = {
            'success': True,
            'outcome': 'AUTHORIZED',
            'cae': '86000000000001',
            'fecha_vto_cae': date.today() + timedelta(days=10),
            'motivos_obs': [],
            'advertencias': [],
            'respuesta_completa': '<ok><CAE>86000000000001</CAE></ok>',
            'error': None,
        }

        service = FacturacionService('20180545574')
        with patch.object(Comprobante, 'marcar_como_autorizado', side_effect=Exception('DB save boom')):
            res = service.emitir_comprobante(comprobante_borrador.id)

        assert res['success'] is False
        assert mock_solicitar.call_count == 1
        log = LogARCA.objects.filter(tipo='FE_AUTORIZAR', comprobante=comprobante_borrador).first()
        assert log is not None
        assert '86000000000001' in log.response_xml
        assert 'SECRET_T' not in log.request_xml
        assert 'SECRET_S' not in log.request_xml

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_incident_11_07_regression_rejected_attempt_frees_slot_for_next_voucher_as_number_1(
        self, mock_wsaa, mock_ult_nro, mock_solicitar, comprobante_factory
    ):
        """Regresión exacta del incidente 11/07: #1 rechazado libera ranura para el siguiente."""
        comp1 = comprobante_factory()
        comp2 = comprobante_factory()

        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 0, 'error': None}
        mock_solicitar.side_effect = [
            {
                'success': False,
                'outcome': 'REJECTED_BY_ARCA',
                'cae': None,
                'fecha_vto_cae': None,
                'motivos_obs': ['[10015] Rechazo de negocio'],
                'advertencias': [],
                'respuesta_completa': '<Resultado>R</Resultado>',
                'error': 'Resultado=R',
            },
            {
                'success': True,
                'outcome': 'AUTHORIZED',
                'cae': '86000000000001',
                'fecha_vto_cae': date.today() + timedelta(days=10),
                'motivos_obs': [],
                'advertencias': [],
                'respuesta_completa': '<ok><CAE>86000000000001</CAE></ok>',
                'error': None,
            },
        ]

        service = FacturacionService('20180545574')
        res1 = service.emitir_comprobante(comp1.id)
        res2 = service.emitir_comprobante(comp2.id)

        assert res1['success'] is False
        assert res1['outcome'] == 'REJECTED_BY_ARCA'
        assert res2['success'] is True
        assert res2['outcome'] == 'AUTHORIZED'
        assert mock_solicitar.call_count == 2

        comp1.refresh_from_db()
        comp2.refresh_from_db()
        assert comp1.estado == 'RECHAZADO'
        assert comp1.numero is None
        assert comp1.respuesta_arca_json.get('attempted_number') == 1
        assert comp2.estado == 'AUTORIZADO'
        assert comp2.numero == 1

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_timeout_during_fecae_recovers_cae_immediately_via_fe_comp_consultar(
        self, mock_wsaa, mock_ult_nro, mock_solicitar, mock_consultar, comprobante_borrador
    ):
        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 5, 'error': None}
        mock_solicitar.return_value = {
            'success': False,
            'outcome': 'UNCERTAIN',
            'cae': None,
            'fecha_vto_cae': None,
            'motivos_obs': [],
            'advertencias': [],
            'respuesta_completa': None,
            'error': 'Timeout',
        }
        mock_consultar.return_value = {
            'success': True,
            'outcome': 'AUTHORIZED',
            'cae': '86000000000006',
            'fecha_vto_cae': date.today() + timedelta(days=10),
            'doc_tipo': 80,
            'doc_nro': '30707680098',
            'imp_total': Decimal('121.00'),
            'fecha_cbte': date.today(),
            'respuesta_completa': '<FECompConsultarResponse><CodAutorizacion>86000000000006</CodAutorizacion></FECompConsultarResponse>',
            'error': None,
        }

        service = FacturacionService('20180545574')
        res = service.emitir_comprobante(comprobante_borrador.id)

        assert res['success'] is True
        assert res['outcome'] == 'AUTHORIZED'
        assert res['cae'] == '86000000000006'
        assert mock_solicitar.call_count == 1
        assert mock_consultar.call_count == 1

        comprobante_borrador.refresh_from_db()
        assert comprobante_borrador.estado == 'AUTORIZADO'
        assert comprobante_borrador.numero == 6
        assert LogARCA.objects.filter(tipo='FE_CONSULTAR', comprobante=comprobante_borrador).exists()

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_conciliar_602_with_matching_ult_nro_releases_number_and_marks_rejected(
        self, mock_wsaa, mock_consultar, mock_ult_nro, comprobante_factory
    ):
        comp = comprobante_factory(estado='PENDIENTE', numero=10)
        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_consultar.return_value = {
            'success': False,
            'outcome': 'NOT_FOUND',
            'motivos_obs': ['[602] Sin resultados'],
            'error': 'Not found',
        }
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 9, 'error': None}

        service = FacturacionService('20180545574')
        res = service.conciliar_comprobante_pendiente(comp.id)

        assert res['success'] is False
        assert res['outcome'] == 'REJECTED_BY_ARCA'
        comp.refresh_from_db()
        assert comp.estado == 'RECHAZADO'
        assert comp.numero is None

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_consultar_ult_nro')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_conciliar_602_with_divergent_ult_nro_raises_pendiente_fail_closed(
        self, mock_wsaa, mock_consultar, mock_ult_nro, comprobante_factory
    ):
        comp = comprobante_factory(estado='PENDIENTE', numero=10)
        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_consultar.return_value = {
            'success': False,
            'outcome': 'NOT_FOUND',
            'motivos_obs': ['[602] Sin resultados'],
            'error': 'Not found',
        }
        mock_ult_nro.return_value = {'success': True, 'ultimo_numero': 12, 'error': None}

        service = FacturacionService('20180545574')
        with pytest.raises(ComprobantePendienteException):
            service.conciliar_comprobante_pendiente(comp.id)

        comp.refresh_from_db()
        assert comp.estado == 'PENDIENTE'
        assert comp.numero == 10

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_conciliar_authorized_with_mismatched_amount_or_doc_raises_pendiente_fail_closed(
        self, mock_wsaa, mock_consultar, comprobante_factory
    ):
        comp = comprobante_factory(estado='PENDIENTE', numero=10)
        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_consultar.return_value = {
            'success': True,
            'outcome': 'AUTHORIZED',
            'cae': '86000000000010',
            'fecha_vto_cae': date.today() + timedelta(days=10),
            'doc_tipo': 80,
            'doc_nro': '30707680098',
            'imp_total': Decimal('999.99'),
            'fecha_cbte': date.today(),
            'respuesta_completa': '<xml/>',
            'error': None,
        }

        service = FacturacionService('20180545574')
        with pytest.raises(ComprobantePendienteException):
            service.conciliar_comprobante_pendiente(comp.id)

        comp.refresh_from_db()
        assert comp.estado == 'PENDIENTE'
        assert comp.numero == 10

    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_cae_solicitar')
    @patch('afip.clients.wsfev1_client.WSFEv1Client.fe_comp_consultar')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_sibling_pendiente_uncertain_blocks_subsequent_voucher_in_same_sequence(
        self, mock_wsaa, mock_consultar, mock_solicitar, comprobante_factory
    ):
        sibling = comprobante_factory(estado='PENDIENTE', numero=5)
        target = comprobante_factory(estado='BORRADOR', numero=None)

        mock_wsaa.return_value = {'success': True, 'token': 't', 'sign': 's'}
        mock_consultar.return_value = {
            'success': False,
            'outcome': 'UNCERTAIN',
            'error': 'ARCA unreachable',
            'motivos_obs': [],
        }

        service = FacturacionService('20180545574')
        res = service.emitir_comprobante(target.id)

        assert res['success'] is False
        assert res['outcome'] == 'UNCERTAIN'
        assert mock_solicitar.call_count == 0
        sibling.refresh_from_db()
        target.refresh_from_db()
        assert sibling.estado == 'PENDIENTE'
        assert sibling.numero == 5
        assert target.estado == 'BORRADOR'
        assert target.numero is None


@pytest.mark.django_db
class TestCertificadoService:
    """Tests directos de borde para afip.services.certificado_service (AF7)."""

    def test_verificar_certificados_ignores_inactive_arca_configs(self):
        from afip.models import ConfiguracionARCA
        from afip.services.certificado_service import verificar_certificados_arca

        ConfiguracionARCA.objects.create(
            empresa_cuit='20999999998',
            razon_social='Inactiva SA',
            email_contacto='inactiva@example.com',
            ambiente='homologacion',
            punto_venta=9,
            activo=False,
            ruta_certificado='/no/existe.pem',
        )

        res = verificar_certificados_arca()

        assert res == {'ok': [], 'por_vencer': [], 'errores': []}

    def test_verificar_certificados_classifies_already_expired_cert_as_por_vencer_with_negative_days(
        self, arca_config, tmp_path
    ):
        import subprocess
        from datetime import datetime, timezone as dt_timezone
        from afip.services.certificado_service import verificar_certificados_arca

        cert_file = tmp_path / 'expired.pem'
        cert_file.write_text('dummy-pem')
        arca_config.ruta_certificado = str(cert_file)
        arca_config.save(update_fields=['ruta_certificado'])

        past = datetime.now(dt_timezone.utc) - timedelta(days=5)
        months = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
        not_after = f"{months[past.month - 1]} {past.day:2d} {past:%H:%M:%S %Y} GMT"

        with patch('afip.services.certificado_service.subprocess.run') as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=0,
                stdout=f"notAfter={not_after}\n",
                stderr='',
            )
            res = verificar_certificados_arca(dias_alerta=30)

        assert len(res['por_vencer']) == 1
        assert res['por_vencer'][0]['dias_restantes'] < 0
        assert res['errores'] == []

    @pytest.mark.parametrize(
        'exc',
        [
            __import__('subprocess').TimeoutExpired(cmd='openssl', timeout=15),
            FileNotFoundError('openssl not found'),
        ],
    )
    def test_verificar_certificados_handles_openssl_timeout_and_missing_binary(
        self, arca_config, tmp_path, exc
    ):
        from afip.services.certificado_service import verificar_certificados_arca

        cert_file = tmp_path / 'cert.pem'
        cert_file.write_text('dummy-pem')
        arca_config.ruta_certificado = str(cert_file)
        arca_config.save(update_fields=['ruta_certificado'])

        with patch('afip.services.certificado_service.subprocess.run', side_effect=exc):
            res = verificar_certificados_arca()

        assert len(res['errores']) == 1
        assert res['ok'] == []
        assert res['por_vencer'] == []

    @pytest.mark.parametrize(
        'bad_date',
        [
            'Foo  7 17:30:05 2028 GMT',
            'May  7 17:30:05 2028 ART',
            'invalid',
        ],
    )
    def test_parsear_fecha_openssl_rejects_invalid_format_and_timezone(self, bad_date):
        from afip.services.certificado_service import _parsear_fecha_openssl

        with pytest.raises(ValueError):
            _parsear_fecha_openssl(bad_date)
