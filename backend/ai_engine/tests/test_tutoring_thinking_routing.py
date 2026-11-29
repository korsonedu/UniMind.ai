import json
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from ai_engine.config import FALLBACK_FAST, get_model_for_task, get_vision_model_for_task
from ai_engine.service import AIEngine


PLANNER = 'assistant.chat.planner'


@pytest.mark.parametrize('operation', [PLANNER, f'{PLANNER}.learning', f'{PLANNER}.prototype'])
def test_tutoring_thinking_is_enabled_for_text_and_vision(monkeypatch, operation):
    monkeypatch.delenv('AI_CHAT_THINKING', raising=False)
    monkeypatch.delenv('AI_VISION_THINKING', raising=False)
    assert get_model_for_task(operation)['thinking'] == 'high'
    assert get_vision_model_for_task(operation)['thinking'] == 'high'


@pytest.mark.parametrize('operation', [f'{PLANNER}.workbench_overview', f'{PLANNER}.workbench.qbank_extract',
                                       f'{PLANNER}.studio.notes', f'{PLANNER}.rsi_shadow'])
def test_non_tutoring_planner_operations_keep_thinking_off(monkeypatch, operation):
    monkeypatch.setenv('AI_CHAT_THINKING', 'true')
    monkeypatch.setenv('AI_VISION_THINKING', 'true')
    assert get_model_for_task(operation)['thinking'] is None
    assert get_vision_model_for_task(operation)['thinking'] is None


@pytest.mark.parametrize('switch', ['false', '0'])
def test_vision_override_and_chat_opt_out_preserve_other_routes(monkeypatch, switch):
    monkeypatch.delenv('AI_CHAT_THINKING', raising=False)
    monkeypatch.delenv('AI_MODEL_VISION', raising=False)
    monkeypatch.setenv('AI_VISION_THINKING', switch)
    assert get_model_for_task(PLANNER)['thinking'] == 'high'
    assert get_vision_model_for_task(PLANNER)['thinking'] is None

    monkeypatch.setenv('AI_CHAT_THINKING', switch)
    monkeypatch.setenv('AI_VISION_THINKING', 'true')
    assert get_model_for_task(PLANNER)['thinking'] is None
    assert get_vision_model_for_task(PLANNER)['thinking'] is None
    assert get_model_for_task('pipeline.reviewer')['thinking'] == 'high'
    assert get_vision_model_for_task('pipeline.reviewer')['thinking'] == 'high'
    assert get_vision_model_for_task('quizzes.grade')['model'] == FALLBACK_FAST
    assert get_vision_model_for_task('quizzes.grade')['thinking'] is None


@pytest.mark.parametrize('preserve_choice', [False, True])
def test_required_tool_disables_thinking_without_mutating_history(preserve_choice):
    config = {'model': FALLBACK_FAST, 'thinking': 'high'}
    tools = [AIEngine._tool_def('lookup', 'Lookup', {'type': 'object'})]
    messages = [{'role': 'assistant', 'content': None, 'reasoning_content': '内部核验'}]

    required = AIEngine._build_body(config, messages, 0.7, 1024, tools, 'required',
                                    _preserve_tool_choice=preserve_choice)
    assert required['tool_choice'] == 'required'
    assert required['thinking'] == {'type': 'disabled'}
    assert required['tools'] == tools
    assert required['messages'] == [{'role': 'assistant', 'content': None}]

    automatic = AIEngine._build_body(config, messages, 0.7, 1024, tools, 'auto')
    assert automatic['thinking'] == {'type': 'enabled'}
    assert automatic['messages'][0]['reasoning_content'] == '内部核验'


@pytest.mark.parametrize('runtime', ['ulr', 'legacy'])
def test_structured_output_preserves_required_submission(monkeypatch, settings, runtime):
    settings.UNIMIND_LEARNING_RUNTIME = runtime
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('AI_CHAT_THINKING', 'true')
    response = MagicMock(status_code=200)
    response.json.return_value = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [
        {'id': 'submission', 'type': 'function', 'function': {'name': 'output', 'arguments': '{"checked": true}'}},
    ]}}]}
    post = MagicMock(return_value=response)
    monkeypatch.setattr('ai_engine.service._session.post', post)

    schema = {'type': 'object', 'properties': {'checked': {'type': 'boolean'}}, 'required': ['checked']}
    assert AIEngine.structured_output([{'role': 'user', 'content': '核验这一步。'}], schema,
                                      operation=PLANNER, raise_on_error=True) == {'checked': True}
    body = post.call_args.kwargs['json']
    assert body['tool_choice'] == 'required' and body['thinking'] == {'type': 'disabled'}
    assert 'stream' not in body


def stream_response(deltas, finish, *, decode_unicode=False):
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    choices = [{'delta': delta, 'finish_reason': None} for delta in deltas]
    choices.append({'delta': {}, 'finish_reason': finish})
    lines = [f'data: {json.dumps({"choices": [choice]})}' for choice in choices] + ['data: [DONE]']
    response.iter_lines.return_value = iter(lines if decode_unicode else [line.encode() for line in lines])
    return response


def test_legacy_stream_with_thinking_off_sends_clean_history(monkeypatch, settings):
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('AI_CHAT_THINKING', 'false')
    post = MagicMock(return_value=stream_response([{'reasoning_content': '内部核验'}, {'content': '答复'}],
                                                  'stop', decode_unicode=True))
    monkeypatch.setattr('ai_engine.service._session.post', post)

    messages = [{'role': 'assistant', 'content': '旧答复', 'reasoning_content': '旧推理'}]
    assert list(AIEngine.call_ai_stream(messages, operation=PLANNER, max_retries=0)) == ['答复']
    body = post.call_args.kwargs['json']
    assert body['thinking'] == {'type': 'disabled'}
    assert 'reasoning_content' not in body['messages'][0]


def test_legacy_tool_stream_does_not_show_reasoning_only_final_reply(monkeypatch, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setattr(AIEngine, 'call_ai', lambda **kwargs: {
        'choices': [{'finish_reason': 'length', 'message': {'content': None, 'reasoning_content': '内部核验'}}],
    })
    emit = MagicMock()

    reply = AIEngine.call_ai_with_streaming_tools([], [], None, on_step=emit, operation=PLANNER, max_tool_rounds=0)
    assert reply['content'] == ''
    emit.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize('has_image,thinking,turn_budget,initial_timeout', [
    (False, True, 90, 45),
    (True, True, 90, 45),
    (True, False, 90, 45),
    (False, False, 60, 20),
])
def test_tutoring_round_trip_keeps_reasoning_private_and_caps_request_timeout(
        monkeypatch, settings, user, has_image, thinking, turn_budget, initial_timeout):
    from ai_assistant.models import AIChatMessage, Bot, Conversation
    from ai_assistant.services.runtime import ulr_runtime
    from users.models import CourseStudentStatus

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('AI_CHAT_THINKING', str(thinking).lower())
    monkeypatch.delenv('AI_VISION_THINKING', raising=False)
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    image = 'https://example.invalid/diagram.png'
    question = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
        role='user', content='请解释这个概念。', metadata={'chat_images': [{'url': image}]} if has_image else {})
    claims = {'message_id': question.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    requests, events = [], []
    elapsed = 0
    monkeypatch.setattr(ulr_runtime, 'monotonic', lambda: elapsed)

    def post(url, *, json, timeout, **kwargs):
        nonlocal elapsed
        requests.append((json, timeout))
        if len(requests) == 1:
            elapsed = turn_budget - 7
            return stream_response(([
                {'reasoning_content': '核对条件。'}, {'reasoning_content': '检查单位。'},
            ] if thinking else []) + [
                {'tool_calls': [{'index': 0, 'id': 'find', 'function': {
                    'name': 'find_learning_tools', 'arguments': '{"group":'}}]},
                {'tool_calls': [{'index': 0, 'function': {'arguments': '"resources"}'}}]},
            ], 'tool_calls')
        return stream_response([{'content': '这是核对后的讲解。'}], 'stop')

    monkeypatch.setattr('ai_engine.service._session.post', post)
    content, *_ = ulr_runtime.run_turn(user, question.content, claims, events.append, source=question.pk,
                                       check_active=lambda: None)

    (first, first_timeout), (second, second_timeout) = requests
    assert first_timeout == initial_timeout and second_timeout == 7
    assert first['thinking'] == second['thinking'] == {'type': 'enabled' if thinking else 'disabled'}
    if thinking:
        assert first['max_completion_tokens'] >= 4096
    else:
        assert first['max_completion_tokens'] == 1024
    if has_image:
        assert first['messages'][1]['content'][-1] == {'type': 'image_url', 'image_url': {'url': image}}
    assistant, result = second['messages'][-2:]
    assert assistant['tool_calls'][0]['function']['arguments'] == '{"group":"resources"}'
    assert result['role'] == 'tool' and result['tool_call_id'] == 'find'
    if thinking:
        assert assistant['reasoning_content'] == '核对条件。检查单位。'
    else:
        assert 'reasoning_content' not in assistant
    visible_events = json.dumps(events, ensure_ascii=False)
    assert '核对条件。' not in visible_events and '检查单位。' not in visible_events
    assert content == '这是核对后的讲解。'


def test_api_key_pool_round_robin_and_failover_on_402(monkeypatch):
    from unittest.mock import Mock
    import requests as req
    from ai_engine.circuit_breaker import AICircuitBreaker
    from ai_engine.config import get_model_for_task, ordered_api_keys, reset_api_key_pool_state

    reset_api_key_pool_state()
    AICircuitBreaker._reset_all() if hasattr(AICircuitBreaker, '_reset_all') else None
    monkeypatch.setenv('LLM_API_KEYS', 'sk-key-alpha, sk-key-beta')
    monkeypatch.setenv('LLM_API_KEY', 'sk-key-alpha')

    cfg = get_model_for_task('answer')
    assert cfg['api_keys'] == ('sk-key-alpha', 'sk-key-beta')
    assert ordered_api_keys(cfg['api_keys']) == ['sk-key-alpha', 'sk-key-beta']
    assert ordered_api_keys(cfg['api_keys']) == ['sk-key-beta', 'sk-key-alpha']

    reset_api_key_pool_state()
    seen_auths = []

    def fake_post(url, *, headers, json, timeout, **kwargs):
        auth = headers['Authorization']
        seen_auths.append(auth)
        resp = Mock()
        if auth == 'Bearer sk-key-alpha':
            resp.status_code = 402
            resp.text = '{"error":{"type":"insufficient_balance_error"}}'
            resp.raise_for_status.side_effect = req.HTTPError('402 Payment Required', response=resp)
            return resp
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        resp.json.return_value = {
            'choices': [{'finish_reason': 'stop', 'message': {'content': 'ok-from-beta'}}],
            'usage': {},
        }
        return resp

    monkeypatch.setattr('ai_engine.service._session.post', fake_post)
    monkeypatch.setattr('ai_engine.service.record_ai_operation', Mock())

    res1 = AIEngine.call_provider([{'role': 'user', 'content': 'hi'}], operation='answer', max_retries=0, raise_on_error=True)
    assert res1['choices'][0]['message']['content'] == 'ok-from-beta'
    assert seen_auths == ['Bearer sk-key-alpha', 'Bearer sk-key-beta']

    # Next call should skip cooled-down sk-key-alpha immediately
    seen_auths.clear()
    res2 = AIEngine.call_provider([{'role': 'user', 'content': 'hi2'}], operation='answer', max_retries=0, raise_on_error=True)
    assert res2['choices'][0]['message']['content'] == 'ok-from-beta'
    assert seen_auths == ['Bearer sk-key-beta']
    reset_api_key_pool_state()
