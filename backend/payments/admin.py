from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_safe

from core.admin_base import ReadOnlyPlatformAdmin
from school_system.media_serve import _is_valid_media_path
from .models import Coupon, Invoice, Order, PaymentTransaction, Subscription, UserCouponUse


class PaymentRecordAdmin(ReadOnlyPlatformAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

@admin.register(Order)
class OrderAdmin(PaymentRecordAdmin):
    list_display = ['id', 'user', 'product', 'plan', 'amount_cents', 'gateway', 'status', 'created_at']
    list_filter = ['status', 'gateway', 'plan', 'billing_cycle']
    search_fields = ['user__email', 'gateway_order_id']
    readonly_fields = ['created_at', 'paid_at', 'gateway_order_id']


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(PaymentRecordAdmin):
    list_display = ['id', 'order', 'gateway', 'gateway_txn_id', 'status', 'created_at']
    list_filter = ['gateway', 'status']
    search_fields = ['gateway_txn_id']
    readonly_fields = ['created_at']


@admin.register(Subscription)
class SubscriptionAdmin(PaymentRecordAdmin):
    list_display = ('institution', 'plan', 'status', 'gateway', 'current_period_end')
    list_filter = ('status', 'plan', 'gateway')
    search_fields = ('institution__name', 'gateway_subscription_id')


@admin.register(Coupon)
class CouponAdmin(PaymentRecordAdmin):
    list_display = ('code', 'institution', 'discount_type', 'current_uses', 'expires_at')
    search_fields = ('code', 'institution__name')


@admin.register(UserCouponUse)
class UserCouponUseAdmin(PaymentRecordAdmin):
    list_display = ('user', 'coupon', 'order', 'used_at')
    search_fields = ('coupon__code', 'user__username', 'user__email')


@admin.register(Invoice)
class InvoiceAdmin(PaymentRecordAdmin):
    list_display = ['id', 'order', 'invoice_number', 'created_at']
    search_fields = ['invoice_number']
    exclude = ('pdf_file',)

    def has_module_permission(self, request):
        return False

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return tuple('pdf_download' if field == 'pdf_file' else field for field in fields)

    def get_urls(self):
        return [
            path('<int:object_id>/pdf/', self.admin_site.admin_view(require_safe(self.download_pdf)),
                 name='payments_invoice_pdf'),
        ] + super().get_urls()

    @admin.display(description='PDF 发票')
    def pdf_download(self, obj):
        if not obj or not obj.pdf_file:
            return '—'
        url = reverse('admin:payments_invoice_pdf', args=[obj.pk], current_app=self.admin_site.name)
        return format_html('<a href="{}">下载发票</a>', url)

    def download_pdf(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if not obj or not obj.pdf_file:
            raise Http404
        name = obj.pdf_file.name
        if not _is_valid_media_path(name) or not name.startswith('invoices/'):
            raise Http404
        try:
            file = obj.pdf_file.open('rb')
        except FileNotFoundError as exc:
            raise Http404 from exc
        response = FileResponse(file, as_attachment=True, content_type='application/pdf')
        response['X-Content-Type-Options'] = 'nosniff'
        response['Cache-Control'] = 'private, no-store'
        return response
