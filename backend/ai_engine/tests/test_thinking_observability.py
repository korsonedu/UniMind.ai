import json
import logging
import time
from unittest.mock import MagicMock, patch

from ai_engine.observability import model_token_counts
from ai_engine.service import AIEngine


def test_model_token_counts_extracts_reasoning_tokens_from_details():
    usage = {
        'prompt_tokens': 120,
        'completion_tokens': 450,
        'completion_tokens_details': {'reasoning_tokens': 300},
    }
    counts = model_token_counts(usage)
    assert counts['prompt_tokens'] == 120
    assert counts['completion_tokens'] == 450
    assert counts['reasoning_tokens'] == 300


def test_model_token_counts_extracts_reasoning_tokens_fallback_and_ignores_invalid():
    assert model_token_counts({'prompt_tokens': 10, 'completion_tokens': 20, 'reasoning_tokens': 15}) == {
        'prompt_tokens': 10,
        'completion_tokens': 20,
        'reasoning_tokens': 15,
    }
    assert 'reasoning_tokens' not in model_token_counts({
        'completion_tokens_details': {'reasoning_tokens': -5},
        'reasoning_tokens': True,
    })
    assert model_token_counts({
        'completion_tokens_details': None,
        'reasoning_tokens': 0,
    }) == {'reasoning_tokens': 0}


def test_read_provider_stream_invokes_on_reasoning_once_without_leaking_reasoning():
    chunks = [
        b'data: ' + json.dumps({
            'model': 'deepseek-reasoner',
            'choices': [{'delta': {'reasoning_content': 'step 1'}}],
        }).encode(),
        b'data: ' + json.dumps({
            'choices': [{'delta': {'reasoning_content': ' step 2'}}],
        }).encode(),
        b'data: ' + json.dumps({
            'choices': [{'delta': {'content': 'final '}}],
        }).encode(),
        b'data: ' + json.dumps({
            'choices': [{'delta': {'content': 'answer'}, 'finish_reason': 'stop'}],
            'usage': {
                'prompt_tokens': 50,
                'completion_tokens': 30,
                'completion_tokens_details': {'reasoning_tokens': 20},
            },
        }).encode(),
        b'data: [DONE]',
    ]
    response = MagicMock()
    response.iter_lines.return_value = iter(chunks)

    emitted_text = []
    reasoning_calls = []

    payload = AIEngine._read_provider_stream(
        response,
        on_text=emitted_text.append,
        deadline=time.monotonic() + 10,
        on_reasoning=lambda: reasoning_calls.append('reasoning'),
    )

    assert reasoning_calls == ['reasoning']
    assert ''.join(emitted_text) == 'final answer'
    assert 'step 1' not in ''.join(emitted_text)
    assert payload['choices'][0]['message']['reasoning_content'] == 'step 1 step 2'
    assert payload['choices'][0]['finish_reason'] == 'stop'
    assert payload['usage']['completion_tokens_details']['reasoning_tokens'] == 20


def test_call_provider_logs_finish_reason_and_truncated_on_length(caplog):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        'model': 'deepseek-chat',
        'choices': [{'finish_reason': 'length', 'message': {'content': 'partial'}}],
        'usage': {
            'prompt_tokens': 100,
            'completion_tokens': 4096,
            'completion_tokens_details': {'reasoning_tokens': 2048},
        },
    }

    with patch('ai_engine.service._session.post', return_value=mock_resp), \
         patch('ai_engine.service.get_model_for_task', return_value={
             'model': 'deepseek-chat',
             'api_key': 'test-key',
             'base_url': 'https://api.deepseek.com/v1/chat/completions',
             'thinking': 'high',
         }), \
         patch('ai_engine.circuit_breaker.AICircuitBreaker.check'), \
         patch('ai_engine.circuit_breaker.AICircuitBreaker.record_success'), \
         patch('ai_engine.service.record_ai_operation') as mock_record, \
         caplog.at_level(logging.WARNING, logger='ai_engine.service'):
        payload = AIEngine.call_provider(
            messages=[{'role': 'user', 'content': 'hi'}],
            operation='assistant.chat.planner.learning',
            max_tokens=4096,
            max_retries=0,
        )

    assert payload['choices'][0]['finish_reason'] == 'length'
    mock_record.assert_called_once()
    metadata = mock_record.call_args.kwargs['metadata']
    assert metadata['finish_reason'] == 'length'
    assert metadata['truncated'] is True
    assert metadata['reasoning_tokens'] == 2048
    assert any('截断' in rec.message for rec in caplog.records)


def test_call_provider_does_not_mark_truncated_on_stop():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {
        'model': 'deepseek-chat',
        'choices': [{'finish_reason': 'stop', 'message': {'content': 'done'}}],
        'usage': {'prompt_tokens': 10, 'completion_tokens': 5},
    }

    with patch('ai_engine.service._session.post', return_value=mock_resp), \
         patch('ai_engine.service.get_model_for_task', return_value={
             'model': 'deepseek-chat',
             'api_key': 'test-key',
             'base_url': 'https://api.deepseek.com/v1/chat/completions',
             'thinking': None,
         }), \
         patch('ai_engine.circuit_breaker.AICircuitBreaker.check'), \
         patch('ai_engine.circuit_breaker.AICircuitBreaker.record_success'), \
         patch('ai_engine.service.record_ai_operation') as mock_record:
        AIEngine.call_provider(
            messages=[{'role': 'user', 'content': 'hi'}],
            operation='assistant.title',
            max_tokens=256,
            max_retries=0,
        )

    metadata = mock_record.call_args.kwargs['metadata']
    assert metadata['finish_reason'] == 'stop'
    assert 'truncated' not in metadata
