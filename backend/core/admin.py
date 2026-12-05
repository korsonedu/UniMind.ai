from django.contrib import admin
from users.accounts.forms import LockedAdminAuthenticationForm
from .admin_base import PlatformModelAdmin
from .models import PromptTemplate, PromptQualityLog, LegalDocument

admin.site.login_form = LockedAdminAuthenticationForm
admin.site.site_header = 'UniMind 统一管理后台'
admin.site.site_title = 'UniMind 管理'
admin.site.index_title = '内容与服务配置'


@admin.register(PromptTemplate)
class HistoricalPromptTemplateAdmin(PlatformModelAdmin):
    list_display = ('name', 'version', 'agent_role', 'temperature', 'is_active', 'created_at')
    list_filter = ('agent_role', 'is_active')
    search_fields = ('name', 'content')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PromptQualityLog)
class HistoricalPromptQualityLogAdmin(PlatformModelAdmin):
    list_display = ('task_type', 'prompt_name', 'prompt_version', 'accepted', 'quality_score', 'created_at')
    list_filter = ('task_type', 'accepted')
    date_hierarchy = 'created_at'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(LegalDocument, PlatformModelAdmin)
