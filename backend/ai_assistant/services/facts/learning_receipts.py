"""Project learning writes and their originating, user-owned runtime receipts."""
from uuid import UUID

from django.db.models import Q
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from ai_assistant.models import AIChatMessage, Conversation, ProjectLearningEvent
from ai_assistant.services.facts.canonical_json import canonical_hash
from ai_assistant.services.runtime.ulr_config import ulr_enabled
from users.models import AIUsageReservation


CURRENT_PROGRESS = 'current_progress'


class LearningConflict(APIException):
    status_code = 409
    default_detail = '学习安排已更新，请重新读取后再修改。'


def independent_request(metadata):
    # Only a native, text-only request can stand on its own when the answer loses a source.
    return bool(metadata.get('runtime_request_id')) and metadata.keys() <= {
        'runtime_request_id', 'trace_id', 'ui_language', 'rsi_sidecar', 'rsi_observations',
    }


def model_event_reservation(event):
    """Distinguish earlier untracked events from events missing their required receipt."""
    if not event or not event.request_key:
        return False, None
    if not event.message_id:
        return True, None
    metadata = event.message.metadata
    if 'runtime_request_id' not in metadata:
        return False, None
    try:
        request_id = UUID(metadata['runtime_request_id'])
    except (ValueError, TypeError, AttributeError):
        return True, None
    receipt = AIUsageReservation.objects.filter(user_id=event.message.user_id, request_id=request_id).only(
        'user_id', 'status', 'updated_at', 'response').first()
    return True, receipt


def message_receipts(user_id, rows, *, key='pk'):
    # Only messages carrying a request ID require receipts. Malformed IDs cannot prove a write.
    origins = {}
    tracked = rows.filter(message__metadata__has_key='runtime_request_id')
    for pk, owner, role, raw in tracked.values_list(
            key, 'message__user_id', 'message__role', 'message__metadata__runtime_request_id'):
        try:
            origins[pk] = UUID(raw) if owner == user_id and role == 'user' else None
        except (ValueError, TypeError, AttributeError):
            origins[pk] = None
    receipts = {row[0]: row[1:] for row in AIUsageReservation.objects.filter(user_id=user_id,
        request_id__in=set(origins.values()) - {None}).values_list('request_id', 'status', 'response')}
    return {pk: receipts.get(request_id, (None, {})) for pk, request_id in origins.items()}


def unconfirmed_progress_ids(user_id, project_id=None):
    if not ulr_enabled():
        return set()
    events = ProjectLearningEvent.objects.filter(project__user_id=user_id, kind='progress', request_key__isnull=False)
    if project_id is not None:
        events = events.filter(project_id=project_id)
    hidden = set()
    for pk, (status, response) in message_receipts(user_id, events).items():
        native_event = ((response.get('metadata') or {}).get('ulr_progress') or {}).get('event_id')
        if status != 'succeeded' or response.get('deleted') or (response.get('engine') == 'ulr' and native_event != pk):
            hidden.add(pk)
    return hidden


def _focused_task(project, state, tasks):
    version_id = (state.plan.get('knowledge_path') or {}).get('version_id')
    tasks = tasks.filter(knowledge_version_id=version_id, stage_id=state.current_stage)
    event = project.learning_events.filter(kind='focus', content__version_id=version_id).first()
    focused = tasks.filter(pk=event.content['task_id']).first() if event else None
    return focused or tasks.order_by('created_at', 'pk').first()


def confirmed_mainline(project, state, tasks):
    """Read confirmed progress independently of the page's recent event limit."""
    progress = project.learning_events.filter(kind='progress').exclude(
        content__has_key='mainline', content__mainline=False)
    unconfirmed = unconfirmed_progress_ids(project.user_id, project.pk)
    visible = progress.filter(content__stage=state.current_stage).exclude(pk__in=unconfirmed).first()
    if unconfirmed:
        latest = progress.first()
        if latest and latest.pk in unconfirmed:
            stage = next((row for row in state.plan.get('stages', []) if row['id'] == state.current_stage), {})
            if state.feedback == latest.content.get('feedback'):
                state.feedback = visible.content.get('feedback', '') if visible else ''
            if state.next_action == latest.content.get('next_action'):
                if state.followup_text == state.next_action:
                    state.followup_at, state.followup_text = None, ''
                state.next_action = visible.content.get('next_action', '') if visible else stage.get('task') or stage.get('outcome', '')
    focused = _focused_task(project, state, tasks)
    return str(focused.pk) if focused else None, visible.created_at if visible else None, unconfirmed


def unconfirmed_plan_ids(project):
    if not ulr_enabled():
        return set()
    events = project.learning_events.filter(kind='plan', content__has_key='proposed_plan', request_key__isnull=False)
    hidden = set()
    for pk, (status, response) in message_receipts(project.user_id, events).items():
        plan = (response.get('metadata') or {}).get('ulr_plan') or {}
        if (status != 'succeeded' or response.get('deleted')
                or response.get('engine') == 'ulr' and (plan.get('pending_plan') is not True or plan.get('event_id', pk) != pk)):
            hidden.add(pk)
    return hidden


def unconfirmed_pending_plan(project, pending, hidden):
    if not pending.get('plan') or not hidden:
        return False
    proposal = project.learning_events.filter(kind='plan', content__proposed_plan=pending['plan']).values_list('pk', flat=True).first()
    return proposal in hidden


def current_project(user, context, *, require_project=True):
    context = context or {}
    message = AIChatMessage.objects.filter(pk=context.get('message_id'), user=user, role='user',
        conversation_id=context.get('conversation_id'), bot_id=context.get('bot_id')).first()
    if not message:
        raise PermissionDenied('缺少服务端核验的当前提问。')
    conversation = Conversation.objects.select_related('project').filter(user=user,
        conversation_id=message.conversation_id, project__user=user).first()
    if not conversation and require_project:
        raise ValidationError('请先在一个学习项目内开始对话。')
    snapshot = message.metadata.get('learning_snapshot')
    if snapshot and snapshot.get('project_id') != (conversation.project_id if conversation else None):
        raise PermissionDenied('对话所属项目已变化，请重新开始本轮学习。')
    return (conversation.project if conversation else None), message


def assert_learning_turn(project, message):
    if ProjectLearningEvent.objects.filter(project=project, created_at__gt=message.timestamp).filter(
            Q(kind='turn') | Q(message__isnull=True, kind__in=['pause', 'resume', 'complete', 'schedule', 'accept', 'reject', 'focus'])).exists():
        raise LearningConflict('已有新的提问或用户安排，本轮学习写入已失效，请沿最新反馈继续。')


def method_snapshot(strategy):
    if not strategy.source_event.message_id or strategy.source_event.message.user_id != strategy.user_id:
        raise ValidationError('教学方法原始依据已不可用。')
    source = strategy.source_event
    snapshot = {'method': str(source.content.get('strategy', '')), 'domain': strategy.domain,
                'topic': strategy.topic, 'source_event_id': source.pk,
                'source_message_id': source.message_id, 'context': source.content.get('context', {})}
    snapshot['source_message_hash'] = canonical_hash(source.message.content)
    snapshot['source_event_hash'] = canonical_hash(source.content)
    if not snapshot['method'].strip():
        raise ValidationError('教学方法内容为空。')
    return snapshot


def _adopted_method(use):
    """Read the adopted version without silently adopting changed source content."""
    version = use.method_version
    state = 'unversioned'
    if version:
        state = 'source_changed'
        if version.strategy_id == use.strategy_id and version.digest == canonical_hash(version.snapshot):
            try:
                matches = version.digest == canonical_hash(method_snapshot(use.strategy))
            except ValidationError:
                matches = False
            if matches:
                state = 'retired' if use.strategy.is_retired else 'available'
    return {'method': version.snapshot['method'] if state == 'available' else '',
            'method_version_id': version.pk if version else None,
            'method_digest': version.digest if version else None, 'method_state': state}


def unconfirmed_strategy_use_ids(user_id, uses):
    if not ulr_enabled():
        return set()
    return {pk for pk, (status, response) in message_receipts(user_id, uses).items()
            if status != 'succeeded' or response.get('deleted') or (
                response.get('engine') == 'ulr' and pk not in (response.get('metadata') or {}).get('ulr_strategy_use_ids', []))}
