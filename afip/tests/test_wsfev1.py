"""
afip/tests/test_wsfev1.py
==========================
Tests unitarios para wsfev1_client.py.

Usan respuestas XML simuladas – sin conexión real a ARCA.
"""

from decimal import Decimal
from datetime import date
from unittest.mock import MagicMock, patch

from django.test import TestCase


# ============================================================================
# Tests para GeneradorSolicitudFECAE
# ============================================================================

class TestGeneradorSolicitudFECAE(TestCase):

    def _make_comprobante_mock(
        self,
        numero=1,
        tipo=6,
        doc_tipo=86,
        doc_nro='20123456789',
        neto=Decimal('100.00'),
        iva=Decimal('21.00'),
        total=Decimal('121.00'),
    ):
        """Crea un mock de Comprobante con los datos mínimos."""
        comp = MagicMock()
        comp.numero          = numero
        comp.tipo_compr      = tipo
        comp.punto_venta     = 3
        comp.fecha_compr     = date(2026, 3, 1)
        comp.doc_cliente_tipo = doc_tipo
        comp.doc_cliente     = doc_nro
        comp.monto_neto      = neto
        comp.monto_iva       = iva
        comp.monto_total     = total
        comp.numero_completo = f"0003-{numero:08d}"

        # Simula renglones vacíos (el generador usa fallback al 21%)
        renglon_mock = MagicMock()
        renglon_mock.subtotal     = neto
        renglon_mock.alicuota_iva = Decimal('21')
        comp.renglones.all.return_value = [renglon_mock]
        comp.renglones.exists.return_value = True

        return comp

    def test_genera_xml_con_campos_obligatorios(self):
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE
        gen = GeneradorSolicitudFECAE(
            punto_venta=3, tipo_compr=6, cuit_empresa='20180545574'
        )
        comp = self._make_comprobante_mock()
        gen.agregar_comprobante(comp)

        xml = gen.generar_xml_fe_det_req()
        self.assertIn('<ar:Concepto>', xml)
        self.assertIn('<ar:DocTipo>', xml)
        self.assertIn('<ar:DocNro>', xml)
        self.assertIn('<ar:CbteDesde>', xml)
        self.assertIn('<ar:CbteHasta>', xml)
        self.assertIn('<ar:CbteFch>', xml)
        self.assertIn('<ar:ImpTotal>', xml)
        self.assertIn('<ar:ImpNeto>', xml)
        self.assertIn('<ar:ImpIVA>', xml)
        self.assertIn('<ar:MonId>PES</ar:MonId>', xml)

    def test_cantidad_registros_correcto(self):
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE
        gen = GeneradorSolicitudFECAE(3, 6, '20180545574')
        self.assertEqual(gen.cantidad_registros, 0)

        gen.agregar_comprobante(self._make_comprobante_mock(numero=1))
        self.assertEqual(gen.cantidad_registros, 1)

        gen.agregar_comprobante(self._make_comprobante_mock(numero=2))
        self.assertEqual(gen.cantidad_registros, 2)

    def test_fecha_formato_yyyymmdd(self):
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE
        gen = GeneradorSolicitudFECAE(3, 6, '20180545574')
        gen.agregar_comprobante(self._make_comprobante_mock())
        xml = gen.generar_xml_fe_det_req()
        self.assertIn('<ar:CbteFch>20260301</ar:CbteFch>', xml)

    def test_incluye_bloque_iva(self):
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE
        gen = GeneradorSolicitudFECAE(3, 6, '20180545574')
        gen.agregar_comprobante(self._make_comprobante_mock())
        xml = gen.generar_xml_fe_det_req()
        self.assertIn('<ar:Iva>', xml)
        self.assertIn('<ar:AlicIva>', xml)
        # Alícuota 21% → Id=5
        self.assertIn('<ar:Id>5</ar:Id>', xml)

    def test_formatea_montos_con_dos_decimales(self):
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE
        gen = GeneradorSolicitudFECAE(3, 6, '20180545574')
        gen.agregar_comprobante(self._make_comprobante_mock(
            neto=Decimal('100'), iva=Decimal('21'), total=Decimal('121')
        ))
        xml = gen.generar_xml_fe_det_req()
        self.assertIn('100.00', xml)
        self.assertIn('121.00', xml)

    def test_genera_xml_con_doc_tipo_99_sin_identificar_consumidor_final(self):
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE

        # Arrange
        comp = self._make_comprobante_mock(tipo=6, doc_tipo=99, doc_nro='0')
        comp.condicion_iva_receptor = 5
        gen = GeneradorSolicitudFECAE(
            punto_venta=3, tipo_compr=6, cuit_empresa='20180545574'
        )
        gen.agregar_comprobante(comp)

        # Act
        xml = gen.generar_xml_fe_det_req()

        # Assert
        self.assertIn('<ar:DocTipo>99</ar:DocTipo>', xml)
        self.assertIn('<ar:DocNro>0</ar:DocNro>', xml)
        self.assertIn('<ar:CondicionIVAReceptorId>5</ar:CondicionIVAReceptorId>', xml)


# ============================================================================
# Tests para WSFEv1Client._parsear_fe_cae_solicitar
# ============================================================================

class TestParsearFECAESolicitar(TestCase):

    def _make_client(self):
        from afip.clients.wsfev1_client import WSFEv1Client
        return WSFEv1Client(ambiente='homologacion')

    RESPUESTA_EXITOSA = """<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
    <soap:Body>
        <ar:FECAESolicitarResponse>
            <ar:FECAESolicitarResult>
                <ar:FeCabResp>
                    <ar:Resultado>A</ar:Resultado>
                </ar:FeCabResp>
                <ar:FeDetResp>
                    <ar:FeCbteDetResp>
                        <ar:Resultado>A</ar:Resultado>
                        <ar:CAE>12345678901234</ar:CAE>
                        <ar:CAEFchVto>20260311</ar:CAEFchVto>
                    </ar:FeCbteDetResp>
                </ar:FeDetResp>
            </ar:FECAESolicitarResult>
        </ar:FECAESolicitarResponse>
    </soap:Body>
</soap:Envelope>"""

    RESPUESTA_RECHAZADA = """<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
    <soap:Body>
        <ar:FECAESolicitarResponse>
            <ar:FECAESolicitarResult>
                <ar:FeCabResp>
                    <ar:Resultado>R</ar:Resultado>
                </ar:FeCabResp>
                <ar:FeDetResp>
                    <ar:FeCbteDetResp>
                        <ar:Resultado>R</ar:Resultado>
                        <ar:Obs>
                            <ar:Code>22</ar:Code>
                            <ar:Msg>El numero del comprobante no es el esperado</ar:Msg>
                        </ar:Obs>
                    </ar:FeCbteDetResp>
                </ar:FeDetResp>
            </ar:FECAESolicitarResult>
        </ar:FECAESolicitarResponse>
    </soap:Body>
</soap:Envelope>"""

    RESPUESTA_FAULT = """<?xml version="1.0"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
    <soap:Body>
        <soap:Fault>
            <faultcode>soap:Server</faultcode>
            <faultstring>Token inválido</faultstring>
        </soap:Fault>
    </soap:Body>
</soap:Envelope>"""

    def test_parsea_cae_correctamente(self):
        client = self._make_client()
        result = client._parsear_fe_cae_solicitar(self.RESPUESTA_EXITOSA)
        self.assertTrue(result['success'])
        self.assertEqual(result['cae'], '12345678901234')
        self.assertEqual(result['fecha_vto_cae'], date(2026, 3, 11))

    def test_parsea_rechazo_con_observacion(self):
        client = self._make_client()
        result = client._parsear_fe_cae_solicitar(self.RESPUESTA_RECHAZADA)
        self.assertFalse(result['success'])
        # El código 22 = número fuera de secuencia
        self.assertIn('22', result['error'])

    def test_detecta_soap_fault(self):
        client = self._make_client()
        result = client._parsear_fe_cae_solicitar(self.RESPUESTA_FAULT)
        self.assertFalse(result['success'])
        self.assertIn('Token inválido', result['error'])

    def test_xml_invalido_retorna_error(self):
        client = self._make_client()
        result = client._parsear_fe_cae_solicitar("<xml roto<<<")
        self.assertFalse(result['success'])
        self.assertIsNotNone(result['error'])

    def test_parsea_eventos_ar_evt(self):
        client = self._make_client()
        xml = """<?xml version="1.0" encoding="utf-8"?>
        <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
          <soap:Header><FEHeaderInfo xmlns="http://ar.gov.afip.dif.FEV1/"><ambiente>Produccion</ambiente></FEHeaderInfo></soap:Header>
          <soap:Body>
            <FECAESolicitarResponse xmlns="http://ar.gov.afip.dif.FEV1/">
              <FECAESolicitarResult>
                <FeCabResp><Resultado>A</Resultado></FeCabResp>
                <FeDetResp>
                  <FECAEDetResponse>
                    <CAE>74312345678901</CAE>
                    <CAEFchVto>20260815</CAEFchVto>
                  </FECAEDetResponse>
                </FeDetResp>
                <Events>
                  <Evt>
                    <Code>39</Code>
                    <Msg>A partir del 01/09/2026 debera informar el campo CondicionIVAReceptorId</Msg>
                  </Evt>
                </Events>
              </FECAESolicitarResult>
            </FECAESolicitarResponse>
          </soap:Body>
        </soap:Envelope>"""
        result = client._parsear_fe_cae_solicitar(xml)
        self.assertTrue(result['success'])
        self.assertIn('[Evt-39] A partir del 01/09/2026 debera informar el campo CondicionIVAReceptorId', result['advertencias'])


# ============================================================================
# Tests para _parsear_consultar_ult_nro
# ============================================================================

class TestParsearConsultarUltNro(TestCase):

    RESPUESTA_EXITOSA = """<?xml version="1.0"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
    <soap:Body>
        <ar:FECAEConsultarUltNroResponse>
            <ar:FECAEConsultarUltNroResult>
                <ar:CbteNro>15</ar:CbteNro>
            </ar:FECAEConsultarUltNroResult>
        </ar:FECAEConsultarUltNroResponse>
    </soap:Body>
</soap:Envelope>"""

    def test_parsea_ultimo_numero(self):
        from afip.clients.wsfev1_client import WSFEv1Client
        client = WSFEv1Client(ambiente='homologacion')
        result = client._parsear_consultar_ult_nro(self.RESPUESTA_EXITOSA)
        self.assertTrue(result['success'])
        self.assertEqual(result['ultimo_numero'], 15)

    def test_sin_cbte_nro_retorna_error(self):
        from afip.clients.wsfev1_client import WSFEv1Client
        client = WSFEv1Client(ambiente='homologacion')
        xml = """<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
            <soap:Body><vacío/></soap:Body>
        </soap:Envelope>"""
        result = client._parsear_consultar_ult_nro(xml)
        self.assertFalse(result['success'])


# ============================================================================
# AF3 — Sanitizador XML fail-closed
# ============================================================================

class TestLogSanitizer:
    def test_redacts_namespaces_and_case_variations(self):
        from afip.utils.log_sanitizer import REDACTED_PLACEHOLDER, redactar_xml_arca

        xml = (
            '<soapenv:Envelope><soapenv:Body>'
            '<ns1:Auth><ar:Token>SECRET_TOK_123</ar:Token>'
            '<ws:token>SECRET_TOK_LOW</ws:token>'
            '<ws-aa:Sign>SECRET_HYPHEN_NS</ws-aa:Sign>'
            '<SIGN>SECRET_SIGN_456</SIGN></ns1:Auth>'
            '</soapenv:Body></soapenv:Envelope>'
        )

        out = redactar_xml_arca(xml, secrets=('SECRET_TOK_123', 'SECRET_SIGN_456'))

        assert 'SECRET_TOK_123' not in out
        assert 'SECRET_TOK_LOW' not in out
        assert 'SECRET_HYPHEN_NS' not in out
        assert 'SECRET_SIGN_456' not in out
        assert f'<ar:Token>{REDACTED_PLACEHOLDER}</ar:Token>' in out
        assert f'<ws:token>{REDACTED_PLACEHOLDER}</ws:token>' in out
        assert f'<ws-aa:Sign>{REDACTED_PLACEHOLDER}</ws-aa:Sign>' in out
        assert f'<SIGN>{REDACTED_PLACEHOLDER}</SIGN>' in out

    def test_redacts_xml_escaped_literal_secrets(self):
        from afip.utils.log_sanitizer import REDACTED_PLACEHOLDER, redactar_xml_arca

        raw_secret = 'TOK&1<2>'
        xml = '<soap:Body><ar:Custom>TOK&amp;1&lt;2&gt;</ar:Custom></soap:Body>'

        out = redactar_xml_arca(xml, secrets=(raw_secret,))

        assert 'TOK&amp;1&lt;2&gt;' not in out
        assert raw_secret not in out
        assert REDACTED_PLACEHOLDER in out

    def test_fail_closed_on_truncated_or_unclosed_tag(self, caplog):
        import logging
        from afip.utils.log_sanitizer import UNSAFE_PAYLOAD_SENTINEL, redactar_xml_arca

        log = logging.getLogger('afip.utils.log_sanitizer')
        log.disabled = False
        log.addHandler(caplog.handler)
        truncated = '<ar:Auth><ar:Token>LEAKED_TOKEN_WITHOUT_CLOSING_TAG'

        try:
            with caplog.at_level(logging.ERROR, logger='afip.utils.log_sanitizer'):
                out = redactar_xml_arca(truncated)
        finally:
            log.removeHandler(caplog.handler)

        assert 'LEAKED_TOKEN_WITHOUT_CLOSING_TAG' not in out
        assert out == UNSAFE_PAYLOAD_SENTINEL
        assert len(caplog.records) > 0
        assert any(r.levelno >= logging.ERROR for r in caplog.records)


# ============================================================================
# 1.3b — Contrato explícito de 3 estados SOAP en FECAESolicitar
# ============================================================================

class TestParsearFECAESolicitarOutcomes:
    def _make_client(self):
        from afip.clients.wsfev1_client import WSFEv1Client
        return WSFEv1Client(ambiente='homologacion')

    def test_outcome_authorized_when_resultado_a_and_cae(self):
        client = self._make_client()
        result = client._parsear_fe_cae_solicitar(TestParsearFECAESolicitar.RESPUESTA_EXITOSA)

        assert result['success'] is True
        assert result['outcome'] == 'AUTHORIZED'
        assert result['cae'] == '12345678901234'

    def test_outcome_rejected_only_when_valid_xml_resultado_r_without_cae(self):
        client = self._make_client()
        result = client._parsear_fe_cae_solicitar(TestParsearFECAESolicitar.RESPUESTA_RECHAZADA)

        assert result['success'] is False
        assert result['outcome'] == 'REJECTED_BY_ARCA'
        assert len(result['motivos_obs']) > 0

    def test_outcome_uncertain_on_parse_error_fault_err_or_timeout(self):
        import requests
        from afip.clients.wsfev1_client import GeneradorSolicitudFECAE

        client = self._make_client()

        # (a) XML malformado
        res_parse = client._parsear_fe_cae_solicitar('<xml roto<<<')
        assert res_parse['outcome'] == 'UNCERTAIN'

        # (b) SOAP Fault
        res_fault = client._parsear_fe_cae_solicitar(TestParsearFECAESolicitar.RESPUESTA_FAULT)
        assert res_fault['outcome'] == 'UNCERTAIN'

        # (c) <ar:Err> sin Resultado=R
        xml_err = """<?xml version="1.0" encoding="UTF-8"?>
        <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
          <soap:Body>
            <ar:FECAESolicitarResponse>
              <ar:FECAESolicitarResult>
                <ar:Errors><ar:Err><ar:Code>500</ar:Code><ar:Msg>Error interno</ar:Msg></ar:Err></ar:Errors>
              </ar:FECAESolicitarResult>
            </ar:FECAESolicitarResponse>
          </soap:Body>
        </soap:Envelope>"""
        res_err = client._parsear_fe_cae_solicitar(xml_err)
        assert res_err['outcome'] == 'UNCERTAIN'

        # (d) Timeout y HTTPError 502 en transporte
        gen = GeneradorSolicitudFECAE(punto_venta=5, tipo_compr=1, cuit_empresa='20180545574')
        comp_mock = TestGeneradorSolicitudFECAE()._make_comprobante_mock(numero=1, tipo=1)
        gen.agregar_comprobante(comp_mock)

        with patch('afip.clients.wsfev1_client.crear_session_afip') as mock_sess_factory:
            mock_sess = MagicMock()
            mock_sess.post.side_effect = requests.exceptions.Timeout('read timed out')
            mock_sess_factory.return_value = mock_sess
            res_timeout = client.fe_cae_solicitar('TOK', 'SIGN', '20180545574', gen)
        assert res_timeout['success'] is False
        assert res_timeout['outcome'] == 'UNCERTAIN'

        with patch('afip.clients.wsfev1_client.crear_session_afip') as mock_sess_factory:
            bad_resp = MagicMock()
            bad_resp.status_code = 502
            bad_resp.text = 'Bad Gateway'
            bad_resp.raise_for_status.side_effect = requests.exceptions.HTTPError(response=bad_resp)
            mock_sess = MagicMock()
            mock_sess.post.return_value = bad_resp
            mock_sess_factory.return_value = mock_sess
            res_502 = client.fe_cae_solicitar('TOK', 'SIGN', '20180545574', gen)
        assert res_502['success'] is False
        assert res_502['outcome'] == 'UNCERTAIN'


# ============================================================================
# 1.3b — Operación FECompConsultar y redacción en DEBUG
# ============================================================================

class TestFECompConsultar:
    def _make_client(self):
        from afip.clients.wsfev1_client import WSFEv1Client
        return WSFEv1Client(ambiente='homologacion')

    def test_builds_valid_soap_and_redacts_debug_log(self, caplog):
        import logging

        # POR QUÉ: settings.test deshabilita loggers existentes; reactivar para validar caplog real.
        log = logging.getLogger('afip.clients.wsfev1_client')
        log.disabled = False
        log.addHandler(caplog.handler)

        client = self._make_client()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body/></soap:Envelope>'

        try:
            with patch('afip.clients.wsfev1_client.crear_session_afip') as mock_sess_factory:
                mock_sess = MagicMock()
                mock_sess.post.return_value = mock_resp
                mock_sess_factory.return_value = mock_sess

                with caplog.at_level(logging.DEBUG, logger='afip.clients.wsfev1_client'):
                    client.fe_comp_consultar(
                        token='TOK_SEC',
                        sign='SIGN_SEC',
                        cuit='20180545574',
                        punto_venta=5,
                        tipo_compr=1,
                        cbte_nro=42,
                    )
        finally:
            log.removeHandler(caplog.handler)

        sent_xml = mock_sess.post.call_args.kwargs['data'].decode('utf-8')
        assert '<ar:FECompConsultar>' in sent_xml
        assert '<ar:FeCompConsReq>' in sent_xml
        assert '<ar:CbteTipo>1</ar:CbteTipo>' in sent_xml
        assert '<ar:CbteNro>42</ar:CbteNro>' in sent_xml
        assert '<ar:PtoVta>5</ar:PtoVta>' in sent_xml

        assert len(caplog.records) > 0
        all_logs = '\n'.join(r.getMessage() for r in caplog.records)
        assert 'TOK_SEC' not in all_logs
        assert 'SIGN_SEC' not in all_logs

    def test_parses_authorized_voucher_metadata(self):
        client = self._make_client()
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
          <soap:Body>
            <ar:FECompConsultarResponse>
              <ar:FECompConsultarResult>
                <ar:ResultGet>
                  <ar:Resultado>A</ar:Resultado>
                  <ar:CodAutorizacion>86000000000042</ar:CodAutorizacion>
                  <ar:FchVto>20261231</ar:FchVto>
                  <ar:DocTipo>80</ar:DocTipo>
                  <ar:DocNro>30707680098</ar:DocNro>
                  <ar:ImpTotal>121.00</ar:ImpTotal>
                  <ar:CbteFch>20261221</ar:CbteFch>
                </ar:ResultGet>
              </ar:FECompConsultarResult>
            </ar:FECompConsultarResponse>
          </soap:Body>
        </soap:Envelope>"""

        res = client._parsear_fe_comp_consultar(xml)

        assert res['success'] is True
        assert res['outcome'] == 'AUTHORIZED'
        assert res['cae'] == '86000000000042'
        assert res['fecha_vto_cae'] == date(2026, 12, 31)
        assert res['doc_tipo'] == 80
        assert res['doc_nro'] == '30707680098'
        assert res['imp_total'] == Decimal('121.00')
        assert res['fecha_cbte'] == date(2026, 12, 21)

    def test_parses_code_602_as_not_found(self):
        client = self._make_client()
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
          <soap:Body>
            <ar:FECompConsultarResponse>
              <ar:FECompConsultarResult>
                <ar:Errors>
                  <ar:Err><ar:Code>602</ar:Code><ar:Msg>No existen datos en nuestros registros</ar:Msg></ar:Err>
                </ar:Errors>
              </ar:FECompConsultarResult>
            </ar:FECompConsultarResponse>
          </soap:Body>
        </soap:Envelope>"""

        res = client._parsear_fe_comp_consultar(xml)

        assert res['success'] is False
        assert res['outcome'] == 'NOT_FOUND'

    def test_parses_other_arca_err_or_fault_as_uncertain(self):
        client = self._make_client()
        xml_err = """<?xml version="1.0" encoding="UTF-8"?>
        <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
          <soap:Body>
            <ar:FECompConsultarResponse>
              <ar:FECompConsultarResult>
                <ar:Errors>
                  <ar:Err><ar:Code>500</ar:Code><ar:Msg>Error temporal</ar:Msg></ar:Err>
                </ar:Errors>
              </ar:FECompConsultarResult>
            </ar:FECompConsultarResponse>
          </soap:Body>
        </soap:Envelope>"""

        res_err = client._parsear_fe_comp_consultar(xml_err)
        assert res_err['success'] is False
        assert res_err['outcome'] == 'UNCERTAIN'

        res_fault = client._parsear_fe_comp_consultar(TestParsearFECAESolicitar.RESPUESTA_FAULT)
        assert res_fault['success'] is False
        assert res_fault['outcome'] == 'UNCERTAIN'
