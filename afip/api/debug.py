"""
Debug endpoints para troubleshooting de AFIP Padrón A13.
Solo accesibles para admins en modo DEBUG.
"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from django.conf import settings
from afip.clients.ws_padron_client import WSPadronClient
from afip.models import ConfiguracionARCA
from afip.utils.log_sanitizer import redactar_xml_arca
import logging

logger = logging.getLogger(__name__)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def debug_padron_xml(request):
    """
    DEBUG ENDPOINT: Consulta AFIP y retorna el XML crudo (sin parsear).
    Solo para admins en modo DEBUG. Uso: GET /afip/api/debug/padron/?cuit={CUIT}
    """
    if not getattr(request.user, 'is_admin', False):
        return Response(
            {'error': 'Acceso restringido a administradores.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    if not settings.DEBUG:
        return Response(
            {'error': 'Este endpoint de depuración solo está disponible cuando DEBUG=True.'},
            status=status.HTTP_403_FORBIDDEN
        )

    cuit = request.GET.get('cuit') or request.query_params.get('cuit')
    
    if not cuit:
        return Response({'error': 'CUIT requerido en query params'}, status=400)
    
    cuit_limpio = cuit.replace('-', '')
    if len(cuit_limpio) != 11:
        return Response({'error': 'CUIT debe tener 11 dígitos'}, status=400)
    
    try:
        config = ConfiguracionARCA.objects.get(activo=True)
    except ConfiguracionARCA.DoesNotExist:
        return Response({'error': 'No hay config ARCA activa'}, status=500)
    
    try:
        from afip.clients.wsaa_client import WSAAClient
        
        wsaa = WSAAClient(
            ambiente=config.ambiente,
            cert_path=config.ruta_certificado,
            cuit=config.empresa_cuit
        )
        token_res = wsaa.obtener_ticket_acceso(servicio='ws_sr_constancia_inscripcion', usar_cache=True)
        
        if not token_res.get('success'):
            return Response({'error': f"WSAA error: {token_res.get('error')}"}, status=500)
        
        # --- Realizar consulta a AFIP ---
        padron = WSPadronClient(ambiente=config.ambiente)
        
        # Hacer request directo para capturar XML
        import requests
        from afip.clients.ssl_adapter import crear_session_afip
        
        soap_request = padron._construir_soap_get_persona(
            token=token_res['token'],
            sign=token_res['sign'],
            cuit_representada=config.empresa_cuit,
            id_persona=cuit_limpio
        )
        
        session = crear_session_afip()
        response = session.post(
            padron.endpoint,
            data=soap_request.encode('utf-8'),
            headers={
                'Content-Type': 'text/xml; charset=utf-8',
                'SOAPAction': '""',
            },
            timeout=30,
            verify=True,
        )
        
        xml_raw = response.text
        result = padron._parsear_respuesta(xml_raw, cuit_limpio)

        # Redactar token y sign con sanitizador fail-closed
        soap_request_redacted = redactar_xml_arca(
            soap_request,
            secrets=(token_res.get('token', ''), token_res.get('sign', '')),
        )
        
        return Response({
            'success': True,
            'cuit': cuit,
            'ambiente': config.ambiente,
            'http_status': response.status_code,
            'soap_request_sent': soap_request_redacted[:2000],  # Lo que ENVIAMOS a AFIP (redactado)
            'xml_raw': xml_raw[:5000],  # Lo que RECIBIMOS de AFIP
            'xml_raw_length': len(xml_raw),
            'parser_result': result,
        })
    
    except Exception as e:
        logger.exception(f"[DEBUG PADRON] Error en CUIT {cuit}: {e}")
        return Response(
            {'error': 'Error interno consultando el Padrón de ARCA.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
