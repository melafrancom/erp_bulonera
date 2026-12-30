"""Tests de management commands para afip (AF7: afip_renovar_certificado)."""

import subprocess
from datetime import datetime, timedelta, timezone as dt_timezone
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from afip.models import ConfiguracionARCA

_MONTHS = (
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
)


def _format_openssl_gmt(dt_obj: datetime) -> str:
    """Formatea un datetime UTC al estilo OpenSSL (doble espacio en días < 10)."""
    utc_dt = dt_obj.astimezone(dt_timezone.utc)
    return f"{_MONTHS[utc_dt.month - 1]} {utc_dt.day:2d} {utc_dt:%H:%M:%S %Y} GMT"


@pytest.mark.django_db
class TestAfipRenovarCertificadoCommand:
    def test_valid_cert_far_from_expiry_outputs_success_and_exits_0(
        self, arca_config, tmp_path
    ):
        # Arrange: usar día de un dígito para cubrir el doble espacio real de OpenSSL
        cert_file = tmp_path / 'cert.pem'
        cert_file.write_text('dummy-pem')
        arca_config.ruta_certificado = str(cert_file)
        arca_config.save(update_fields=['ruta_certificado'])

        future_dt = (datetime.now(dt_timezone.utc) + timedelta(days=120)).replace(day=7)
        openssl_date = _format_openssl_gmt(future_dt)
        assert '  7 ' in openssl_date

        stdout, stderr = StringIO(), StringIO()
        with patch('afip.services.certificado_service.subprocess.run') as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=0,
                stdout=f"notBefore=May  8 17:30:05 2026 GMT\nnotAfter={openssl_date}\n",
                stderr='',
            )

            # Act
            call_command('afip_renovar_certificado', stdout=stdout, stderr=stderr)

        # Assert
        assert '✓' in stdout.getvalue()
        assert arca_config.empresa_cuit in stdout.getvalue()
        assert stderr.getvalue() == ''

    def test_valid_cert_within_alert_window_outputs_warning_and_exits_0(
        self, arca_config, tmp_path
    ):
        # Arrange
        cert_file = tmp_path / 'expiring.pem'
        cert_file.write_text('dummy-pem')
        arca_config.ruta_certificado = str(cert_file)
        arca_config.save(update_fields=['ruta_certificado'])

        expiring_date = _format_openssl_gmt(datetime.now(dt_timezone.utc) + timedelta(days=10))
        stdout, stderr = StringIO(), StringIO()
        with patch('afip.services.certificado_service.subprocess.run') as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=0,
                stdout=f"notAfter={expiring_date}\n",
                stderr='',
            )

            # Act
            call_command(
                'afip_renovar_certificado',
                '--dias-alerta', '30',
                stdout=stdout,
                stderr=stderr,
            )

        # Assert
        assert '⚠️' in stdout.getvalue()
        assert arca_config.empresa_cuit in stdout.getvalue()
        assert stderr.getvalue() == ''

    def test_missing_cert_file_writes_stderr_and_raises_command_error(
        self, arca_config, tmp_path
    ):
        # Arrange
        arca_config.ruta_certificado = str(tmp_path / 'missing.pem')
        arca_config.save(update_fields=['ruta_certificado'])
        stdout, stderr = StringIO(), StringIO()

        # Act / Assert
        with pytest.raises(CommandError):
            call_command('afip_renovar_certificado', stdout=stdout, stderr=stderr)

        assert arca_config.empresa_cuit in stderr.getvalue()
        assert 'no encontrado' in stderr.getvalue()

    @pytest.mark.parametrize(
        'returncode,openssl_stdout,openssl_stderr,expected_detail',
        [
            (1, '', 'unable to load certificate', 'unable to load certificate'),
            (0, 'notBefore=Jan  1 00:00:00 2026 GMT\n', '', 'notAfter'),
        ],
    )
    def test_openssl_nonzero_or_missing_not_after_raises_command_error(
        self, arca_config, tmp_path, returncode, openssl_stdout, openssl_stderr, expected_detail
    ):
        # Arrange
        cert_file = tmp_path / 'broken.pem'
        cert_file.write_text('dummy-pem')
        arca_config.ruta_certificado = str(cert_file)
        arca_config.save(update_fields=['ruta_certificado'])

        stdout, stderr = StringIO(), StringIO()
        with patch('afip.services.certificado_service.subprocess.run') as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=returncode,
                stdout=openssl_stdout,
                stderr=openssl_stderr,
            )

            # Act / Assert
            with pytest.raises(CommandError):
                call_command('afip_renovar_certificado', stdout=stdout, stderr=stderr)

        assert expected_detail in stderr.getvalue()

    def test_continues_checking_remaining_configs_before_raising_command_error(
        self, arca_config, tmp_path
    ):
        # Arrange: primera config falla (archivo ausente), segunda vence en 5 días
        arca_config.ruta_certificado = str(tmp_path / 'missing_first.pem')
        arca_config.save(update_fields=['ruta_certificado'])

        expiring_cert = tmp_path / 'second_expiring.pem'
        expiring_cert.write_text('dummy-pem')
        second = ConfiguracionARCA.objects.create(
            empresa_cuit='30707680098',
            razon_social='Segunda Empresa SA',
            email_contacto='segunda@example.com',
            ambiente='homologacion',
            punto_venta=2,
            activo=True,
            ruta_certificado=str(expiring_cert),
        )
        expiring_date = _format_openssl_gmt(datetime.now(dt_timezone.utc) + timedelta(days=5))
        stdout, stderr = StringIO(), StringIO()

        with patch('afip.services.certificado_service.subprocess.run') as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=0,
                stdout=f"notAfter={expiring_date}\n",
                stderr='',
            )

            # Act / Assert
            with pytest.raises(CommandError):
                call_command('afip_renovar_certificado', stdout=stdout, stderr=stderr)

        assert arca_config.empresa_cuit in stderr.getvalue()
        assert second.empresa_cuit in stdout.getvalue()
        assert '⚠️' in stdout.getvalue()
