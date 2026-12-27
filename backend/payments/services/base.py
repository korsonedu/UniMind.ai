"""
Payment gateway base — shared utilities for processing payment callbacks.
"""
import logging

from django.db import transaction
from django.utils import timezone

from payments.models import Order, PaymentTransaction
from users.services.membership import activate_membership

logger = logging.getLogger(__name__)

# Historical subscription durations for payment callbacks.
PLAN_DURATION_DAYS = {
    'monthly': 30,
    'annual': 365,
}


def confirm_order(order_id: int, gateway_txn_id: str, raw_callback: dict, amount_cents: int | None = None):
    """Called when a payment gateway confirms payment.

    Uses select_for_update() to prevent race conditions from concurrent
    webhook deliveries — only one thread can process a given order.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(id=order_id)

        # 校验回调金额与订单金额一致，防止金额篡改
        if amount_cents is not None and amount_cents != order.amount_cents:
            logger.error("Order %s amount mismatch: expected %s, got %s", order.id, order.amount_cents, amount_cents)
            raise ValueError(f"Payment amount mismatch: expected {order.amount_cents}, got {amount_cents}")

        if order.status in {'cancelled', 'refunded'}:
            receipt, _ = PaymentTransaction.objects.get_or_create(gateway_txn_id=gateway_txn_id, defaults={
                'order': order, 'gateway': order.gateway, 'raw_callback': raw_callback,
                'amount_cents': amount_cents, 'status': 'success',
            })
            if receipt.order_id != order.pk:
                raise ValueError('Payment transaction mismatch')
            logger.warning("Reconcile payment confirmation for %s order %s", order.status, order.pk)
            return False

        if order.status == 'paid':
            if order.gateway_order_id != gateway_txn_id:
                raise ValueError('Payment transaction mismatch')
            logger.warning("Order %s already paid, ignoring duplicate callback", order.id)
            return True

        if order.coupon_code:
            from .coupon import record_order_coupon
            record_order_coupon(order)

        PaymentTransaction.objects.create(
            order=order,
            gateway=order.gateway,
            gateway_txn_id=gateway_txn_id,
            raw_callback=raw_callback,
            amount_cents=amount_cents,
            status='success',
        )

        order.status = 'paid'
        order.paid_at = timezone.now()
        order.gateway_order_id = gateway_txn_id
        order.save(update_fields=['status', 'paid_at', 'gateway_order_id'])

        # 会员激活移入 atomic 块内，确保崩溃窗口中不会出现已付款未激活
        if order.plan == 'ai_addon':
            from users.learning import grant_ai_addon
            grant_ai_addon(order)
        elif order.product_id:
            from users.learning import grant_product
            grant_product(order.user, order.product, source='payment', order=order, snapshot=order.entitlement_snapshot)
        else:
            duration = PLAN_DURATION_DAYS.get(order.billing_cycle, 30)
            activate_membership(order.user, order.plan, duration, source='payment')

    logger.info("Order %s confirmed via %s, txn=%s", order.id, order.gateway, gateway_txn_id)
    return True
