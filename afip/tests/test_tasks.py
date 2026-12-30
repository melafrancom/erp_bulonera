"""Tests de tareas Celery para afip (1.3a/1.3b: UNCERTAIN, MaxRetries y reconciliador)."""

import subprocess
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from celery.exceptions import MaxRetriesExceededError
from django.utils import timezone

from afip.models import Comprobante, ConfiguracionARCA
from afip.tasks import (
    emitir_comprobante_async,
    reconciliar_comprobantes_pendientes,
    verificar_certificados_arca_task,
)
from afip.utils.exceptions import ComprobantePendienteException
from bills.models import Invoice
from sales.models import Sale


@pytest.mark.django_db(transaction=True)
class TestAFIPCeleryTasks:
    def _link_invoice_and_sale(self, comp, user, estado_fiscal='borrador'):
        sale = Sale.objects.create(
            number=f'V-AFIP-{comp.pk}',
            status='confirmed',
            fiscal_status='pending',
            created_by=user,
            payment_method='cash',
        )
        comp.sale = sale
        comp.save(update_fields=['sale'])
        invoice = Invoice.objects.create(
            sale=sale,
            comprobante_arca=comp,
            emitida_por=user,
            tipo_comprobante=comp.tipo_compr,
            punto_venta=comp.punto_venta,
            numero_secuencial=None,
            number='',
            estado_fiscal=estado_fiscal,
            total=comp.monto_total,
        )
        return sale, invoice

    @patch('afip.services.facturacion_service.FacturacionService.emitir_comprobante')
    def test_emitir_comprobante_async_uncertain_sets_invoice_pendiente_and_preserves_sale_pending(
        self, mock_emitir, comprobante_factory, admin_user
    ):
        comp = comprobante_factory(estado='PENDIENTE', numero=12)
        sale, invoice = self._link_invoice_and_sale(comp, admin_user)
        mock_emitir.return_value = {
            'success': False,
            'outcome': 'UNCERTAIN',
            'error': 'Timeout en ARCA',
            'cae': None,
            'fecha_vto_cae': None,
            'motivos_obs': [],
        }

        emitir_comprobante_async(comp.id, comp.empresa_cuit_id)

        invoice.refresh_from_db()
        sale.refresh_from_db()
        comp.refresh_from_db()
        assert comp.estado == 'PENDIENTE'
        assert invoice.estado_fiscal == 'pendiente'
        assert sale.fiscal_status == 'pending'

    @patch('afip.services.facturacion_service.FacturacionService.emitir_comprobante')
    def test_emitir_comprobante_async_rejected_by_arca_sets_invoice_rechazada_and_sale_rejected(
        self, mock_emitir, comprobante_factory, admin_user
    ):
        comp = comprobante_factory(estado='RECHAZADO', numero=None)
        sale, invoice = self._link_invoice_and_sale(comp, admin_user)
        mock_emitir.return_value = {
            'success': False,
            'outcome': 'REJECTED_BY_ARCA',
            'error': 'Rechazo definitivo ARCA',
            'cae': None,
            'fecha_vto_cae': None,
            'motivos_obs': ['[10015] error'],
        }

        emitir_comprobante_async(comp.id, comp.empresa_cuit_id)

        invoice.refresh_from_db()
        sale.refresh_from_db()
        assert invoice.estado_fiscal == 'rechazada'
        assert sale.fiscal_status == 'rejected'

    @patch('afip.services.facturacion_service.FacturacionService.emitir_comprobante')
    def test_emitir_comprobante_async_max_retries_preserves_pendiente_when_number_assigned(
        self, mock_emitir, comprobante_factory, admin_user
    ):
        comp = comprobante_factory(estado='PENDIENTE', numero=12)
        sale, invoice = self._link_invoice_and_sale(comp, admin_user)
        mock_emitir.side_effect = ConnectionError('socket drop')

        with patch.object(
            emitir_comprobante_async,
            'retry',
            side_effect=MaxRetriesExceededError('max retries'),
        ):
            res = emitir_comprobante_async(comp.id, comp.empresa_cuit_id)

        assert res['success'] is False
        comp.refresh_from_db()
        invoice.refresh_from_db()
        assert comp.estado == 'PENDIENTE'
        assert comp.numero == 12
        assert invoice.estado_fiscal == 'pendiente'

    @patch('afip.services.facturacion_service.FacturacionService.conciliar_comprobante_pendiente')
    def test_reconciliar_pendientes_without_number_marks_rejected_without_network(
        self, mock_conciliar, comprobante_factory
    ):
        comp_null = comprobante_factory(estado='PENDIENTE', numero=None)
        comp_zero = comprobante_factory(estado='PENDIENTE', numero=0)
        hace_15_min = timezone.now() - timedelta(minutes=15)
        Comprobante.objects.filter(pk__in=[comp_null.pk, comp_zero.pk]).update(
            actualizado_en=hace_15_min
        )

        resumen = reconciliar_comprobantes_pendientes()

        assert mock_conciliar.call_count == 0
        assert len(resumen['reconciliados']) == 2
        comp_null.refresh_from_db()
        comp_zero.refresh_from_db()
        assert comp_null.estado == 'RECHAZADO'
        assert comp_null.numero is None
        assert comp_zero.estado == 'RECHAZADO'
        assert comp_zero.numero is None

    @patch('afip.services.facturacion_service.FacturacionService.conciliar_comprobante_pendiente')
    def test_reconciliar_pendientes_with_number_consults_arca_recovers_cae_or_keeps_pendiente_on_uncertainty(
        self, mock_conciliar, comprobante_factory, admin_user
    ):
        comp_ok = comprobante_factory(estado='PENDIENTE', numero=20)
        sale_ok, inv_ok = self._link_invoice_and_sale(comp_ok, admin_user, estado_fiscal='pendiente')
        comp_unc = comprobante_factory(estado='PENDIENTE', numero=21)
        hace_15_min = timezone.now() - timedelta(minutes=15)
        Comprobante.objects.filter(pk__in=[comp_ok.pk, comp_unc.pk]).update(
            actualizado_en=hace_15_min
        )

        def _side_effect(comp_id):
            if comp_id == comp_ok.id:
                c = Comprobante.objects.get(pk=comp_id)
                c.marcar_como_autorizado(
                    cae='86000000000020',
                    fecha_vto_cae=date.today() + timedelta(days=10),
                    respuesta_json={'cae': '86000000000020'},
                )
                return {
                    'success': True,
                    'outcome': 'AUTHORIZED',
                    'cae': '86000000000020',
                    'fecha_vto_cae': date.today() + timedelta(days=10),
                    'error': None,
                    'motivos_obs': [],
                }
            raise ComprobantePendienteException('ARCA sigue inaccesible')

        mock_conciliar.side_effect = _side_effect

        resumen = reconciliar_comprobantes_pendientes()

        assert mock_conciliar.call_count == 2
        inv_ok.refresh_from_db()
        sale_ok.refresh_from_db()
        comp_unc.refresh_from_db()

        assert inv_ok.estado_fiscal == 'autorizada'
        assert inv_ok.number == '0005-00000020'
        assert inv_ok.cae == '86000000000020'
        assert sale_ok.fiscal_status == 'authorized'
        assert comp_unc.estado == 'PENDIENTE'
        assert comp_unc.numero == 21
        assert len(resumen['errores']) == 1


@pytest.mark.django_db
class TestVerificarCertificadosTask:
    def test_verificar_certificados_task_emails_admins_on_expiring_or_error(
        self, arca_config, tmp_path
    ):
        # Arrange: 1 cert por vencer y 1 faltante
        expiring_cert = tmp_path / 'expiring.pem'
        expiring_cert.write_text('dummy-pem')
        arca_config.ruta_certificado = str(expiring_cert)
        arca_config.save(update_fields=['ruta_certificado'])

        missing = ConfiguracionARCA.objects.create(
            empresa_cuit='30707680098',
            razon_social='Empresa Faltante SA',
            email_contacto='faltante@example.com',
            ambiente='homologacion',
            punto_venta=2,
            activo=True,
            ruta_certificado=str(tmp_path / 'missing.pem'),
        )
        soon = datetime.now(dt_timezone.utc) + timedelta(days=5)
        months = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
        not_after = f"{months[soon.month - 1]} {soon.day:2d} {soon:%H:%M:%S %Y} GMT"

        with patch('afip.services.certificado_service.subprocess.run') as mock_run, \
             patch('django.core.mail.mail_admins') as mock_mail:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=0,
                stdout=f"notAfter={not_after}\n",
                stderr='',
            )

            # Act
            res = verificar_certificados_arca_task()

        # Assert
        assert len(res['por_vencer']) == 1
        assert len(res['errores']) == 1
        assert mock_mail.call_count == 1
        message = mock_mail.call_args.kwargs['message']
        assert arca_config.empresa_cuit in message
        assert missing.empresa_cuit in message

    def test_verificar_certificados_task_sends_no_mail_when_all_certs_healthy(
        self, arca_config, tmp_path
    ):
        # Arrange
        healthy_cert = tmp_path / 'healthy.pem'
        healthy_cert.write_text('dummy-pem')
        arca_config.ruta_certificado = str(healthy_cert)
        arca_config.save(update_fields=['ruta_certificado'])

        far = datetime.now(dt_timezone.utc) + timedelta(days=90)
        months = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
        not_after = f"{months[far.month - 1]} {far.day:2d} {far:%H:%M:%S %Y} GMT"

        with patch('afip.services.certificado_service.subprocess.run') as mock_run, \
             patch('django.core.mail.mail_admins') as mock_mail:
            mock_run.return_value = subprocess.CompletedProcess(
                args=['openssl'],
                returncode=0,
                stdout=f"notAfter={not_after}\n",
                stderr='',
            )

            # Act
            res = verificar_certificados_arca_task()

        # Assert
        assert len(res['ok']) == 1
        assert res['por_vencer'] == []
        assert res['errores'] == []
        mock_mail.assert_not_called()

    def test_celery_beat_schedule_registers_daily_cert_check_on_afip_queue(self):
        from django.conf import settings

        assert 'afip-verificar-certificados' in settings.CELERY_BEAT_SCHEDULE
        entry = settings.CELERY_BEAT_SCHEDULE['afip-verificar-certificados']
        assert entry['task'] == 'afip.verificar_certificados_arca'
        assert entry['schedule'].hour == {6}
        assert entry['schedule'].minute == {0}
        assert verificar_certificados_arca_task.queue == 'afip'
