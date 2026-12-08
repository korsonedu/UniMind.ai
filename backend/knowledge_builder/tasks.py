import logging
from hashlib import blake2b
from math import ceil
from time import monotonic

from celery import shared_task
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from kombu.exceptions import OperationalError

from ai_assistant.services.ulr_config import standalone_ulr
from ai_engine.observability import observe_background
from .build_state import CONTINUATION_KEY, pending_continuation
from .models import KnowledgeTreeBuild
from .pipeline import run_build


logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0)
def build_knowledge_tree(self, build_id, continuation=None):
    hard, soft = self.request.timelimit or (None, None)
    hard = hard or self.time_limit or self.app.conf.task_time_limit
    soft = soft or self.soft_time_limit or self.app.conf.task_soft_time_limit
    windows = [limit for limit in (hard, soft) if limit and limit > 0]
    deadline = None
    if windows:
        limit = min(windows)
        # Leave time for the checkpoint and PAUSED state before the worker signal.
        deadline = monotonic() + limit - min(30, limit / 10)
    build = run_build(
        build_id, redelivered=bool((self.request.delivery_info or {}).get('redelivered')),
        deadline=deadline, continuation=continuation,
    )
    return str(build.pk)


def dispatch_build_continuation(build_id, token, *, using):
    def dispatch():
        builds = KnowledgeTreeBuild.objects.using(using).filter(pk=build_id)
        build = builds.filter(status=KnowledgeTreeBuild.Status.PAUSED).first()
        state = pending_continuation(build) if build is not None else None
        if not state or state['token'] != token:
            return
        options = {}
        if 'not_before' in state:
            remaining = ceil(state['not_before'] - timezone.now().timestamp())
            if remaining > 0:
                options['countdown'] = remaining
        try:
            build_knowledge_tree.apply_async(args=(str(build_id), token), retry=False, **options)
        except Exception:
            logger.exception('Could not queue continuation build_id=%s paused_run_id=%s', build_id, token)
            return
        # A broker message may have been consumed before this acknowledgement.
        # Preserve any newer checkpoint, and let token fencing handle duplicate deliveries.
        checkpoint = {**build.checkpoint, CONTINUATION_KEY: {**state, 'dispatched': True}}
        builds.filter(status=build.status, updated_at=build.updated_at, checkpoint=build.checkpoint).update(checkpoint=checkpoint)

    transaction.on_commit(dispatch, using=using, robust=True)


@shared_task(ignore_result=True)
def sync_project_source_alignments(project_id, build_id=None):
    from ai_assistant.models import ConversationProject
    from .source_alignment import project_source_builds, sync_project_sources_to_build

    project = ConversationProject.objects.select_related('user').filter(pk=project_id).first()
    if project is None:
        return
    if build_id is None:
        sync_project_sources_to_build(project)
        return
    build = project_source_builds(project).defer('checkpoint').filter(pk=build_id).first()
    if build is not None:
        sync_project_sources_to_build(project, build=build)


def dispatch_project_source_alignment(project_id, *, build_id=None, using=None):
    """Schedule alignment only after the source or learning plan becomes visible."""
    def dispatch():
        if settings.CELERY_TASK_ALWAYS_EAGER:
            sync_project_source_alignments(project_id, build_id)
            return
        try:
            sync_project_source_alignments.apply_async(args=(project_id, build_id), retry=False)
        except OperationalError:
            logger.exception('Could not queue source alignment for project %s and build %s', project_id, build_id)

    transaction.on_commit(dispatch, using=using, robust=True)


def assessment_lock_key(event_id):
    digest = blake2b(str(event_id).encode(), digest_size=8, person=b'kb-assessment').digest()
    return int.from_bytes(digest, 'big', signed=True)


@shared_task(bind=True, max_retries=0, soft_time_limit=600, time_limit=630,
             acks_late=True, reject_on_worker_lost=True)
def prepare_block_assessment(self, event_id):
    if connection.vendor != 'postgresql':
        return _prepare_block_assessment(event_id)
    key = assessment_lock_key(event_id)
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [key])
        if not cursor.fetchone()[0]:
            return
    try:
        return _prepare_block_assessment(event_id, resume_running=bool((self.request.delivery_info or {}).get('redelivered')))
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [key])


def _prepare_block_assessment(event_id, *, resume_running=False):
    from ai_assistant.models import ProjectLearningEvent
    from .models import LearningBlock
    from .block_assessments import generate_assessment
    statuses = ('pending', 'running') if resume_running else ('pending',)
    events = ProjectLearningEvent.objects.filter(pk=event_id, kind='block_prepare')
    event = events.filter(content__status__in=statuses).select_related('project__user').first()
    if event is None:
        return
    native = standalone_ulr()
    current = events.filter(content=event.content)
    if event.content.get('requires_ulr') and not native:
        current.update(content={**event.content, 'status': 'failed', 'queue_retryable': True,
            'error': '本轮出题需要 ULR，请恢复工作进程配置后重试。'})
        return
    claimed = {**event.content, 'status': 'running', 'started_at': int(timezone.now().timestamp()), 'requires_ulr': native}
    if not current.update(content=claimed):
        return
    event.content = claimed
    try:
        block = LearningBlock.objects.get(pk=event.content['block_id'])
        with observe_background('ulr' if native else 'legacy', f'assessment:{event.pk}'):
            generate_assessment(event, block)
    except Exception:
        logger.exception('Block task preparation failed: event=%s', event_id)
        events.filter(content=claimed).update(content={
            **event.content, 'status': 'failed', 'error': '暂未能准备有效的新题，未创建本轮任务或证据。请稍后重试。'})
