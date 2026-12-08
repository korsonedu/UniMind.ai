import json

import pytest

from ai_assistant.services.runtime.ulr_structured import (
    InvalidStructuredOutput, StructuredOutputSchemaError, collect_messages,
)
from ai_engine.service import AIEngine


SCHEMA = {
    "type": "object",
    "properties": {
        "bindings": {"type": "array", "items": {
            "type": "object",
            "properties": {"from_atom": {"type": "string"}, "to_atom": {"type": "string"}},
            "required": ["from_atom", "to_atom"], "additionalProperties": False,
        }},
        "confidence": {"type": "number"},
    },
    "required": ["bindings", "confidence"], "additionalProperties": False,
}


def collect(monkeypatch, arguments, *, name="emit", finish="tool_calls", normalize_result=None):
    def provider(messages, **kwargs):
        assert kwargs["request_id"] == "test-correlation"
        return {"choices": [{"finish_reason": finish, "message": {"tool_calls": [
            {"id": "test-id", "function": {"name": name, "arguments": arguments}},
        ]}}]}

    monkeypatch.setattr(AIEngine, "call_provider", provider)
    return collect_messages(
        [{"role": "user", "content": "编排结构"}],
        operation="knowledge_tree_block", name="emit", schema=SCHEMA, max_tokens=128, temperature=0,
        request_id="test-correlation", normalize_result=normalize_result,
    )


@pytest.mark.parametrize(("arguments", "category"), [
    ('{"bindings":[{"from_atom":"P1-A1","from_atom":"P1-A2"}],"confidence":1}', "duplicate_key"),
    ('{\n  "bindings": [}\n', "json_syntax_error"),
    ('{"bindings":[],"confidence":NaN}', "non_finite_number"),
    ('{"bindings":[],"confidence":1e999}', "non_finite_number"),
])
def test_argument_decoder_reports_distinct_root_cause_and_location(monkeypatch, arguments, category):
    with pytest.raises(InvalidStructuredOutput) as raised:
        collect(monkeypatch, arguments)
    error = raised.value
    assert error.error_category == category and error.request_id == "test-correlation"
    if category == "duplicate_key":
        assert error.duplicate_key == "from_atom" and "from_atom" in str(error)
    if category == "json_syntax_error":
        with pytest.raises(json.JSONDecodeError) as expected:
            json.loads(arguments)
        assert (error.offset, error.line, error.column) == (expected.value.pos, expected.value.lineno, expected.value.colno)


def test_schema_issues_keep_exact_keys_and_original_payload(monkeypatch):
    payload = {"bindings": [{"to_block": "B1", "hallucinated_note": "text"}] * 10, "confidence": "certain"}
    with pytest.raises(StructuredOutputSchemaError) as raised:
        collect(monkeypatch, json.dumps(payload))
    error = raised.value
    assert error.parsed_payload == payload and error.request_id == "test-correlation"
    assert error.error_category == "schema_validation"
    assert 3 <= len(error.issues) <= 8
    assert len({(str(row["path"]), row["rule"], row["message"]) for row in error.issues}) == len(error.issues)
    missing = next(row for row in error.issues if row["rule"] == "required")
    unexpected = next(row for row in error.issues if row["rule"] == "additionalProperties")
    assert set(missing["missing_keys"]) == {"from_atom", "to_atom"}
    assert set(unexpected["unexpected_keys"]) == {"to_block", "hallucinated_note"}
    assert set(unexpected["allowed_keys"]) == {"from_atom", "to_atom"}
    assert {"to_block", "hallucinated_note", "from_atom", "to_atom"} <= {
        value for value in ("to_block", "hallucinated_note", "from_atom", "to_atom") if value in str(error)
    }


def test_normalization_runs_before_full_local_validation(monkeypatch):
    original = {"bindings": [{"from_atom": "P1-A1", "to_atom": "A1", "to_block": "B1"}], "confidence": 1}

    def normalize(payload):
        assert payload == original
        return {**payload, "bindings": [{"from_atom": "P1-A1", "to_atom": "A1"}]}

    assert collect(monkeypatch, json.dumps(original), normalize_result=normalize) == normalize(original)


@pytest.mark.parametrize(("name", "finish", "category"), [
    ("different_tool", "tool_calls", "wrong_tool"),
    ("emit", None, "incomplete"),
    ("emit", "length", "truncated_length"),
])
def test_wrong_tool_incomplete_and_length_have_separate_diagnostics(monkeypatch, name, finish, category):
    with pytest.raises(InvalidStructuredOutput) as raised:
        collect(monkeypatch, '{"bindings":[', name=name, finish=finish)
    assert raised.value.error_category == category and raised.value.request_id == "test-correlation"
