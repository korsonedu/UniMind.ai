"""Private task replies, method assignments and sourced observations."""
from datetime import datetime

from django.utils import timezone
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from ai_assistant.models import AIChatMessage, Conversation, TaskMemoryObject
from ai_assistant.services.facts.canonical_json import canonical_hash as digest
from ai_assistant.services.state.sdtm.method_history import render_history


def _put(project, kind, identity, value, **authority):
    row, created = TaskMemoryObject.objects.get_or_create(owner_id=project.user_id,
        digest=digest([project.pk, kind, identity]), defaults={
            'project': project, 'kind': kind, 'value': value, **authority})
    return row, created


def apply_public(project, data, message):
    from ai_assistant.services.state.sdtm.fact_evidence import active
    from ai_assistant.services.state.sdtm.task_memory_store import preview
    if not active() or not message or not all(data.get(key) for key in ('reason', 'task_id', 'public_method_id', 'method_digest')):
        raise ValidationError('请在开启记忆的实际项目对话中说明方法适用原因。')
    task = get_object_or_404(project.learning_tasks, pk=data['task_id'])
    if message.user_id != project.user_id or message.role != 'user' or not Conversation.objects.filter(
            user_id=project.user_id, project=project, conversation_id=message.conversation_id).exists():
        raise ValidationError('方法采用不属于当前项目提问。')
    identity = [message.pk, str(task.pk), data.get('public_method_id')]
    previous = TaskMemoryObject.objects.filter(owner_id=project.user_id,
        digest=digest([project.pk, 'method_use', identity])).first()
    if previous:
        if previous.value['method_digest'] != data.get('method_digest') or previous.value['question_hash'] != digest(message.content):
            raise ValidationError('该轮方法采用的原始内容已变化。')
        return {**read_use(project, previous.digest), 'created': False}
    if AIChatMessage.objects.filter(user_id=project.user_id, role='assistant', bot_id=message.bot_id,
            conversation_id=message.conversation_id, metadata__learning_turn__message_id=message.pk,
            metadata__learning_turn__completed=True).exists():
        raise ValidationError('不能在本轮答复完成之后补记方法采用。')
    candidate = next((row for row in preview(project, project.user, task_id=task.pk)['packet']['public_methods']
        if row['method_id'] == data.get('public_method_id') and row['method_digest'] == data.get('method_digest')
        and row['binding']['task_id'] == str(task.pk)), None)
    if candidate is None:
        raise ValidationError('方法版本或当前任务条件已变化，请先重新读取。')
    value = {'method_id': candidate['method_id'], 'method_digest': candidate['method_digest'],
        'method_key': candidate['key'], 'task_id': str(task.pk), 'binding': candidate['binding'],
        'reason': data['reason'], 'assigned_at': timezone.now().isoformat(), 'question_hash': digest(message.content)}
    frozen = message.metadata.get('rsi_sidecar')
    bundle = (frozen or {}).get('bundle')
    value['mechanisms_status'] = 'observed' if frozen else 'unobserved_turn'
    if bundle is not None:
        value['rsi_bundle_digest'] = digest(bundle)
    row, created = _put(project, 'method_use', identity, value, question=message, task=task)
    return {'use_id': row.digest, 'created': created, 'status': 'assigned',
            'instruction': candidate['instruction'], 'method_id': candidate['method_id'], 'adherence': 'unverified'}


def record_completion(reply):
    turn = reply.metadata['learning_turn']
    completed = datetime.fromisoformat(turn['completed_at'])
    if not timezone.is_aware(completed):
        return
    uses = TaskMemoryObject.objects.filter(owner_id=reply.user_id, kind='method_use',
        question_id=turn.get('message_id')).select_related('question', 'task__project')
    task_ids = set()
    for use in uses:
        q = use.question
        if (q.user_id != reply.user_id or q.role != 'user' or q.bot_id != reply.bot_id or q.conversation_id != reply.conversation_id
                or use.value['question_hash'] != digest(q.content)
                or completed < datetime.fromisoformat(use.value['assigned_at'])):
            continue
        value = {'use_digest': use.digest, 'reply_hash': digest(reply.content),
                 'completed_at': turn['completed_at'], 'saved_at': reply.timestamp.isoformat()}
        _put(use.task.project, 'method_reply', [use.digest, reply.pk], value,
            question=q, answer=reply, task=use.task)
        task_ids.add(str(use.task_id))
    record_task_reply(reply, task_ids)


def record_task_context(project, task, question):
    if not AIChatMessage.objects.filter(user_id=question.user_id, role='assistant',
            metadata__learning_turn__message_id=question.pk, metadata__learning_turn__completed=True).exists():
        _put(project, 'task_context', [question.pk, str(task.pk)],
            {'origin_version_id': task.knowledge_version_id}, question=question, task=task)


def record_task_reply(reply, task_ids):
    """Link a committed reply to its actual task context."""
    turn = reply.metadata['learning_turn']
    question = AIChatMessage.objects.filter(pk=turn['message_id'], user_id=reply.user_id,
        role='user', bot_id=reply.bot_id, conversation_id=reply.conversation_id).first()
    room = Conversation.objects.select_related('project').filter(user_id=reply.user_id,
        conversation_id=reply.conversation_id, project__user_id=reply.user_id).first()
    if not question or not room or not room.project_id:
        return
    task_ids.update(str(pk) for pk in TaskMemoryObject.objects.filter(owner_id=reply.user_id,
        project=room.project, kind='task_context', question=question).values_list('task_id', flat=True))
    activity = question.metadata.get('learning_activity') or {}
    if activity.get('kind') == 'task':
        task_ids.add(activity['task']['id'])
    cards = reply.metadata.get('dsh_cards', [])
    tasks = list(room.project.learning_tasks.filter(pk__in=task_ids))
    if not tasks:
        return
    value = {'question': question.content, 'reply': reply.content, 'cards': cards,
        'completed_at': turn['completed_at'], 'saved_at': reply.timestamp.isoformat(),
        'snapshot_hash': digest(question.metadata.get('learning_snapshot'))}
    artifact, _ = _put(room.project, 'reply_artifact', reply.pk, value, question=question, answer=reply)
    for task in tasks:
        _put(room.project, 'task_reply', [reply.pk, str(task.pk)],
            {'artifact': artifact.digest, 'artifact_hash': digest(artifact.value),
             'origin_version_id': task.knowledge_version_id}, question=question, answer=reply, task=task)


def read_use(project, use_id=None, *, task_id=None):
    from ai_assistant.services.state.sdtm.fact_evidence import active
    from ai_assistant.services.state.sdtm.task_memory_projection import project_source
    if not active():
        raise ValidationError('当前未开启统一记忆。')
    if bool(use_id) == bool(task_id):
        raise ValidationError('请只提供采用编号或任务编号中的一项。')
    if task_id:
        task = get_object_or_404(project.learning_tasks, pk=task_id)
    source = project_source(project)
    if task_id:
        source['method_history'] = [row for row in source['method_history'] if row['task_id'] == str(task.pk)]
        source['project'].pop('method_history_selection', None)
        return {'uses': render_history(source)}
    source['method_history'] = [row for row in source['method_history'] if row['use_id'] == use_id]
    if not source['method_history']:
        raise ValidationError('这条方法采用当前不可读取。')
    return render_history(source)[0]
