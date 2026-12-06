from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_safe

from core.admin_base import PlatformAdminMixin, ReadOnlyPlatformAdmin
from school_system.media_serve import _is_valid_media_path
from .models import Question, Answer

class AnswerInline(PlatformAdminMixin, admin.TabularInline):
    model = Answer
    extra = 0

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(Question)
class QuestionAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'content', 'is_solved', 'is_starred', 'created_at')
    list_filter = ('is_solved', 'is_starred', 'created_at')
    inlines = [AnswerInline]
    exclude = ('attachment',)
    readonly_fields = ('attachment_download',)

    def get_urls(self):
        return [
            path('<int:object_id>/attachment/',
                 self.admin_site.admin_view(require_safe(self.download_attachment)),
                 name='faq_system_question_attachment'),
        ] + super().get_urls()

    @admin.display(description='历史附件')
    def attachment_download(self, obj):
        if not obj.attachment:
            return '—'
        url = reverse('admin:faq_system_question_attachment', args=[obj.pk], current_app=self.admin_site.name)
        return format_html('<a href="{}">下载附件</a>', url)

    def download_attachment(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        obj = self.get_object(request, object_id)
        if obj is None or not obj.attachment:
            raise Http404
        name = obj.attachment.name
        if not _is_valid_media_path(name) or not name.startswith('qa_attachments/'):
            raise Http404
        try:
            file = obj.attachment.open('rb')
        except FileNotFoundError as exc:
            raise Http404 from exc
        response = FileResponse(file, as_attachment=True)
        response['X-Content-Type-Options'] = 'nosniff'
        response['Cache-Control'] = 'private, no-store'
        return response

@admin.register(Answer)
class AnswerAdmin(ReadOnlyPlatformAdmin):
    list_display = ('user', 'question', 'is_teacher', 'created_at')
