from django.contrib import admin
from django.core.exceptions import PermissionDenied
from rest_framework.exceptions import PermissionDenied as APIPermissionDenied

from core.admin_base import PlatformModelAdmin
from core.utils import apply_institution_filter
from users.permissions import is_platform_admin
from .models import Article


@admin.register(Article)
class ArticleArchiveAdmin(PlatformModelAdmin):
    list_display = ('title', 'institution', 'created_at')
    search_fields = ('title',)

    def get_queryset(self, request):
        try:
            return apply_institution_filter(super().get_queryset(request), request.user, request)
        except APIPermissionDenied as exc:
            raise PermissionDenied(exc.detail) from exc

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_view_permission(self, request, obj=None):
        return is_platform_admin(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
