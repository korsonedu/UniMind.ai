from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone


@transaction.atomic
def activate_membership(user, plan, duration_days, source='payment'):
    """Single entry point for membership activation.

    Args:
        user: User instance
        plan: 'starter' | 'growth' | 'enterprise'
        duration_days: 0 = permanent, >0 = expires after N days
        source: 'payment' | 'invite_code' | 'admin'
    """
    now = timezone.now()
    expires_at = None if duration_days <= 0 else now + timedelta(days=duration_days)
    current = get_user_model().objects.select_for_update().get(pk=user.pk)
    current_expiry = current.membership_expires_at
    if current.is_member and (current_expiry is None or (expires_at is not None and current_expiry >= expires_at)):
        return

    user.is_member = True
    user.membership_tier = plan
    user.personal_plan = plan
    user.membership_expires_at = expires_at
    user.membership_source = source
    user.save(update_fields=['is_member', 'personal_plan', 'membership_tier', 'membership_expires_at', 'membership_source'])
