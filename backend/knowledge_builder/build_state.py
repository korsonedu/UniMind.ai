"""Coordinate build recovery with the worker that owns the original task."""
from datetime import timedelta
from hashlib import blake2b
from uuid import UUID

from django.db import connection
from django.db.models import Q
from django.utils import timezone

from ai_assistant.services.ulr_config import ulr_enabled
from .models import KnowledgeTreeBuild


BUILD_RECOVERY_DELAY = timedelta(minutes=5)
WORKER_WINDOW_STOP = 'worker_time_window'
STOPPED_RESUMABLE_STATUSES = (KnowledgeTreeBuild.Status.FAILED, KnowledgeTreeBuild.Status.PAUSED)
CANCELLABLE_STATUSES = (KnowledgeTreeBuild.Status.PENDING, KnowledgeTreeBuild.Status.RUNNING,
                        KnowledgeTreeBuild.Status.PAUSED)
STREAMING_ANCHOR_DEFAULTS = {
    'intent_mode': 'quick_concept',
    'baseline_level': 'beginner',
    'custom_note': '',
}


def visible_builds(user):
    """Builds created by the user or shared trees with no owner."""
    return KnowledgeTreeBuild.objects.filter(
        Q(created_by=user) & (Q(project__isnull=True) | Q(project__user=user))
        | Q(created_by__isnull=True, project__isnull=True)
    ).defer('checkpoint')


def streaming_inputs(requirements, options):
    anchors = {key: options.get(key, default) for key, default in STREAMING_ANCHOR_DEFAULTS.items()}
    return (
        {**requirements, **anchors, 'streaming_cold_start': True},
        {**anchors, 'effective_depth': anchors['baseline_level']},
    )


def build_lock_key(build_id):
    digest = blake2b(UUID(str(build_id)).bytes, digest_size=8, person=b'kb-build').digest()
    return int.from_bytes(digest, 'big', signed=True)


def can_recover_running_build(build):
    # Older legacy workers preceded the advisory lock and never assigned a run id.
    return build.status == KnowledgeTreeBuild.Status.RUNNING and (
        build.run_id is not None or build.requires_ulr or build.requirements.get('streaming_cold_start') is True
    )


def can_resume_build(build):
    if build.requires_ulr and not ulr_enabled():
        return False
    if build.status in STOPPED_RESUMABLE_STATUSES:
        return True
    if connection.vendor != 'postgresql' or build.updated_at > timezone.now() - BUILD_RECOVERY_DELAY:
        return False
    return build.status == KnowledgeTreeBuild.Status.PENDING or can_recover_running_build(build)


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
