from time import monotonic
from unittest.mock import Mock

import pytest

from ai_assistant.services.runtime.ulr_structured import RetryableProviderFailure
from ai_engine.service import AICallError
from ai_engine.transport import provider_scope
from knowledge_builder import llm_runtime
from knowledge_builder.exceptions import StaleBuildAttempt, WorkerTimeWindowExceeded


@pytest.mark.parametrize(("status", "category"), [
    (408, "upstream_4xx"), (409, "upstream_4xx"), (425, "upstream_4xx"), (503, "upstream_5xx"),
    (0, "connect_timeout"), (0, "read_idle_timeout"), (0, "stream_stall"),
    (0, "network"), (0, "attempt_deadline_exceeded"),
])
def test_transient_errors_retry_with_exponential_backoff_and_jitter(status, category, monkeypatch):
    delay = []
    attempts = []
    payload = {"subject": "利率"}
    reply = {"blocks": [], "edges": []}
    monkeypatch.setattr(llm_runtime, "sleep", delay.append)
    monkeypatch.setattr(llm_runtime, "uniform", lambda low, high: 1.2)

    def ask(name, payload, operation):
        attempts.append((name, payload, operation))
        if len(attempts) < 3:
            raise AICallError("transient fixture", upstream_status=status, error_category=category)
        return reply

    assert llm_runtime._call_with_transport_retry(ask, "streaming_seed", payload) == reply
    assert attempts == [("streaming_seed", payload, "knowledge_tree_dispatch")] * 3
    assert delay == pytest.approx([.3, .6])


def test_retry_after_larger_than_worker_window_pauses_before_another_attempt():
    calls = []

    def ask(name, payload, operation):
        calls.append(name)
        raise RetryableProviderFailure("temporarily rate limited", upstream_status=429,
                                       error_category="http_error", retry_after=60)

    with provider_scope(deadline=monotonic() + 0.2), pytest.raises(WorkerTimeWindowExceeded):
        llm_runtime._call_with_transport_retry(ask, "streaming_seed", {})
    assert calls == ["streaming_seed"]


def test_long_retry_after_does_not_hold_the_build_worker(monkeypatch):
    calls, delays = [], []
    monkeypatch.setattr(llm_runtime, "sleep", delays.append)
    limited = RetryableProviderFailure("rate limited", upstream_status=429, retry_after=60)

    def ask(name, payload, operation):
        calls.append(name)
        raise limited

    with pytest.raises(RetryableProviderFailure) as unscoped:
        llm_runtime._call_with_transport_retry(ask, "streaming_seed", {})
    assert unscoped.value is limited
    with provider_scope(deadline=monotonic() + 600), pytest.raises(WorkerTimeWindowExceeded) as scoped:
        llm_runtime._call_with_transport_retry(ask, "streaming_seed", {})
    assert scoped.value.retry_delay == 60
    assert calls == ["streaming_seed", "streaming_seed"]
    assert not delays


@pytest.mark.parametrize('rate_limited', [True, False])
def test_scope_cancellation_stops_retry_and_rejects_stale_reply(rate_limited, monkeypatch):
    ask = Mock(return_value={'steps': []})
    if rate_limited:
        ask.side_effect = RetryableProviderFailure('rate limited', upstream_status=429, retry_after=1.5)
    check_active = Mock(side_effect=[None, StaleBuildAttempt('build cancelled')])
    sleep = Mock()
    monkeypatch.setattr(llm_runtime, 'sleep', sleep)

    with provider_scope(deadline=None, check_active=check_active), pytest.raises(StaleBuildAttempt, match='cancelled'):
        llm_runtime._call_with_transport_retry(ask, 'streaming_entry', {})

    ask.assert_called_once_with('streaming_entry', {}, 'knowledge_tree_dispatch')
    sleep.assert_not_called()


@pytest.mark.parametrize('succeeded', [True, False])
def test_escalation_uses_configured_model_and_records_result(succeeded, monkeypatch):
    error = RuntimeError('block validation failed')
    error.__cause__ = AICallError('invalid JSON', error_category='json_syntax_error', request_id='req-123')
    payload = {'block': {'code': 'B02'}, 'validation_errors': ['invalid JSON']}
    reply = {'atoms': []}
    provider_failure = AICallError('fallback failed')
    ask = Mock(return_value=reply, side_effect=None if succeeded else provider_failure)
    observe = Mock()
    monkeypatch.setattr(llm_runtime, '_default_ask', ask)
    monkeypatch.setattr(llm_runtime, 'get_model_for_task', lambda operation: {'model': 'deepseek-flash'})
    monkeypatch.setattr(llm_runtime, 'log_ai_operation', observe)
    escalate = llm_runtime.make_fallback_caller('deepseek-v4-pro')

    if succeeded:
        assert escalate('block_internals', payload, error) == reply
    else:
        with pytest.raises(AICallError) as raised:
            escalate('block_internals', payload, error)
        assert raised.value is provider_failure

    ask.assert_called_once_with('block_internals', payload, 'knowledge_tree_block', model_override='deepseek-v4-pro')
    operation, success, duration, reason = observe.call_args.args
    assert (operation, success, reason) == ('knowledge_tree.model_escalation', succeeded, 'json_syntax_error')
    assert duration >= 0
    assert observe.call_args.kwargs['metadata'] == {
        'escalated': True, 'tool': 'block_internals', 'block_code': 'B02',
        'from_model': 'deepseek-flash', 'to_model': 'deepseek-v4-pro',
        'reason': 'json_syntax_error', 'request_id': 'req-123',
    }
