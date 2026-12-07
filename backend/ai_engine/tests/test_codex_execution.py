import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from types import SimpleNamespace
from uuid import UUID

import pytest
import requests

from ai_assistant.services.runtime.ulr_structured import InvalidStructuredOutput, collect_messages
from ai_engine import external_provider
from ai_engine.config import use_user_llm_config
from ai_engine.external_provider import CodexExecutionError, run_codex_execution
from ai_engine.observability import observe_background
from ai_engine.transport import ProviderAttempt, ProviderTimeout


EXECUTIONS = '/v1/executions'
TOKEN = 'synthetic-codex-test-token'
BODY = {'model': 'codex', 'messages': [{'role': 'user', 'content': 'Test payload'}]}
SCHEMA = {'type': 'object', 'required': ['value'], 'properties': {'value': {'type': 'integer'}}}
RESULT = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
    'function': {'name': 'submit', 'arguments': '{"value": 2}'},
}]}}]}


@pytest.fixture
def bridge(settings, monkeypatch):
    settings.DEBUG = True
    settings.IS_PROD = False
    settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
    monkeypatch.setattr(external_provider, '_CODEX_POLL_INTERVAL_SECONDS', 0.02)
    calls = []
    handler = None

    class ExecutionHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.reply()

        def do_POST(self):
            self.reply()

        def reply(self):
            length = int(self.headers.get('Content-Length', '0'))
            payload = json.loads(self.rfile.read(length)) if length else None
            execution_id = self.headers['X-UniMind-Execution-Id']
            calls.append((self.command, self.path, self.headers, payload))
            response = handler(self.command, self.path, execution_id)
            if response is None:
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            status, body = response
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'text/event-stream' if isinstance(body, bytes) else 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(('127.0.0.1', 0), ExecutionHandler) as server:
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()

        def configure(answer):
            nonlocal handler
            handler = answer
            return {'base_url': f'http://127.0.0.1:{server.server_port}/v1/chat/completions',
                    'mode': 'local_codex', 'api_key': TOKEN, 'model': 'codex'}

        def run(answer, *, first_delta=1, hard=2, on_reasoning=None):
            config = configure(answer)
            policy = SimpleNamespace(connect_timeout=0.2, read_idle_timeout=0.3,
                first_delta_timeout=first_delta, stream_stall_timeout=0.3, attempt_hard_timeout=hard)
            attempt = ProviderAttempt(policy, streaming=True)
            result = attempt.run(lambda: run_codex_execution(
                config, headers={'Authorization': f'Bearer {TOKEN}'}, json=BODY, attempt=attempt,
            ), on_reasoning=on_reasoning)
            return result, attempt.trace

        yield SimpleNamespace(run=run, configure=configure, calls=calls)
        server.shutdown()
        thread.join()


def envelope(execution_id, status, **fields):
    return {'execution_id': execution_id, 'status': status, **fields}


def test_execution_polls_one_id_and_records_cli_activity(bridge):
    run, calls = bridge.run, bridge.calls
    reasoning = []

    def answer(method, path, execution_id):
        progress = {'first_cli_event_at': 'observed', 'first_reasoning_at': 'observed'}
        if method == 'POST':
            return 202, envelope(execution_id, 'in_progress')
        if len(calls) < 4:
            return 200, envelope(execution_id, 'in_progress', progress=progress)
        return 200, envelope(execution_id, 'completed', result=RESULT, progress=progress)

    with observe_background('ulr', 'test-worker', build_id=17, block_code='B02', block_attempt_id='block-attempt'):
        payload, trace = run(answer, on_reasoning=lambda: reasoning.append(True))

    assert payload == RESULT
    execution_id = trace['execution_id']
    assert UUID(execution_id).version == 4
    assert [call[:2] for call in calls] == [('POST', EXECUTIONS)] + [('GET', f'{EXECUTIONS}/{execution_id}')] * 3
    assert calls[0][3] == BODY
    headers = calls[0][2]
    assert headers['Authorization'] == f'Bearer {TOKEN}'
    assert headers['X-UniMind-Build-Id'] == '17'
    assert headers['X-UniMind-Block-Code'] == 'B02'
    assert headers['X-UniMind-Attempt-Id'] == 'block-attempt'
    assert 0 < int(headers['X-UniMind-Attempt-Timeout-Ms']) <= 2000
    assert reasoning == [True]
    assert trace['request_started_at'] <= trace['response_headers_at'] <= trace['first_cli_event_at']
    assert trace['first_cli_event_at'] <= trace['first_reasoning_at'] <= trace['completed_at']


def test_lost_submit_reply_queries_original_execution_without_resubmitting(bridge):
    run, calls = bridge.run, bridge.calls

    def answer(method, path, execution_id):
        if method == 'POST':
            return None
        return 200, envelope(execution_id, 'completed', result=RESULT)

    result, trace = run(answer)

    assert result == RESULT
    assert [call[:2] for call in calls] == [('POST', EXECUTIONS), ('GET', f"{EXECUTIONS}/{trace['execution_id']}")]


@pytest.mark.parametrize('after_progress', [False, True])
def test_disconnected_poll_requeries_same_execution_without_cancel_or_resubmit(bridge, after_progress):
    polls = 0

    def answer(method, path, execution_id):
        nonlocal polls
        if method == 'POST':
            assert path == EXECUTIONS
            return 202, envelope(execution_id, 'in_progress')
        polls += 1
        if after_progress and polls == 1:
            return 200, envelope(execution_id, 'in_progress')
        if polls == (2 if after_progress else 1):
            return None
        return 200, envelope(execution_id, 'completed', result=RESULT)

    result, trace = bridge.run(answer)

    assert result == RESULT
    execution_id = trace['execution_id']
    assert [call[:2] for call in bridge.calls] == [
        ('POST', EXECUTIONS), *[('GET', f'{EXECUTIONS}/{execution_id}')] * (3 if after_progress else 2),
    ]


def test_only_explicit_submit_404_selects_legacy_sse(bridge):
    run, calls = bridge.run, bridge.calls
    result, trace = run(lambda *args: (404, {'error': {'code': 'not_found'}}))
    assert result is None
    assert trace['execution_id'] == calls[0][2]['X-UniMind-Execution-Id']
    assert [call[:2] for call in calls] == [('POST', EXECUTIONS)]


def test_missing_result_after_an_ambiguous_submit_cancels_the_known_id(bridge):
    run, calls = bridge.run, bridge.calls

    def answer(method, path, execution_id):
        if path == EXECUTIONS:
            return None
        if path.endswith('/cancel'):
            return 200, envelope(execution_id, 'cancelled')
        return 404, {'error': {'code': 'not_found'}}

    with pytest.raises(requests.ConnectionError):
        run(answer)

    execution_id = calls[0][2]['X-UniMind-Execution-Id']
    assert [call[:2] for call in calls] == [('POST', EXECUTIONS), ('GET', f'{EXECUTIONS}/{execution_id}'),
                                          ('POST', f'{EXECUTIONS}/{execution_id}/cancel')]


@pytest.mark.parametrize(('first_delta', 'hard', 'category'), [
    (0.18, 2, 'thinking_timeout'),
    (1, 0.18, 'attempt_deadline_exceeded'),
])
def test_poll_progress_preserves_deadline_and_cancels_detached_execution(bridge, first_delta, hard, category):
    run, calls = bridge.run, bridge.calls
    cancelled = Event()

    def answer(method, path, execution_id):
        if path.endswith('/cancel'):
            cancelled.set()
            return 200, envelope(execution_id, 'cancelled')
        progress = {'first_cli_event_at': 'observed', 'first_reasoning_at': 'observed'}
        return (202 if method == 'POST' else 200), envelope(execution_id, 'in_progress', progress=progress)

    with pytest.raises(ProviderTimeout) as error:
        run(answer, first_delta=first_delta, hard=hard)

    assert error.value.error_category == category
    assert cancelled.wait(1)
    execution_id = calls[0][2]['X-UniMind-Execution-Id']
    assert calls[-1][:2] == ('POST', f'{EXECUTIONS}/{execution_id}/cancel')
    assert {call[2]['X-UniMind-Execution-Id'] for call in calls} == {execution_id}


@pytest.mark.parametrize(('code', 'status', 'error_type', 'category'), [
    ('invalid_json', 502, CodexExecutionError, 'invalid_json'),
    ('capacity', 429, CodexExecutionError, 'rate_limit'),
    ('attempt_deadline_exceeded', 504, ProviderTimeout, 'attempt_deadline_exceeded'),
])
def test_execution_failure_uses_terminal_category_without_echoing_error(bridge, code, status, error_type, category):
    run, calls = bridge.run, bridge.calls

    def answer(method, path, execution_id):
        if method == 'POST':
            return 202, envelope(execution_id, 'in_progress')
        return 200, envelope(execution_id, 'failed', error={'status': status, 'code': code, 'message': TOKEN})

    with pytest.raises(error_type) as error:
        run(answer)

    assert error.value.error_category == category
    assert TOKEN not in str(error.value)
    assert [call[0] for call in calls] == ['POST', 'GET']


@pytest.mark.parametrize('arguments', ['{"value": 2}', '{"value":'])
def test_structured_collector_uses_execution_and_verifies_completed_result(bridge, arguments):
    def answer(method, path, execution_id):
        if method == 'POST':
            return 202, envelope(execution_id, 'in_progress')
        result = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'function': {'name': 'submit', 'arguments': arguments},
        }]}}]}
        return 200, envelope(execution_id, 'completed', result=result)

    with use_user_llm_config(bridge.configure(answer)):
        if arguments.endswith('}'):
            assert collect() == {'value': 2}
        else:
            with pytest.raises(InvalidStructuredOutput):
                collect()

    submit, poll = bridge.calls
    assert submit[:2] == ('POST', EXECUTIONS)
    assert submit[3]['stream'] is True
    assert submit[3]['tools'][0]['function']['name'] == 'submit'
    assert poll[:2] == ('GET', f"{EXECUTIONS}/{submit[2]['X-UniMind-Execution-Id']}")


def test_legacy_local_bridge_still_works_through_sse(bridge):
    def answer(method, path, execution_id):
        if path == EXECUTIONS:
            return 404, {'error': {'code': 'not_found'}}
        tool_call = RESULT['choices'][0]['message']['tool_calls'][0]
        data = {'choices': [{'finish_reason': 'tool_calls', 'delta': {'tool_calls': [{
            'index': 0, 'id': 'tool-1', **tool_call,
        }]}}]}
        return 200, f': keep-alive\n\ndata: {json.dumps(data)}\n\ndata: [DONE]\n\n'.encode()

    with use_user_llm_config(bridge.configure(answer)):
        assert collect() == {'value': 2}

    submit, stream = bridge.calls
    assert submit[:2] == ('POST', EXECUTIONS)
    assert stream[:2] == ('POST', '/v1/chat/completions')
    assert stream[2]['X-UniMind-Execution-Id'] == submit[2]['X-UniMind-Execution-Id']


def collect():
    return collect_messages(BODY['messages'], operation='knowledge_tree_block', name='submit', schema=SCHEMA,
                            max_tokens=500, temperature=0)
