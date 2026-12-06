"""
Tests for payments module — gateway router, historical subscription expiry,
order flow, and stub gateway interface.
"""
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from payments.models import Order, Subscription
from users.models import User, Institution, AIAddonProduct


def _create_institution(name='Test School', plan='free', creator=None):
    slug = name.lower().replace(' ', '-') + '-' + uuid.uuid4().hex[:6]
    return Institution.objects.create(
        name=name, slug=slug,
        contact_name='Admin', contact_email='admin@test.com',
        plan=plan, created_by=creator,
    )


def _create_ai_product():
    return AIAddonProduct.objects.create(
        name='AI 加量', price_cents=9900, ai_calls=100, validity_days=30, is_active=True,
    )


def _historical_addon_order(*, user, product, gateway):
    return Order.objects.create(
        user=user, ai_addon_product=product, plan='ai_addon', billing_cycle='fixed',
        amount_cents=product.price_cents, gateway=gateway,
        entitlement_snapshot={
            'kind': 'ai_addon', 'name': product.name, 'ai_calls': product.ai_calls,
            'validity_days': product.validity_days, 'price_cents': product.price_cents,
        },
        expires_at=timezone.now() + timedelta(minutes=30),
    )


# ═══════════════════════════════════════════════════════════════════
# Gateway Router
# ═══════════════════════════════════════════════════════════════════


class GatewayRouterTests(TestCase):
    def test_get_gateway_known_stub(self):
        from payments.services.gateway_router import get_gateway
        gw = get_gateway('stub')
        self.assertIsNotNone(gw)

    def test_get_gateway_unknown_raises(self):
        from payments.services.gateway_router import get_gateway
        with self.assertRaises(ValueError):
            get_gateway('nonexistent')

    def test_get_gateway_stripe_removed(self):
        from payments.services.gateway_router import get_gateway
        with self.assertRaises(ValueError):
            get_gateway('stripe')

    def test_get_gateway_airwallex_removed(self):
        from payments.services.gateway_router import get_gateway
        with self.assertRaises(ValueError):
            get_gateway('airwallex')


# ═══════════════════════════════════════════════════════════════════
# Order Flow
# ═══════════════════════════════════════════════════════════════════


class OrderFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='buyer', email='buyer@test.com', password='testpass'
        )
        self.institution = _create_institution(
            name='Buyer School', plan='free', creator=self.user,
        )
        self.user.institution = self.institution
        self.user.institution_role = 'owner'
        self.user.save()
        self.product = _create_ai_product()

    def test_confirm_order_grants_ai_addon_from_retired_product(self):
        from payments.services.base import confirm_order

        order = _historical_addon_order(
            user=self.user, product=self.product, gateway='stub',
        )
        self.product.is_active = False
        self.product.save(update_fields=['is_active'])
        txn_id = f'txn_{uuid.uuid4().hex[:12]}'
        confirm_order(order.id, txn_id, {'source': 'test'}, order.amount_cents)

        order.refresh_from_db()
        self.assertEqual(order.status, 'paid')
        self.assertIsNotNone(order.paid_at)

        self.user.refresh_from_db()
        self.assertFalse(self.user.is_member)
        grant = order.ai_addon_grant
        self.assertEqual(grant.user_id, self.user.id)
        self.assertEqual(grant.ai_calls, self.product.ai_calls)
        self.assertEqual(grant.snapshot, order.entitlement_snapshot)
        self.assertAlmostEqual((grant.expires_at - grant.starts_at).days, self.product.validity_days, delta=1)

        self.institution.refresh_from_db()
        self.assertEqual(self.institution.plan, 'free')

    def test_confirm_order_idempotent(self):
        from payments.services.base import confirm_order

        order = _historical_addon_order(
            user=self.user, product=self.product, gateway='stub',
        )
        txn_id = f'txn_{uuid.uuid4().hex[:12]}'
        confirm_order(order.id, txn_id, {'source': 'test'}, order.amount_cents)
        order.refresh_from_db()
        self.assertEqual(order.status, 'paid')

        confirm_order(order.id, txn_id, {'source': 'test'}, order.amount_cents)
        self.assertEqual(order.transactions.count(), 1)
        self.assertEqual(self.user.ai_addon_grants.count(), 1)

        with self.assertRaisesMessage(ValueError, 'Payment transaction mismatch'):
            confirm_order(order.id, f'{txn_id}_dup', {'source': 'test'}, order.amount_cents)
        self.assertEqual(order.transactions.count(), 1)
        self.assertEqual(self.user.ai_addon_grants.count(), 1)

    def test_confirm_historical_order_with_inactive_used_coupon(self):
        from payments.models import Coupon
        from payments.services.base import confirm_order

        coupon = Coupon.objects.create(code='RETIRED', is_active=False, discount_type='fixed',
                                       discount_value=50, max_uses=1, current_uses=1)
        order = _historical_addon_order(user=self.user, product=self.product, gateway='stub')
        order.coupon_code = coupon.code
        order.save(update_fields=['coupon_code'])
        confirm_order(order.pk, 'historical_coupon_txn', {'source': 'test'}, order.amount_cents)
        confirm_order(order.pk, 'historical_coupon_txn', {'source': 'test'}, order.amount_cents)

        order.refresh_from_db()
        coupon.refresh_from_db()
        self.assertEqual(order.status, 'paid')
        self.assertEqual(order.coupon_applied.count(), 1)
        self.assertEqual(coupon.current_uses, 2)
        self.assertEqual(order.transactions.count(), 1)

    def test_confirm_order_amount_mismatch_raises(self):
        from payments.services.base import confirm_order

        order = _historical_addon_order(
            user=self.user, product=self.product, gateway='stub',
        )
        with self.assertRaises(ValueError):
            confirm_order(order.id, f'txn_{uuid.uuid4().hex[:12]}', {'source': 'test'}, 1)
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending')
        self.assertFalse(order.transactions.exists())
        self.assertFalse(self.user.ai_addon_grants.exists())

    def test_confirm_order_updates_gateway_order_id(self):
        from payments.services.base import confirm_order

        order = _historical_addon_order(
            user=self.user, product=self.product, gateway='stub',
        )
        txn_id = f'txn_{uuid.uuid4().hex[:12]}'
        confirm_order(order.id, txn_id, {'source': 'test'}, order.amount_cents)
        order.refresh_from_db()
        self.assertEqual(order.gateway_order_id, txn_id)


# ═══════════════════════════════════════════════════════════════════
# Stub Gateway Interface
# ═══════════════════════════════════════════════════════════════════


class StubGatewayTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='stubber', email='stub@test.com', password='testpass'
        )
        self.institution = _create_institution(
            name='Stub School', creator=self.user,
        )
        self.user.institution = self.institution
        self.user.save()

    def _make_order(self):
        return _historical_addon_order(user=self.user, product=_create_ai_product(), gateway='stub')

    def test_verify_webhook_always_passes(self):
        from payments.services.stub_gateway import verify_webhook

        event = verify_webhook({}, b'{"type":"payment.succeeded"}')
        self.assertEqual(event['type'], 'payment.succeeded')

        event = verify_webhook({}, b'invalid json')
        self.assertEqual(event['type'], 'payment.succeeded')

    def test_process_webhook_ignores_irrelevant_events(self):
        from payments.services.stub_gateway import process_webhook_event

        result = process_webhook_event({'type': 'refund.processed', 'data': {}})
        self.assertIsNone(result)

    def test_process_webhook_payment_succeeded(self):
        from payments.services.stub_gateway import process_webhook_event

        result = process_webhook_event({
            'type': 'payment.succeeded',
            'data': {'order_id': 42, 'txn_id': 'stub_abc123'},
        })
        self.assertIsNotNone(result)
        self.assertEqual(result['order_id'], 42)

    def test_process_webhook_ignores_retired_subscription_events(self):
        from payments.services.stub_gateway import process_webhook_event

        for event_type in ('subscription_checkout_completed', 'subscription_renewed'):
            with self.subTest(event_type=event_type):
                self.assertIsNone(process_webhook_event({'type': event_type, 'data': {'order_id': 42}}))

    def test_process_webhook_missing_order_id_returns_none(self):
        from payments.services.stub_gateway import process_webhook_event

        result = process_webhook_event({'type': 'payment.succeeded', 'data': {}})
        self.assertIsNone(result)


# ═══════════════════════════════════════════════════════════════════
# API Endpoints
# ═══════════════════════════════════════════════════════════════════


class OrderAPITests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='orderer', email='o@test.com', password='testpass'
        )
        self.client.force_authenticate(user=self.user)
        self.product = _create_ai_product()

    @override_settings(DEBUG=True)
    def test_ai_addon_sales_are_retired(self):
        response = self.client.get('/api/users/learning/catalog/')
        self.assertEqual(response.status_code, status.HTTP_410_GONE)
        response = self.client.post('/api/payments/create-session/', {
            'product': self.product.id, 'gateway': 'stub',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_410_GONE)
        self.assertFalse(Order.objects.exists())

    def test_subscription_sales_route_retired(self):
        resp = self.client.post('/api/payments/subscriptions/', {
            'plan': 'starter', 'billing_cycle': 'monthly', 'gateway': 'stub',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(Subscription.objects.exists())
        self.assertFalse(Order.objects.exists())

    def test_get_order_status(self):

        order = _historical_addon_order(
            user=self.user, product=self.product, gateway='stub',
        )
        resp = self.client.get(f'/api/payments/orders/{order.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['plan'], 'ai_addon')
        self.assertEqual(resp.data['product_name'], self.product.name)
        self.assertEqual(resp.data['status'], 'pending')

    def test_get_order_not_found(self):
        resp = self.client.get('/api/payments/orders/99999/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_order_history(self):

        for i in range(3):
            _historical_addon_order(
                user=self.user, product=self.product, gateway='stub',
            )
        resp = self.client.get('/api/payments/orders/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 3)

    def test_webhook_rejects_missing_secret(self):
        resp = self.client.post('/api/payments/webhook/?gateway=stub', {}, format='json')
        self.assertIn(resp.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_500_INTERNAL_SERVER_ERROR))

    def test_coupon_validate_retired(self):
        resp = self.client.post('/api/payments/coupons/validate/', {
            'code': 'NOEXIST', 'plan': 'starter', 'billing_cycle': 'monthly',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_410_GONE)
        self.assertEqual(resp.data['error'], '旧版机构套餐优惠码已停止使用。')
        self.assertFalse(Order.objects.exists())

    def test_coupon_list_retired(self):
        resp = self.client.get('/api/payments/coupons/')
        self.assertEqual(resp.status_code, status.HTTP_410_GONE)


# ═══════════════════════════════════════════════════════════════════
# Celery Tasks
# ═══════════════════════════════════════════════════════════════════


class TaskTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='tasker', email='t@test.com', password='testpass',
        )
        self.institution = _create_institution(
            name='Task School', plan='growth', creator=self.user,
        )
        self.user.institution = self.institution
        self.user.institution_role = 'owner'
        self.user.save()

    def test_expire_stale_orders(self):
        from payments.tasks import expire_stale_orders

        order = _historical_addon_order(
            user=self.user, product=_create_ai_product(), gateway='stub',
        )
        expire_stale_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending')

        order.created_at = timezone.now() - timedelta(minutes=60)
        order.save(update_fields=['created_at'])
        expire_stale_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending')

        order.expires_at = timezone.now() - timedelta(seconds=1)
        order.save(update_fields=['expires_at'])
        expire_stale_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, 'expired')

    def test_check_subscription_expiry(self):
        from payments.tasks import check_subscription_expiry

        sub = Subscription.objects.create(
            institution=self.institution, plan='growth', billing_cycle='monthly',
            gateway='stub', status='active', gateway_subscription_id='sub_task_123',
            current_period_start=timezone.now() - timedelta(days=31),
            current_period_end=timezone.now() - timedelta(days=1),
        )

        check_subscription_expiry()

        sub.refresh_from_db()
        self.assertEqual(sub.status, 'expired')
        self.institution.refresh_from_db()
        self.assertEqual(self.institution.plan, 'free')
