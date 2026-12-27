import json
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from backoffice.transcripts import save_transcript
from courses.models import Course, CourseOutline, OutlineItem, PendingCourseQuestions, TranscriptSegment, VideoTranscript
from courses.services.ai_course_service import AICourseService
from courses.tasks import generate_outline_task


ORIGINAL = '原版现金流讲稿'
REVISED = '改版后的现金流讲稿'


@pytest.fixture
def course_source(admin_user, settings):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    course = Course.objects.create(title='合成课程')
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed', full_text=ORIGINAL)
    segment = TranscriptSegment.objects.create(transcript=transcript, index=0, text=ORIGINAL, start_time=0, end_time=10)

    def revise():
        with transaction.atomic():
            return save_transcript(SimpleNamespace(user=admin_user), {
                'id': course.pk, 'revision': transcript.revision, 'segments': [{'id': segment.pk, 'text': REVISED}],
            })['revision']

    return course, transcript, revise


def submit(name, item):
    return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [
        {'function': {'name': name, 'arguments': json.dumps({'items': [item]})}},
    ]}}]}


@pytest.mark.django_db
def test_revised_transcript_does_not_publish_a_late_outline(course_source):
    course, _, revise = course_source
    outline = CourseOutline.objects.create(course=course, status='completed')
    OutlineItem.objects.create(outline=outline, title='原有大纲', timestamp=0, index=0)

    def model(messages, **kwargs):
        assert kwargs['operation'] == 'courses.generate_outline'
        if ORIGINAL in messages[-1]['content']:
            assert revise() == 1
            title = '旧讲稿生成的晚到大纲'
        else:
            assert REVISED in messages[-1]['content']
            title = '按新讲稿生成的大纲'
        return submit('submit_outline', {'title': title, 'timestamp_seconds': 0, 'description': '合成摘要'})

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        generate_outline_task.run(course.pk)
        assert not CourseOutline.objects.filter(course=course).exists()
        assert not OutlineItem.objects.filter(outline_id=outline.pk).exists()
        generate_outline_task.run(course.pk)
        outline = CourseOutline.objects.get(course=course, status='completed')
        assert list(outline.items.values_list('title', flat=True)) == ['按新讲稿生成的大纲']
        assert not PendingCourseQuestions.objects.exists()
    assert provider.call_count == 2


@pytest.mark.django_db
def test_cutover_waits_for_a_running_legacy_course_outline(course_source, settings, tmp_path):
    from ai_assistant.models import Bot

    course, _, _ = course_source
    Bot.objects.create(is_xiaoyu=True, name='小宇', bot_type='planner')
    settings.UNIMIND_DSH_ENABLED = False
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    original = CourseOutline.objects.create(course=course, status='completed')
    OutlineItem.objects.create(outline=original, title='上一版大纲', timestamp=0, index=0)

    def audit(output):
        call_command('audit_dsh_sessions', state_dir=str(tmp_path), api_url='http://127.0.0.1:8000',
                     require_migrated=True, stdout=output)
        return json.loads(output.getvalue())

    def generate(service, transcript_text):
        assert ORIGINAL in transcript_text
        if provider.call_count == 1:
            output = StringIO()
            with pytest.raises(CommandError, match='未完成的迁移项'):
                audit(output)
            blocked = json.loads(output.getvalue())
            assert blocked['blockers'] == {'active_legacy_course_outlines': 1}
            assert blocked['active_course_outline_ids'] == [original.pk]
            assert '上一版大纲' not in output.getvalue() and ORIGINAL not in output.getvalue()
            original.refresh_from_db()
            assert original.status == 'generating'
            CourseOutline.objects.filter(pk=original.pk).update(updated_at=timezone.now() - timedelta(minutes=11))
            with override_settings(UNIMIND_LEARNING_RUNTIME='ulr'):
                assert audit(StringIO())['migrated']
                generate_outline_task.run(course.pk)
            return [{'title': '旧进程迟到的大纲', 'timestamp_seconds': 0}]
        assert provider.call_count == 2
        assert audit(StringIO())['migrated']
        with override_settings(UNIMIND_LEARNING_RUNTIME='legacy'), patch.object(
                timezone, 'now', return_value=timezone.now() + timedelta(minutes=11)):
            generate_outline_task.run(course.pk)
        return [{'title': 'ULR 完成的大纲', 'timestamp_seconds': 0}]

    with patch.object(AICourseService, '_request_outline_items', autospec=True, side_effect=generate) as provider:
        generate_outline_task.run(course.pk)
    assert provider.call_count == 2
    assert list(original.items.values_list('title', flat=True)) == ['ULR 完成的大纲']
    original.refresh_from_db()
    assert original.status == 'completed'
    assert not PendingCourseQuestions.objects.exists()
