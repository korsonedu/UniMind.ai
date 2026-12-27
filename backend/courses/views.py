import logging
import os
import subprocess
import tempfile
import threading
import uuid

from django.conf import settings
from django.core.files import File
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import generics
from rest_framework.exceptions import ValidationError

from .models import Course, Album, VideoProgress
from .access import CanReadCourse, private_companion_courses, project_station_courses

from core.analytics import record_event
from core.utils import apply_institution_filter, get_content_institution


def _get_course_for_user(pk, user, request=None, *, include_companion=False):
    """按机构隔离获取课程，无权限返回 None。"""
    from .access import visible_courses
    if include_companion:
        private = private_companion_courses(user).filter(pk=pk).first()
        if private is not None:
            return private
    qs = visible_courses(request)
    return qs.filter(pk=pk).first()


def _next_course_sort_order(institution):
    """新课程追加到列表末尾。sort_order 默认值是 0，不赋值会让新课插到最前面。"""
    from django.db.models import Max

    current = Course.objects.filter(institution=institution).aggregate(m=Max('sort_order'))['m']
    return (current or 0) + 1
from .serializers import CourseSerializer, PersonalCourseDetailSerializer, AlbumSerializer
from users.permissions import IsMember
from quizzes.utils import safe_int as _safe_int
OSS_PART_SIZE = 10 * 1024 * 1024  # 10MB per part


logger = logging.getLogger(__name__)


def _get_video_local_path(course) -> tuple[str, bool]:
    """获取视频的本地文件路径。OSS 存储时下载到临时文件。调用者负责清理。"""
    try:
        return course.video_file.path, False
    except NotImplementedError:
        pass
    # OSS 存储：用 requests 下载到临时文件
    import requests as _requests
    tmp = tempfile.NamedTemporaryFile(suffix=os.path.splitext(course.video_file.name)[1] or '.mp4', delete=False)
    tmp.close()
    url = course.video_file.url
    logger.info("Downloading video from OSS to %s for processing", tmp.name)
    try:
        with _requests.get(url, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(tmp.name, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
        return tmp.name, True
    except BaseException:
        os.remove(tmp.name)
        raise

def _cleanup_temp_video(path: str):
    """清理 _get_video_local_path 创建的临时文件。如果是 OSS 临时文件则删除。"""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _extract_first_frame(video_path: str, course_title: str) -> str | None:
    """用 ffmpeg 提取视频第一帧，返回截图临时文件路径。失败返回 None。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
    tmp.close()
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-ss", "0",
                "-i", video_path,
                "-vframes", "1",
                "-q:v", "2",
                "-y",
                tmp.name,
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode != 0:
            logger.error("ffmpeg failed for %s: %s", video_path, result.stderr.decode(errors="replace")[-500:])
        if result.returncode != 0 or not os.path.isfile(tmp.name) or os.path.getsize(tmp.name) == 0:
            return None
        return tmp.name
    except FileNotFoundError:
        logger.error("ffmpeg not found — install ffmpeg on the server")
        return None
    except Exception:
        logger.exception("ffmpeg error for %s", video_path)
        return None


def _extract_cover_async(course_id: int) -> None:
    """Celery 异步提取视频首帧封面。Celery 不可用时回退到线程。"""
    try:
        from courses.tasks import extract_cover_task
        from courses.services.task_dispatcher import _has_active_celery_worker
        if _has_active_celery_worker():
            extract_cover_task.delay(course_id)
            return
    except Exception:
        pass
    # 回退：daemon 线程
    def _run():
        from courses.models import Course
        try:
            course = Course.objects.get(pk=course_id)
            if not course.video_file or course.cover_image:
                return
            try:
                video_src = course.video_file.path
            except NotImplementedError:
                video_src = course.video_file.url
            video_name = course.video_file.name
            frame_path = _extract_first_frame(video_src, course.title)
            if not frame_path:
                return
            try:
                from django.db import transaction
                with transaction.atomic():
                    current = Course.objects.select_for_update().filter(pk=course_id).first()
                    if not current or current.cover_image or current.video_file.name != video_name:
                        return
                    with open(frame_path, "rb") as f:
                        filename = f"cover_{current.id}_{uuid.uuid4().hex[:8]}.jpg"
                        current.cover_image.save(filename, File(f), save=False)
                    current.save(update_fields=['cover_image'])
            finally:
                try:
                    os.remove(frame_path)
                except OSError:
                    pass
        except Exception:
            logger.exception("Async cover extraction failed for course %s", course_id)

    threading.Thread(target=_run, daemon=True).start()


def _get_oss_bucket():
    import oss2
    endpoint = settings.OSS_ENDPOINT
    if not endpoint.startswith(('http://', 'https://')):
        endpoint = 'https://' + endpoint
    auth = oss2.Auth(settings.OSS_ACCESS_KEY_ID, settings.OSS_ACCESS_KEY_SECRET)
    return oss2.Bucket(auth, endpoint, settings.OSS_BUCKET_NAME)


class VideoProgressUpdateView(APIView):
    permission_classes = [IsMember]

    def post(self, request, pk):
        from .portal import ProgressInput
        payload = ProgressInput(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        course = _get_course_for_user(pk, request.user, request)
        if not course:
            return Response({'error': 'Course not found'}, status=404)
        return self.save_progress(request, course, data)

    def save_progress(self, request, course, data, learning_session=None):
        from django.db import transaction
        from users.models import LearningSession
        from .models import LearningActivity
        from .portal import ProgressSerializer
        with transaction.atomic():
            # Serialize per-user progress updates.
            user = request.user.__class__.objects.select_for_update().get(pk=request.user.pk)
            prior = None
            if data.get('event_id'):
                prior = LearningActivity.objects.filter(user=user, event_id=data['event_id']).first()
                if prior and prior.course_id != course.pk:
                    return Response({'error': '活动编号已用于其他课程'}, status=400)
            if not prior and learning_session is not None and LearningSession.objects.filter(user=user, session_id=data['event_id']).exists():
                return Response({'error': '活动编号已用于其他学习记录'}, status=400)
            progress, created = VideoProgress.objects.get_or_create(user=user, course=course)
            if prior:
                return Response({'status': 'ok', 'duplicate': True, 'is_finished': progress.is_finished, 'progress': ProgressSerializer(progress).data})
            if created:
                record_event('course_view', user=user, properties={'course_id': course.id},
                             occurred_at=learning_session['ended_at'] if learning_session else None)
            completed = data['is_finished'] and not progress.is_finished
            if completed:
                progress.is_finished = True
                record_event('course_complete', user=user, properties={'course_id': course.id},
                             occurred_at=learning_session['ended_at'] if learning_session else None)
            update_position = learning_session is None or created or learning_session['ended_at'] >= progress.updated_at
            previous_updated_at = progress.updated_at
            if 'position' in data and update_position:
                progress.last_position = data['position']
            if data.get('duration', 0) > 0 and update_position:
                progress.duration = data['duration']
            progress.save()
            if learning_session is not None:
                progress.updated_at = learning_session['ended_at'] if update_position else previous_updated_at
                VideoProgress.objects.filter(pk=progress.pk).update(updated_at=progress.updated_at)
            if data['watched_seconds'] > 0 or completed or learning_session is not None:
                event = dict(user=user, course=course, watched_seconds=data['watched_seconds'], completed=completed)
                if data.get('event_id'):
                    event['event_id'] = data['event_id']
                activity = LearningActivity.objects.create(**event)
                if learning_session is not None:
                    LearningActivity.objects.filter(pk=activity.pk).update(
                        created_at=learning_session['ended_at'], received_at=activity.created_at,
                    )
                    if int(data['watched_seconds']):
                        LearningSession.objects.create(user=user, session_id=data['event_id'], kind='video', course=course,
                                                       active_seconds=int(data['watched_seconds']), **learning_session)
        return Response({'status': 'ok', 'duplicate': False, 'is_finished': progress.is_finished, 'progress': ProgressSerializer(progress).data})

class AlbumListView(generics.ListAPIView):
    serializer_class = AlbumSerializer
    permission_classes = [IsMember]
    def get_queryset(self):
        from django.db.models import Count, Q
        from django.db.models import Prefetch
        from .access import visible_courses
        visible = visible_courses(self.request)
        qs = Album.objects.annotate(course_count=Count('courses', filter=Q(courses__in=visible))).prefetch_related(Prefetch('courses', queryset=visible)).order_by('-created_at')
        from users.permissions import is_platform_admin
        if is_platform_admin(self.request.user):
            return apply_institution_filter(qs, self.request.user, self.request)
        return qs.filter(pk__in=visible.values_list('album_obj_id', flat=True))
class AlbumDetailView(generics.RetrieveAPIView):
    serializer_class = AlbumSerializer
    permission_classes = [IsMember]
    def get_queryset(self):
        from django.db.models import Count, Q, Prefetch
        from .access import visible_courses, has_full_course_access
        visible = visible_courses(self.request)
        albums = apply_institution_filter(Album.objects.all(), self.request.user, self.request)
        if not has_full_course_access(self.request.user):
            albums = albums.filter(pk__in=visible.values_list('album_obj_id', flat=True))
        return albums.annotate(course_count=Count('courses', filter=Q(courses__in=visible))).prefetch_related(Prefetch('courses', queryset=visible))


class AlbumCoursesView(APIView):
    permission_classes = [IsMember]

    def get(self, request, album_id):
        from .access import visible_courses
        from .access import course_list_queryset
        courses = course_list_queryset(visible_courses(request), request).filter(album_obj_id=album_id).order_by('sort_order', '-created_at')
        album = Album.objects.filter(pk=album_id).first() if courses.exists() else None
        if not album:
            return Response({'error': '专辑不存在'}, status=404)

        return Response(CourseSerializer(courses, many=True, context={'request': request, 'course_list_summary': True}).data)

class CourseListView(generics.ListAPIView):
    serializer_class = CourseSerializer
    permission_classes = [IsMember]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['course_list_summary'] = True
        return context

    def get_queryset(self):
        user = self.request.user
        from .access import visible_courses, course_list_queryset
        from users.workspaces.access import membership_for
        qs = visible_courses(self.request)
        if not membership_for(user):
            project = self.request.query_params.get('workbench_project')
            if project is None:
                qs = qs.none()
            else:
                from ai_assistant.models import ConversationProject
                from users.feature_access import has_learning_feature

                get_object_or_404(ConversationProject, pk=_safe_int(project), user=user)
                if not has_learning_feature(user, 'course.video'):
                    qs = qs.none()
        if self.request.query_params.get('saved') == '1':
            from .models import WatchLater
            qs = qs.filter(pk__in=WatchLater.objects.filter(user=user).values('course_id'))
        ordering = self.request.query_params.get('ordering', '-created_at')
        allowed = ('sort_order', '-sort_order', 'created_at', '-created_at', 'title', '-title')
        if ordering in allowed:
            # 次级按 id：sort_order 相同时保证顺序稳定
            qs = qs.order_by(ordering, 'id')
        else:
            qs = qs.order_by('-created_at')
        q = self.request.query_params.get('search')
        kp = self.request.query_params.get('kp')
        album = self.request.query_params.get('album')
        if q: qs = qs.filter(title__icontains=q)
        if kp: qs = qs.filter(knowledge_point_id=kp)
        module = self.request.query_params.get('module')
        if module == 'unassigned':
            qs = qs.filter(module__isnull=True)
        elif module:
            try:
                qs = qs.filter(module_id=int(module))
            except (ValueError, TypeError):
                raise ValidationError({'module': '模块编号无效。'})
        if album:
            try:
                qs = qs.filter(album_obj_id=int(album))
            except (ValueError, TypeError):
                pass
        tag = self.request.query_params.getlist('tag')
        if tag:
            from courses.models import CourseTagRelation
            from django.db.models import Count
            matching_qs = CourseTagRelation.objects.filter(
                tag__slug__in=tag,
                tag__institution=get_content_institution(self.request.user),
            ).values('course_id').annotate(n=Count('id')).filter(n=len(tag))
            qs = qs.filter(id__in=matching_qs.values('course_id'))
        return course_list_queryset(qs, self.request)

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        page = max(1, _safe_int(request.query_params.get('page'), 1))
        page_size = min(100, max(1, _safe_int(request.query_params.get('page_size'), 10)))
        total = queryset.count()
        offset = (page - 1) * page_size
        paged = queryset[offset:offset + page_size]
        serializer = self.get_serializer(paged, many=True)
        return Response({
            'items': serializer.data,
            'total': total,
            'page': page,
            'total_pages': max(1, (total + page_size - 1) // page_size),
        })


class CourseDetailView(generics.RetrieveAPIView):
    serializer_class = CourseSerializer
    permission_classes = [CanReadCourse]

    def get_serializer_class(self):
        from users.workspaces.identity import learner_identity

        if learner_identity(self.request.user) is None:
            return PersonalCourseDetailSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        from .access import visible_courses
        user = self.request.user
        course_id = self.kwargs['pk']
        project = self.request.query_params.get('workbench_project')
        if project is not None:
            project_id = _safe_int(project)
            if not project_id:
                return Course.objects.none()
            private = private_companion_courses(user, project_id).filter(pk=course_id)
            if private.exists():
                return private
            return project_station_courses(self.request, project_id, course_id)
        private = private_companion_courses(user).filter(pk=course_id)
        if private.exists():
            return private
        return visible_courses(self.request)


class CourseOutlineView(APIView):
    permission_classes = [CanReadCourse]

    def get(self, request, pk):
        course = _get_course_for_user(pk, request.user, request, include_companion=True)
        if not course:
            return Response({'error': '课程不存在'}, status=404)

        try:
            outline = course.outline
        except Exception:
            return Response({'status': 'not_available', 'items': []})

        items = list(outline.items.values('title', 'timestamp', 'description', 'index').order_by('index'))
        return Response({
            'status': outline.status,
            'items': items,
        })


class CourseTranscriptView(APIView):
    permission_classes = [CanReadCourse]

    def get(self, request, pk):
        course = _get_course_for_user(pk, request.user, request, include_companion=True)
        if not course:
            return Response({'error': '课程不存在'}, status=404)

        try:
            transcript = course.transcript
        except Exception:
            return Response({'status': 'not_available', 'segments': [], 'full_text': ''})

        segments = list(transcript.segments.values('start_time', 'end_time', 'text', 'index').order_by('index'))
        return Response({
            'status': transcript.asr_status,
            'segments': segments,
            'full_text': transcript.full_text,
        })
