"""历史订单的优惠券核销。"""

import logging

from django.db.models import F

from ..models import Coupon, UserCouponUse

logger = logging.getLogger(__name__)


def record_order_coupon(order):
    """在已锁定订单的对账事务中记录优惠，不重新判断下单条件。"""
    coupon = Coupon.objects.select_for_update().filter(code=order.coupon_code).first()
    if coupon is None:
        logger.warning("Historical order %s has no matching coupon record", order.pk)
        return

    _, created = UserCouponUse.objects.get_or_create(user=order.user, coupon=coupon, order=order)
    if created:
        Coupon.objects.filter(pk=coupon.pk).update(current_uses=F('current_uses') + 1)
