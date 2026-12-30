"""Tests de API para endpoints de depuración AFIP (AF1: debug_padron_xml)."""

from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from django.urls import reverse


@pytest.mark.django_db
class TestDebugPadronXmlEndpoint:
    def test_debug_padron_unauthenticated_denied(self, api_client):
        url = reverse('afip_web:debug_padron_xml') + '?cuit=20180545574'
        resp = api_client.get(url)
        assert resp.status_code in (401, 403)

    def test_debug_padron_operator_and_manager_denied_403(
        self, api_client, operator_user, manager_user
    ):
        url = reverse('afip_web:debug_padron_xml') + '?cuit=20180545574'

        api_client.force_authenticate(user=operator_user)
        assert api_client.get(url).status_code == 403

        # POR QUÉ: Probar que is_staff=True ya no otorga acceso (reemplazado por is_admin).
        manager_user.is_staff = True
        manager_user.save(update_fields=['is_staff'])
        api_client.force_authenticate(user=manager_user)
        assert api_client.get(url).status_code == 403

    @override_settings(DEBUG=False)
    def test_debug_padron_admin_denied_403_when_debug_false(self, api_client, admin_user):
        url = reverse('afip_web:debug_padron_xml') + '?cuit=20180545574'
        api_client.force_authenticate(user=admin_user)
        assert api_client.get(url).status_code == 403

    @override_settings(DEBUG=True)
    @patch('afip.clients.ssl_adapter.crear_session_afip')
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_debug_padron_admin_returns_parser_result_and_redacted_soap_when_debug_true(
        self, mock_wsaa, mock_session_factory, api_client, admin_user, arca_config
    ):
        mock_wsaa.return_value = {
            'success': True,
            'token': 'TOK_SECRET',
            'sign': 'SIGN_SECRET',
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = """<?xml version="1.0" encoding="UTF-8"?>
        <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
            <soap:Body>
                <ns2:getPersonaResponse xmlns:ns2="http://a5.soap.ws.server.puc.sr/">
                    <personaReturn>
                        <datosGenerales>
                            <idPersona>30707680098</idPersona>
                            <tipoPersona>JURIDICA</tipoPersona>
                            <razonSocial>CLIENTE RI TEST SA</razonSocial>
                        </datosGenerales>
                        <datosRegimenGeneral>
                            <impuesto>
                                <idImpuesto>30</idImpuesto>
                                <estadoImpuesto>AC</estadoImpuesto>
                            </impuesto>
                        </datosRegimenGeneral>
                    </personaReturn>
                </ns2:getPersonaResponse>
            </soap:Body>
        </soap:Envelope>"""
        mock_session = MagicMock()
        mock_session.post.return_value = mock_resp
        mock_session_factory.return_value = mock_session

        url = reverse('afip_web:debug_padron_xml') + '?cuit=30707680098'
        api_client.force_authenticate(user=admin_user)
        resp = api_client.get(url)

        assert resp.status_code == 200
        assert resp.data['parser_result']['condicion_iva'] == 'RI'
        assert 'TOK_SECRET' not in resp.data['soap_request_sent']
        assert 'SIGN_SECRET' not in resp.data['soap_request_sent']

    @override_settings(DEBUG=True)
    @patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso')
    def test_debug_padron_internal_exception_hides_raw_exception_string(
        self, mock_wsaa, api_client, admin_user, arca_config
    ):
        mock_wsaa.side_effect = RuntimeError('SENSITIVE_TRACE_DETAIL')

        url = reverse('afip_web:debug_padron_xml') + '?cuit=20180545574'
        api_client.force_authenticate(user=admin_user)
        resp = api_client.get(url)

        assert resp.status_code == 500
        assert 'SENSITIVE_TRACE_DETAIL' not in str(resp.data)
