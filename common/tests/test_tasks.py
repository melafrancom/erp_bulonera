from datetime import timedelta
import pytest
from django.utils import timezone

from common.tasks import cleanup_old_logs
from core.models import User, UserLog, EmailLog


@pytest.mark.django_db
def test_cleanup_old_logs_purges_old_active_and_soft_deleted_rows():
    """cleanup_old_logs elimina físicamente UserLog y EmailLog > days vía all_objects."""
    # Arrange
    user = User.objects.create_user(
        username='log_owner',
        email='log_owner@test.com',
        password='StrongTestPassword123!',
    )
    old_ts = timezone.now() - timedelta(days=100)
    recent_ts = timezone.now() - timedelta(days=10)

    old_active_ul = UserLog.objects.create(user=user, action='old_active')
    old_deleted_ul = UserLog.objects.create(user=user, action='old_deleted')
    old_deleted_ul.delete(user=user)
    recent_active_ul = UserLog.objects.create(user=user, action='recent_active')
    recent_deleted_ul = UserLog.objects.create(user=user, action='recent_deleted')
    recent_deleted_ul.delete(user=user)

    old_active_el = EmailLog.objects.create(subject='Old Active', recipient='a@test.com', status='sent')
    old_deleted_el = EmailLog.objects.create(subject='Old Deleted', recipient='b@test.com', status='sent')
    old_deleted_el.delete(user=user)
    recent_active_el = EmailLog.objects.create(subject='Recent Active', recipient='c@test.com', status='sent')
    recent_deleted_el = EmailLog.objects.create(subject='Recent Deleted', recipient='d@test.com', status='sent')
    recent_deleted_el.delete(user=user)

    UserLog.all_objects.filter(pk__in=[old_active_ul.pk, old_deleted_ul.pk]).update(created_at=old_ts)
    UserLog.all_objects.filter(pk__in=[recent_active_ul.pk, recent_deleted_ul.pk]).update(created_at=recent_ts)
    EmailLog.all_objects.filter(pk__in=[old_active_el.pk, old_deleted_el.pk]).update(created_at=old_ts)
    EmailLog.all_objects.filter(pk__in=[recent_active_el.pk, recent_deleted_el.pk]).update(created_at=recent_ts)

    # Act
    result = cleanup_old_logs(days=90)

    # Assert
    assert result == {'user_logs_deleted': 2, 'email_logs_deleted': 2}
    assert set(UserLog.all_objects.values_list('pk', flat=True)) == {recent_active_ul.pk, recent_deleted_ul.pk}
    assert set(EmailLog.all_objects.values_list('pk', flat=True)) == {recent_active_el.pk, recent_deleted_el.pk}
