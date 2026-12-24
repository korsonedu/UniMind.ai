from unittest.mock import MagicMock, Mock

import pytest

from ai_engine.config import get_model_for_task, get_model_tier_for_operation
from ai_engine.service import AIEngine


OPERATION = 'quizzes.misconception_diagnosis'
MESSAGES = [{'role': 'user', 'content': '诊断这道题的错因'}]


@pytest.mark.parametrize(('override', 'expected'), [
    (None, 'high'), (' LOW ', 'low'), ('medium', 'medium'), ('max', 'max'), ('invalid', 'high'),
])
def test_misconception_reasoning_effort(monkeypatch, override, expected):
    monkeypatch.delenv('AI_MODEL_MISCONCEPTION_DIAGNOSIS', raising=False)
    monkeypatch.delenv('AI_MODEL_FAST', raising=False)
    if override is None:
        monkeypatch.delenv('AI_MISCONCEPTION_REASONING_EFFORT', raising=False)
    else:
        monkeypatch.setenv('AI_MISCONCEPTION_REASONING_EFFORT', override)

    config = get_model_for_task(OPERATION)
    body = AIEngine._build_body(config, MESSAGES, 0.7, 16384, None, None)

    assert get_model_tier_for_operation(OPERATION) == 'fast'
    assert body['model'] == 'deepseek-flash'
    assert body['thinking'] == {'type': 'enabled'}
    assert body['reasoning_effort'] == expected


def test_misconception_model_override_takes_precedence_over_fast_tier(monkeypatch):
    monkeypatch.setenv('AI_MODEL_MISCONCEPTION_DIAGNOSIS', 'diagnosis-model')
    monkeypatch.setenv('AI_MODEL_FAST', 'fast-model')

    assert get_model_for_task(OPERATION)['model'] == 'diagnosis-model'
    assert get_model_for_task('quizzes.bulk_generate')['thinking'] == 'medium'
    assert get_model_for_task('assistant.title')['thinking'] is None


@pytest.mark.parametrize('thinking', [True, 'enabled'])
def test_existing_truthy_thinking_modes_are_still_enabled(thinking):
    body = AIEngine._build_body({'model': 'test-model', 'thinking': thinking}, MESSAGES, 0.7, 100, None, None)

    assert body['thinking'] == {'type': 'enabled'}
    assert 'reasoning_effort' not in body


def test_disabled_thinking_still_strips_reasoning_from_history():
    messages = [{'role': 'assistant', 'content': '回答', 'reasoning_content': '推理'}]
    config = {'model': 'test-model', 'thinking': False}
    body = AIEngine._build_body(config, messages, 0.7, 100, [{'type': 'function'}], 'required')

    assert body['thinking'] == {'type': 'disabled'}
    assert body['messages'] == [{'role': 'assistant', 'content': '回答'}]
    assert body['tool_choice'] == 'required'
    assert 'reasoning_effort' not in body


@pytest.mark.parametrize(('operation', 'host', 'effort', 'expected'), [
    (OPERATION, 'example.invalid', None, 'low'),
    ('assistant.chat.planner.learning', 'api.deepseek.com', 'none', None),
    ('assistant.chat.planner.learning', 'example.invalid', 'none', 'high'),
    ('assistant.chat.planner.learning', 'api.deepseek.com', None, 'high'),
])
def test_stream_reasoning_policy(monkeypatch, operation, host, effort, expected):
    monkeypatch.setenv('AI_MISCONCEPTION_REASONING_EFFORT', 'low')
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('LLM_BASE_URL', f'https://{host}/chat')
    monkeypatch.setenv('AI_MODEL_CHAT_LEARNING', 'deepseek-flash')
    monkeypatch.setattr('ai_engine.circuit_breaker.AICircuitBreaker.check', Mock())
    monkeypatch.setattr('ai_engine.circuit_breaker.AICircuitBreaker.record_success', Mock())
    monkeypatch.setattr('ai_engine.service.record_ai_operation', Mock())
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.iter_lines.return_value = [
        b'data: {"choices":[{"delta":{"content":"result"},"finish_reason":"stop"}]}',
        b'data: [DONE]',
    ]
    post = Mock(return_value=response)
    monkeypatch.setattr('ai_engine.service._session.post', post)

    chunks = []
    result = AIEngine.call_provider(MESSAGES, operation=operation, on_text=chunks.append, reasoning_effort=effort)
    assert chunks == ['result']
    assert result['choices'][0]['message']['content'] == 'result'
    request_body = post.call_args.kwargs['json']
    assert request_body['stream'] is True
    assert request_body['thinking'] == {'type': 'enabled' if expected else 'disabled'}
    assert request_body.get('reasoning_effort') == expected
