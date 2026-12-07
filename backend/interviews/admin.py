from django.contrib import admin

from core.admin_base import ReadOnlyPlatformAdmin
from .models import InterviewSession, InterviewTurn, ResumeRecord


@admin.register(InterviewSession)
class HistoricalInterviewSessionAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'session_type', 'status', 'started_at')
    list_select_related = ('user',)


@admin.register(InterviewTurn)
class HistoricalInterviewTurnAdmin(ReadOnlyPlatformAdmin):
    list_display = ('session', 'turn_number', 'speaker', 'created_at')
    list_select_related = ('session__user',)
    exclude = ('audio_url',)


@admin.register(ResumeRecord)
class HistoricalResumeAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'created_at')
    list_select_related = ('user',)
    exclude = ('original_file',)
