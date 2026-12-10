import logging
from functools import partial
from hashlib import blake2b
from math import ceil
from time import monotonic
from uuid import uuid4

from billiard.einfo import ExceptionWithTraceback
from celery import shared_task
from celery.exceptions import Reject, SoftTimeLimitExceeded, TimeLimitExceeded
from celery.worker.request import Request
from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone
from kombu.exceptions import OperationalError

from ai_assistant.services.ulr_config import standalone_ulr
from ai_engine.observability import MODEL_TIMEOUT_CATEGORIES, observe_background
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
    if build.status == KnowledgeTreeBuild.Status.STREAMING:
        if build.project_id:
            entry = build.blocks.get(code='B01')
            dispatch_project_source_alignment(
                build.project_id, build_id=str(build.pk), block_id=entry.pk, using=build._state.db,
            )
        _dispatch_from_worker(build.pk)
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
def sync_project_source_alignments(project_id, build_id=None, block_id=None):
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
        sync_project_sources_to_build(project, build=build, block_id=block_id)


def dispatch_project_source_alignment(project_id, *, build_id=None, block_id=None, using=None):
    """Schedule alignment only after the source or learning plan becomes visible."""
    def dispatch():
        args = (project_id, build_id) if block_id is None else (project_id, build_id, block_id)
        if settings.CELERY_TASK_ALWAYS_EAGER:
            sync_project_source_alignments(*args)
            return
        try:
            sync_project_source_alignments.apply_async(args=args, retry=False)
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


BLOCK_MAX_RETRIES = 2
BLOCK_WORKER_WINDOW = 85


def dispatch_next_skeleton_blocks(build_id, concurrency=2):
    """Fill the free slots. Workers re-check the order under the build lock."""
    transaction.on_commit(partial(_submit_skeleton_blocks, build_id, concurrency), robust=True)


def _dispatch_from_worker(build_id, concurrency=2):
    if connection.in_atomic_block:
        dispatch_next_skeleton_blocks(build_id, concurrency)
        return
    try:
        _submit_skeleton_blocks(build_id, concurrency)
    except OperationalError as exc:
        # The completed block is durable. Late redelivery can safely resume dispatch.
        raise Reject(str(exc), requeue=True) from exc


def _submit_skeleton_blocks(build_id, concurrency):
    from .streaming_queue import finalize_streaming_build, queued_block_ids

    block_ids = queued_block_ids(build_id, concurrency)
    if not block_ids:
        if KnowledgeTreeBuild.objects.filter(
            pk=build_id, status=KnowledgeTreeBuild.Status.STREAMING, completed_blocks=F('planned_blocks'),
        ).exists():
            finalize_streaming_build(build_id)
        return

    for block_id in block_ids:
        options = {'kwargs': {'concurrency': concurrency}} if concurrency != 2 else {}
        materialize_single_block.apply_async(args=(str(build_id), block_id), retry=False, **options)


def _block_lock_key(block_id):
    digest = blake2b(str(block_id).encode(), digest_size=8, person=b'kb-stream-block').digest()
    return int.from_bytes(digest, 'big', signed=True)


class StreamingBlockRequest(Request):
    def on_timeout(self, soft, timeout):
        if not soft:
            self.reject(requeue=True)
        super().on_timeout(soft, timeout)

    def on_failure(self, exc_info, *args, **kwargs):
        error = exc_info.exception
        if isinstance(error, ExceptionWithTraceback):
            error = error.exc
        if isinstance(error, TimeLimitExceeded):
            self.reject(requeue=True)
        return super().on_failure(exc_info, *args, **kwargs)


@shared_task(bind=True, ignore_result=True, max_retries=BLOCK_MAX_RETRIES, soft_time_limit=90, time_limit=105,
             acks_late=True, reject_on_worker_lost=True, Request=StreamingBlockRequest)
def materialize_single_block(self, build_id, block_id, *, concurrency=2):
    """Materialize a selected block with a replay fence shared by all workers."""
    if connection.vendor != 'postgresql':
        return _materialize_single_block(self, build_id, block_id, concurrency)
    key = _block_lock_key(block_id)
    with connection.cursor() as cursor:
        if self.request.retries or (self.request.delivery_info or {}).get('redelivered'):
            cursor.execute('SELECT pg_advisory_lock(%s)', [key])
        else:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [key])
            if not cursor.fetchone()[0]:
                return
    try:
        return _materialize_single_block(self, build_id, block_id, concurrency)
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [key])


def _materialize_single_block(task, build_id, block_id, concurrency):
    from ai_assistant.services.ulr_config import ulr_enabled
    from ai_engine.transport import provider_scope
    from .exceptions import InvariantViolationError, StaleBuildAttempt, WorkerTimeWindowExceeded
    from .pipeline import _failure_reason
    from .streaming_queue import (
        claim_block, complete_block, ensure_active, fail_block, generate_streaming_block, prepare_block_retry,
    )

    owner = task.request.id or str(uuid4())
    redelivered = bool((task.request.delivery_info or {}).get('redelivered'))
    claimed = claim_block(build_id, block_id, owner, task.request.retries,
                          redelivered=redelivered, concurrency=concurrency)
    if claimed is None:
        if redelivered:
            from .models import LearningBlock

            ready = LearningBlock.objects.filter(
                pk=block_id, build_id=build_id, materialization_status=LearningBlock.MaterializationStatus.READY,
            ).select_related('build').first()
            if ready is not None:
                _queue_block_alignment(ready.build, block_id)
            _dispatch_from_worker(build_id, concurrency)
        return
    build, block, attempt = claimed

    def fail(message, retry_number):
        if fail_block(build_id, block_id, owner, retry_number, message):
            _dispatch_from_worker(build_id, concurrency)

    if attempt > BLOCK_MAX_RETRIES:
        fail('生成多次中断，请重试本块。', attempt)
        return
    try:
        native = ulr_enabled()
        if build.requires_ulr and not native:
            raise InvariantViolationError('streaming block requires an ULR worker')
        check_active = partial(ensure_active, build_id, block_id, owner, attempt)
        with observe_background('ulr' if native else 'legacy', f'build:{build_id}:block:{block.code}',
                                build_id=build_id, block_code=block.code, block_attempt=attempt, stage='streaming_blocks'):
            with provider_scope(deadline=monotonic() + BLOCK_WORKER_WINDOW, check_active=check_active):
                module, generated = generate_streaming_block(build, block)
            published = complete_block(build_id, block_id, owner, attempt, module, generated)
    except StaleBuildAttempt:
        return
    except Exception as exc:
        reason = _failure_reason(exc)
        logger.warning('Streaming block attempt failed build_id=%s block_id=%s attempt=%s reason=%s request_id=%s',
                       build_id, block_id, attempt, reason, getattr(exc, 'request_id', None))
        if attempt >= BLOCK_MAX_RETRIES:
            timeout = isinstance(exc, (SoftTimeLimitExceeded, WorkerTimeWindowExceeded)) or reason in MODEL_TIMEOUT_CATEGORIES
            fail('生成超时，请重试本块。' if timeout else '生成失败，请重试本块。', attempt)
        elif prepare_block_retry(build_id, block_id, owner, attempt):
            try:
                task.apply_async(args=(str(build_id), block_id), kwargs={'concurrency': concurrency},
                                 task_id=owner, retries=attempt + 1, countdown=2 ** attempt, retry=False)
            except OperationalError:
                logger.exception('Could not queue streaming block retry build_id=%s block_id=%s', build_id, block_id)
                fail('生成任务暂时无法排队，请重试本块。', attempt + 1)
        return
    if published is not None:
        _queue_block_alignment(published, block_id)
        _dispatch_from_worker(build_id, concurrency)


def _queue_block_alignment(build, block_id):
    if build.project_id:
        dispatch_project_source_alignment(
            build.project_id, build_id=str(build.pk), block_id=block_id, using=build._state.db,
        )
