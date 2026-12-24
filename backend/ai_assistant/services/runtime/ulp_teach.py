"""One model-generated teaching action, constrained to the active graph."""
import json
from uuid import uuid4

from jsonschema import Draft202012Validator
from rest_framework.exceptions import APIException
from django.shortcuts import get_object_or_404

from ai_assistant.models import AIChatMessage, Conversation, ConversationProject, Bot
from ai_assistant.services.decision.ulp import POLICY, observation, schedule_review, teach, teaching_context
from ai_assistant.services.facts.ulp import write_event
from ai_assistant.services.state.ulp import block_evidence, records, teaching_state
from ai_assistant.services.state.project_state import LearningConflict

from ai_engine.config import chat_input_budget, chat_tokens, model_provider_configured
from ai_engine.service import AICallError, AIEngine
from ai_assistant.services.dsh_runtime import DshUnavailable
from .ulr_structured import InvalidStructuredOutput, StructuredProviderFailure
from .workbench_grounding import workbench_prompt


class TeachingUnavailable(APIException):
    status_code = 503
    default_detail = '小宇本轮未能生成有效讲解，学习记录没有改变，请重试。'


def propose_turn(context):
    operation = 'assistant.chat.planner.ulp'
    if not model_provider_configured(operation):
        raise TeachingUnavailable('当前服务未配置教学模型。')
    fields = {'block': {'type': 'integer', 'enum': [b['id'] for b in context['candidates']]},
              'module': {'type': 'string', 'enum': context['allowed']},
              'message': {'type': 'string', 'minLength': 1, 'maxLength': 900},
              'prompt': {'type': 'string', 'maxLength': 240},
              'result': {'type': 'string', 'enum': ['gap', 'progress', 'unclear', 'unobserved']},
              'focus': {'type': 'string', 'maxLength': 200},
              'aid': {'type': 'string', 'enum': ['none', 'clue', 'partial', 'demo']},
              'feedback': {'type': 'string', 'enum': ['step', 'after', 'end']},
              'criterion': {'type': 'string', 'maxLength': 160},
              'retention_goal': {'type': 'string', 'maxLength': 200},
              'evidence_quote': {'type': 'string', 'maxLength': 240},
              'bridge_id': {'type': 'integer', 'enum': [0] + [b['id'] for b in context['bridges']]},
              'variation': {'type': 'string', 'maxLength': 150}}
    schema = {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}
    prompt = workbench_prompt('ulp_teach.txt')
    if context.get('project_dialogue'):
        from .ulr_history import fit_history
        body = {key: value for key, value in context.items() if key != 'project_dialogue'}
        remaining = chat_input_budget(operation, 2400) - chat_tokens([prompt, schema, body])
        context = {**body, 'project_dialogue': fit_history(context['project_dialogue'], remaining)}
    try:
        result = AIEngine.structured_output(
            messages=[{'role': 'system', 'content': prompt},
                      {'role': 'user', 'content': json.dumps(context, ensure_ascii=False)}],
            schema=schema, tool_name='teach_one_step', operation=operation,
            max_tokens=2400, temperature=0.3, raise_on_error=True)
    except (AICallError, DshUnavailable, InvalidStructuredOutput, StructuredProviderFailure) as exc:
        raise TeachingUnavailable() from exc
    if not Draft202012Validator(schema).is_valid(result) or not result['message'].strip():
        raise TeachingUnavailable()
    if result['module'] == 'agent':
        return result
    if not result['prompt'].strip() and result['module'] not in ('explain', 'feedback'):
        raise TeachingUnavailable()
    if result['result'] != 'unobserved' and not result['focus'].strip():
        raise TeachingUnavailable()
    if result['module'] == 'verify':
        seen = {row['teacher']['prompt'].strip() for row in context['recent']}
        if context['recheck']:
            seen.add(context['recheck']['prompt'].strip())
        if (result['aid'] != 'none' or not result['variation'].strip() or not result['criterion'].strip()
                or result['prompt'].strip() in seen or (result['bridge_id'] and result['block'] != context['current'])):
            raise TeachingUnavailable()
    return result


def teaching_content(turn):
    return '\n\n'.join(part for part in (turn['message'], turn['prompt']) if part)


def teaching_marker(event):
    turn = event.content['turn']
    return {'unit': event.content['unit'], 'revision': event.pk, 'block': turn['block'],
            'title': turn['title'], 'module': turn['module'], 'transfer_title': turn.get('transfer_title')}


def connect_history(project, state, bot_id):
    """Called with the project locked. Import unlinked pilot turns once, in their original order."""
    bot = get_object_or_404(Bot, pk=bot_id, is_xiaoyu=True, is_active=True)
    rows = records(project, {'version': state['unit']})
    linked = rows.filter(message__isnull=False).last()
    if linked:
        chat = get_object_or_404(Conversation, user=project.user, project=project,
                                 conversation_id=linked.message.conversation_id, bot=bot)
    else:
        chat = Conversation.objects.create(user=project.user, project=project, bot=bot,
            conversation_id=uuid4(), title=('小宇带学 · ' + project.name)[:120])
    for event in rows.filter(message__isnull=True).exclude(content__has_key='conversation_id'):
        data = event.content
        question = data['text'] or {'show': '做给我看', 'try': '我自己试试'}.get(data['intent'])
        if question:
            AIChatMessage.objects.create(user=project.user, bot=bot, conversation_id=chat.conversation_id,
                                         role='user', content=question)
        answer = AIChatMessage.objects.create(user=project.user, bot=bot, conversation_id=chat.conversation_id,
            role='assistant', content=teaching_content(data['turn']), metadata={'ulp': teaching_marker(event)})
        event.message = answer
        event.content['conversation_id'] = str(chat.conversation_id)
        event.save(update_fields=['message', 'content'])
    if not linked or linked.pk != rows.last().pk:
        chat.save(update_fields=['updated_at'])
    return str(chat.conversation_id)


def plan_teaching(project, state, data, *, chat=False):
    evidence = block_evidence(project, state['unit'], data['block'])
    context = teaching_context(state, data['block'], data['intent'], data['text'], evidence)
    if 'project_dialogue' in state:
        context['project_dialogue'] = state['project_dialogue']
    if chat and data['intent'] == 'reply':
        context['allowed'].append('agent')
    proposal = propose_turn(context)
    if proposal['module'] == 'agent':
        return None
    return context, proposal, teach(state, proposal, context)


def commit_teaching(project, state, current, data, plan, request_id, submitted_at, conversation=None):
    context, proposal, turn = plan
    if state['unit'] != current['unit'] or state['revision'] != current['revision']:
        raise LearningConflict('图谱或对话已更新，请重新载入。')
    for i in {data['block'], turn['block']}:
        if i not in current['blocks'] or any(current['blocks'][i][k] != state['blocks'][i][k]
                for k in ('source', 'question', 'points', 'status')):
            raise LearningConflict('学习依据发生变化，请重新载入。')
    if turn.get('bridge_id') and current['bridges'].get(turn['bridge_id']) != state['bridges'][turn['bridge_id']]:
        raise LearningConflict('知识关联已更新，请重新载入。')
    intent, text = data['intent'], data['text']
    evidence = observation(current, intent, proposal, text)
    if 'project_dialogue' in state and evidence and evidence['condition'] == 'no_in_app_hint':
        evidence.update(condition='unknown', checked=False)
    review = None
    if intent == 'reply' and 'project_dialogue' not in state:
        review = schedule_review(current, project.user_id, text, proposal, submitted_at)
    return write_event(project, 'ulp_activity', {**data, 'action': 'teach',
        'version_id': current['version'], 'policy_version': POLICY, 'turn': turn,
        'observation': evidence, 'review': review,
        'allowed': context['allowed'], 'request_id': str(request_id),
        **({'conversation_id': str(conversation.conversation_id)} if conversation else {})})


def plan_chat_teaching(conversation, marker, current, intent):
    if intent not in ('reply', 'show', 'try') or not isinstance(marker, dict) or type(marker.get('revision')) is not int:
        raise LearningConflict('请重新打开当前知识块。')
    project = get_object_or_404(ConversationProject, user=conversation.user, pk=conversation.project_id)
    event = get_object_or_404(project.learning_events, pk=marker.get('revision'), kind='ulp_activity',
        message__conversation_id=conversation.conversation_id, message__user=conversation.user, content__action='teach')
    unit = event.content['unit']
    build_id = unit.split(':')[1]
    state = teaching_state(project, build_id)
    if state['revision'] != event.pk or state['unit'] != unit:
        raise LearningConflict('学习进度已更新，请返回图谱继续。')
    if AIChatMessage.objects.filter(user=conversation.user, conversation_id=conversation.conversation_id,
                                    role='assistant', pk__gt=event.message_id, pk__lt=current.pk).exists():
        from .ulr_history import native_history_messages, scoped_history
        recent = scoped_history(conversation.user, current, set(), include_workbench=True)
        state['project_dialogue'] = native_history_messages([
            row for row in recent if not any(row[1:]) and not row[0].get('workbench_sources')])
    data = {'block': event.content['turn']['block'], 'intent': intent, 'unit': unit,
            'revision': event.pk, 'text': current.content if intent == 'reply' else ''}
    plan = plan_teaching(project, state, data, chat=True)
    if not plan:
        return None

    def commit(locked, request_id, submitted_at):
        owner = get_object_or_404(ConversationProject.objects.select_for_update(), pk=project.pk, user=locked.user)
        if locked.project_id != owner.pk:
            raise LearningConflict('项目已变化，请重新进入。')
        return commit_teaching(owner, state, teaching_state(owner, build_id), data, plan, request_id, submitted_at, locked)

    return teaching_content(plan[2]), commit
