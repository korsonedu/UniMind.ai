import json
import time
from email.utils import formatdate
from types import SimpleNamespace

import pytest

from ai_assistant.services.runtime.ulr_structured import (
    InvalidStructuredOutput, RetryableProviderFailure, StructuredOutputSchemaError, collect_messages,
)
from ai_engine.circuit_breaker import AICircuitBreaker, CircuitBreakerError
from ai_engine.config import knowledge_tree_fallback_model, use_user_llm_config
from ai_engine.service import AICallError, AIEngine
from ai_engine.tests.test_provider_timeouts import DONE, MESSAGES, _delta, provider
from ai_engine.tool_run import compile_provider_tool_schema


OPERATION = "knowledge_tree_block"
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"rows": {
        "type": "array", "minItems": 1, "uniqueItems": True,
        "items": {"type": "object", "additionalProperties": False,
                  "properties": {"title": {"type": "string", "minLength": 2, "maxLength": 12},
                                 "second": {"type": "string"}}, "required": ["title"]},
    }}, "required": ["rows"],
}


def test_provider_projection_is_recursive_and_preserves_local_schema():
    strict = compile_provider_tool_schema(SCHEMA, strict=True)
    assert strict["additionalProperties"] is False and strict["required"] == ["rows"]
    rows = strict["properties"]["rows"]
    assert "minItems" not in rows and "uniqueItems" not in rows
    item = rows["items"]
    assert item["additionalProperties"] is False and set(item["required"]) == {"title", "second"}
    assert item["properties"]["title"] == {"type": "string"}
    assert SCHEMA["properties"]["rows"]["minItems"] == 1
    assert SCHEMA["properties"]["rows"]["items"]["required"] == ["title"]
    assert compile_provider_tool_schema(SCHEMA) == SCHEMA


def test_platform_fallback_defaults_to_pro_and_respects_custom_compute(monkeypatch, settings):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1/chat/completions")
    monkeypatch.setenv("AI_MODEL_KNOWLEDGE_TREE", "deepseek-flash")
    monkeypatch.setenv("AI_MODEL_FAST", "deepseek-flash")
    settings.AI_MODEL_KNOWLEDGE_TREE_FALLBACK = ""
    assert knowledge_tree_fallback_model() == "deepseek-v4-pro"

    personal = {"mode": "user_api_key", "api_key": "fixture-only-token",
                "base_url": "https://api.deepseek.com/v1/chat/completions", "model": "deepseek-flash"}
    with use_user_llm_config(personal):
        assert knowledge_tree_fallback_model() is None
        settings.AI_MODEL_KNOWLEDGE_TREE_FALLBACK = "deepseek-v4-pro"
        assert knowledge_tree_fallback_model() == "deepseek-v4-pro"


def call_payload(arguments, *, name="emit", finish="tool_calls"):
    return {"choices": [{"finish_reason": finish, "message": {"tool_calls": [
        {"id": "fixture-call", "type": "function", "function": {"name": name, "arguments": arguments}},
    ]}}]}


def send_json(handler, status, payload, *, retry_after=None):
    data = json.dumps(payload).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Connection", "close")
    if retry_after is not None:
        handler.send_header("Retry-After", str(retry_after))
    handler.end_headers()
    handler.wfile.write(data)


def collect(**kwargs):
    return collect_messages(MESSAGES, operation=OPERATION, name="emit", schema=SCHEMA,
                            max_tokens=128, temperature=0, **kwargs)


def test_strict_rejection_falls_back_once_and_full_local_validation_still_applies(provider, settings, caplog):
    settings.AI_STRICT_TOOL_SCHEMA_ENABLED = True
    definitions = []

    def script(handler, request):
        function = request["tools"][0]["function"]
        definitions.append(function)
        if function.get("strict"):
            send_json(handler, 400, {"error": {"message": "Unsupported parameter 'strict'"}})
        else:
            send_json(handler, 200, call_payload('{"rows":[{"title":"x"}]}'))

    caplog.set_level("INFO", logger="ai_engine.observability")
    with provider(script) as observation, pytest.raises(StructuredOutputSchemaError) as raised:
        collect(request_id="strict-correlation")

    first, second = definitions
    assert first["strict"] is True and first["parameters"] == compile_provider_tool_schema(SCHEMA, strict=True)
    assert second.get("strict") is not True and second["parameters"] == SCHEMA
    assert raised.value.request_id == "strict-correlation"
    assert any(issue["rule"] == "minLength" for issue in raised.value.issues)
    assert observation.call_args.kwargs["metadata"]["request_id"] == "strict-correlation"
    assert any("ai.schema" in record.message and "strict-correlation" in record.message for record in caplog.records)


@pytest.mark.parametrize(('operation', 'setting', 'strict'), [
    ('knowledge_builder_micro_lesson', None, True),
    ('knowledge_builder_micro_lesson', False, False),
    ('knowledge_tree_block', None, False),
])
def test_micro_lesson_prefers_strict_tool_schema_without_global_opt_in(
    provider, settings, monkeypatch, operation, setting, strict,
):
    monkeypatch.delenv('AI_STRICT_TOOL_SCHEMA_ENABLED', raising=False)
    settings.AI_STRICT_TOOL_SCHEMA_ENABLED = setting
    functions = []

    def script(handler, request):
        functions.append(request['tools'][0]['function'])
        send_json(handler, 200, call_payload('{"rows":[{"title":"合法"}]}'))

    with provider(script):
        assert collect_messages(
            MESSAGES, operation=operation, name='emit', schema=SCHEMA, max_tokens=128, temperature=0,
        ) == {'rows': [{'title': '合法'}]}
    function, = functions
    assert function.get('strict', False) is strict


@pytest.mark.parametrize('status', [408, 409, 425, 429, 503])
def test_retry_after_header_reaches_structured_caller(provider, status):
    def script(handler, request):
        send_json(handler, status, {"error": {"message": "retryable provider failure"}}, retry_after=3)

    with provider(script), pytest.raises(RetryableProviderFailure) as raised:
        collect()
    assert raised.value.upstream_status == status and raised.value.retry_after == 3


def test_retry_after_accepts_http_date(provider, monkeypatch):
    now = 1_800_000_000
    header = formatdate(now + 5, usegmt=True)
    monkeypatch.setattr('ai_engine.service.time', SimpleNamespace(time=lambda: now, monotonic=time.monotonic))

    def script(handler, request):
        send_json(handler, 429, {"error": {"message": "rate limited"}}, retry_after=header)

    with provider(script), pytest.raises(RetryableProviderFailure) as raised:
        collect()
    assert raised.value.retry_after == 5


@pytest.mark.parametrize(('retry_after', 'deadline_in'), [(3600, None), (3600, 7200), (3, 2)])
def test_retry_after_cannot_exceed_transport_wait_cap_or_deadline(provider, monkeypatch, retry_after, deadline_in):
    requests, sleeps = [], []
    monkeypatch.setattr('ai_engine.service.time', SimpleNamespace(
        time=time.time, monotonic=time.monotonic, sleep=sleeps.append,
    ))

    def script(handler, request):
        requests.append(request)
        send_json(handler, 429, {'error': {'message': 'rate limited'}}, retry_after=retry_after)

    with provider(script), pytest.raises(AICallError) as raised:
        deadline = None if deadline_in is None else time.monotonic() + deadline_in
        AIEngine.call_provider(MESSAGES, operation=OPERATION, raise_on_error=True,
                               max_retries=1, deadline=deadline)

    assert (raised.value.error_category, raised.value.upstream_status) == ('rate_limit', 429)
    assert raised.value.retry_after == retry_after
    assert len(requests) == 1 and sleeps == []


def test_sse_tools_without_index_are_tracked_by_id_and_length_is_sticky():
    calls = lambda *rows: {"tool_calls": list(rows)}
    first = {"id": "left", "function": {"name": "emit", "arguments": '{"a":'}}
    second = {"id": "right", "function": {"name": "other", "arguments": '{"b":'}}
    frames = b"".join([
        _delta(calls(first, second)),
        _delta(calls({"id": "right", "function": {"arguments": "2}"}})),
        _delta(calls({"id": "left", "function": {"arguments": "1}"}})),
        _delta({}, "length"), _delta({}, "stop"), DONE,
    ])
    response = SimpleNamespace(iter_lines=lambda **_: iter(frames.splitlines()))
    result = AIEngine._read_provider_stream(response)
    choice, = result["choices"]
    assert choice["finish_reason"] == "length"
    assert {row["id"]: row["function"] for row in choice["message"]["tool_calls"]} == {
        "left": {"name": "emit", "arguments": '{"a":1}'},
        "right": {"name": "other", "arguments": '{"b":2}'},
    }


def test_sse_ignores_null_optional_tool_delta_fields(provider):
    def script(handler, request):
        handler.begin_sse()
        frames = [
            {'index': 0, 'id': 'fixture-call', 'type': 'function', 'function': {'name': 'emit', 'arguments': ''}},
            {'id': None, 'type': None, 'function': {'name': None, 'arguments': '{"rows":'}},
            {'index': 0, 'id': None, 'function': {'name': None, 'arguments': None}},
            {'index': 0, 'function': {'arguments': '[{"title":"金融"}]}'}},
        ]
        for row in frames:
            handler.wfile.write(_delta({'tool_calls': [row]}))
        handler.wfile.write(_delta({}, 'tool_calls') + DONE)

    with provider(script):
        assert collect() == {'rows': [{'title': '金融'}]}


@pytest.mark.parametrize("row", [
    None, {"id": "broken"}, {"function": None}, {"function": {"arguments": 12}},
    {"function": {"name": 123}}, {"id": [], "function": {}}, {"type": False, "function": {}},
])
def test_malformed_sse_tool_rows_produce_typed_errors(provider, row):
    def script(handler, request):
        handler.begin_sse()
        handler.wfile.write(_delta({"tool_calls": [row]}) + _delta({}, "tool_calls") + DONE)

    with provider(script), pytest.raises(InvalidStructuredOutput) as raised:
        collect(request_id="malformed-stream")
    assert raised.value.request_id == "malformed-stream" and raised.value.error_category == "incomplete"


@pytest.mark.parametrize("status", [400, 403, 404, 422])
def test_non_retryable_http_errors_do_not_record_breaker_failure(provider, status):
    def script(handler, request):
        send_json(handler, status, {"error": {"message": "invalid client request"}})

    with provider(script), pytest.raises(AICallError) as raised:
        AIEngine.call_provider(MESSAGES, operation=OPERATION, stream=True, raise_on_error=True, max_retries=0)
    assert raised.value.upstream_status == status and not raised.value.retryable
    AICircuitBreaker.record_failure.assert_not_called()
    AICircuitBreaker.record_success.assert_not_called()


@pytest.mark.parametrize(("arguments", "finish"), [('{}', 'length'), ('{"rows": [', 'tool_calls')])
def test_invalid_structured_attempt_does_not_reset_breaker(provider, arguments, finish):
    def script(handler, request):
        send_json(handler, 200, call_payload(arguments, finish=finish))

    with provider(script), pytest.raises(InvalidStructuredOutput):
        collect()
    AICircuitBreaker.record_success.assert_not_called()


def test_breaker_isolates_routes_and_allows_one_half_open_probe(monkeypatch, settings):
    settings.AI_CB_FAILURE_THRESHOLD = 2
    settings.AI_CB_PRO_FAILURE_THRESHOLD = 2
    settings.AI_CB_RECOVERY_TIMEOUT = 5
    now = [100.0]
    monkeypatch.setattr("ai_engine.circuit_breaker.time", SimpleNamespace(time=lambda: now[0]))
    route = (OPERATION, "fast", "platform:api.deepseek.com")

    for _ in range(2):
        AICircuitBreaker.record_failure(*route)
    with pytest.raises(CircuitBreakerError):
        AICircuitBreaker.check(*route)
    assert AICircuitBreaker.check(OPERATION, "pro", route[-1]) is None
    assert AICircuitBreaker.check(OPERATION, "fast", "user_api_key:api.deepseek.com") is None
    assert AICircuitBreaker.check("knowledge_tree_edges", "fast", route[-1]) is None

    now[0] += 5
    assert not AICircuitBreaker.is_open(*route)
    probe = AICircuitBreaker.check(*route)
    assert probe
    with pytest.raises(CircuitBreakerError):
        AICircuitBreaker.check(*route)
    AICircuitBreaker.record_failure(*route, probe=probe)
    assert AICircuitBreaker.is_open(*route)

    now[0] += 5
    new_probe = AICircuitBreaker.check(*route)
    assert new_probe != probe
    AICircuitBreaker.record_success(*route, probe=probe)
    assert AICircuitBreaker.is_open(*route)
    AICircuitBreaker.record_success(*route, probe=new_probe)
    assert AICircuitBreaker.check(*route) is None
