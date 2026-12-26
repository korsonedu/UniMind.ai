"""Check the visible lesson separately from the teaching decision and the student's record."""
import json
from time import monotonic

from ai_engine.config import chat_input_budget, chat_tokens
from ai_engine.service import AICallError, AIEngine
from ai_assistant.services.state.project_state import LearningConflict
from ai_assistant.services.state.ulp import sources_current, teaching_state
from .ulp_arithmetic import arithmetic_evidence, calculation, matches_answer
from .ulr_history import fit_history
from .ulr_structured import InvalidStructuredOutput, StructuredProviderFailure
from .workbench_grounding import workbench_prompt


_EDITS = {'type': 'array', 'maxItems': 6, 'items': {
    'type': 'object', 'additionalProperties': False, 'required': ['before', 'after'],
    'properties': {'before': {'type': 'string', 'minLength': 1}, 'after': {'type': 'string'}},
}}


def _apply_edits(draft, edits):
    # Locate every span against the original, never against another replacement.
    spans = []
    for edit in edits:
        before = edit['before']
        start = draft.find(before)
        if not before.strip() or start < 0 or draft.find(before, start + 1) >= 0:
            return None
        spans.append((start, start + len(before), edit['after']))
    limit = len(draft)
    for start, end, replacement in sorted(spans, reverse=True):
        if end > limit:
            return None
        draft = draft[:start] + replacement + draft[end:]
        limit = start
    return draft if draft.strip() else None


def _visible_text(turn):
    return '\n'.join(filter(None, (turn.get('message'), turn.get('prompt'))))


def review_explanation(project, state, context, proposal):
    explanation = proposal['module'] in ('explain', 'contrast', 'feedback') and not proposal['prompt']
    assessment = context.get('request') == 'reply' and proposal['result'] != 'unobserved'
    if not explanation and not assessment:
        return proposal

    block = state['blocks'][proposal['block']]
    problem = matches = None
    if (proposal.get('arithmetic_mode') == 'exact_base10' and not context['pending_task'] and not context.get('project_dialogue')
            and not block['source'] and proposal['result'] == 'unobserved' and proposal['block'] == context['current']):
        problem = calculation(context['student'])
        matches = matches_answer(problem, proposal['message'])
        if matches:
            return {**proposal, 'content_check': 'calculated'}

    # Reauthorize before the second model request. Never send answer keys or planning history.
    current = teaching_state(project, state['unit'].split(':')[1])
    if (current['unit'] != state['unit'] or current['revision'] != state['revision']
            or proposal['block'] not in current['blocks']
            or not sources_current(state['used_sources'], current)):
        raise LearningConflict('教学资料或对话已变化，请重新载入。')
    packet = dict(topic=block['title'], student=context['student'], draft=proposal['message'])
    if proposal['prompt']:
        # The next exercise is context only. Edits apply to feedback on the previous attempt.
        packet['next_prompt'] = proposal['prompt']
    if problem:
        packet['exact_arithmetic'] = arithmetic_evidence(problem[1])
    recent = context.get('recent', [])
    previous = recent[-1]['teacher'] if recent else {}
    if previous.get('block') == context['current']:
        packet['previous'] = _visible_text(previous)
    pending = _visible_text(context['pending_task'] or {})
    if pending and pending != packet.get('previous'):
        packet['pending_task'] = pending
    earlier = []
    for index, row in enumerate(reversed(recent)):
        if row['teacher'].get('block', context['current']) != context['current']:
            break
        if index and row['teacher']:
            earlier.append(dict(role='assistant', content=_visible_text(row['teacher'])))
        if row.get('student'):
            earlier.append(dict(role='user', content=row['student']))
        if row.get('student_omitted'):
            break
    if earlier:
        # An opening example can precede the first student message.
        earlier.reverse()
        packet['earlier'] = earlier if chat_tokens(earlier) <= 2048 else fit_history(earlier, 2048)
    if context.get('project_dialogue'):
        packet['project_dialogue'] = fit_history(context['project_dialogue'], 2048)
    if block['source']:
        packet['source'] = block['source']['quote']
    original = state['blocks'][context['current']]
    if original['source'] and original['source'] != block['source']:
        packet['current_task'] = dict(topic=original['title'], source=original['source']['quote'])
    fields = {'edits': _EDITS, 'discard_assessment': {'type': 'boolean'}}
    required = ['edits']
    if proposal['result'] != 'unobserved':
        packet['assessment'] = {k: proposal[k] for k in ('result', 'focus', 'evidence_quote')}
        required.append('discard_assessment')

    operation = 'assistant.chat.planner.ulp'
    schema = dict(type='object', properties=fields, required=required, additionalProperties=False)
    messages = [dict(role='system', content=workbench_prompt('ulp_review.txt')),
                dict(role='user', content=json.dumps(packet, ensure_ascii=False))]
    tool = AIEngine._tool_def('review_explanation', 'Submit the structured output', schema)
    unchecked = {**proposal, 'content_check': 'unchecked', 'result': 'unobserved'}
    calculated = f'按十进制四则运算，结果为 {problem[1]}。' if problem else None
    if matches is False:
        unchecked['message'] = calculated
    if chat_tokens([messages, [tool]]) > chat_input_budget(operation, 1700):
        return unchecked
    try:
        check = AIEngine.structured_output(messages=messages, schema=schema, tool_name='review_explanation',
            operation=operation, temperature=0, max_tokens=1700, deadline=monotonic() + 12, raise_on_error=True)
    except (AICallError, StructuredProviderFailure, InvalidStructuredOutput):
        return unchecked

    message = _apply_edits(proposal['message'], check['edits'])
    if message is None:
        return {**unchecked, 'message': '这段解释有一处我还无法核实，暂时不能给出可靠结论。',
                'content_check': 'conflict', 'task_relation': 'aside', 'block': context['current'], 'aid': 'none',
                'module': 'feedback', 'prompt': '', 'variation': ''}
    # A second model can agree with a wrong result or introduce a new arithmetic error.
    if problem and matches_answer(problem, message) is False:
        message = calculated
    corrected = message != proposal['message']
    result = {**proposal, 'message': message, 'content_check': 'corrected' if corrected else 'passed'}
    if check.get('discard_assessment') or corrected:
        result['result'] = 'unobserved'
    return result
