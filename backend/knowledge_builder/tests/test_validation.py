"""Exercise strict trust boundaries and repair-driving invariant reports."""
import httpx
import jsonschema
import numpy as np
import pytest

from ai_engine import config
from knowledge_builder.archetypes import get_profile
from knowledge_builder.embedding_client import _request_batch
from knowledge_builder.exceptions import ArchetypeDispatchError, EmbeddingError
from knowledge_builder.validators import (
    find_strong_cycle, validate_atoms, validate_edges, validate_grounded_citations, validate_steps,
)


def atoms_fixture(count=6):
    return [{"code": f"A{index}", "module_code": "M1", "name": f"学习点{index}",
             "goal_statement": "独立完成一个计算动作", "parent_path": "基础", "goal_type": "实操计算",
             "granularity_minutes": 4, "cognitive_level": "应用", "key_elements": ["核心要素"],
             "prerequisites_hint": [], "common_misconceptions": [], "branch_condition": ""}
            for index in range(count)]


def plan_fixture(atoms):
    return {"steps": [{"step_title": "定义", "step_role": "前置定义与公理", "branch_condition": "",
                       "core_atoms": [atom["code"] for atom in atoms[:3]], "extension_atoms": [], "intra_lines": []},
                      {"step_title": "应用", "step_role": "典型计算与建模", "branch_condition": "",
                       "core_atoms": [atom["code"] for atom in atoms[3:]], "extension_atoms": [], "intra_lines": []}],
            "narrative_summary": "、".join(atom["name"] for atom in atoms)}


def edge(source, target, strength="strong"):
    return {"from_atom": source, "to_atom": target, "edge_strength": strength,
            "relation_label": "计算输入", "rationale": "前者提供后者所需输入", "confidence": .9, "similarity": .5}


def test_profile_dispatch_and_atom_coverage():
    profile = get_profile("formula_derivation_chain")
    modules = [{"code": "M1", "title": "基础", "parent_code": None}]
    atoms = atoms_fixture()
    assert validate_atoms(atoms, modules, profile) == []
    atoms[-1]["name"] = atoms[0]["name"]
    atoms[0]["granularity_minutes"] = 7
    errors = validate_atoms(atoms, modules, profile)
    assert any("duplicate" in message for message in errors)
    assert any("granularity" in message for message in errors)
    with pytest.raises(ArchetypeDispatchError):
        get_profile("unrecognized")


def test_strong_cycle_r3_and_containment_are_reported():
    atoms = atoms_fixture()
    edges = [edge("A0", "A1"), edge("A1", "A2"), edge("A2", "A0")]
    assert len(find_strong_cycle(edges)) == 3
    errors = validate_edges(edges, atoms, get_profile("formula_derivation_chain"))
    assert any("R1" in message for message in errors)
    edges = [edge("A0", "A1"), edge("A0", "A1", "weak"), edge("A2", "A2")]
    edges[0]["relation_label"] = "组成"
    errors = validate_edges(edges, atoms, get_profile("formula_derivation_chain"))
    assert any("R5" in message for message in errors)
    assert any("duplicate" in message for message in errors)
    assert any("self-loop" in message for message in errors)


def test_strict_local_relations_reject_foreign_endpoints_and_synthesis_conflicts():
    profile = get_profile("institution_mechanism_theory")
    atoms = atoms_fixture(4)
    atoms[2]["overview_role"] = "synthesis"
    into_synthesis = edge("A0", "A2")
    assert validate_edges([into_synthesis, edge("A1", "A2")], atoms, profile, strict_rules=True) == []

    errors = validate_edges([
        into_synthesis, edge("A2", "A0", "contrast"), edge("A2", "A3"), edge("A3", "OTHER"),
    ], atoms, profile, strict_rules=True)
    assert any("mutually exclusive" in error for error in errors)
    assert any("requires at least 2" in error for error in errors)
    assert any("cannot be a strong prerequisite source" in error for error in errors)
    assert any("OTHER" in error and "unknown atom endpoint" in error for error in errors)


def test_grounded_citations_require_one_role_per_supplied_chunk():
    atom = {"code": "A1", "evidence_chunk_keys": ["S1#C0"]}
    assert not validate_grounded_citations([atom], {"S1#C0"})
    assert validate_grounded_citations([atom], {"S1#C0"}, require_roles=True) == [
        "A1: each citation must have exactly one valid evidence role",
    ]

    role = {"cite_key": "S1#C0", "role": "primary"}
    atom["evidence_roles"] = [role]
    assert not validate_grounded_citations([atom], {"S1#C0"}, require_roles=True)
    assert validate_grounded_citations([atom], {"S1#C1"}) == ["A1: unknown citation keys ['S1#C0']"]
    atom["evidence_roles"].append({**role, "role": "extension"})
    assert validate_grounded_citations([atom], {"S1#C0"}, require_roles=True)


def test_step_positive_and_same_step_transitive_coverage():
    atoms = atoms_fixture()
    plan = plan_fixture(atoms)
    plan["steps"][0]["intra_lines"] = [
        {"from_atom_code": "A0", "to_atom_code": "A1", "kind": "progression", "reason": "推导"},
        {"from_atom_code": "A1", "to_atom_code": "A2", "kind": "progression", "reason": "应用"},
    ]
    assert validate_steps(plan, atoms, [edge("A0", "A2"), edge("A2", "A3")], get_profile("formula_derivation_chain")) == []


@pytest.mark.parametrize("atom_count", [2, 3])
def test_multi_atom_block_requires_two_steps(atom_count):
    atoms = atoms_fixture(atom_count)
    plan = plan_fixture(atoms)
    plan["steps"].pop()
    errors = validate_steps(plan, atoms, [], get_profile("formula_derivation_chain"))
    assert errors == ["steps: a multi-atom block needs at least two steps"]


def test_steps_can_cover_more_than_twenty_atoms():
    from knowledge_builder.models import BlockStep

    atoms = atoms_fixture(25)
    plan = plan_fixture(atoms)
    per_step = 4
    plan["steps"] = [
        {**plan["steps"][0], "core_atoms": [atom["code"] for atom in atoms[start:start + per_step]]}
        for start in range(0, len(atoms), per_step)
    ]
    assert len(plan["steps"]) == 7
    edges = [edge("A15", "A16"), edge("A23", "A24")]
    assert validate_steps(plan, atoms, edges, get_profile("formula_derivation_chain")) == []
    BlockStep._meta.get_field("step_index").run_validators(len(plan["steps"]))


@pytest.mark.parametrize("violation", ["backward", "capacity", "lines", "missing", "duplicate", "summary", "same_step"])
def test_step_invariant_failures(violation):
    atoms = atoms_fixture()
    plan = plan_fixture(atoms)
    edges = []
    profile = get_profile("formula_derivation_chain")
    if violation == "backward":
        edges = [edge("A5", "A0")]
    elif violation == "capacity":
        plan["steps"][0]["core_atoms"] = [atom["code"] for atom in atoms[:5]]
        plan["steps"][1]["core_atoms"] = ["A5"]
    elif violation == "lines":
        plan["steps"][0]["intra_lines"] = [
            {"from_atom_code": "A0", "to_atom_code": "A1", "kind": "contrast", "reason": "比较"}
            for _ in range(4)]
    elif violation == "missing":
        plan["steps"][1]["core_atoms"].pop()
    elif violation == "duplicate":
        plan["steps"][1]["extension_atoms"].append("A0")
    elif violation == "summary":
        plan["narrative_summary"] = "学习点0"
    elif violation == "same_step":
        edges = [edge("A0", "A1")]
    assert validate_steps(plan, atoms, edges, profile)


@pytest.mark.parametrize("dimension", [384, 1024, 1536])
def test_online_embedding_dynamic_dimensions_and_normalization(monkeypatch, dimension):
    monkeypatch.setattr(config, "EMBEDDING_DIMENSIONS", dimension)
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["json"])
        data = [{"index": index, "embedding": [float(index + 1)] * dimension}
                for index in reversed(range(len(kwargs["json"]["input"])))]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    matrix = _request_batch([atom["name"] for atom in atoms_fixture()])
    assert len(calls) == 1
    assert matrix.shape == (6, dimension)
    assert matrix.dtype == np.float64
    np.testing.assert_allclose(np.linalg.norm(matrix, axis=1), 1)


@pytest.mark.parametrize("status", [400, 503])
def test_embedding_http_error_raises_typed_failure(monkeypatch, status):
    monkeypatch.setattr(httpx, "post", lambda url, **kwargs: httpx.Response(status, request=httpx.Request("POST", url)))
    with pytest.raises(EmbeddingError, match="HTTP/JSON"):
        _request_batch(["术语", "示例"])


@pytest.mark.parametrize("bad", ["zero", "nonfinite", "ragged", "index", "dimension"])
def test_embedding_malformed_response_raises(monkeypatch, bad):
    monkeypatch.setattr(config, "EMBEDDING_DIMENSIONS", 2)

    def post(url, **kwargs):
        rows = [{"index": index, "embedding": [1., 2.]} for index in range(len(kwargs["json"]["input"]))]
        if bad == "zero":
            rows[0]["embedding"] = [0., 0.]
        elif bad == "nonfinite":
            rows[0]["embedding"] = [np.nan, 1.]
        elif bad == "ragged":
            rows[0]["embedding"] = [1.]
        elif bad == "index":
            rows[0]["index"] = 1
        else:
            for row in rows:
                row["embedding"] = [1.]
        response = httpx.Response(200, request=httpx.Request("POST", url))
        response.json = lambda: {"data": rows}
        return response

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(EmbeddingError):
        _request_batch(["术语", "示例"])


@pytest.mark.parametrize(("title", "name", "goal_type"), [
    ("数据结构", "折半查找", "实操计算"),
    ("网络层与路由", "转发表查找", "机制分析"),
    ("计算机网络", "路由表查找", "机制分析"),
    ("数据结构", "查找失效排查", "排错诊断"),
])
def test_diagnostic_atoms_allow_empty_branch_conditions(title, name, goal_type):
    atoms = atoms_fixture()
    atoms[0].update(name=name, goal_type=goal_type)
    modules = [{"code": "M1", "title": title, "parent_code": ""}]
    profile = get_profile("taskflow_diagnostic_tree")
    assert validate_atoms(atoms, modules, profile) == []


@pytest.mark.parametrize("step_role", ["典型计算与建模", "路由表查找"])
def test_diagnostic_steps_allow_empty_branch_conditions(step_role):
    atoms = atoms_fixture()
    plan = plan_fixture(atoms)
    plan["steps"][1]["step_role"] = step_role
    assert validate_steps(plan, atoms, [], get_profile("taskflow_diagnostic_tree")) == []


@pytest.mark.parametrize("target", ["atom", "step"])
def test_branch_conditions_preserve_string_contract(target):
    from knowledge_builder.canonical_ir import load_and_validate_canonical_ir
    from knowledge_builder.exceptions import InvariantViolationError
    from knowledge_builder.schemas import STEP, UNGROUNDED_ATOM

    atoms = atoms_fixture()
    plan = plan_fixture(atoms)
    payload = {
        "version": 1,
        "subject": "408 数据结构",
        "archetype": "taskflow_diagnostic_tree",
        "modules": [{"code": "M1", "title": "查找"}],
        "atoms": atoms,
        "blocks": [{"code": "ds_search", "module_code": "M1", "short_title": "查找", "core_question": "如何查找？"}],
        "plans": {"ds_search": plan},
    }
    row, schema = {"atom": (atoms[0], UNGROUNDED_ATOM), "step": (plan["steps"][0], STEP)}[target]
    branch_schema = schema["properties"]["branch_condition"]
    jsonschema.validate(row["branch_condition"], branch_schema)
    load_and_validate_canonical_ir(payload)

    row["branch_condition"] = 1
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(row["branch_condition"], branch_schema)
    with pytest.raises(InvariantViolationError, match=r"branch_condition must be a string"):
        load_and_validate_canonical_ir(payload)


def test_bge_model_omits_dimensions_param_for_siliconflow(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1")
    monkeypatch.setattr(config, "EMBEDDING_MODEL", "BAAI/bge-m3")
    monkeypatch.setattr(config, "EMBEDDING_DIMENSIONS", 8)
    bodies = []

    def post(url, **kwargs):
        assert url == "https://api.siliconflow.cn/v1/embeddings"
        bodies.append(kwargs["json"])
        data = [{"index": idx, "embedding": [float(idx + 1)] * 8} for idx in range(len(kwargs["json"]["input"]))]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    matrix = _request_batch([atom["name"] for atom in atoms_fixture()])
    assert all("dimensions" not in body for body in bodies)
    assert matrix.shape == (6, 8)


def test_qwen3_model_sends_dimensions_and_normalizes_full_endpoint(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1/embeddings/")
    monkeypatch.setattr(config, "EMBEDDING_MODEL", "Qwen/Qwen3-Embedding-0.6B")
    monkeypatch.setattr(config, "EMBEDDING_DIMENSIONS", 6)
    bodies = []

    def post(url, **kwargs):
        assert url == "https://api.siliconflow.cn/v1/embeddings"
        bodies.append(kwargs["json"])
        data = [{"index": idx, "embedding": [1.0] * 6} for idx in range(len(kwargs["json"]["input"]))]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    matrix = _request_batch([atom["name"] for atom in atoms_fixture()])
    assert all(body["dimensions"] == 6 for body in bodies)
    assert matrix.shape == (6, 6)


def test_zero_configured_dimensions_discovers_native_dimension_dynamically(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1")
    monkeypatch.setattr(config, "EMBEDDING_MODEL", "Qwen/Qwen3-Embedding-4B")
    monkeypatch.setattr(config, "EMBEDDING_DIMENSIONS", 0)
    bodies = []

    def post(url, **kwargs):
        bodies.append(kwargs["json"])
        data = [{"index": idx, "embedding": [2.0] * 12} for idx in range(len(kwargs["json"]["input"]))]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    matrix = _request_batch([atom["name"] for atom in atoms_fixture()])
    assert all("dimensions" not in body for body in bodies)
    assert matrix.shape == (6, 12)


def test_embedding_http_error_surfaces_provider_body(monkeypatch):
    def post(url, **kwargs):
        return httpx.Response(400, text='{"message":"dimensions unsupported"}', request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(EmbeddingError, match="dimensions unsupported"):
        _request_batch(["术语", "示例"])


def test_knowledge_builder_tasks_all_use_flash_tier(monkeypatch):
    monkeypatch.delenv("AI_MODEL_GENERATE_KNOWLEDGE_TREE", raising=False)
    monkeypatch.delenv("AI_MODEL_KNOWLEDGE_TREE_DISPATCH", raising=False)
    monkeypatch.delenv("AI_MODEL_SCHEMA_REPAIR", raising=False)
    monkeypatch.delenv("AI_MODEL_FAST", raising=False)
    for task in ("knowledge_tree_dispatch", "knowledge_tree_decompose", "knowledge_tree_edges",
                 "knowledge_tree_repair", "knowledge_tree_block"):
        assert config.get_model_for_task(task)["model"] == config.FALLBACK_FAST


def test_outline_normalization_derives_canonical_paths_and_rejects_broken_trees():
    from knowledge_builder.exceptions import InvariantViolationError
    from knowledge_builder.canonical_ir import normalize_modules

    normalized = normalize_modules([
        {"code": "M1.1", "parent_code": "M1", "title": "第二节", "path": "x/y", "depth": 0, "order": 1},
        {"code": "M1", "parent_code": "", "title": "第一章", "path": "ignored", "depth": 9, "order": 1},
    ])
    assert [m["code"] for m in normalized] == ["M1", "M1.1"]
    assert normalized[0]["depth"] == 1 and normalized[0]["path"] == "第一章"
    assert normalized[1]["depth"] == 2 and normalized[1]["path"] == "第一章 > 第二节"

    with pytest.raises(InvariantViolationError, match="cycle"):
        normalize_modules([
            {"code": "A", "parent_code": "B", "title": "A", "path": "A", "depth": 1, "order": 1},
            {"code": "B", "parent_code": "A", "title": "B", "path": "B", "depth": 2, "order": 2},
        ])


def test_ask_retries_once_on_schema_error_and_then_raises(monkeypatch):
    from ai_engine.ai_service import AIService
    from knowledge_builder.exceptions import AIResponseError
    from knowledge_builder.prompts import ask

    prompts = []

    def flaky(**kwargs):
        prompts.append(kwargs["user_prompt"])
        if len(prompts) == 1:
            return {"archetype": "wrong_enum"}
        return {"archetype": "institution_mechanism_theory"}

    monkeypatch.setattr(AIService, "structured_output", flaky)
    assert ask("archetype_classify", {"subject": "PE"}, "knowledge_tree_dispatch") == {"archetype": "institution_mechanism_theory"}
    assert len(prompts) == 2 and "schema_error" in prompts[1]

    monkeypatch.setattr(AIService, "structured_output", lambda **kwargs: {"archetype": "still_wrong"})
    with pytest.raises(AIResponseError, match="invalid structured response"):
        ask("archetype_classify", {"subject": "PE"}, "knowledge_tree_dispatch")


def test_render_messages_keeps_block_context_out_of_the_system_prefix():
    from knowledge_builder.prompts import render_messages

    profile = get_profile("institution_mechanism_theory").as_dict()
    context = {"subject": "私募", "requirements": {"scope": "募集"}, "profile": profile, "track": "fast"}
    first = {
        **context, "block": {"code": "B01", "short_title": "核心定义"},
        "chunks": [{"cite_key": "S1#C0", "text": "适用对象"}], "predecessors": [],
    }
    second = {
        **context, "block": {"code": "B02", "short_title": "信息披露"},
        "chunks": [{"cite_key": "S1#C1", "text": "披露义务"}],
        "predecessors": [{"code": "B01", "short_title": "核心定义"}],
    }
    system_first, user_first = render_messages("grounded_block_internals", first)
    system_second, user_second = render_messages("grounded_block_internals", second)
    assert system_first == system_second
    assert '"subject":"私募"' in system_first and "S1#C0" not in system_first
    assert '"chunks":' in user_first and "适用对象" in user_first and "披露义务" not in user_first
    assert '"predecessors":' in user_second and "核心定义" in user_second and "披露义务" in user_second


def test_validate_steps_reports_exact_coverage_diffs():
    atoms = atoms_fixture(4)
    plan = {
        "steps": [
            {"step_title": "步一", "step_role": "核心概念", "branch_condition": "", "core_atoms": ["A0", "A0", "AX"], "extension_atoms": [], "intra_lines": []},
            {"step_title": "步二", "step_role": "传导机制", "branch_condition": "", "core_atoms": ["A1"], "extension_atoms": [], "intra_lines": []},
        ],
        "narrative_summary": "学习点0 学习点1 学习点2 学习点3",
    }
    errors = validate_steps(plan, atoms, [], get_profile("institution_mechanism_theory"))
    coverage = [msg for msg in errors if msg.startswith("coverage:")]
    assert len(coverage) == 1
    assert "missing=['A2', 'A3']" in coverage[0]
    assert "duplicated=['A0']" in coverage[0]
    assert "unknown=['AX']" in coverage[0]


def test_call_ai_logs_cached_tokens_from_usage(monkeypatch):
    from unittest.mock import Mock
    from ai_engine import service

    events = []
    fake_resp = Mock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 50, "prompt_cache_hit_tokens": 1024, "prompt_cache_miss_tokens": 176},
    }
    monkeypatch.setattr(service, "get_model_for_task", lambda op: {"api_key": "k", "base_url": "https://example.com", "model": "deepseek-v4-flash", "thinking": None})
    monkeypatch.setattr(service._session, "post", lambda *args, **kwargs: fake_resp)
    monkeypatch.setattr(service, "record_ai_operation", lambda **kwargs: events.append(kwargs))

    service.AIEngine.call_ai([{"role": "user", "content": "hi"}], operation="knowledge_tree_edges")
    assert events[0]["metadata"]["cached_tokens"] == 1024
    assert events[0]["metadata"]["cache_miss_tokens"] == 176
    fake_resp.json.return_value.pop("usage")
    service.AIEngine.call_ai([{"role": "user", "content": "hi"}], operation="knowledge_tree_edges")
    assert not {"prompt_tokens", "completion_tokens"} & events[1]["metadata"].keys()
