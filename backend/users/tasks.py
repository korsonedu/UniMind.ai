import logging

from celery import shared_task
from django.contrib.auth import get_user_model
from django.utils import timezone

logger = logging.getLogger(__name__)

User = get_user_model()


@shared_task(soft_time_limit=60, time_limit=120)
def check_membership_expiry():
    """每日检查会员到期，自动降级。使用批量 update 避免逐条 save。"""
    count = User.objects.filter(
        is_member=True,
        membership_expires_at__lt=timezone.now(),
    ).update(
        is_member=False,
        membership_tier='free',
        membership_expires_at=None,
        membership_source=None,
    )
    if count:
        logger.info("check_membership_expiry: %s users downgraded", count)
