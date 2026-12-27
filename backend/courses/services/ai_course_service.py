import json
import logging
import math
from typing import Any, Dict, List
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ai_assistant.services.ulr_config import standalone_ulr
from ai_engine.ai_service import AIService
from ai_engine.tools import OUTLINE_ITEMS_SCHEMA
from courses.asr import ASRProviderRegistry
from courses.models import (
    Course,
    CourseOutline,
    OutlineItem,
    TranscriptSegment,
    VideoTranscript,
)

logger = logging.getLogger(__name__)


class AICourseService:
    """编排课程视频的 AI 转录 + 大纲 + 出题流水线。"""

    def __init__(self, ai_service_cls=None):
        self.ai = ai_service_cls or AIService

    # ── 转录 ──────────────────────────────────────────────────────────

    def transcribe_video(self, course: Course, force: bool = False, expected=None) -> VideoTranscript:
        with transaction.atomic():
            course = Course.objects.select_for_update().get(pk=course.pk)
            if expected:
                transcript = VideoTranscript.objects.select_for_update().filter(course=course).first()
                if not transcript or [transcript.pk, transcript.revision] != expected:
                    return transcript
            else:
                transcript, _ = VideoTranscript.objects.select_for_update().get_or_create(course=course)
            if transcript.is_manually_edited and not force:
                return transcript

            claimed_at = timezone.now()
            claim_filter = ~Q(asr_status='processing') | Q(updated_at__lt=claimed_at - timedelta(seconds=5400))
            if not force:
                claim_filter &= Q(manual_edited_at__isnull=True)
            claimed = VideoTranscript.objects.filter(pk=transcript.pk).filter(claim_filter).update(
                asr_status='processing', updated_at=claimed_at,
            )
            if not claimed:
                transcript.refresh_from_db()
                return transcript
            Course.objects.filter(pk=course.pk).update(is_published=False)
        ownership = {'pk': transcript.pk, 'asr_status': 'processing', 'updated_at': claimed_at}
        if not force:
            ownership['manual_edited_at__isnull'] = True

        try:
            from django.conf import settings
            from courses.views import _get_video_local_path, _cleanup_temp_video
            provider = ASRProviderRegistry.get_default_provider()
            provider_name = getattr(settings, 'ASR_DEFAULT_PROVIDER', 'dummy')
            if getattr(provider, 'supports_url', False):
                video_url = course.video_file.url if course.video_file else ''
                if not video_url.startswith(('http://', 'https://')):
                    raise ValueError("Qwen URL ASR 需要配置 OSS：视频文件必须是 HTTP(S) 可访问 URL")
                result = provider.transcribe_url(video_url)
            else:
                local_path, temporary = _get_video_local_path(course)
                try:
                    result = provider.transcribe(local_path)
                finally:
                    if temporary:
                        _cleanup_temp_video(local_path)

            if not isinstance(result.full_text, str) or not result.full_text.strip() or not result.segments:
                raise ValueError("转录结果为空，等待重试")

            segments = []
            for idx, seg in enumerate(result.segments):
                start, end = float(seg.start), float(seg.end)
                if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start:
                    raise ValueError("转录分段时间无效")
                if not isinstance(seg.text, str) or not seg.text.strip():
                    raise ValueError("转录分段文本为空")
                segment = TranscriptSegment(
                    transcript=transcript, start_time=start, end_time=end,
                    text=seg.text, index=idx,
                )
                segment.full_clean(exclude=['transcript'], validate_unique=False, validate_constraints=False)
                segments.append(segment)

            transcript.full_text = result.full_text
            transcript.language = result.language
            transcript.asr_provider = provider_name
            transcript.asr_status = 'completed'
            transcript.error_message = ''
            transcript.full_clean(exclude=['course'], validate_unique=False, validate_constraints=False)
            with transaction.atomic():
                locked = VideoTranscript.objects.select_for_update().filter(**ownership).first()
                if not locked:
                    transcript.refresh_from_db()
                    return transcript
                if locked.is_manually_edited and not force:
                    transcript.refresh_from_db()
                    return transcript
                transcript.is_manually_edited = False
                transcript.manual_edited_at = None
                transcript.manual_edited_by = None
                transcript.revision = (locked.revision or 0) + 1
                transcript.save()
                CourseOutline.objects.filter(course=course).delete()
                transcript.segments.all().delete()
                TranscriptSegment.objects.bulk_create(segments)
                transaction.on_commit(lambda: self._schedule_outline_generation(course.id), robust=True)

            return transcript
        except Exception as e:
            failed = VideoTranscript.objects.filter(**ownership).update(
                asr_status='failed', error_message=str(e)[:500], updated_at=timezone.now(),
            )
            if not failed:
                transcript.refresh_from_db()
                return transcript
            logger.exception("ASR failed for course %s", course.id)
            raise

    def _schedule_outline_generation(self, course_id: int) -> None:
        from courses.services.task_dispatcher import dispatch_outline_generation
        dispatch_outline_generation(course_id)

    # ── 大纲生成 ──────────────────────────────────────────────────────

    @staticmethod
    def _format_transcript_with_timestamps(transcript) -> str:
        """将带时间戳的转录分段格式化为 AI 可读取的文本。

        输出格式: [MM:SS] 文本内容
        每个分段独立一行，AI 可以直接按行引用时间戳。
        """
        segments = transcript.segments.order_by('index')
        lines: List[str] = []
        for seg in segments:
            m = int(seg.start_time // 60)
            s = int(seg.start_time % 60)
            lines.append(f"[{m:02d}:{s:02d}] {seg.text}")
        return "\n".join(lines)

    @staticmethod
    def _current_transcript(transcript):
        return VideoTranscript.objects.filter(pk=transcript.pk, revision=transcript.revision, asr_status='completed')

    def generate_outline(self, course_id: int) -> List[Dict[str, Any]]:
        native = standalone_ulr()
        with transaction.atomic():
            course = Course.objects.select_for_update().get(pk=course_id)
            transcript = VideoTranscript.objects.select_for_update().filter(course=course, asr_status='completed').first()
            if not transcript or not transcript.full_text.strip():
                raise ValueError("转录不可用或尚未完成")
            outline, _ = CourseOutline.objects.get_or_create(course=course)
            if outline.status == 'generating' and outline.generating_with_ulr and not native:
                return []
            claimed_at = timezone.now()
            claimed = CourseOutline.objects.filter(pk=outline.pk).filter(
                ~Q(status='generating') | Q(updated_at__lt=claimed_at - CourseOutline.GENERATION_LEASE),
            ).update(status='generating', updated_at=claimed_at, generating_with_ulr=native)
            if not claimed:
                return []
            transcript_with_timestamps = self._format_transcript_with_timestamps(transcript)
        ownership = {'pk': outline.pk, 'status': 'generating', 'updated_at': claimed_at}

        try:
            items = self._request_outline_items(transcript_with_timestamps)
            if not items:
                raise ValueError("大纲生成结果为空，等待重试")
            replacements = []
            for idx, item in enumerate(items):
                replacement = OutlineItem(
                    outline=outline,
                    title=item.get('title') or item.get('chapter') or '',
                    timestamp=float(
                        item.get('timestamp_seconds')
                        or item.get('timestamp')
                        or item.get('time')
                        or item.get('start')
                        or 0
                    ),
                    description=item.get('description') or item.get('summary') or '',
                    index=idx,
                )
                if not isinstance(replacement.title, str) or not replacement.title.strip():
                    raise ValueError("大纲标题为空或无效")
                if not math.isfinite(replacement.timestamp) or replacement.timestamp < 0:
                    raise ValueError("大纲时间戳无效")
                replacement.full_clean(exclude=['outline'], validate_unique=False, validate_constraints=False)
                replacements.append(replacement)
            with transaction.atomic():
                if not Course.objects.select_for_update().filter(pk=course_id).exists():
                    return []
                transcript_current = self._current_transcript(transcript).select_for_update().exists()
                current_outline = CourseOutline.objects.select_for_update().filter(**ownership)
                if not current_outline.exists():
                    return []
                if not transcript_current:
                    current_outline.update(status='pending', updated_at=timezone.now())
                    return []
                outline.items.all().delete()
                OutlineItem.objects.bulk_create(replacements)
                outline.status = 'completed'
                outline.save(update_fields=['status', 'updated_at'])

            return items
        except Exception as e:
            failed = CourseOutline.objects.filter(**ownership).update(status='failed', updated_at=timezone.now())
            if not failed:
                return []
            logger.exception("Outline generation failed for course %s", course_id)
            raise

    def _request_outline_items(self, transcript_text: str) -> List[Dict[str, Any]]:
        template = self.ai.get_template('courses', 'transcript_outline_prompt.txt') or ''
        prompt = self.ai.format_template(template, transcript_text=transcript_text)

        result = self.ai.structured_output(
            system_prompt="",
            user_prompt=prompt,
            schema=OUTLINE_ITEMS_SCHEMA,
            tool_name="submit_outline",
            tool_description="提交课程大纲条目",
            temperature=0.3,
            max_tokens=4096,
            raise_on_error=True,
            operation='courses.generate_outline',
        )

        if isinstance(result, list):
            return result

        # fallback to old extract_json path
        response = self.ai.call_ai(
            messages=[
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
            max_tokens=4096,
            raise_on_error=True,
            operation='courses.generate_outline',
        )
        content = self.ai.extract_content(response)
        parsed = self.ai.extract_json(content)

        if not isinstance(parsed, list):
            raise ValueError(f"大纲结果不是数组: {type(parsed)}")
        return parsed
