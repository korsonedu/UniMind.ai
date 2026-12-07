from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from core.admin_base import PlatformAdminMixin, PlatformModelAdmin, ReadOnlyPlatformAdmin
from .models import (User, Institution, InstitutionInvite, JoinRequest, SystemConfig,
                     PermissionGroup, UserTag, UserAccessProfile, PlanInviteCode,
                     LearningProduct, LearningGrant, LearningUsage, DailyPlan, UserAchievement, HistoricalFocusSettings,
                     ActivationCode, APICredential)


@admin.register(User)
class UserAdmin(PlatformAdminMixin, DjangoUserAdmin):
    list_display = ('username', 'email', 'nickname', 'institution', 'institution_role', 'is_staff', 'is_active')
    list_filter = ('is_staff', 'is_active', 'institution', 'institution_role')
    readonly_fields = ('is_member', 'personal_plan', 'membership_tier', 'membership_expires_at', 'membership_source')
    fieldsets = DjangoUserAdmin.fieldsets + (
        ('学习账户', {'fields': ('nickname', 'email_verified', 'role', 'institution', 'institution_role')}),
        ('历史权益', {'fields': readonly_fields}),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ('账户资料', {'fields': ('email', 'nickname', 'email_verified', 'institution', 'institution_role')}),
    )


@admin.register(Institution)
class InstitutionAdmin(PlatformAdminMixin, admin.ModelAdmin):
    list_display = ('name', 'slug', 'is_active')
    search_fields = ('name', 'slug')
    fields = ('name', 'slug', 'is_active', 'contact_name', 'contact_email', 'contact_phone', 'notes')


@admin.register(LearningProduct)
class LearningProductAdmin(PlatformModelAdmin):
    list_display = ('name', 'price_cents', 'duration_days', 'monthly_ai_calls', 'is_active', 'sort_order')
    list_filter = ('is_active',)
    search_fields = ('name',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LearningGrant)
class LearningGrantAdmin(PlatformModelAdmin):
    list_display = ('user', 'product', 'source', 'starts_at', 'expires_at', 'revoked')
    list_filter = ('source', 'revoked', 'product')
    search_fields = ('user__email', 'user__username', 'snapshot__name')
    readonly_fields = ('user', 'product', 'source', 'snapshot', 'order', 'request_id', 'starts_at', 'expires_at')
    actions = ('revoke_grants',)

    @admin.action(description='撤销选中的学习权益')
    def revoke_grants(self, request, queryset):
        self.message_user(request, f'已撤销 {queryset.update(revoked=True)} 条学习权益。')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LearningUsage)
class LearningUsageAdmin(PlatformAdminMixin, admin.ModelAdmin):
    list_display = ('user', 'month', 'ai_calls')
    search_fields = ('user__email', 'user__username')
    readonly_fields = ('user', 'month', 'ai_calls')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlanInviteCode)
class PlanInviteCodeAdmin(PlatformAdminMixin, admin.ModelAdmin):
    list_display = ('code', 'plan', 'duration_days', 'used_count', 'max_uses', 'is_active')
    search_fields = ('code',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class HistoricalSettingsAdmin(PlatformModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SystemConfig)
class HistoricalSchoolConfigAdmin(HistoricalSettingsAdmin):
    def has_module_permission(self, request):
        return False


admin.site.register(PermissionGroup, HistoricalSettingsAdmin)
admin.site.register(UserTag, HistoricalSettingsAdmin)


@admin.register(DailyPlan)
class DailyPlanAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'content', 'is_completed', 'created_at')
    search_fields = ('user__username', 'content')


@admin.register(UserAchievement)
class UserAchievementAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'achievement', 'progress', 'unlocked_at')
    search_fields = ('user__username', 'achievement__name')


@admin.register(HistoricalFocusSettings)
class HistoricalFocusSettingsAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'current_task', 'current_timer_end')
    readonly_fields = ('allow_broadcast', 'show_others_broadcast')
    search_fields = ('user__username', 'current_task')


@admin.register(ActivationCode)
class ActivationCodeAdmin(ReadOnlyPlatformAdmin):
    list_display = ('code', 'code_type', 'is_used', 'used_by', 'used_at')
    list_filter = ('code_type', 'is_used')
    search_fields = ('code', 'used_by__username')


@admin.register(APICredential)
class APICredentialAdmin(ReadOnlyPlatformAdmin):
    list_display = ('name', 'key_id', 'institution', 'was_active', 'last_used_at')
    search_fields = ('name', 'key_id', 'institution__name')
    readonly_fields = ('was_active',)
    exclude = ('key_secret_hash',)


@admin.register(UserAccessProfile)
class UserAccessProfileAdmin(PlatformModelAdmin):
    readonly_fields = ('permission_groups', 'extra_permissions', 'tags')


@admin.register(InstitutionInvite)
class InstitutionInviteAdmin(ReadOnlyPlatformAdmin):
    list_display = ('slug', 'institution', 'assigned_role', 'used_count', 'requires_approval', 'created_at')
    list_filter = ('assigned_role', 'requires_approval')
    search_fields = ('slug', 'institution__name')


@admin.register(JoinRequest)
class JoinRequestAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'institution', 'status', 'created_at', 'reviewed_at')
    list_filter = ('status',)
    search_fields = ('user__username', 'institution__name')
