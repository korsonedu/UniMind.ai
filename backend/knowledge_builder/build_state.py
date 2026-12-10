"""Coordinate build recovery with the worker that owns the original task."""
from datetime import timedelta
from hashlib import blake2b
from uuid import UUID

from django.db import connection
from django.utils import timezone

from ai_assistant.services.ulr_config import ulr_enabled
from .models import KnowledgeTreeBuild
from .mother_tree_engine import CHECKPOINT_KEY, STAGE_NAMES


BUILD_RECOVERY_DELAY = timedelta(minutes=5)
CONTINUATION_KEY = 'auto_continuation'
WORKER_WINDOW_STOP = 'worker_time_window'
STOPPED_RESUMABLE_STATUSES = (KnowledgeTreeBuild.Status.FAILED, KnowledgeTreeBuild.Status.PAUSED)
CANCELLABLE_STATUSES = (KnowledgeTreeBuild.Status.PENDING, KnowledgeTreeBuild.Status.RUNNING,
                        KnowledgeTreeBuild.Status.PAUSED)


def build_lock_key(build_id):
    digest = blake2b(UUID(str(build_id)).bytes, digest_size=8, person=b'kb-build').digest()
    return int.from_bytes(digest, 'big', signed=True)


def is_block_first_run(build):
    if build.current_stage in STAGE_NAMES[:-1]:
        return True
    if build.current_stage != 'publication':
        return False
    if 'checkpoint' in build.get_deferred_fields():
        return KnowledgeTreeBuild.objects.filter(
            pk=build.pk, **{f'checkpoint__{CHECKPOINT_KEY}__stages__has_key': 'block_internals'},
        ).exists()
    return 'block_internals' in build.checkpoint.get(CHECKPOINT_KEY, {}).get('stages', {})


def can_resume_build(build):
    status = KnowledgeTreeBuild.Status
    if build.requires_ulr and not ulr_enabled():
        return False
    if build.status in STOPPED_RESUMABLE_STATUSES:
        return True
    if connection.vendor != 'postgresql' or build.updated_at > timezone.now() - BUILD_RECOVERY_DELAY:
        return False
    # Old RUNNING jobs might still be owned by workers from before advisory locking.
    return build.status == status.PENDING or (
        build.status == status.RUNNING and (
            build.requirements.get('streaming_cold_start') or build.requires_ulr or is_block_first_run(build)
        )
    )


def can_claim_continuation(build, token, *, redelivered):
    state = build.checkpoint.get(CONTINUATION_KEY, {})
    if state.get('token') != token:
        return False
    if build.status == KnowledgeTreeBuild.Status.PAUSED:
        return build.stop_reason == WORKER_WINDOW_STOP
    return (redelivered and build.status == KnowledgeTreeBuild.Status.RUNNING
            and state.get('claimed_run_id') == str(build.run_id))


def pending_continuation(build):
    if build.status == KnowledgeTreeBuild.Status.PAUSED and build.stop_reason == WORKER_WINDOW_STOP:
        state = build.checkpoint.get(CONTINUATION_KEY, {})
        if state.get('token') and not state.get('dispatched'):
            return state
    return None


def lock_build_for_resume(build):
    """For in-flight recovery, hold the lock through the retry transaction."""
    if build.status in STOPPED_RESUMABLE_STATUSES:
        return True
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_xact_lock(%s)', [build_lock_key(build.pk)])
        return cursor.fetchone()[0]


def reset_for_queue(build):
    now = timezone.now()
    updated = KnowledgeTreeBuild.objects.filter(
        pk=build.pk, created_by_id=build.created_by_id, status=build.status, updated_at=build.updated_at,
    ).update(
        status=KnowledgeTreeBuild.Status.PENDING, requires_ulr=build.requires_ulr or ulr_enabled(),
        error_message='', stop_reason='', run_id=None, updated_at=now,
    )
    if updated:
        build.updated_at = now
    return bool(updated)
