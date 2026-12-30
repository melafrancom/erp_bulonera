"""Template tags utilitarios para vistas de auditoría AFIP/ARCA."""

from django import template

from afip.utils.log_sanitizer import redactar_xml_arca

register = template.Library()


@register.filter(name='redact_arca_xml')
def redact_arca_xml(value: str) -> str:
    """
    Aplica redacción fail-closed de credenciales WSAA al renderizar LogARCA.

    # POR QUÉ: Defensa en lectura para registros históricos persistidos antes
    # de la sanitización en escritura sin mutar filas de auditoría fiscal.
    """
    return redactar_xml_arca(value or '')
