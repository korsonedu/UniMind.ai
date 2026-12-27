"""Live visibility, reviewer authority and origin checks for PRISM memories."""
from types import SimpleNamespace

from django.conf import settings
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied, ValidationError

from ai_assistant.models import AIChatMessage, Experience, LearningStrategy, PrismMemory
from ai_assistant.services.facts.learning_receipts import method_snapshot
from .prism_kernel import digest


def mode():
    return getattr(settings, 'UNIMIND_PRISM_MODE', 'off')


def prism_active():
    return mode() == 'active'


def allowed(question):
    from users import feature_access
    from notes.context import conversation_uses_notes
    return (question.role == 'user' and question.bot_id and question.bot.bot_type == 'planner'
            and feature_access.can_use_learning_context(question.user)
            and not conversation_uses_notes(question.user, question.conversation_id))


def accessible_ids(user, questions):
    from users.feature_access import can_use_learning_context
    candidates = [q for q in questions if q and q.user_id == user.pk and q.role == 'user'
                  and q.bot_id and q.bot.bot_type == 'planner']
    if not candidates or not can_use_learning_context(user):
        return set()
    private = set(AIChatMessage.objects.filter(user=user, conversation_id__in={q.conversation_id for q in candidates},
        metadata__notes_context_used=True).values_list('conversation_id', flat=True))
    course_ids = {q.metadata['course_context']['course_id'] for q in candidates if q.metadata.get('course_context')}
    visible = set()
    if course_ids:
        from courses.access import visible_courses
        visible = set(visible_courses(SimpleNamespace(user=user, query_params={})).filter(
            pk__in=course_ids).values_list('pk', flat=True))
    return {q.pk for q in candidates if q.conversation_id not in private and (
        not q.metadata.get('course_context') or q.metadata['course_context']['course_id'] in visible)}


def accessible(question):
    if not allowed(question):
        return False
    course = question.metadata.get('course_context')
    if course:
        from courses.access import visible_courses
        request = SimpleNamespace(user=question.user, query_params={})
        return visible_courses(request).filter(pk=course['course_id']).exists()
    return True


def source_snapshot(user, kind, source_id):
    if kind == 'experience':
        row = Experience.objects.select_related('trajectory__bot').filter(pk=source_id, user=user, status='active').first()
        if not row or not row.trajectory or row.trajectory.user_id != user.pk:
            raise ValidationError('Owned legacy trajectory unavailable.')
        if row.scope_type == 'student' and row.scope_value.get('student_id') != user.pk:
            raise ValidationError('Legacy student scope does not match its owner.')
        trajectory = row.trajectory
        texts = {item['content'] for item in trajectory.messages[-10:] if item.get('role') == 'user'
                 and isinstance(item.get('content'), str) and item['content'].strip()}
        if not texts:
            raise ValidationError('Legacy trajectory has no identifiable user evidence.')
        sources = list(AIChatMessage.objects.filter(user=user, bot=trajectory.bot,
            conversation_id=trajectory.conversation_id, role='user', content__in=texts,
            timestamp__lte=trajectory.created_at).select_related('user', 'bot'))
        if {item.content for item in sources} != texts:
            raise ValidationError('Legacy trajectory evidence is deleted or cannot be matched.')
        content = {'title': row.title, 'effect': row.effect, 'trigger': row.trigger,
                   'dimension': row.dimension, 'scope_type': row.scope_type, 'scope_value': row.scope_value,
                   'trajectory_id': trajectory.pk, 'trajectory_hash': digest(trajectory.messages)}
    elif kind == 'method':
        row = LearningStrategy.objects.select_related('source_event__message__user', 'source_event__message__bot').filter(
            pk=source_id, user=user, is_retired=False, source_event__project__user=user).first()
        if not row or not row.source_event.message:
            raise ValidationError('Owned method source unavailable.')
        sources = [row.source_event.message]
        content = method_snapshot(row)
    else:
        raise ValidationError('Only experience and method sources are transferable candidates.')
    if any(item.user_id != user.pk or not accessible(item) for item in sources):
        raise ValidationError('Legacy evidence is outside current source permissions.')
    evidence = sorted((item.pk, digest(item.content)) for item in sources)
    origin = {'kind': kind, 'source_id': source_id, 'owner_id': user.pk,
              'fingerprint': digest([kind, source_id, content, evidence]),
              'source_message_ids': sorted(item.pk for item in sources)}
    return {'origin': origin, 'content': content}


def validate_origin(memory):
    if not memory.provenance:
        return
    origin = memory.provenance
    if memory.scope != 'student' or memory.owner_id != origin.get('owner_id'):
        raise ValidationError('Migrated evidence must remain private to its owner.')
    current = source_snapshot(memory.owner, origin['kind'], origin['source_id'])['origin']
    if current != origin:
        raise ValidationError('Legacy evidence changed; reviewed migration is stale.')


def _reviewer(memory, reviewer, *, shared=False):
    from users.permissions import is_platform_admin
    if not reviewer.is_active or (shared and not is_platform_admin(reviewer)):
        raise PermissionDenied('Shared memory publication requires a platform administrator.')
    if not shared and memory.owner_id != reviewer.pk and not is_platform_admin(reviewer):
        raise PermissionDenied('This memory belongs to another learner.')


def _sources(memory, cases):
    validate_origin(memory)
    ids = {case['source_message_id'] for case in cases if case.get('source_message_id')}
    rows = list(AIChatMessage.objects.filter(pk__in=ids, user_id=memory.owner_id).select_related('user', 'bot'))
    if len(rows) != len(ids) or any(not accessible(row) for row in rows):
        raise ValidationError('Reference evidence is unavailable or belongs to another learner.')


def visible_memories(user):
    return PrismMemory.objects.filter(Q(scope='system', owner__isnull=True) |
                                      Q(scope='student', owner=user), active=True).order_by('scope', 'key')


def checked_memories(user, candidates=None):
    for memory in visible_memories(user) if candidates is None else candidates:
        if memory.provenance.get('kind') == 'objective_outcomes':
            continue
        try:
            validate_origin(memory)
        except ValidationError:
            continue
        cases = [case for case in memory.cases if case.get('verified') is True]
        if len(cases) != len(memory.cases):
            continue
        source_ids = [case['source_message_id'] for case in cases if case.get('source_message_id')]
        sources = list(AIChatMessage.objects.filter(pk__in=source_ids, user=user).select_related('user', 'bot'))
        if memory.scope == 'system' and source_ids:
            continue
        if len(sources) != len(set(source_ids)) or any(not accessible(source) for source in sources):
            continue
        yield memory
