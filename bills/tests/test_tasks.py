"""Tests de tareas Celery para bills (1.2: guarda de PDF en borradores sin número)."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core import mail

from bills.models import Invoice
from bills.tasks import send_invoice_email_task


@pytest.mark.django_db
class TestBillsCeleryTasks:
    def test_send_invoice_email_task_blocks_unnumbered_draft_and_does_not_send_mail(self):
        # Arrange
        draft = Invoice.objects.create(
            tipo_comprobante=1,
            punto_venta=5,
            numero_secuencial=None,
            number='',
            estado_fiscal='borrador',
            total=Decimal('100.00'),
        )

        # Act / Assert
        with patch.object(
            send_invoice_email_task,
            'retry',
            side_effect=RuntimeError('retry_triggered'),
        ):
            with pytest.raises(RuntimeError, match='retry_triggered'):
                send_invoice_email_task(draft.id, 'cliente@example.com')

        assert len(mail.outbox) == 0
