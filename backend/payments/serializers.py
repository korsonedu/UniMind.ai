from django.utils import timezone
from rest_framework import serializers

from payments.models import Order


class OrderSerializer(serializers.ModelSerializer):
    product_name = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    def get_status(self, obj):
        if obj.status == 'pending' and obj.expires_at <= timezone.now():
            return 'expired'
        return obj.status

    def get_product_name(self, obj):
        return obj.entitlement_snapshot.get('name', obj.get_plan_display())

    class Meta:
        model = Order
        fields = [
            'id', 'product', 'ai_addon_product', 'product_name', 'plan', 'billing_cycle', 'amount_cents', 'status',
            'gateway', 'coupon_code', 'discount_cents', 'paid_at', 'created_at', 'expires_at',
        ]
