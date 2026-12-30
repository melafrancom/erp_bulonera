import pytest
import xml.etree.ElementTree as ET
from afip.clients.ws_padron_client import WSPadronClient

def test_parsea_persona_juridica_correctamente():
    xml_juridica = """<?xml version="1.0" encoding="UTF-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Body>
            <ns2:getPersonaResponse xmlns:ns2="http://a5.soap.ws.server.puc.sr/">
                <personaReturn>
                    <datosGenerales>
                        <idPersona>30707680098</idPersona>
                        <tipoPersona>JURIDICA</tipoPersona>
                        <razonSocial>MERCADOLIBRE S.R.L.</razonSocial>
                        <domicilioFiscal>
                            <direccion>ARIAS 3751</direccion>
                            <localidad>CAPITAL FEDERAL</localidad>
                            <descripcionProvincia>CAPITAL FEDERAL</descripcionProvincia>
                            <codPostal>1430</codPostal>
                        </domicilioFiscal>
                    </datosGenerales>
                    <datosRegimenGeneral>
                        <impuesto>
                            <idImpuesto>30</idImpuesto>
                            <estadoImpuesto>ACTIVO</estadoImpuesto>
                            <descripcionImpuesto>IMPUESTO AL VALOR AGREGADO</descripcionImpuesto>
                        </impuesto>
                        <actividad>
                            <descripcionActividad>Comercio al por mayor</descripcionActividad>
                            <orden>1</orden>
                        </actividad>
                    </datosRegimenGeneral>
                </personaReturn>
            </ns2:getPersonaResponse>
        </soap:Body>
    </soap:Envelope>
    """
    client = WSPadronClient(ambiente='homologacion')
    resultado = client._parsear_respuesta(xml_juridica, "30707680098")
    
    assert resultado['success'] is True
    assert resultado['razon_social'] == 'MERCADOLIBRE S.R.L.'
    assert resultado['tipo_persona'] == 'JURIDICA'
    assert resultado['cuit'] == '30-70768009-8'
    assert resultado['condicion_iva'] == 'RI'
    assert resultado['domicilio'] == 'ARIAS 3751, CAPITAL FEDERAL, CAPITAL FEDERAL, CP 1430'
    assert resultado['actividad_principal'] == 'Comercio al por mayor'


def test_parsea_persona_fisica_correctamente():
    xml_fisica = """<?xml version="1.0" encoding="UTF-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Body>
            <ns2:getPersonaResponse xmlns:ns2="http://a5.soap.ws.server.puc.sr/">
                <personaReturn>
                    <datosGenerales>
                        <idPersona>20123456789</idPersona>
                        <tipoPersona>FISICA</tipoPersona>
                        <nombre>JUAN PABLO</nombre>
                        <apellido>PEREZ</apellido>
                        <domicilioFiscal>
                            <direccion>AV SIEMPRE VIVA 742</direccion>
                            <localidad>SPRINGFIELD</localidad>
                        </domicilioFiscal>
                    </datosGenerales>
                    <datosMonotributo>
                        <impuesto>
                            <idImpuesto>20</idImpuesto>
                            <estadoImpuesto>ACTIVO</estadoImpuesto>
                            <descripcionImpuesto>MONOTRIBUTO</descripcionImpuesto>
                        </impuesto>
                    </datosMonotributo>
                </personaReturn>
            </ns2:getPersonaResponse>
        </soap:Body>
    </soap:Envelope>
    """
    client = WSPadronClient(ambiente='homologacion')
    resultado = client._parsear_respuesta(xml_fisica, "20123456789")
    
    assert resultado['success'] is True
    assert resultado['razon_social'] == 'PEREZ JUAN PABLO'
    assert resultado['condicion_iva'] == 'MONO'
    assert resultado['domicilio'] == 'AV SIEMPRE VIVA 742, SPRINGFIELD'
    assert resultado['tipo_persona'] == 'FISICA'


def test_detecta_soap_fault():
    xml_fault = """<?xml version="1.0" encoding="UTF-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Body>
            <soap:Fault>
                <faultcode>soap:Server</faultcode>
                <faultstring>Cuit invalida</faultstring>
            </soap:Fault>
        </soap:Body>
    </soap:Envelope>
    """
    client = WSPadronClient(ambiente='homologacion')
    resultado = client._parsear_respuesta(xml_fault, "20123456789")
    
    assert resultado['success'] is False
    assert "SOAP Fault: Cuit invalida" in resultado['error']


def test_mapea_condicion_iva_correctamente():
    client = WSPadronClient(ambiente='homologacion')
    
    # Simular RI (ID 30)
    xml_ri = ET.fromstring("<personaReturn><impuesto><idImpuesto>30</idImpuesto></impuesto></personaReturn>")
    iva_ri, label_ri = client._determinar_condicion_iva(xml_ri)
    assert iva_ri == 'RI'
    
    # Simular MONO (ID 20)
    xml_mono = ET.fromstring("<personaReturn><impuesto><idImpuesto>20</idImpuesto></impuesto></personaReturn>")
    iva_mono, label_mono = client._determinar_condicion_iva(xml_mono)
    assert iva_mono == 'MONO'
    
    # Simular EXENTO (ID 32)
    xml_ex = ET.fromstring("<personaReturn><impuesto><idImpuesto>32</idImpuesto></impuesto></personaReturn>")
    iva_ex, label_ex = client._determinar_condicion_iva(xml_ex)
    assert iva_ex == 'EX'
    
    # Simular Consumidor Final (Sin impuestos de IVA)
    xml_cf = ET.fromstring("<personaReturn><impuesto><idImpuesto>11</idImpuesto></impuesto></personaReturn>")
    iva_cf, label_cf = client._determinar_condicion_iva(xml_cf)
    assert iva_cf == 'CF'


# ============================================================================
# AF4 — Protección de PII y credenciales WSAA en logs de Padrón A5
# ============================================================================

def test_get_persona_scrubs_soap_credentials_and_omits_response_xml_from_logs(caplog):
    import logging
    from unittest.mock import MagicMock, patch

    xml_response = """<?xml version="1.0" encoding="UTF-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Body>
            <ns2:getPersonaResponse xmlns:ns2="http://a5.soap.ws.server.puc.sr/">
                <personaReturn>
                    <datosGenerales>
                        <idPersona>30707680098</idPersona>
                        <tipoPersona>JURIDICA</tipoPersona>
                        <razonSocial>EMPRESA SENSIBLE S.A.</razonSocial>
                        <domicilioFiscal>
                            <direccion>CALLE PRIVADA 999</direccion>
                        </domicilioFiscal>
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

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = xml_response
    client = WSPadronClient(ambiente='homologacion')

    log = logging.getLogger('afip.clients.ws_padron_client')
    log.disabled = False
    log.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.DEBUG, logger='afip.clients.ws_padron_client'):
            with patch('afip.clients.ws_padron_client.crear_session_afip') as mock_sess_factory:
                mock_sess = MagicMock()
                mock_sess.post.return_value = mock_resp
                mock_sess_factory.return_value = mock_sess
                res = client.get_persona(
                    token='TOK_PADRON_SECRET',
                    sign='SIGN_PADRON_SECRET',
                    cuit_representada='20180545574',
                    cuit_consultar='30707680098',
                )
    finally:
        log.removeHandler(caplog.handler)

    assert res['success'] is True
    assert len(caplog.records) > 0
    combined = '\n'.join(r.getMessage() for r in caplog.records)
    assert 'TOK_PADRON_SECRET' not in combined
    assert 'SIGN_PADRON_SECRET' not in combined
    assert 'EMPRESA SENSIBLE S.A.' not in combined
    assert 'CALLE PRIVADA 999' not in combined


def test_determinar_condicion_iva_without_taxes_does_not_dump_persona_xml_in_warning(caplog):
    import logging

    client = WSPadronClient(ambiente='homologacion')
    elem = ET.fromstring(
        '<personaReturn><datosGenerales><razonSocial>PRIVADO SA</razonSocial></datosGenerales></personaReturn>'
    )

    log = logging.getLogger('afip.clients.ws_padron_client')
    log.disabled = False
    log.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING, logger='afip.clients.ws_padron_client'):
            iva, _ = client._determinar_condicion_iva(elem)
    finally:
        log.removeHandler(caplog.handler)

    assert iva == 'CF'
    assert len(caplog.records) > 0
    combined = '\n'.join(r.getMessage() for r in caplog.records)
    assert 'PRIVADO SA' not in combined
    assert '<personaReturn>' not in combined


# ============================================================================
# AF10 — Cobertura directa de afip.services.padron_service.consultar_padron_afip
# ============================================================================

@pytest.mark.django_db
class TestConsultarPadronAfipService:
    def test_consultar_padron_afip_rejects_invalid_cuit_without_db_or_network(self):
        from unittest.mock import patch
        from afip.services.padron_service import consultar_padron_afip

        with patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso') as mock_wsaa, \
             patch('afip.clients.ws_padron_client.WSPadronClient.get_persona') as mock_padron:
            for bad_cuit in ('12345', '20-12345678-A'):
                res = consultar_padron_afip(bad_cuit)
                assert res['success'] is False
                assert 'CUIT inválido' in res['error']

        mock_wsaa.assert_not_called()
        mock_padron.assert_not_called()

    def test_consultar_padron_afip_returns_error_when_no_active_arca_config(self):
        from afip.services.padron_service import consultar_padron_afip

        res = consultar_padron_afip('30707680098')

        assert res['success'] is False
        assert 'configuración ARCA activa' in res['error']

    def test_consultar_padron_afip_orchestrates_wsaa_and_padron_client_success(self, arca_config):
        from unittest.mock import patch
        from afip.services.padron_service import consultar_padron_afip

        expected = {
            'success': True,
            'cuit': '30-70768009-8',
            'razon_social': 'EMPRESA TEST SA',
            'condicion_iva': 'RI',
            'condicion_iva_label': 'Responsable Inscripto',
            'domicilio': 'Av. Test 123',
            'tipo_persona': 'JURIDICA',
            'actividad_principal': 'Comercio',
            'error': None,
        }
        with patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso') as mock_wsaa, \
             patch('afip.clients.ws_padron_client.WSPadronClient.get_persona') as mock_padron:
            mock_wsaa.return_value = {
                'success': True,
                'token': 'T',
                'sign': 'S',
                'from_cache': True,
                'error': None,
            }
            mock_padron.return_value = expected

            res = consultar_padron_afip('30-70768009-8')

        mock_wsaa.assert_called_once_with(
            servicio='ws_sr_constancia_inscripcion',
            usar_cache=True,
        )
        mock_padron.assert_called_once_with(
            token='T',
            sign='S',
            cuit_representada=arca_config.empresa_cuit,
            cuit_consultar='30707680098',
        )
        assert res == expected

    def test_consultar_padron_afip_returns_error_on_wsaa_failure_without_calling_padron(
        self, arca_config
    ):
        from unittest.mock import patch
        from afip.services.padron_service import consultar_padron_afip
        from afip.utils.exceptions import WSAAException

        with patch('afip.clients.wsaa_client.WSAAClient.obtener_ticket_acceso') as mock_wsaa, \
             patch('afip.clients.ws_padron_client.WSPadronClient.get_persona') as mock_padron:
            # Caso 1: respuesta success=False
            mock_wsaa.return_value = {'success': False, 'error': 'cert inválido'}
            res_dict = consultar_padron_afip('30707680098')
            assert res_dict['success'] is False
            assert 'cert inválido' in res_dict['error']

            # Caso 2: excepción WSAAException
            mock_wsaa.side_effect = WSAAException('boom')
            res_exc = consultar_padron_afip('30707680098')
            assert res_exc['success'] is False
            assert 'boom' in res_exc['error']

        mock_padron.assert_not_called()
