"""
Sanitizador determinista (fail-closed) para payloads XML de ARCA/AFIP.

# POR QUÉ: Los requests SOAP hacia WSFEv1 y Padrón A5 incluyen credenciales
# WSAA (<Token> y <Sign>) válidas por 12 horas. Si se persisten o loguean en
# texto plano, cualquier lectura de LogARCA o logs de servidor habilita la
# suplantación fiscal.
"""

import logging
import re
from xml.sax.saxutils import escape

logger = logging.getLogger(__name__)

REDACTED_PLACEHOLDER = '[REDACTED]'
UNSAFE_PAYLOAD_SENTINEL = '[REDACTED_XML_UNSAFE_PAYLOAD]'

# Regex insensible a mayúsculas y prefijo de namespace NCName (ej: ar:Token, ws-aa:Sign, Token)
_CREDENTIAL_TAG_PAIR_RE = re.compile(
    r'(<(?:[a-zA-Z0-9_.-]+:)?(?P<tag>Token|Sign)\b[^>]*>)(.*?)(</(?:[a-zA-Z0-9_.-]+:)?(?P=tag)\s*>)',
    flags=re.IGNORECASE | re.DOTALL,
)

# Detecta cualquier etiqueta de apertura de credencial remanente (ej: XML truncado sin cierre)
_OPEN_CREDENTIAL_TAG_RE = re.compile(
    r'<(?:[a-zA-Z0-9_.-]+:)?(?:Token|Sign)\b[^>]*>(.*?)(?:</|$)',
    flags=re.IGNORECASE | re.DOTALL,
)


def _replace_tag_pair(match: re.Match) -> str:
    return f'{match.group(1)}{REDACTED_PLACEHOLDER}{match.group(4)}'


def redactar_xml_arca(xml_text: str, secrets: tuple = ()) -> str:
    """
    Redacta credenciales WSAA (Token y Sign) de un payload XML.

    Falla cerrado: si tras la sustitución queda algún secreto literal o una
    etiqueta Token/Sign cuyo contenido no sea exactamente '[REDACTED]'
    (p. ej. XML truncado o malformado), descarta el payload completo y
    retorna '[REDACTED_XML_UNSAFE_PAYLOAD]'.

    Efectos secundarios:
        Registra logger.error cuando se activa el modo fail-closed.
    """
    if not xml_text:
        return ''

    if not isinstance(xml_text, str):
        xml_text = str(xml_text)

    # Normalizar secretos no vacíos (incluyendo variante XML-escapada)
    active_secrets = []
    for raw_secret in secrets:
        if raw_secret and isinstance(raw_secret, str):
            active_secrets.append(raw_secret)
            escaped = escape(raw_secret)
            if escaped != raw_secret:
                active_secrets.append(escaped)

    sanitized = xml_text

    # 1. Reemplazo literal exacto de secretos conocidos en memoria
    for secret in active_secrets:
        if secret in sanitized:
            sanitized = sanitized.replace(secret, REDACTED_PLACEHOLDER)

    # 2. Reemplazo por etiqueta XML agnóstico de namespace y capitalización
    sanitized = _CREDENTIAL_TAG_PAIR_RE.sub(_replace_tag_pair, sanitized)

    # 3. Verificación fail-closed: ningún secreto literal ni tag sin redactar
    for secret in active_secrets:
        if secret in sanitized:
            logger.error(
                '[LogSanitizer] Redacción XML fallida (secreto residual detectado). '
                'Activando descarte fail-closed.'
            )
            return UNSAFE_PAYLOAD_SENTINEL

    for match in _OPEN_CREDENTIAL_TAG_RE.finditer(sanitized):
        body = match.group(1)
        if body != REDACTED_PLACEHOLDER:
            logger.error(
                '[LogSanitizer] Redacción XML fallida (tag Token/Sign sin redactar o truncado). '
                'Activando descarte fail-closed.'
            )
            return UNSAFE_PAYLOAD_SENTINEL

    return sanitized
