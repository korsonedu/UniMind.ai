from django.urls import path

from payments.views import (
    RetiredCheckoutView, OrderStatusView, OrderHistoryView,
    WebhookView,
    RetiredCouponView,
    MyReferralView, ReferralValidityView,
)

urlpatterns = [
    path('create-session/', RetiredCheckoutView.as_view(), name='payment-create-session'),
    path('orders/<int:order_id>/', OrderStatusView.as_view(), name='payment-order-status'),
    path('orders/', OrderHistoryView.as_view(), name='payment-order-history'),
    path('coupons/validate/', RetiredCouponView.as_view(), name='coupon-validate'),
    path('coupons/', RetiredCouponView.as_view(), name='coupon-list'),
    path('coupons/<int:pk>/', RetiredCouponView.as_view(), name='coupon-detail'),
    path('referral/', MyReferralView.as_view(), name='my-referral'),
    path('referral/validate/', ReferralValidityView.as_view(), name='referral-validity'),
    path('webhook/', WebhookView.as_view(), name='payment-webhook'),
]
