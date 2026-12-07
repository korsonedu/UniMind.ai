import json
import threading
import time
import pytest

from ai_engine.service import AIEngine


class _StreamingResponse:
    status_code = 200
    headers = {'Content-Type': 'text/event-stream'}

    def __init__(self, chunks):
        self._chunks = chunks

    def raise_for_status(self):
        return None

    def close(self):
        pass

    def iter_lines(self, **_):
        for chunk in self._chunks:
            payload = {
                "choices": [{"delta": {"content": chunk}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(payload, ensure_ascii=False)}"
        yield 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}'
        yield "data: [DONE]"


class _StreamingToolResponse:
    status_code = 200
    headers = {'Content-Type': 'text/event-stream'}

    def __init__(self, tool_calls):
        self._tool_calls = tool_calls

    def raise_for_status(self):
        return None

    def close(self):
        pass

    def iter_lines(self, **_):
        payload = {
            "choices": [{
                "delta": {"tool_calls": self._tool_calls},
                "finish_reason": "tool_calls",
            }],
        }
        yield f"data: {json.dumps(payload, ensure_ascii=False)}"
        yield "data: [DONE]"


def _tool_definition(name="lookup"):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"Run {name}",
            "parameters": {
                "type": "object",
                "properties": {"subject": {"type": "string"}},
                "required": ["subject"],
                "additionalProperties": False,
            },
        },
    }


def _tool_call_chunk(name, arguments, call_id):
    return {
        "index": 0,
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def test_tool_observation_records_submissions_without_arguments(monkeypatch, caplog):
    from types import SimpleNamespace
    from ai_engine.observability import runtime_observation

    calls = [_tool_call_chunk('lookup', {'subject': 'PRIVATE_ARGUMENT'}, 'first'),
             _tool_call_chunk('PRIVATE_UNOFFERED_NAME', {}, 'second')]
    payload = {'choices': [{'message': {'tool_calls': calls}}], 'model': 'test-model'}
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload, close=lambda: None,
                               status_code=200, headers={'Content-Type': 'application/json'})
    monkeypatch.setattr('ai_engine.service._session.post', lambda *a, **k: response)
    monkeypatch.setattr('ai_engine.service.get_model_for_task', lambda _: {
        'api_key': 'test-key', 'base_url': 'https://example.invalid/chat', 'model': 'test-model', 'thinking': False})
    monkeypatch.setattr('ai_engine.circuit_breaker.AICircuitBreaker.check', lambda *a, **k: None)
    monkeypatch.setattr('ai_engine.circuit_breaker.AICircuitBreaker.record_success', lambda *a, **k: None)
    token = runtime_observation.set({'runtime': 'ulr'})
    try:
        with caplog.at_level('INFO', logger='ai_engine.observability'):
            assert AIEngine.call_provider([{'role': 'user', 'content': 'fixture'}], tools=[_tool_definition()]) == payload
    finally:
        runtime_observation.reset(token)
    assert 'lookup,<unoffered>' in caplog.text
    assert 'PRIVATE_ARGUMENT' not in caplog.text and 'PRIVATE_UNOFFERED_NAME' not in caplog.text


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("failed", [True, False])
def test_each_reply_receives_current_execution_evidence(monkeypatch, streaming, failed):
    from ai_engine.observability import observe_background, runtime_observation

    requests = []
    tool_observations = []
    tool_call = _tool_call_chunk("render_visual", {"subject": "词汇"}, "choice-call")
    responses = iter([
        {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [tool_call]}}]},
        {"choices": [{"message": {"role": "assistant", "content": "请回复你的选择。"}}]},
    ])
    streaming_responses = iter([
        _StreamingToolResponse([tool_call]), _StreamingResponse(["请回复你的选择。"]),
    ])

    def record(messages):
        requests.append(json.loads(json.dumps(messages)))

    def call_ai(**kwargs):
        record(kwargs["messages"])
        return next(responses)

    def post(*args, **kwargs):
        record(kwargs["json"]["messages"])
        return next(streaming_responses)

    monkeypatch.setattr(AIEngine, "call_ai", call_ai)
    monkeypatch.setattr("ai_engine.service._session.post", post)
    monkeypatch.setattr("ai_engine.service.get_model_for_task", lambda operation: {
        "api_key": "test-key", "base_url": "https://example.invalid/chat",
        "model": "test-model", "thinking": False,
    })
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.check", lambda *a, **k: None)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.record_success", lambda *a, **k: None)

    def execute(name, arguments):
        tool_observations.append(runtime_observation.get())
        if failed:
            return json.dumps({"error": "rendering failed"})
        return json.dumps({"visual": {"type": "action_cards", "payload": {
            "cards": [{"action": {"type": "reply"}}],
        }}})

    method = AIEngine.call_ai_with_streaming_tools if streaming else AIEngine.call_ai_with_tools
    with observe_background('ulr', 'teaching:17'):
        observation = runtime_observation.get()
        method(
            messages=[{"role": "assistant", "content": "已保存，请点击下方卡片。"},
                      {"role": "user", "content": "重新给我选项"}],
            tools=[_tool_definition("render_visual")], tool_executor=execute, max_tool_rounds=2,
        )
    assert tool_observations == [observation] and not runtime_observation.get()

    def evidence(messages):
        context = messages[-1]
        assert context["role"] == "system"
        return json.loads(context["content"].split("\n", 1)[1])

    assert evidence(requests[0])["calls"] == []
    current = evidence(requests[1])
    assert current["calls"][0]["status"] == ("failed" if failed else "succeeded")
    assert current["visuals"] == ([] if failed else [{"call_id": "choice-call", "type": "action_cards"}])
    assert current["waiting_for_user"] is not failed


@pytest.mark.parametrize("streaming", [True, False])
def test_round_limit_final_reply_receives_failed_execution_evidence(monkeypatch, streaming):
    requests = []
    calls = [_tool_call_chunk("lookup", {}, "invalid")]

    def call_ai(**kwargs):
        requests.append(kwargs)
        if len(requests) == 1 and not streaming:
            return {"choices": [{"message": {"content": None, "tool_calls": calls}}]}
        return {"choices": [{"message": {"content": "参数不完整，请补充。"}}]}

    monkeypatch.setattr(AIEngine, "call_ai", call_ai)
    monkeypatch.setattr("ai_engine.service._session.post", lambda *a, **k: _StreamingToolResponse(calls))
    monkeypatch.setattr("ai_engine.service.get_model_for_task", lambda operation: {
        "api_key": "test-key", "base_url": "https://example.invalid/chat",
        "model": "test-model", "thinking": False,
    })
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.check", lambda *a, **k: None)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.record_success", lambda *a, **k: None)
    executed = []
    method = AIEngine.call_ai_with_streaming_tools if streaming else AIEngine.call_ai_with_tools

    method(messages=[{"role": "user", "content": "查询"}], tools=[_tool_definition()],
           tool_executor=lambda *args: executed.append(args), max_tool_rounds=1)

    final = requests[-1]
    assert final["tools"] is None
    assert final["tool_choice"] == "none"
    evidence = json.loads(final["messages"][-1]["content"].split("\n", 1)[1])
    assert evidence["calls"] == [{
        "call_id": "invalid", "name": "lookup", "status": "failed", "error_code": "invalid_arguments",
    }]
    assert executed == []


def test_streaming_function_calls_markup_executes_tools_without_leaking(monkeypatch):
    first_round = (
        "我先获取你目前的学习数据，以判断从何处切入。\n"
        '\\<function_calls>\n'
        '\\<invoke name="get_learning_stats">\\</invoke>\n'
        '\\<invoke name="get_knowledge_mastery_map">\\</invoke>\n'
        '\\<invoke name="get_due_reviews">\\</invoke>\n'
        '\\</function_calls>'
    )
    responses = iter([
        _StreamingResponse([
            first_round[:24],
            first_round[24:31],
            first_round[31:87],
            first_round[87:],
        ]),
        _StreamingResponse(["已经获取完成。"]),
    ])

    monkeypatch.setattr(
        "ai_engine.service.get_model_for_task",
        lambda operation: {
            "api_key": "test-key",
            "base_url": "https://example.invalid/chat",
            "model": "test-model",
            "thinking": False,
        },
    )
    monkeypatch.setattr(
        "ai_engine.service._session.post",
        lambda *args, **kwargs: next(responses),
    )
    monkeypatch.setattr(
        "ai_engine.circuit_breaker.AICircuitBreaker.check",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "ai_engine.circuit_breaker.AICircuitBreaker.record_success",
        lambda *args, **kwargs: None,
    )

    executed = []
    emitted = []

    def execute_tool(name, args):
        executed.append((name, args))
        return json.dumps({"ok": True}, ensure_ascii=False)

    result = AIEngine.call_ai_with_streaming_tools(
        messages=[{"role": "user", "content": "1"}],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": name,
                    "parameters": {"type": "object", "properties": {}},
                },
            }
            for name in (
                "get_learning_stats",
                "get_knowledge_mastery_map",
                "get_due_reviews",
            )
        ],
        tool_executor=execute_tool,
        on_step=emitted.append,
        max_tool_rounds=2,
    )

    assert result["content"] == "已经获取完成。"
    assert result["run_id"].startswith("run_")
    assert sorted(name for name, _ in executed) == sorted([
        "get_learning_stats",
        "get_knowledge_mastery_map",
        "get_due_reviews",
    ])
    visible_text = "".join(
        event["delta"] for event in emitted if event.get("type") == "text_delta"
    )
    assert "<function_calls>" not in visible_text
    assert "<invoke" not in visible_text


def test_streaming_rounds_share_run_id_and_keep_call_ids_unique(monkeypatch):
    responses = iter([
        _StreamingToolResponse([_tool_call_chunk("lookup", {"subject": "数学"}, "reused")]),
        _StreamingToolResponse([_tool_call_chunk("lookup", {"subject": "物理"}, "reused")]),
        _StreamingResponse(["分析完成。"]),
    ])
    monkeypatch.setattr(
        "ai_engine.service.get_model_for_task",
        lambda operation: {
            "api_key": "test-key",
            "base_url": "https://example.invalid/chat",
            "model": "test-model",
            "thinking": False,
        },
    )
    monkeypatch.setattr("ai_engine.service._session.post", lambda *args, **kwargs: next(responses))
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.check", lambda *args, **kwargs: None)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.record_success", lambda *args, **kwargs: None)

    emitted = []
    result = AIEngine.call_ai_with_streaming_tools(
        messages=[{"role": "user", "content": "分析两个学科"}],
        tools=[_tool_definition()],
        tool_executor=lambda name, arguments: json.dumps({"subject": arguments["subject"]}),
        on_step=emitted.append,
        max_tool_rounds=3,
    )

    step_events = [event for event in emitted if event.get("type") == "step"]
    terminal_events = [event for event in step_events if event["status"] == "succeeded"]
    assert result["content"] == "分析完成。"
    assert {event["run_id"] for event in step_events} == {result["run_id"]}
    assert [event["call_id"] for event in terminal_events][0] == "reused"
    assert [event["call_id"] for event in terminal_events][1].startswith("call_")
    assert len({event["call_id"] for event in terminal_events}) == 2
    assert all(event["status"] != "batch_start" for event in step_events)


def test_invalid_arguments_are_returned_to_model_before_retry(monkeypatch):
    responses = iter([
        _StreamingToolResponse([_tool_call_chunk("lookup", {}, "invalid-call")]),
        _StreamingToolResponse([_tool_call_chunk("lookup", {"subject": "数学"}, "retry-call")]),
        _StreamingResponse(["已修正。"]),
    ])
    request_bodies = []

    def post(*args, **kwargs):
        request_bodies.append(kwargs["json"])
        return next(responses)

    monkeypatch.setattr(
        "ai_engine.service.get_model_for_task",
        lambda operation: {
            "api_key": "test-key",
            "base_url": "https://example.invalid/chat",
            "model": "test-model",
            "thinking": False,
        },
    )
    monkeypatch.setattr("ai_engine.service._session.post", post)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.check", lambda *args, **kwargs: None)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.record_success", lambda *args, **kwargs: None)

    executed = []
    emitted = []

    def execute(name, arguments):
        executed.append((name, arguments))
        return json.dumps({"ok": True})

    result = AIEngine.call_ai_with_streaming_tools(
        messages=[{"role": "user", "content": "查询"}],
        tools=[_tool_definition()],
        tool_executor=execute,
        on_step=emitted.append,
        max_tool_rounds=3,
    )

    second_request_tool_messages = [
        message for message in request_bodies[1]["messages"] if message["role"] == "tool"
    ]
    assert json.loads(second_request_tool_messages[-1]["content"])["error"]["code"] == "invalid_arguments"
    assert executed == [("lookup", {"subject": "数学"})]
    retry_queued = next(
        event for event in emitted
        if event.get("call_id") == "retry-call" and event.get("status") == "queued"
    )
    assert retry_queued["retry_of"] == "invalid-call"
    assert result["content"] == "已修正。"


def test_reply_visual_in_parallel_batch_stops_follow_up_tool_calls(monkeypatch):
    visual_definition = {
        "type": "function",
        "function": {
            "name": "render_visual",
            "description": "Render a visual",
            "parameters": {
                "type": "object",
                "properties": {"kind": {"type": "string"}},
                "required": ["kind"],
                "additionalProperties": False,
            },
        },
    }
    responses = iter([
        _StreamingToolResponse([
            {**_tool_call_chunk("render_visual", {"kind": "reply"}, "reply-call"), "index": 0},
            {**_tool_call_chunk("render_visual", {"kind": "data"}, "data-call"), "index": 1},
        ]),
        _StreamingResponse(["请点击上方卡片确认。"]),
    ])
    request_bodies = []

    def post(*args, **kwargs):
        request_bodies.append(kwargs["json"])
        return next(responses)

    class VisualExecutor:
        def __init__(self):
            self.pending_visuals = []

        def __call__(self, name, arguments):
            if arguments["kind"] == "reply":
                time.sleep(0.01)
                visual = {
                    "type": "action_cards",
                    "payload": {"cards": [{"action": {"type": "reply"}}]},
                }
            else:
                time.sleep(0.02)
                visual = {"type": "data_card", "payload": {"value": 1}}
            self.pending_visuals.append(visual)
            return json.dumps({"status": "ok", "visual": visual})

    monkeypatch.setattr(
        "ai_engine.service.get_model_for_task",
        lambda operation: {
            "api_key": "test-key",
            "base_url": "https://example.invalid/chat",
            "model": "test-model",
            "thinking": False,
        },
    )
    monkeypatch.setattr("ai_engine.service._session.post", post)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.check", lambda *args, **kwargs: None)
    monkeypatch.setattr("ai_engine.circuit_breaker.AICircuitBreaker.record_success", lambda *args, **kwargs: None)

    result = AIEngine.call_ai_with_streaming_tools(
        messages=[{"role": "user", "content": "执行需要确认的操作"}],
        tools=[visual_definition],
        tool_executor=VisualExecutor(),
        max_tool_rounds=2,
    )

    assert result["content"] == "请点击上方卡片确认。"
    assert request_bodies[1].get("tool_choice") == "none"
    assert "tools" not in request_bodies[1]
    assert any(
        message.get("role") == "system" and "点击卡片确认" in message.get("content", "")
        for message in request_bodies[1]["messages"]
    )


def test_tool_timeout_returns_without_waiting_for_worker_shutdown():
    release = threading.Event()

    def blocked_tool(name, args):
        release.wait(timeout=0.5)
        return "late result"

    started = time.monotonic()
    try:
        result = AIEngine._run_tool_with_timeout(
            blocked_tool,
            "blocked_tool",
            {},
            timeout=0.01,
        )
    finally:
        release.set()
    elapsed = time.monotonic() - started

    assert json.loads(result)["error"] == "timeout"
    assert elapsed < 0.1
