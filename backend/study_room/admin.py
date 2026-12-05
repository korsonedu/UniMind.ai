from django.contrib import admin
from core.admin_base import ReadOnlyPlatformAdmin
from .models import ChatMessage, StudySession

@admin.register(ChatMessage)
class ChatMessageAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'content', 'related_plan', 'timestamp')
    list_filter = ('timestamp',)
    search_fields = ('content', 'user__username')


@admin.register(StudySession)
class StudySessionAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'task_name', 'status', 'started_at', 'ended_at')
    list_filter = ('status',)
    search_fields = ('user__username', 'task_name')

