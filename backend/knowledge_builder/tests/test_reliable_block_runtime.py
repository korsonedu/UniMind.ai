from threading import Barrier, Event, Lock, current_thread

import pytest

from ai_assistant.services.runtime.ulr_structured import (
    InvalidStructuredOutput, RetryableProviderFailure, StructuredProviderFailure,
)
from ai_engine.service import AICallError
from ai_engine.transport import current_provider_scope, provider_scope
from knowledge_builder import mother_tree_engine
from knowledge_builder.canonical_ir import load_and_validate_canonical_ir
from knowledge_builder.exceptions import AIResponseError, PipelineRepairExhaustedError, StaleBuildAttempt, WorkerTimeWindowExceeded
from knowledge_builder.source_corpus import build_corpus_from_project_sources
from knowledge_builder.tests.test_mother_tree_engine import (
    BlockFirstModel, INTERNAL_PROMPTS, build, chunk, relation, sample_corpus, source,
)


def test_resume_repairs_a_dirty_block_and_its_dependents_while_reusing_clean_sibling():
    saved = {}
    baseline = build(BlockFirstModel(), corpus=sample_corpus(), checkpoint_store=saved)
    checkpoint = saved[mother_tree_engine.CHECKPOINT_KEY]
    checkpoint["stages"]["block_internals"]["B02"]["atoms"][0]["order"] = 2_147_483_648

    model = BlockFirstModel()
    result = build(model, corpus=sample_corpus(), checkpoint_store=saved)

    assert model.generated_blocks == ["B02", "B01"]
    assert {name for name, _ in model.calls} == {"grounded_block_internals"}
    assert result.to_dict() == baseline.to_dict()
    assert saved[mother_tree_engine.CHECKPOINT_KEY]["stages"]["block_internals"]["B02"]["atoms"][0]["order"] == 0


def test_invalid_order_never_enters_checkpoint_even_if_other_parts_are_valid():
    saved = {}
    model = BlockFirstModel()

    def ask(name, payload, operation):
        result = model(name, payload, operation)
        if name in INTERNAL_PROMPTS and payload["block"]["code"] == "B01" and not payload.get("validation_errors"):
            result["atoms"][0]["order"] = 2_147_483_648
        if name in INTERNAL_PROMPTS and payload["block"]["code"] == "B01" and payload.get("validation_errors"):
            checkpoint = saved[mother_tree_engine.CHECKPOINT_KEY]["stages"]["block_internals"]
            assert "B01" not in checkpoint
            assert "order" in str(payload["validation_errors"])
        return result

    result = build(ask, corpus=sample_corpus(), checkpoint_store=saved)
    assert model.generated_blocks.count("B01") == 2
    assert all(type(atom["order"]) is int and 0 <= atom["order"] <= 2_147_483_647 for atom in result.atoms)


def diamond_review(payload):
    first, left, right, join, *tail = [block["code"] for block in payload["blocks"]]
    paths = [(first, left), (first, right), (left, join), (right, join), *zip([join, *tail], tail)]
    return {"entry_blocks": [first], "edges": [relation(*pair) for pair in paths]}


def test_diamond_waves_are_bounded_and_assemble_in_graph_order(monkeypatch):
    model = BlockFirstModel()
    branches_ready = Barrier(2, timeout=3)
    right_finished = Event()
    observed = []
    released = []
    lock = Lock()

    def close_connections():
        assert current_thread().name.startswith("knowledge-block")
        with lock:
            released.append(current_thread().name)

    monkeypatch.setattr(mother_tree_engine.connections, "close_all", close_connections)

    def ask(name, payload, operation):
        if name == "interblock_review":
            return diamond_review(payload)
        if name not in INTERNAL_PROMPTS:
            return model(name, payload, operation)
        code = payload["block"]["code"]
        if code in {"B02", "B03"}:
            branches_ready.wait()
        if code == "B02":
            assert right_finished.wait(3)
        if code == "B04":
            assert {item["code"] for item in payload["predecessors"]} == {"B02", "B03"}
            assert {"B02", "B03"} <= set(observed)
        draft = model(name, payload, operation)
        with lock:
            observed.append(code)
        if code == "B03":
            right_finished.set()
        return draft

    saved = {}
    result = build(ask, block_concurrency=2, checkpoint_store=saved)
    assert observed[:4] == ["B01", "B03", "B02", "B04"]
    assert len(released) == len(result.blocks) and len(set(released)) == 2
    assert [block["code"] for block in result.blocks] == [f"B{i:02}" for i in range(1, 11)]
    assert [atom["code"] for atom in result.atoms][:12] == [
        f"B{block:02}-A{index}" for block in range(1, 5) for index in range(1, 4)
    ]
    assert saved[mother_tree_engine.CHECKPOINT_KEY]["stages"]["publication"] == result.to_dict()


def test_cancellation_reaches_both_workers_and_prevents_join_and_publication():
    model = BlockFirstModel()
    cancelled = Event()
    branches_ready = Barrier(2, action=cancelled.set, timeout=3)
    visited = []

    def active():
        if cancelled.is_set():
            raise StaleBuildAttempt("build cancelled")

    def ask(name, payload, operation):
        if name == "interblock_review":
            return diamond_review(payload)
        if name in INTERNAL_PROMPTS:
            code = payload["block"]["code"]
            visited.append(code)
            if code in {"B02", "B03"}:
                branches_ready.wait()
                _, check_active = current_provider_scope()
                check_active()
        return model(name, payload, operation)

    saved = {}
    with provider_scope(deadline=None, check_active=active), pytest.raises(StaleBuildAttempt, match="cancelled"):
        build(ask, block_concurrency=2, checkpoint_store=saved)
    assert set(visited) == {"B01", "B02", "B03"}
    stages = saved[mother_tree_engine.CHECKPOINT_KEY]["stages"]
    assert set(stages["block_internals"]) == {"B01"}
    assert "publication" not in stages


@pytest.mark.parametrize("category", ["json_syntax_error", "circuit_open"])
def test_only_stubborn_block_uses_pro_model(category, caplog):
    model = BlockFirstModel()
    calls = []

    def ask(name, payload, operation, *, model_override=None):
        if name in INTERNAL_PROMPTS:
            block = payload["block"]["code"]
            calls.append((block, model_override or "deepseek-flash"))
            if block == "B01" and model_override is None:
                if category == "circuit_open":
                    raise StructuredProviderFailure("flash route open", error_category=category)
                raise InvalidStructuredOutput("flash returned malformed JSON", error_category=category)
        return model(name, payload, operation)

    caplog.set_level("INFO")
    result = build(ask, corpus=sample_corpus(), fallback_model="deepseek-v4-pro")

    assert len(result.blocks) == 3
    assert calls.count(("B01", "deepseek-flash")) == (1 if category == "circuit_open" else 2)
    assert [block for block, model_name in calls if model_name == "deepseek-v4-pro"] == ["B01"]
    assert any("escalated" in record.message or getattr(record, "escalated", False) for record in caplog.records)


def test_windowed_evidence_uses_grounded_excerpts_on_a_pro_block_escalation():
    phrase = "解释原文中的利率变化。"
    corpus = build_corpus_from_project_sources([source(1, [chunk(content=phrase * 2_500)])])
    model = BlockFirstModel()
    calls = []

    def ask(name, payload, operation, *, model_override=None):
        calls.append((name, model_override))
        if name == "block_evidence_window":
            raise StructuredProviderFailure("flash route open", error_category="circuit_open")
        if name == "grounded_block_internals":
            assert model_override == "deepseek-v4-pro" and payload["chunks"] == []
            note, = payload["source_notes"]
            assert note["cite_key"] == "S1#C0" and (phrase * 2_500).startswith(note["note"])
            payload = {**payload, "chunks": payload["source_notes"]}
        return model(name, payload, operation)

    result = build(ask, corpus=corpus, fallback_model="deepseek-v4-pro")
    assert calls[-2:] == [("block_evidence_window", None), ("grounded_block_internals", "deepseek-v4-pro")]
    assert all(row["evidence_chunk_keys"] == ["S1#C0"] for row in result.atoms)


@pytest.mark.parametrize('target', ['plan_blocks', 'plan_source_blocks', 'interblock_review'])
def test_planning_stage_escalates_once_with_latest_draft_and_validation_errors(target, caplog):
    model = BlockFirstModel()
    rejected, models = [], []
    previous_key = 'previous_graph' if target == 'interblock_review' else 'previous_plan'

    def ask(name, payload, operation, *, model_override=None):
        if name != target:
            assert model_override is None
            return model(name, payload, operation)
        models.append(model_override or 'deepseek-flash')
        if rejected:
            assert payload[previous_key] == rejected[-1]
            issue, = payload['validation_errors']
            assert issue['path'] == '$' and issue['rule'] == 'invariant'
            if target == 'interblock_review':
                assert 'degree_bottlenecks=' in issue['message'] and 'mandatory degree 4 > edge_cap 3' in issue['message']
            else:
                assert f'unknown{len(rejected)}' in issue['message']
        if model_override:
            return model(name, payload, operation)
        if target == 'interblock_review':
            first, *rest = [block['code'] for block in payload['blocks']]
            children, tail = rest[:4], rest[4:]
            reply = {'entry_blocks': [first], 'edges': [
                *(relation(first, child) for child in children),
                *(relation(source, dest) for source, dest in zip([children[-1], *tail], tail)),
            ]}
            reply['edges'][0]['directness_score'] = 3 + len(rejected)
        else:
            reply = model(name, payload, operation)
            reply['blocks'][0]['module_code'] = f'unknown{len(rejected) + 1}'
        rejected.append(reply)
        return reply

    result = mother_tree_engine.run_mother_tree_pipeline(
        subject='408考研', requirements={'scope_inclusions': ['algo_design', 'cn']},
        archetype='formula_derivation_chain', ask_fn=ask, fallback_model='deepseek-v4-pro',
        corpus=sample_corpus() if target == 'plan_source_blocks' else None,
    )

    assert models == ['deepseek-flash', 'deepseek-flash', 'deepseek-v4-pro']
    assert result.atoms and load_and_validate_canonical_ir(result).to_dict() == result.to_dict()
    if target == 'interblock_review':
        assert 'interblock_review draft rejected' in caplog.text and "B01 (mandatory degree 4" in caplog.text


def test_pro_planning_failure_ends_repair_and_preserves_schema_diagnostics():
    attempts = []
    previous = {'modules': [], 'blocks': []}
    issues = [{'path': '$.blocks', 'rule': 'minItems', 'message': 'blocks must not be empty'}]

    def ask(name, payload, operation, *, model_override=None):
        assert name == 'plan_blocks'
        if attempts:
            assert payload['previous_plan'] == previous and payload['validation_errors'] == issues
        attempts.append(model_override)
        error = AIResponseError('blocks must not be empty')
        error.parsed_payload = previous
        error.issues = issues
        raise error

    with pytest.raises(PipelineRepairExhaustedError, match='plan_blocks: blocks must not be empty'):
        build(ask, archetype='formula_derivation_chain', fallback_model='deepseek-v4-pro')
    assert attempts == [None, None, 'deepseek-v4-pro']


@pytest.mark.parametrize("stage", [
    "archetype_classify", "plan_blocks", "plan_source_blocks", "interblock_review", "block_evidence_window",
    "block_internals", "grounded_block_internals",
])
def test_each_stage_retries_transient_provider_errors(stage, monkeypatch):
    model = BlockFirstModel()
    target_attempts = []
    delays = []
    monkeypatch.setattr(mother_tree_engine, "sleep", delays.append)
    corpus = None
    if stage == "block_evidence_window":
        corpus = build_corpus_from_project_sources([source(1, [chunk(content="解释利率变化与房贷成本。" * 2_500)])])
    elif stage in {"plan_source_blocks", "grounded_block_internals"}:
        corpus = sample_corpus()

    def ask(name, payload, operation):
        if name == stage:
            target_attempts.append(payload)
            if len(target_attempts) == 1:
                raise RetryableProviderFailure("temporarily rate limited", upstream_status=429,
                                               error_category="http_error", retry_after=1.5)
        if name == "block_evidence_window":
            assert payload["chunks"]
            return {"notes": [{"cite_key": payload["chunks"][0]["cite_key"], "note": "解释利率变化"}]}
        if name == "grounded_block_internals" and payload.get("source_notes"):
            payload = {**payload, "chunks": payload["source_notes"]}
        return model(name, payload, operation)

    result = build(ask, corpus=corpus)
    assert result.blocks
    assert len(target_attempts) >= 2 and target_attempts[0] == target_attempts[1]
    assert "validation_errors" not in target_attempts[1]
    assert delays == [1.5]


@pytest.mark.parametrize(("status", "category"), [
    (408, "upstream_4xx"), (409, "upstream_4xx"), (425, "upstream_4xx"), (503, "upstream_5xx"),
    (0, "connect_timeout"), (0, "read_idle_timeout"), (0, "stream_stall"),
    (0, "network"), (0, "attempt_deadline_exceeded"),
])
def test_transport_failure_classification_obeys_jitter_and_can_retry_with_time_remaining(status, category, monkeypatch):
    delay = []
    attempts = []
    monkeypatch.setattr(mother_tree_engine, "sleep", delay.append)
    monkeypatch.setattr(mother_tree_engine, "uniform", lambda low, high: 1.2)

    def ask(name, payload, operation):
        attempts.append((name, payload, operation))
        if len(attempts) < 3:
            raise AICallError("transient fixture", upstream_status=status, error_category=category)
        return {"archetype": "institution_mechanism_theory"}

    result = mother_tree_engine._call_with_transport_retry(ask, "archetype_classify", {"subject": "利率"})
    assert result["archetype"] == "institution_mechanism_theory"
    assert len(attempts) == 3 and all(row == attempts[0] for row in attempts)
    assert delay == pytest.approx([.3, .6])


def test_retry_after_larger_than_worker_window_pauses_before_another_attempt():
    from time import monotonic

    calls = []

    def ask(name, payload, operation):
        calls.append(name)
        raise RetryableProviderFailure("temporarily rate limited", upstream_status=429,
                                       error_category="http_error", retry_after=60)

    with provider_scope(deadline=monotonic() + 0.2), pytest.raises(WorkerTimeWindowExceeded):
        build(ask)
    assert calls == ["archetype_classify"]


def test_long_retry_after_does_not_hold_the_build_worker(monkeypatch):
    from time import monotonic

    calls, delays = [], []
    monkeypatch.setattr(mother_tree_engine, "sleep", delays.append)
    limited = RetryableProviderFailure("rate limited", upstream_status=429, retry_after=60)

    def ask(name, payload, operation):
        calls.append(name)
        raise limited

    with pytest.raises(RetryableProviderFailure) as unscoped:
        build(ask)
    assert unscoped.value is limited
    with provider_scope(deadline=monotonic() + 600), pytest.raises(WorkerTimeWindowExceeded) as scoped:
        build(ask)
    assert scoped.value.retry_delay == 60
    assert calls == ["archetype_classify", "archetype_classify"]
    assert not delays
