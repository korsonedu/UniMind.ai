import logging
from celery import shared_task
from django.db import transaction
from django.utils import timezone

from payments.models import Order

logger = logging.getLogger(__name__)


@shared_task(soft_time_limit=60, time_limit=120)
def expire_stale_orders():
    """Expire pending orders after their recorded deadline."""
    expired = Order.objects.filter(status='pending', expires_at__lte=timezone.now()).update(status='expired')
    if expired:
        logger.info("expire_stale_orders: %s orders expired", expired)


@shared_task(soft_time_limit=120, time_limit=180)
@transaction.atomic
def check_subscription_expiry():
    """Expire legacy institutional subscriptions. Account memberships use their own expiry."""
    from payments.models import Subscription
    from users.models import Institution

    now = timezone.now()
    expired = list(Subscription.objects.select_for_update().filter(
        status='active', current_period_end__lt=now,
    ).values_list('id', 'institution_id'))
    if not expired:
        return

    sub_ids, inst_ids = zip(*expired)
    Subscription.objects.filter(id__in=sub_ids).update(status='expired')
    active_institutions = Subscription.objects.filter(status='active').values('institution_id')
    downgraded = Institution.objects.filter(id__in=set(inst_ids)).exclude(
        id__in=active_institutions,
    ).exclude(plan_expires_at__gt=now).update(plan='free', plan_expires_at=None)

    logger.info("check_subscription_expiry: %s subscriptions expired, %s institutions downgraded",
                len(sub_ids), downgraded)
