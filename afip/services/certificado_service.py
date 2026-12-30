"""Servicio de verificación de vigencia para certificados X.509 de ARCA/AFIP."""

import logging
import subprocess
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from django.utils import timezone

from afip.models import ConfiguracionARCA

logger = logging.getLogger(__name__)

OPENSSL_TIMEOUT_SECONDS = 15

_OPENSSL_MONTHS = {
    'Jan': 1, 'Feb': 2, 'Mar': 3, 'Apr': 4,
    'May': 5, 'Jun': 6, 'Jul': 7, 'Aug': 8,
    'Sep': 9, 'Oct': 10, 'Nov': 11, 'Dec': 12,
}


def _parsear_fecha_openssl(date_str: str) -> datetime:
    """
    Parsea una fecha `notAfter` de `openssl x509 -dates` en UTC sin depender del locale.

    Ejemplo: `'May  7 17:30:05 2028 GMT'` (con doble espacio en días de un dígito).
    """
    parts = date_str.split()
    if len(parts) != 5 or parts[0] not in _OPENSSL_MONTHS or parts[4] != 'GMT':
        raise ValueError(f"Formato de fecha OpenSSL no reconocido: '{date_str}'")

    month = _OPENSSL_MONTHS[parts[0]]
    day = int(parts[1])
    hour, minute, second = (int(v) for v in parts[2].split(':'))
    year = int(parts[3])
    return datetime(year, month, day, hour, minute, second, tzinfo=dt_timezone.utc)


def verificar_certificados_arca(dias_alerta: int = 30) -> dict:
    """
    Inspecciona la vigencia de todos los certificados ARCA activos vía OpenSSL.

    Qué: Lee `notAfter` de cada `ConfiguracionARCA(activo=True)` y clasifica en
    `ok`, `por_vencer` (incluye ya vencidos) o `errores`.
    Por qué: Comparte una única lógica entre el comando CLI y Celery Beat, y
    continúa evaluando todas las configuraciones aunque una falle.
    Cómo:
    1. Comprueba existencia del archivo `.pem` en disco.
    2. Ejecuta `openssl x509 -in <cert> -noout -dates` con timeout acotado.
    3. Parsea `notAfter` en UTC y compara contra `ahora + dias_alerta`.
    """
    ahora = timezone.now()
    fecha_alerta = ahora + timedelta(days=dias_alerta)

    ok = []
    por_vencer = []
    errores = []

    for config in ConfiguracionARCA.objects.filter(activo=True):
        cuit = config.empresa_cuit
        ambiente = config.ambiente
        try:
            cert_path = Path(config.ruta_certificado)
            if not cert_path.exists():
                errores.append({
                    'cuit': cuit,
                    'ambiente': ambiente,
                    'error': 'Certificado no encontrado',
                })
                continue

            result = subprocess.run(
                ['openssl', 'x509', '-in', str(cert_path), '-noout', '-dates'],
                capture_output=True,
                text=True,
                timeout=OPENSSL_TIMEOUT_SECONDS,
            )
            if result.returncode != 0:
                detalle = result.stderr.strip() or 'sin detalle'
                error_msg = f"OpenSSL falló (código {result.returncode}): {detalle}"
                logger.error("[AFIP/Certs] %s (%s): %s", cuit, ambiente, error_msg)
                errores.append({'cuit': cuit, 'ambiente': ambiente, 'error': error_msg})
                continue

            not_after_line = next(
                (line for line in result.stdout.splitlines() if line.startswith('notAfter=')),
                None,
            )
            if not not_after_line:
                error_msg = 'Salida de OpenSSL sin campo notAfter'
                logger.error("[AFIP/Certs] %s (%s): %s", cuit, ambiente, error_msg)
                errores.append({'cuit': cuit, 'ambiente': ambiente, 'error': error_msg})
                continue

            date_str = not_after_line.split('=', 1)[1].strip()
            vencimiento = _parsear_fecha_openssl(date_str)
            dias_restantes = (vencimiento - ahora).days
            entry = {
                'cuit': cuit,
                'ambiente': ambiente,
                'fecha_str': date_str,
                'vencimiento': vencimiento.isoformat(),
                'dias_restantes': dias_restantes,
            }

            if vencimiento < fecha_alerta:
                por_vencer.append(entry)
            else:
                ok.append(entry)
        except Exception as exc:
            logger.error("[AFIP/Certs] Error verificando %s (%s): %s", cuit, ambiente, exc)
            errores.append({'cuit': cuit, 'ambiente': ambiente, 'error': str(exc)})

    return {'ok': ok, 'por_vencer': por_vencer, 'errores': errores}
