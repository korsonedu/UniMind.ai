"""One model-generated teaching action, constrained to the active graph."""
import json
from uuid import uuid4

from jsonschema import Draft202012Validator
from rest_framework.exceptions import APIException
from django.shortcuts import get_object_or_404

from ai_assistant.models import AIChatMessage, Conversation, ConversationProject, Bot
from ai_assistant.services.decision.ulp import POLICY, last_teaching_turn, observation, schedule_review, teach, teaching_context
from ai_assistant.services.facts.ulp import write_event
from ai_assistant.services.state.ulp import block_evidence, teaching_events, teaching_history, teaching_state, visible_teaching_event
from ai_assistant.services.state.project_state import LearningConflict

from ai_engine.config import chat_input_budget, chat_tokens, model_provider_configured
from ai_engine.service import AICallError, AIEngine
from ai_assistant.services.dsh_runtime import DshUnavailable
from .ulp_arithmetic import calculation
from .ulp_review import review_explanation
from .ulr_structured import InvalidStructuredOutput, StructuredProviderFailure
from .workbench_grounding import workbench_prompt


class TeachingUnavailable(APIException):
    status_code = 503
    default_detail = '小宇本轮未能生成有效讲解，学习记录没有改变，请重试。'


_WORK_ITEM = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'action': {'type': 'string', 'minLength': 1, 'maxLength': 60},
        'quote': {'type': 'string', 'minLength': 1, 'maxLength': 120},
        'result': {'enum': ['progress', 'gap', 'unclear'], 'type': 'string'},
        'basis': {'enum': ['attempt', 'guided', 'provided', 'unknown'], 'type': 'string'},
        'help_quote': {'type': 'string', 'maxLength': 120},
    },
    'required': ['action', 'quote', 'result', 'basis', 'help_quote'],
}

_WORK = {'type': 'array', 'maxItems': 4, 'items': _WORK_ITEM}
_WORK_VALIDATOR = Draft202012Validator(_WORK)


def _normalize_turn(result, context):
    if not isinstance(result, dict):
        return result
    # A standalone explanation has no next exercise or feedback schedule.
    if result.get('module') in ('explain', 'contrast', 'feedback') and result.get('prompt') == '':
        result.update(feedback='end', criterion='', retention_goal='', bridge_id=0, variation='')
    # Keep the reply if the optional attribution cannot be verified.
    if 'work' not in result:
        return result
    work = result['work']
    if not _WORK_VALIDATOR.is_valid(work):
        result.pop('work')
        result['result'] = 'unobserved'
        return result
    if not work:
        return result
    teachers = [context.get('pending_task') or {}] + [r['teacher'] for r in context.get('recent', [])]
    for part in work:
        quote, help_quote = part['quote'].strip(), part['help_quote'].strip()
        if not quote or quote not in context.get('student', '') or not part['action'].strip():
            result.pop('work')
            result['result'] = 'unobserved'
            break
        if help_quote and not any(help_quote in t.get(k, '') for t in teachers for k in ('message', 'prompt')):
            part.update(basis='unknown', help_quote='')
        elif bool(help_quote) != (part['basis'] in ('provided', 'guided')):
            part['basis'] = 'unknown'
    return result


def propose_turn(context, *, history=(), used=None, review_refs=None, previous_check=None):
    operation = 'assistant.chat.planner.ulp'
    if not model_provider_configured(operation):
        raise TeachingUnavailable('当前服务未配置教学模型。')
    fields = {}
    if context['request'] == 'reply':
        if not context.get('pending_task') and not context.get('project_dialogue') and calculation(context.get('student', '')):
            fields['arithmetic_mode'] = {'type': 'string', 'enum': ['exact_base10', 'rounded', 'other_or_unsure']}
        fields['followup'] = {
            'type': 'string', 'enum': ['none', 'requested', 'agreed', 'clarify'],
            'description': '新任务的依据。仅求讲解、作答或复述填 none。学生要求练习或继续填 requested，已约定连续练习填 agreed，缺少必要信息无法解答才填 clarify。',
        }
    if context.get('pending_task'):
        fields['task_relation'] = {'type': 'string', 'enum': ['answer', 'help', 'solution', 'aside', 'leave']}
        if context['pending_task'].get('module') == 'verify':
            fields['criterion_status'] = {
                'type': 'string', 'enum': ['valid', 'invalid', 'unchecked'],
                'description': '作答时先独立核对旧题。题面足以推出旧 criterion 填 valid，学生使用等价解法不影响核对。缺关键条件或参考答案错误填 invalid。未核对填 unchecked。',
            }
    fields.update({
        'result': {'type': 'string', 'enum': ['gap', 'progress', 'unclear', 'unobserved'],
                   'description': '只按可见题面要求判定。未指定方法时接受等价论证。要求理由却仅排除个别其他答案用 unclear。'},
        'focus': {'type': 'string', 'maxLength': 200,
                  'description': '有作答写表现。仅求补讲时写「已知…；未知…」，区分题设给出的事实和不能推断的细节。其余留空。'},
        'evidence_quote': {'type': 'string', 'maxLength': 240},
        'block': {'type': 'integer', 'enum': [b['id'] for b in context['candidates']]},
        'module': {'type': 'string', 'enum': context['allowed']},
        'message': {'type': 'string', 'minLength': 1,
                    'description': '从已知事实直接推到学生缺的一步，保留原话中限定数量和范围的词。示意假设需明说。可用简短对照展示差别，不给原句中的单个词硬套含义。'},
        'prompt': {'type': 'string'},
        'aid': {'type': 'string', 'enum': ['none', 'clue', 'partial', 'demo']},
        'feedback': {'type': 'string', 'enum': ['step', 'after', 'end']},
        'criterion': {'type': 'string', 'maxLength': 160},
        'retention_goal': {'type': 'string', 'maxLength': 200},
        'bridge_id': {'type': 'integer', 'enum': [0] + [b['id'] for b in context['bridges']]},
        'variation': {'type': 'string', 'maxLength': 150},
    })
    schema = {'type': 'object', 'properties': fields, 'required': list(fields), 'additionalProperties': False}
    prompt = workbench_prompt('ulp_teach.txt')
    # Reserve the current request, grading contract and intervening project dialogue before older lessons.
    prior = context.get('last_observation')
    if prior and prior.get('work'):
        context['last_observation'] = {**prior, 'work': [
            {k: part[k] for k in ('action', 'result', 'basis')} for part in prior['work']]}
    dialogue = context.pop('project_dialogue', [])
    optional_review = context['recheck'] if context['request'] == 'reply' else None
    if optional_review:
        context['recheck'] = None

    def messages():
        return [{'role': 'system', 'content': prompt},
                {'role': 'user', 'content': json.dumps(context, ensure_ascii=False)}]

    tool = AIEngine._tool_def('teach_one_step', 'Submit the structured output', schema)
    remaining = chat_input_budget(operation, 2400) - chat_tokens([messages(), [tool]]) - 64
    if remaining <= 0:
        raise TeachingUnavailable('当前问题和教学材料超过模型可用范围，请缩短本次输入。')
    if dialogue:
        from .ulr_history import fit_history
        context['project_dialogue'] = fit_history(
            dialogue, remaining, measure=lambda row: chat_tokens(json.dumps(row, ensure_ascii=False)))
        remaining -= chat_tokens(json.dumps(context['project_dialogue'], ensure_ascii=False))
    recent = []
    for row in history:
        teacher = {} if row.get('withheld') else row['turn']
        item = {'student': row['text'], 'request': row['intent'],
                'teacher': {k: teacher[k] for k in ('block', 'module', 'message', 'prompt', 'aid', 'feedback') if k in teacher}}
        cost = chat_tokens(json.dumps(item, ensure_ascii=False)) + 2
        # A long pasted document can overflow even when the explanation the student refers to fits.
        if cost > remaining and row['text'] and teacher.get('message'):
            item = {'student_omitted': True, 'teacher': item['teacher']}
            cost = chat_tokens(json.dumps(item, ensure_ascii=False)) + 2
        # Preserve the newest complete exchange before adding an older assessment.
        if not recent and previous_check:
            obs = previous_check['observation']
            extra = {'previous_check': {k: obs[k] for k in ('result', 'focus', 'quote') if k in obs}}
            size = chat_tokens(json.dumps(extra, ensure_ascii=False))
            reserved = cost if cost <= remaining else 0
            if size <= remaining - reserved:
                context.update(extra)
                remaining -= size
                used.update(previous_check['source_refs'])
        if cost > remaining:
            break
        remaining -= cost
        used.update(row.get('source_refs', {}))
        recent.append(item)
        if item.get('student_omitted'):
            break
    context['recent'] = recent[::-1]

    # Do not evict the student's task or dialogue to fit an optional review.
    if optional_review:
        relation = {
            'type': 'string', 'enum': ['same_skill', 'different_skill', 'no_practice'],
            'description': '只比较新题和 recheck 的核心判断。换情境、数字或正确答案仍可考同一能力。同章节不等于同能力。',
        }
        extra = [json.dumps(optional_review, ensure_ascii=False), {'practice_relation': relation}, 'practice_relation']
        if chat_tokens(extra) <= remaining:
            remaining -= chat_tokens(extra)
            context['recheck'] = optional_review
            fields['practice_relation'] = relation
            schema['required'].append('practice_relation')

    if context['request'] == 'reply' and context.get('student') and chat_tokens({'work': _WORK}) <= remaining:
        fields['work'] = _WORK

    if context['recheck'] and review_refs:
        used.update(review_refs)

    used_text = False

    def text_reply(text):
        nonlocal used_text
        # Dialogue alone cannot change blocks, certify an attempt or schedule a review.
        reply = dict(block=context['current'], module='feedback', message=text, prompt='', result='unobserved',
                     focus='', aid='none', feedback='end', criterion='', retention_goal='', evidence_quote='',
                     bridge_id=0, variation='')
        if 'arithmetic_mode' in fields:
            reply['arithmetic_mode'] = 'other_or_unsure'
        if 'followup' in fields:
            reply['followup'] = 'none'
        if context.get('pending_task'):
            reply['task_relation'] = 'aside'
            used_text = True
        if 'criterion_status' in fields:
            reply['criterion_status'] = 'unchecked'
        if 'practice_relation' in fields:
            reply['practice_relation'] = 'no_practice'
        return reply

    try:
        result = AIEngine.structured_output(
            messages=messages(), schema=schema, tool_name='teach_one_step', operation=operation,
            normalize_result=lambda data: _normalize_turn(data, context),
            text_result=text_reply if 'feedback' in context['allowed'] else None,
            max_tokens=2400, temperature=0.3, raise_on_error=True)
    except (AICallError, DshUnavailable, InvalidStructuredOutput, StructuredProviderFailure) as exc:
        raise TeachingUnavailable() from exc
    if not Draft202012Validator(schema).is_valid(result) or not result['message'].strip():
        raise TeachingUnavailable()
    if used_text:
        result['interrupted'] = True
    if result['module'] == 'agent':
        return result
    if result['module'] in ('pause', 'resume'):
        return {**result, 'task_relation': 'aside', 'block': context['current'], 'prompt': '', 'aid': 'none', 'variation': '',
                'result': 'unobserved', 'focus': '', 'evidence_quote': ''}
    needs_prompt = result['module'] in ('diagnose', 'produce', 'verify', 'consolidate')
    if result.get('followup') == 'none' and (result['prompt'].strip() or needs_prompt):
        result = {**result, 'module': 'feedback', 'block': context['current'], 'prompt': '', 'variation': ''}
    elif context['request'] == 'show':
        result = {**result, 'prompt': ''}
    elif needs_prompt and not result['prompt'].strip():
        raise TeachingUnavailable()
    if result['result'] != 'unobserved' and not result['focus'].strip():
        result['result'] = 'unobserved'
    if result['module'] == 'verify':
        seen = {row['teacher'].get('prompt', '').strip() for row in context.get('recent', [])}
        if context.get('pending_task'):
            seen.add(context['pending_task']['prompt'].strip())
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
    anchor = event.content.get('source_anchor')
    return {'unit': event.content['unit'], 'revision': event.pk, 'block': turn['block'],
            **({'source': anchor} if anchor and turn['module'] != 'verify' else {}),
            'title': turn['title'], 'module': turn['module'], 'transfer_title': turn.get('transfer_title')}


def teaching_sources(event):
    versions = {source: stamp for source, stamp, _ in event.content.get('source_refs', {}).values()}
    return {'workbench_project': event.project_id, 'workbench_sources': versions} if versions else {}


def connect_history(project, state, bot_id):
    """Called with the project locked. Import unlinked pilot turns once, in their original order."""
    bot = get_object_or_404(Bot, pk=bot_id, is_xiaoyu=True, is_active=True)
    rows = teaching_events(project, state['unit'])
    linked = rows.filter(message__isnull=False).last()
    if linked:
        chat = get_object_or_404(Conversation, user=project.user, project=project,
                                 conversation_id=linked.message.conversation_id, bot=bot)
    else:
        chat = Conversation.objects.create(user=project.user, project=project, bot=bot,
            conversation_id=uuid4(), title=('小宇带学 · ' + project.name)[:120])
    for event in rows.filter(message__isnull=True).exclude(content__has_key='conversation_id'):
        data = visible_teaching_event(event.content, state)
        question = data['text'] or {'show': '做给我看', 'try': '我自己试试'}.get(data['intent'])
        if question:
            AIChatMessage.objects.create(user=project.user, bot=bot, conversation_id=chat.conversation_id,
                                         role='user', content=question)
        answer = AIChatMessage.objects.create(user=project.user, bot=bot, conversation_id=chat.conversation_id,
            role='assistant', content=teaching_content(data['turn']), metadata={'ulp': teaching_marker(event),
                'ulr_context_sources': teaching_sources(event)})
        event.message = answer
        event.content['conversation_id'] = str(chat.conversation_id)
        event.save(update_fields=['message', 'content'])
    if not linked or linked.pk != rows.last().pk:
        chat.save(update_fields=['updated_at'])
    return str(chat.conversation_id)


def plan_teaching(project, state, data, *, chat=False):
    evidence = block_evidence(project, state, data['block'])
    context = teaching_context(state, data['block'], data['intent'], data['text'], evidence.get('observation'))
    ids = {str(item['id']) for item in context['candidates']}
    used = {k: v for k, v in state['source_refs'].items() if k in ids}
    used.update(evidence.get('source_refs', {}))
    if state['history']:
        used.update(state['history'][-1].get('source_refs', {}))
    state['used_sources'] = used
    if 'project_dialogue' in state:
        context['project_dialogue'] = state['project_dialogue']
    if chat and data['intent'] == 'reply':
        context['allowed'].append('agent')
    # Both model calls use the same fitted exchanges, separate from the business state.
    model_context = dict(context)
    proposal = propose_turn(model_context, history=teaching_history(project, state), used=used,
                            previous_check=evidence.get('previous_check'),
                            review_refs=state['reviews'].get(data['block'], {}).get('source_refs'))
    if proposal['module'] == 'agent':
        return None
    proposal = review_explanation(project, state, model_context, proposal)
    return context, proposal, teach(state, proposal, context)


def commit_teaching(project, state, current, data, plan, request_id, submitted_at, conversation=None):
    context, proposal, turn = plan
    if state['unit'] != current['unit'] or state['revision'] != current['revision']:
        raise LearningConflict('图谱或对话已更新，请重新载入。')
    if state['used_sources']:
        from .workbench_grounding import current_workbench_source_versions
        versions = {source: stamp for source, stamp, _ in state['used_sources'].values()}
        if current_workbench_source_versions(project.user, project.pk, versions, lock=True, selected_only=True) != versions:
            raise LearningConflict('教学资料已变化，请重新载入。')
    if any(current['source_refs'].get(key) != ref for key, ref in state['used_sources'].items()):
        raise LearningConflict('教学资料已变化，请重新载入。')
    for i in {data['block'], turn['block'], proposal['block']}:
        if i not in current['blocks'] or any(current['blocks'][i][k] != state['blocks'][i][k]
                for k in ('source', 'question', 'points', 'status')):
            raise LearningConflict('学习依据发生变化，请重新载入。')
    if turn.get('bridge_id') and current['bridges'].get(turn['bridge_id']) != state['bridges'][turn['bridge_id']]:
        raise LearningConflict('知识关联已更新，请重新载入。')
    intent, text = data['intent'], data['text']
    evidence = observation(current, intent, proposal, text)
    interrupted = ('project_dialogue' in state or proposal.get('interrupted')
                   or bool(state['history'] and state['history'][-1].get('interrupted')))
    if evidence and evidence['condition'] == 'no_in_app_hint' and project.learning_events.filter(
            pk=data['revision'], message__metadata__revisited=True).exists():
        evidence.update(condition='assisted', checked=False)
    if interrupted and evidence and evidence['condition'] == 'no_in_app_hint':
        evidence.update(condition='unknown', checked=False)
    review = schedule_review(current, project.user_id, evidence, submitted_at)
    relation = proposal.get('task_relation')
    held = None
    if (context['pending_task'] and proposal.get('criterion_status') != 'invalid'
            and relation in ('aside', 'help') and not turn['prompt']):
        held = last_teaching_turn(current)
        aid = 'clue' if relation == 'help' and turn['aid'] == 'none' else turn['aid']
        levels = ('none', 'clue', 'partial', 'demo')
        held = {**held, 'aid': max(held['aid'], aid, key=levels.index)}
    return write_event(project, 'ulp_activity', {**data, 'action': 'teach',
        'version_id': current['version'], 'policy_version': POLICY, 'turn': turn,
        'observation': evidence, 'review': review,
        'submitted_at': submitted_at.isoformat(),
        **({'content_check': proposal['content_check']} if 'content_check' in proposal else {}),
        'task_relation': relation, 'source_refs': state['used_sources'],
        'source_anchor': current.get('source_anchors', {}).get(turn['block'])
        if str(turn['block']) in state['used_sources'] else None,
        **({'criterion_status': proposal['criterion_status']} if 'criterion_status' in proposal else {}),
        **({'paused_task': held} if held else {}),
        **({'interrupted': True} if interrupted and (held or proposal['module'] == 'resume') else {}),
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
        recent = scoped_history(conversation.user, current, include_workbench=True)
        state['project_dialogue'] = native_history_messages([
            row for row in recent if row[0]['pk'] > event.message_id and not any(row[1:]) and not row[0].get('workbench_sources') and not row[0].get('note_versions')])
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
