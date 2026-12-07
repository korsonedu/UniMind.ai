import json
import socket
import time
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from select import select
from threading import Event, Thread
from unittest.mock import Mock

import pytest
from requests.exceptions import ConnectTimeout

from ai_engine import AIExecutionCancelled
from ai_engine.circuit_breaker import AICircuitBreaker
from ai_engine.config import TimeoutPolicy
from ai_engine.service import AICallError, AIEngine


POLICY = TimeoutPolicy(
    connect_timeout=0.5,
    read_idle_timeout=0.24,
    first_delta_timeout=1.2,
    stream_stall_timeout=0.32,
    attempt_hard_timeout=2.5,
)
MESSAGES = [{'role': 'user', 'content': 'Build the next block'}]
KEEPALIVE = b': keep-alive\n\n'
DONE = b'data: [DONE]\n\n'


@pytest.fixture
def provider(monkeypatch):
    for method in ('check', 'record_failure', 'record_success'):
        monkeypatch.setattr(AICircuitBreaker, method, Mock())

    @contextmanager
    def serve(script, policy=POLICY):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                try:
                    script(self, request)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    self.close_connection = True

            def begin_sse(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Connection', 'close')
                self.end_headers()

            def wait_for_close(self, closed):
                self.connection.settimeout(1.5)
                try:
                    if not self.connection.recv(1):
                        closed.set()
                except ConnectionResetError:
                    closed.set()
                except TimeoutError:
                    pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            monkeypatch.setenv('LLM_API_KEY', 'loopback-only')
            monkeypatch.setenv('LLM_BASE_URL', f'http://127.0.0.1:{server.server_port}/v1/chat/completions')
            monkeypatch.setenv('NO_PROXY', '127.0.0.1')
            monkeypatch.setenv('no_proxy', '127.0.0.1')
            monkeypatch.setattr('ai_engine.service.get_timeout_policy', lambda *_args, **_kwargs: policy)
            record = Mock()
            monkeypatch.setattr('ai_engine.service.record_ai_operation', record)
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
            thread.start()
            try:
                yield record
            finally:
                server.shutdown()
                thread.join()

    return serve


def _call(**kwargs):
    return AIEngine.call_provider(
        MESSAGES, operation='knowledge_tree_block', stream=True,
        raise_on_error=True, max_retries=0, **kwargs,
    )


def _delta(delta, finish_reason=None):
    return b'data: ' + json.dumps({
        'choices': [{'delta': delta, 'finish_reason': finish_reason}],
    }).encode() + b'\n\n'


def _tool_arguments(arguments, *, first=False):
    function = {'arguments': arguments}
    call = {'index': 0, 'function': function}
    if first:
        function['name'] = 'emit_block'
        call['id'] = 'call_0'
    return _delta({'tool_calls': [call]})


def _keep_alive(handler):
    for _ in range(30):
        handler.wfile.write(KEEPALIVE)
        time.sleep(0.06)


def _error(record, category, **kwargs):
    with pytest.raises(AICallError) as error:
        _call(**kwargs)
    assert error.value.error_category == category
    record.assert_called_once()
    assert record.call_args.kwargs['error_category'] == category
    return record.call_args.kwargs['metadata']


def test_connect_timeout_reports_connection_phase_and_uses_separate_read_timeout(provider, monkeypatch):
    post = Mock(side_effect=ConnectTimeout())
    with provider(Mock()) as record:
        monkeypatch.setattr('ai_engine.service._session.post', post)
        meta = _error(record, 'connect_timeout')

    assert post.call_args.kwargs['timeout'] == (POLICY.connect_timeout, POLICY.read_idle_timeout)
    assert 'response_headers_at' not in meta


def test_connection_budget_expires_during_address_resolution(provider, monkeypatch):
    lookup_started = Event()
    release_lookup = Event()
    received = Event()
    resolve = socket.getaddrinfo

    def slow_lookup(host, *args, **kwargs):
        if host == '127.0.0.1':
            lookup_started.set()
            release_lookup.wait(1.5)
        return resolve(host, *args, **kwargs)

    def script(_handler, _request):
        received.set()

    with provider(script, replace(POLICY, connect_timeout=0.24)) as record:
        monkeypatch.setattr(socket, 'getaddrinfo', slow_lookup)
        try:
            meta = _error(record, 'connect_timeout')
        finally:
            release_lookup.set()
        assert lookup_started.is_set()
        assert not received.wait(0.15)

    assert 'response_headers_at' not in meta


def test_heartbeat_and_reasoning_keep_slow_reply_open(provider):
    requests = []

    def script(handler, request):
        requests.append(request)
        handler.begin_sse()
        for frame in (
            KEEPALIVE, b'event: ping\ndata: alive\n\n', b'ping\n\n', b'data: ping\n\n',
            _delta({'reasoning_content': 'thinking'}), KEEPALIVE,
        ):
            handler.wfile.write(frame)
            time.sleep(0.07)
        handler.wfile.write(_delta({'content': 'complete'}, 'stop') + DONE)

    chunks = []
    reasoning = Mock()
    with provider(script) as record:
        result = _call(on_text=chunks.append, on_reasoning=reasoning)

    assert requests[0]['stream'] is True
    assert chunks == ['complete']
    reasoning.assert_called_once_with()
    assert result['choices'][0]['message']['content'] == 'complete'
    record.assert_called_once()
    meta = record.call_args.kwargs['metadata']
    milestones = [meta[key] for key in (
        'request_started_at', 'response_headers_at', 'first_keepalive_at', 'first_reasoning_at',
        'first_content_at', 'last_valid_delta_at', 'completed_at',
    )]
    assert milestones == sorted(milestones)


def test_buffered_json_response_reports_unobservable_stream_progress(provider):
    result = {'choices': [{'message': {'content': 'complete'}, 'finish_reason': 'stop'}]}

    def script(handler, _request):
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json; charset=utf-8')
        handler.send_header('Connection', 'close')
        handler.end_headers()
        for _ in range(7):
            handler.wfile.write(b'\n')
            time.sleep(0.07)
        handler.wfile.write(json.dumps(result).encode())

    with provider(script, replace(POLICY, first_delta_timeout=0.32)) as record:
        assert _call() == result

    meta = record.call_args.kwargs['metadata']
    assert meta['progress_observable'] is False
    assert 'first_content_at' not in meta
    assert 'last_valid_delta_at' not in meta


def test_reasoning_and_heartbeat_do_not_extend_first_delta_window(provider):
    def script(handler, _request):
        handler.begin_sse()
        handler.wfile.write(_delta({'role': 'assistant'}) + _tool_arguments('', first=True))
        for _ in range(30):
            handler.wfile.write(KEEPALIVE + _delta({'reasoning_content': 'still thinking'}))
            time.sleep(0.06)

    with provider(script, replace(POLICY, first_delta_timeout=0.44)) as record:
        meta = _error(record, 'thinking_timeout')

    assert meta['first_reasoning_at'] >= meta['first_keepalive_at']
    assert 'first_content_at' not in meta
    assert 'first_tool_delta_at' not in meta
    assert 'last_valid_delta_at' not in meta


def test_unframed_bytes_keep_transport_active_without_counting_as_model_output(provider):
    def script(handler, _request):
        handler.begin_sse()
        handler.wfile.write(b'data: {')
        for _ in range(30):
            handler.wfile.write(b' ')
            time.sleep(0.06)

    with provider(script, replace(POLICY, first_delta_timeout=0.44)) as record:
        meta = _error(record, 'thinking_timeout')

    assert 'last_valid_delta_at' not in meta


@pytest.mark.parametrize('send_headers', [False, True], ids=['before-headers', 'after-headers'])
def test_quiet_connection_times_out_on_read_idle(provider, send_headers):
    closed = Event()

    def script(handler, _request):
        if send_headers:
            handler.begin_sse()
        handler.wait_for_close(closed)

    with provider(script) as record:
        meta = _error(record, 'read_idle_timeout')
        assert closed.wait(0.6)

    assert ('response_headers_at' in meta) is send_headers


@pytest.mark.parametrize('task_budget', [False, True], ids=['policy-cap', 'remaining-task-budget'])
def test_heartbeats_do_not_extend_attempt_deadline(provider, task_budget):
    def script(handler, _request):
        handler.begin_sse()
        _keep_alive(handler)

    policy = POLICY if task_budget else replace(POLICY, attempt_hard_timeout=0.45)
    with provider(script, policy) as record:
        deadline = time.monotonic() + 0.45 if task_budget else None
        meta = _error(record, 'attempt_deadline_exceeded', deadline=deadline)

    assert 'first_keepalive_at' in meta
    assert 'first_content_at' not in meta


def test_deadline_closes_connection_while_response_headers_are_pending(provider):
    closed = Event()

    def script(handler, _request):
        handler.wfile.write(b'HTTP/1.1 200 OK\r\nX-Slow: ')
        for _ in range(25):
            readable, _, _ = select([handler.connection], [], [], 0.06)
            if readable:
                handler.wait_for_close(closed)
                return
            handler.wfile.write(b'x')

    with provider(script, replace(POLICY, read_idle_timeout=1.8)) as record:
        meta = _error(record, 'attempt_deadline_exceeded', deadline=time.monotonic() + 0.38)
        assert closed.wait(0.5)

    assert 'response_headers_at' not in meta


@pytest.mark.parametrize('error_type', [AIExecutionCancelled, RuntimeError], ids=['user-cancel', 'scope-stop'])
def test_cancelled_scope_closes_connection_before_headers(provider, error_type):
    cancelled = Event()
    closed = Event()
    stop = error_type('scope cancelled')

    def script(handler, _request):
        cancelled.set()
        handler.wait_for_close(closed)

    def check_active():
        if cancelled.is_set():
            raise stop

    with provider(script, replace(POLICY, read_idle_timeout=1.8)):
        with pytest.raises(error_type, match='scope cancelled') as caught:
            _call(check_active=check_active)
        assert closed.wait(0.5)
    assert caught.value is stop


def test_heartbeat_does_not_extend_output_stall_after_tool_arguments(provider):
    def script(handler, _request):
        handler.begin_sse()
        handler.wfile.write(_tool_arguments('{"topic":', first=True))
        _keep_alive(handler)

    with provider(script) as record:
        meta = _error(record, 'stream_stall')

    assert meta['first_tool_delta_at'] <= meta['last_valid_delta_at'] <= meta['first_keepalive_at']


@pytest.mark.parametrize('terminal', [b'', DONE], ids=['eof', 'done-marker-only'])
def test_partial_tool_arguments_without_finish_reason_are_incomplete(provider, terminal):
    def script(handler, _request):
        handler.begin_sse()
        handler.wfile.write(_tool_arguments('{"topic":', first=True) + terminal)

    with provider(script) as record:
        _error(record, 'incomplete')


def test_malformed_sse_data_is_classified_as_invalid_json(provider):
    def script(handler, _request):
        handler.begin_sse()
        handler.wfile.write(b'data: {"choices":\n\n')

    with provider(script) as record:
        _error(record, 'invalid_json')


def test_structured_stream_collects_split_tool_arguments(provider):
    def script(handler, _request):
        handler.begin_sse()
        payload = _tool_arguments('{"topic":', first=True)
        handler.wfile.write(payload[:12])
        time.sleep(0.06)
        handler.wfile.write(payload[12:] + KEEPALIVE)
        time.sleep(0.08)
        handler.wfile.write(_tool_arguments('"circuits"}') + _delta({}, 'tool_calls') + DONE)

    with provider(script) as record:
        choice, = _call()['choices']

    assert choice['finish_reason'] == 'tool_calls'
    call, = choice['message']['tool_calls']
    assert call['id'] == 'call_0'
    assert call['function']['name'] == 'emit_block'
    assert json.loads(call['function']['arguments']) == {'topic': 'circuits'}
    meta = record.call_args.kwargs['metadata']
    assert meta['first_tool_delta_at'] < meta['last_valid_delta_at'] <= meta['completed_at']
