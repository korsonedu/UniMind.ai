"""
Payment views — 通过 gateway_router 动态选择支付网关。
"""
import logging
import secrets
from sys import maxsize
from urllib.parse import urlencode

from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from django.conf import settings
from django.http import HttpResponse

from payments.models import Order
from payments.serializers import OrderSerializer
from payments.services.base import confirm_order
from payments.services.gateway_router import get_gateway

logger = logging.getLogger(__name__)


class RetiredCheckoutView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        return Response({'error': 'AI 加量已停止销售。'}, status=410)


class OrderStatusView(APIView):
    """查询订单支付状态。"""
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        try:
            order = Order.objects.get(id=order_id, user=request.user)
        except Order.DoesNotExist:
            return Response({'error': '订单不存在'}, status=404)
        return Response(OrderSerializer(order).data)


class OrderHistoryView(APIView):
    """用户历史订单列表。"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Order.objects.filter(user=request.user).order_by('-created_at', '-pk')
        try:
            page = int(request.query_params.get('page', 1))
            page_size = int(request.query_params.get('page_size', 20))
        except (ValueError, TypeError):
            page, page_size = 1, 20
        if page < 1 or page_size < 1:
            return Response({'error': '页码和每页数量必须大于零。'}, status=400)
        page_size = min(page_size, 100)
        start = (page - 1) * page_size
        end = start + page_size
        if end > maxsize:
            return Response([])
        qs = qs[start:end]
        return Response(OrderSerializer(qs, many=True).data)


class RetiredCouponView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def _retired(self, request, *args, **kwargs):
        return Response({'error': '旧版机构套餐优惠码已停止使用。'}, status=410)

    get = post = put = patch = delete = _retired


# ── Referral ──


class MyReferralView(APIView):
    """GET /api/payments/referral/ — 获取或创建用户推荐码。"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from payments.models import ReferralCode
        from users.workspaces.identity import account_user
        code_obj, _ = ReferralCode.objects.get_or_create(
            user=account_user(request.user),
            defaults={'code': secrets.token_hex(4).upper()},
        )
        return Response({
            'code': code_obj.code,
            'url': f"{settings.ACCOUNT_UNIMIND_ORIGIN}/register?{urlencode({'ref': code_obj.code})}",
            'signups': code_obj.signups,
        })


class ReferralValidityView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        from payments.models import ReferralCode
        code = request.query_params.get('code', '').strip().upper()
        valid = 0 < len(code) <= 20 and ReferralCode.objects.filter(code=code, user__is_active=True).exists()
        return Response({'valid': valid})


# ── Webhook (no auth — 真实支付时校验签名) ──

class WebhookView(APIView):
    """支付网关 webhook 接收端。通过 ?gateway=xxx 路由到对应网关。"""
    permission_classes = []
    authentication_classes = []

    def post(self, request):
        import hmac
        from django.conf import settings
        gateway_name = request.query_params.get('gateway')
        if not gateway_name:
            return Response({'error': 'Missing gateway parameter'}, status=400)
        if gateway_name not in {'stub', 'alipay'}:
            return Response({'error': '不支持该支付网关。'}, status=400)
        if gateway_name != 'alipay':
            webhook_secret = getattr(settings, 'PAYMENT_WEBHOOK_SECRET', '')
            if not webhook_secret:
                return Response({"error": "Webhook not configured"}, status=500)
            provided = request.headers.get('X-Webhook-Secret', '')
            if not hmac.compare_digest(str(provided), str(webhook_secret)):
                return Response({'detail': 'Invalid webhook secret'}, status=403)

        from django.conf import settings as django_settings
        if gateway_name == 'stub' and not getattr(django_settings, 'DEBUG', False):
            return Response({'error': 'Stub gateway not available in production'}, status=400)

        try:
            gw = get_gateway(gateway_name)
        except ValueError:
            return Response({'error': f'Unknown gateway: {gateway_name}'}, status=400)

        try:
            event = gw.verify_webhook(request.headers, request.body)
            result = gw.process_webhook_event(event)
            if not result:
                return HttpResponse('success') if gateway_name == 'alipay' else Response({'status': 'ignored'})

            if result.get('order_id'):
                order = Order.objects.get(pk=result['order_id'], gateway=gateway_name)
                if gateway_name == 'alipay':
                    expected_number = f'unimind-{order.id}-{order.created_at.strftime("%Y%m%d%H%M%S")}'
                    if event.get('out_trade_no') != expected_number or result.get('amount_cents') is None:
                        raise ValueError('Invalid Alipay order notification')

            # One-time payment events
            confirm_order(result['order_id'], result['gateway_txn_id'], result['raw'], result.get('amount_cents'))
            return HttpResponse('success') if gateway_name == 'alipay' else Response({'status': 'ok'})
        except Order.DoesNotExist:
            return Response({'status': 'order not found'}, status=404)
        except Exception:
            logger.exception('Webhook error')
            return Response({'error': 'webhook processing failed'}, status=400)
