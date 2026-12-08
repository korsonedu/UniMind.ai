from copy import deepcopy
import json

import pytest
from jsonschema import ValidationError

from ai_assistant.services.runtime.ulr_structured import InvalidStructuredOutput
from knowledge_builder.archetypes import get_profile
from knowledge_builder.block_internals import generate_block_internals
from knowledge_builder.canonical_ir import load_and_validate_canonical_ir
from knowledge_builder.draft_compiler import compile_atom_edges, compile_atoms, normalize_draft
from knowledge_builder.exceptions import PipelineRepairExhaustedError
from knowledge_builder.tests.test_block_internals import _chunk
from knowledge_builder.tests.test_mother_tree_engine import BlockFirstModel, PROFILE, local_edge
from knowledge_builder.tests.test_pipeline_e2e import SemanticFixture


BLOCK = {
    "code": "B1", "module_code": "M1", "short_title": "利率", "core_question": "利率如何比较？",
}
PREDECESSORS = [{"code": "P1", "short_title": "资金成本", "core_atoms": [{"code": "P1-A1", "name": "折现率"}]}]


def slim_reply(reply, *, grounded=False):
    """Translate the existing model fixture to the semantic-only tool contract."""
    reply = deepcopy(reply)
    codes = {atom["code"]: atom["code"].rsplit("-", 1)[-1] for atom in reply["atoms"]}
    for atom in reply["atoms"]:
        atom["id"] = codes[atom.pop("code")]
        if grounded:
            atom["citations"] = atom["evidence_roles"]
        for key in ("module_code", "order", "parent_path", "evidence_chunk_keys", "evidence_roles"):
            atom.pop(key)
    for edge in reply["atom_edges"]:
        for field in ("from_atom", "to_atom"):
            edge[field] = codes[edge[field]]
    for step in reply["plan"]["steps"]:
        step.pop("intra_lines", None)
        for field in ("core_atoms", "extension_atoms"):
            step[field] = [codes[code] for code in step[field]]
    for row in reply["interface_bindings"]:
        row["to_atom"] = codes[row["to_atom"]]
        del row["from_block"], row["target_step_index"]
    if not reply["interface_bindings"]:
        del reply["interface_bindings"]
    return reply


def draft(*, predecessors=(), chunks=(), atom_count=3, module_path="路由 > 常规"):
    model = BlockFirstModel(atom_counts={BLOCK["code"]: atom_count})
    return slim_reply(model("block_internals", {
        "block": BLOCK, "module_path": module_path, "predecessors": predecessors, "chunks": chunks,
    }, "knowledge_tree_block"), grounded=bool(chunks))


def generate(call, *, predecessors=(), chunks=(), profile=PROFILE):
    return generate_block_internals(
        call, {"subject": "金融"}, BLOCK, "路由 > 常规", predecessors, chunks, get_profile(profile),
    )


def test_semantic_draft_compiles_and_projects_legacy_echoes():
    reply = draft(predecessors=PREDECESSORS)
    first = reply["atoms"][0]
    first.update(id="B1-A1", name="  Ａ组利率  ", module_code="M1", order=1.0, parent_path="路由 > 常规",
                 granularity_minutes=4.0, point_question="  如何比较利率  ",
                 parent_question="如何折现", evidence_chunk_keys=[], evidence_roles=[])
    first["key_elements"] = ["  通胀  ", "通胀"]
    first["covered_concepts"] = ["名义利率", "名义利率"]
    reply["atom_edges"].append(deepcopy(reply["atom_edges"][0]))
    reply["plan"]["steps"][0]["step_index"] = 1.0
    reply["plan"]["narrative_summary"] = "先看[A1]，再联系{A2}。"
    reply["interface_bindings"][0].update(from_block="P1", to_block="B1", target_step_index=2.0)
    result = generate(lambda *_: deepcopy(reply), predecessors=PREDECESSORS)

    first, second, third = result["atoms"]
    assert first["name"] == "Ａ组利率"
    assert first["point_question"] == "如何比较利率？"
    assert first["parent_question"] == "如何折现？"
    assert first["key_elements"] == ["通胀"] and first["covered_concepts"] == ["名义利率"]
    assert first["parent_path"] == "路由 > 常规"
    assert type(first["order"]) is type(first["granularity_minutes"]) is int
    assert first["evidence_chunk_keys"] == first["evidence_roles"] == []
    assert [row["code"] for row in result["atoms"]] == ["B1-A1", "B1-A2", "B1-A3"]
    edge, = result["atom_edges"]
    assert (edge["from_atom"], edge["to_atom"]) == ("B1-A1", "B1-A2")
    step = result["plan"]["steps"][0]
    line, = step["intra_lines"]
    assert (line["from_atom_code"], line["to_atom_code"], line["kind"]) == ("B1-A1", "B1-A2", "progression")
    narrative = result["plan"]["narrative_summary"]
    assert narrative.startswith(f"先看{first['name']}，再联系{second['name']}。")
    assert third["name"] in narrative
    binding, = result["interfaces"]
    assert (binding["from_block"], binding["to_block"], binding["target_step_index"]) == ("P1", "B1", 2)


def test_draft_normalization_and_compilation_preserve_unicode_math_in_teaching_text():
    sentence = "令 x₁ = σ²，再求 x₁²。"
    reply = draft(predecessors=PREDECESSORS, module_path="α₁ > H₂O")
    prose = {
        "name": "H₂O 中的 α₁", "goal_statement": sentence,
        "point_question": "如何计算 x₁²？", "parent_question": "σ² 与 H₂O 如何关联？",
        "key_elements": ["x²", "H₂O"], "prerequisites_hint": ["已知 α₁"],
        "common_misconceptions": ["x₁² 与 x² 不同"], "branch_condition": "当 α₁ > 0 时",
        "covered_concepts": ["x₁²", "σ²"],
    }
    reply["atoms"][0].update(prose, id="Ａ１", module_code="Ｍ１", parent_path="α₁ > H₂O", overview_role="ｃｏｎｃｒｅｔｅ")
    reply["atom_edges"][0].update(from_atom="Ａ１", relation_label="α₁ 的后续计算", rationale=sentence)
    first_step = {"step_title": "求 x₁²", "step_role": "使用 σ²", "branch_condition": "当 α₁ > 0 时"}
    reply["plan"]["steps"][0].update(first_step)
    names = "、".join(atom["name"] for atom in reply["atoms"])
    summary = f"{sentence}保留数学记号 [A₁]，再学习{names}。"
    reply["plan"]["narrative_summary"] = summary
    reply["interface_bindings"][0]["bridge_explanation"] = sentence
    context = {"block": BLOCK, "module_path": "α₁ > H₂O", "predecessors": PREDECESSORS}

    normalized = normalize_draft("block_internals", reply, context)
    assert normalized["atoms"][0]["id"] == "A1"
    assert normalized["atoms"][0]["overview_role"] == "concrete"
    result = generate_block_internals(
        lambda *_: deepcopy(reply), {"subject": "金融"}, BLOCK, context["module_path"], PREDECESSORS,
        (), get_profile(PROFILE),
    )
    for first in (normalized["atoms"][0], result["atoms"][0]):
        assert {field: first[field] for field in prose} == prose
    for compiled in (normalized, result):
        edge = compiled["atom_edges"][0]
        assert edge["relation_label"] == "α₁ 的后续计算"
        assert edge["rationale"] == sentence
        step = compiled["plan"]["steps"][0]
        assert {field: step[field] for field in first_step} == first_step
        assert compiled["plan"]["narrative_summary"] == summary
    assert result["plan"]["steps"][0]["intra_lines"][0]["reason"] == sentence
    assert normalized["interface_bindings"][0]["bridge_explanation"] == result["interfaces"][0]["bridge_explanation"] == sentence


def test_planning_preserves_unicode_math_in_titles_and_module_paths():
    reply = {
        "modules": [{"code": "Ｍ１", "title": "理解 H₂O 与 α₁", "parent_code": "", "path": "理解 H₂O 与 α₁"}],
        "blocks": [{"code": "Ｂ１", "module_code": "Ｍ１", "short_title": "推导 σ²", "core_question": "如何求 x₁²？"}],
    }

    normalized = normalize_draft("plan_blocks", reply, {})

    assert normalized["modules"] == [{"code": "M1", "title": "理解 H₂O 与 α₁", "parent_code": ""}]
    assert normalized["blocks"] == [{"code": "B1", "module_code": "M1", "short_title": "推导 σ²", "core_question": "如何求 x₁²？"}]


@pytest.mark.parametrize(("field", "value"), [("to_block", "OTHER"), ("unexpected_guide", True),
                                               ("target_step_index", 99)])
def test_interface_projection_rejects_conflicts_and_unknown_fields(field, value):
    reply = draft(predecessors=PREDECESSORS)
    reply["interface_bindings"][0][field] = value

    def call(name, payload):
        if name == "repair_block_interfaces":
            return {"interface_bindings": deepcopy(reply["interface_bindings"])}
        return deepcopy(reply)

    with pytest.raises(PipelineRepairExhaustedError, match=field):
        generate(call, predecessors=PREDECESSORS)


def test_large_same_step_strong_chain_is_rebalanced_without_changing_teaching_atoms():
    reply = draft(atom_count=4)
    reply["atom_edges"] = [local_edge(f"A{i}", f"A{i + 1}") for i in range(1, 4)]
    first = reply["plan"]["steps"][0]
    first["core_atoms"] = ["A1", "A2", "A3", "A4"]
    reply["plan"]["steps"] = [first]
    calls = []

    def call(name, payload):
        calls.append(name)
        return reply

    result = generate(call)
    assert calls == ["block_internals"]
    steps = result["plan"]["steps"]
    assert len(steps) >= 2
    assert [code for step in steps for code in step["core_atoms"]] == [f"B1-A{i}" for i in range(1, 5)]
    assert sum(len(step["intra_lines"]) for step in steps) <= len(result["atoms"]) // 2
    for step in steps:
        codes = set(step["core_atoms"] + step["extension_atoms"])
        assert len(codes) <= 4
        assert {(line["from_atom_code"], line["to_atom_code"]) for line in step["intra_lines"]} == {
            (edge["from_atom"], edge["to_atom"]) for edge in result["atom_edges"]
            if {edge["from_atom"], edge["to_atom"]} <= codes
        }


def contrast_line(source, target, reason):
    return {"from_atom_code": source, "to_atom_code": target, "kind": "contrast", "reason": reason}


def test_b11_echoed_cross_step_contrast_survives_rebalance_as_prose_and_publishes():
    block = {**BLOCK, "code": "B11"}
    reply = draft(atom_count=8)
    first, last = reply["plan"]["steps"]
    reply["plan"]["steps"] = [first, {**last, "core_atoms": ["A5"]},
                              {**last, "core_atoms": ["A6", "A7", "A8"]}]
    reply["atom_edges"] = [local_edge(f"A{i}", f"A{i + 1}") for i in (1, 2, 3, 6, 7)]
    note = "比较分组交换与电路交换的适用场景"
    reply["plan"]["steps"][2]["intra_lines"] = [
        contrast_line("A1", "B11-A6", note),
        contrast_line("A6", "A1", note),
        contrast_line("A6", "A6", "无效自环"),
        contrast_line("A6", "A99", "无效端点"),
    ]
    projected = []
    normalized = normalize_draft("block_internals", reply, {"block": block}, on_projection=projected.append)
    assert "intra_lines" not in normalized["plan"]["steps"][2]
    assert projected == [1]

    calls = []

    def call(name, payload):
        calls.append(name)
        return reply

    compiled = generate_block_internals(call, {"subject": "408 考研"}, block, "路由 > 常规",
                                        (), (), get_profile(PROFILE))
    assert calls == ["block_internals"]
    plan = compiled["plan"]
    assert len(plan["steps"]) == 4  # Five same-step strong edges need rebalancing to fit four lines.
    assert sum(len(step["intra_lines"]) for step in plan["steps"]) <= 4
    assert plan["narrative_summary"].count(note) == 1
    assert "无效" not in plan["narrative_summary"]
    canonical = load_and_validate_canonical_ir({
        "version": 1, "subject": "408 考研", "track": "ungrounded", "archetype": PROFILE,
        "modules": [{"code": "M1", "title": "路由 > 常规"}],
        "blocks": [{**block, "is_entry_block": True}], "atoms": compiled["atoms"],
        "atom_edges": compiled["atom_edges"], "plans": {"B11": plan},
    })
    assert canonical.plans["B11"] == plan


def test_slim_plan_projects_strong_then_contrast_edges_within_the_global_line_budget():
    reply = draft(atom_count=6)
    first, last = reply["plan"]["steps"]
    assert all("intra_lines" not in step for step in (first, last))
    reply["atom_edges"] = [
        local_edge("A1", "A2"), local_edge("A3", "A4"),
        {**local_edge("A2", "A3"), "edge_strength": "contrast"},
        {**local_edge("A1", "A4"), "edge_strength": "contrast"},
        {**local_edge("A2", "A5"), "edge_strength": "weak"},
        {**local_edge("A4", "A6"), "edge_strength": "weak"},
    ]

    plan = generate(lambda *_: reply)["plan"]
    assert plan == generate(lambda *_: deepcopy(reply))["plan"]
    assert len(plan["steps"]) == 2
    first, last = plan["steps"]
    assert [(line["from_atom_code"], line["to_atom_code"], line["kind"]) for line in first["intra_lines"]] == [
        ("B1-A1", "B1-A2", "progression"), ("B1-A3", "B1-A4", "progression"), ("B1-A2", "B1-A3", "contrast"),
    ]
    assert last["intra_lines"] == []


def test_legacy_same_step_contrasts_use_leftover_slots_without_splitting_steps():
    reply = draft(atom_count=4)
    first = reply["plan"]["steps"][0]
    first["intra_lines"] = [
        contrast_line("A1", "A3", "比较定义"),
        contrast_line("A3", "A1", "比较定义"),
        contrast_line("A2", "A3", "比较应用"),
    ]

    plan = generate(lambda *_: reply)["plan"]
    assert [step["core_atoms"] for step in plan["steps"]] == [
        ["B1-A1", "B1-A2", "B1-A3"], ["B1-A4"],
    ]
    assert [line["kind"] for line in plan["steps"][0]["intra_lines"]] == ["progression", "contrast"]
    assert plan["steps"][0]["intra_lines"][1]["reason"] == "比较定义"
    assert "比较应用" in plan["narrative_summary"]


def test_atom_edge_deduplication_keeps_directional_edges_and_distinct_rationales():
    contrast = {**local_edge("A1", "A2"), "edge_strength": "contrast"}
    reverse = {**contrast, "from_atom": "B1-A2", "to_atom": "B1-A1"}
    different = {**reverse, "rationale": "另一个需要辨析的情形"}
    directed = local_edge("A1", "A3")
    reverse_directed = local_edge("A3", "A1")
    aliases = {f"A{index}": f"B1-A{index}" for index in range(1, 4)}

    edges = compile_atom_edges([contrast, reverse, different, directed, reverse_directed], aliases)

    assert [(edge["from_atom"], edge["to_atom"], edge["rationale"]) for edge in edges] == [
        ("B1-A1", "B1-A2", contrast["rationale"]), ("B1-A2", "B1-A1", different["rationale"]),
        ("B1-A1", "B1-A3", directed["rationale"]), ("B1-A3", "B1-A1", reverse_directed["rationale"]),
    ]


def test_one_contrast_is_valid_for_three_atoms():
    reply = draft()
    reply["atom_edges"].append({**local_edge("A1", "A3"), "edge_strength": "contrast"})
    result = generate(lambda *_: reply)
    assert [row["edge_strength"] for row in result["atom_edges"]] == ["strong", "contrast"]


def test_graft_compilation_keeps_existing_codes_and_remaps_colliding_short_ids():
    original = draft(atom_count=1)
    historical = generate(lambda *_: original)
    reply = deepcopy(original)
    reply["atoms"][0]["name"] = "名义利率及通胀"
    first, = reply["plan"]["steps"]
    reply["plan"]["steps"] = [{**first, "core_atoms": ["B1-A1"]}, first]
    reply["atom_edges"] = [local_edge("B1-A1", "A1")]

    result = generate_block_internals(
        lambda *_: reply, {"subject": "金融"}, BLOCK, "路由 > 常规", (), (), get_profile(PROFILE),
        existing_atoms=historical["atoms"],
    )

    first, second = result["atoms"]
    assert first == historical["atoms"][0]
    assert (second["code"], second["name"]) == ("B1-A2", "名义利率及通胀")
    edge, = result["atom_edges"]
    assert (edge["from_atom"], edge["to_atom"]) == ("B1-A1", "B1-A2")


@pytest.mark.parametrize("code", ["A1", "B1-A1"])
def test_graft_compiler_rejects_a_draft_id_exactly_matching_an_existing_atom_code(code):
    atom = {**draft(atom_count=1)["atoms"][0], "id": code}

    with pytest.raises(ValidationError, match="already an existing atom code"):
        compile_atoms([atom], block=BLOCK, module_path="路由 > 常规", existing_atoms=[{"code": code}])


def test_draft_normalization_is_idempotent_and_does_not_mutate_input():
    original = draft(predecessors=PREDECESSORS)
    original["atoms"][0].update(module_code="M1", granularity_minutes=4.0)
    original["interface_bindings"][0].update(from_block="P1", to_block="B1", target_step_index=2.0)
    context = {"block": BLOCK, "module_path": "路由 > 常规", "predecessors": PREDECESSORS}
    snapshot = deepcopy(original)

    normalized = normalize_draft("block_internals", original, context)
    assert normalize_draft("block_internals", normalized, context) == normalized
    assert original == snapshot


def test_empty_window_notes_fall_back_to_assigned_excerpt_prefixes_and_valid_citations():
    phrase = "资料原文描述利率变化。"
    chunks = [_chunk(0, f"  {phrase}" * 3500), _chunk(1, "另一份关于通胀率的原文。")]
    calls = []

    def call(name, payload):
        calls.append(name)
        if name == "block_evidence_window":
            return {"notes": []}
        assert name == "grounded_block_internals" and payload["chunks"] == []
        notes = payload["source_notes"]
        assert {row["cite_key"] for row in notes} == {chunk.cite_key for chunk in chunks}
        originals = {chunk.cite_key: " ".join(chunk.content.split()) for chunk in chunks}
        assert all(row["note"].strip() and originals[row["cite_key"]].startswith(row["note"]) for row in notes)
        result = draft(chunks=notes)
        result["atoms"][0]["citations"].append(deepcopy(result["atoms"][0]["citations"][0]))
        return result

    result = generate(call, chunks=chunks)
    assert calls.count("block_evidence_window") > 1 and calls.count("grounded_block_internals") == 1
    assert all(set(row["evidence_chunk_keys"]) == {"S1#C0", "S1#C1"} for row in result["atoms"])
    assert all(len(row["evidence_roles"]) == 2 for row in result["atoms"])


def test_only_invalid_interfaces_are_replaced():
    valid = draft(predecessors=PREDECESSORS)
    damaged = deepcopy(valid)
    damaged["interface_bindings"][0]["from_atom"] = "P1-A99"
    calls = []

    def call(name, payload):
        calls.append(name)
        if name == "block_internals":
            return damaged
        assert name == "repair_block_interfaces"
        assert "P1-A99" in str(payload["validation_errors"])
        assert payload["atoms"] and payload["plan"]["steps"] and payload["predecessors"] == PREDECESSORS
        return {"interface_bindings": valid["interface_bindings"]}

    assert generate(call, predecessors=PREDECESSORS) == generate(lambda *_: valid, predecessors=PREDECESSORS)
    assert calls == ["block_internals", "repair_block_interfaces"]


def test_edge_delta_removes_cycle_and_preserves_atoms_and_steps():
    valid = draft()
    valid["plan"]["steps"][-1]["intra_lines"] = [contrast_line("A1", "A3", "比较两步的应用条件")]
    damaged = deepcopy(valid)
    damaged["atom_edges"] += [local_edge("A2", "A1")]
    calls = []

    def call(name, payload):
        calls.append(name)
        if name == "block_internals":
            return damaged
        assert name == "repair_block_edges"
        assert "cycle" in str(payload["validation_errors"])
        return {"remove": [{"from_atom": "A2", "to_atom": "A1"}], "upsert": []}

    assert generate(call) == generate(lambda *_: valid)
    assert calls == ["block_internals", "repair_block_edges"]


@pytest.mark.parametrize("handoff", ["none", "keep", "repair"])
def test_plan_repair_locks_atoms_and_edges_and_reanchors_interfaces(handoff):
    from knowledge_builder.schemas import schema_for

    predecessors = () if handoff == "none" else PREDECESSORS
    valid = draft(predecessors=predecessors)
    damaged = deepcopy(valid)
    damaged["plan"]["steps"][0]["core_atoms"].remove("A2")
    first, last = valid["plan"]["steps"]
    valid["plan"]["steps"] = [{**first, "core_atoms": ["A1"]}, {**first, "core_atoms": ["A2"]}, last]
    if handoff == "keep":
        damaged["interface_bindings"][0]["target_step_index"] = 2
    if handoff == "repair":
        damaged["interface_bindings"][0]["from_atom"] = "P1-A99"
    expected = generate(lambda *_: valid, predecessors=predecessors)
    calls = []

    def call(name, payload):
        calls.append(name)
        if name == "block_internals":
            return damaged
        assert name == "block_plan_and_interfaces"
        assert "missing=['B1-A2']" in str(payload["validation_errors"])
        assert payload["atoms"] == expected["atoms"]
        assert payload["atom_edges"] == expected["atom_edges"]
        assert payload["previous_reply"]["plan"]["steps"]
        schema = schema_for(name, payload)
        assert ("interface_bindings" in schema["required"]) == (handoff == "repair")
        if handoff == "keep":
            assert payload["previous_interface_bindings"][0]["to_atom"] == "B1-A3"
        patch = {"plan": valid["plan"]}
        if handoff == "repair":
            assert "P1-A99" in str(payload["validation_errors"])
            patch["interface_bindings"] = valid["interface_bindings"]
        return patch

    result = generate(call, predecessors=predecessors)
    assert result == expected
    assert calls == ["block_internals", "block_plan_and_interfaces"]
    if predecessors:
        assert result["interfaces"][0]["target_step_index"] == 3


def test_repair_log_correlates_provider_request_and_reports_validation_error(monkeypatch, settings, caplog):
    from ai_engine.service import AIEngine
    from knowledge_builder.prompts import ask

    settings.UNIMIND_LEARNING_RUNTIME = "ulr"
    valid = draft()
    damaged = deepcopy(valid)
    damaged["plan"]["steps"][0]["core_atoms"].remove("A2")
    damaged["plan"]["steps"][-1]["intra_lines"] = [contrast_line("A1", "A3", "比较应用")]
    requests = []

    def provider(messages, *, tools, request_id, **kwargs):
        tool = tools[0]["function"]
        name = tool["name"]
        requests.append((name, request_id))
        assert "intra_lines" not in tool["parameters"]["properties"]["plan"]["properties"]["steps"]["items"]["properties"]
        assert "intra_lines" not in messages[0]["content"]
        payload = damaged if name == "block_internals" else {"plan": valid["plan"]}
        return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"id": name, "function": {"name": name, "arguments": json.dumps(payload)}},
        ]}}]}

    monkeypatch.setattr(AIEngine, "call_provider", provider)
    caplog.set_level("INFO", logger="knowledge_builder.block_internals")
    caplog.set_level("INFO", logger="ai_engine.observability")
    generate(lambda name, payload: ask(name, payload, "knowledge_tree_block", max_attempts=1))

    (initial, request_id), (repair, repair_id) = requests
    assert (initial, repair) == ("block_internals", "block_plan_and_interfaces")
    assert request_id and repair_id and request_id != repair_id
    summary, = [record.message for record in caplog.records if "Repairing knowledge builder block" in record.message]
    assert f"request_id={request_id}" in summary
    assert "sections=['plan']" in summary and "missing=['B1-A2']" in summary
    assert any(request_id in record.message and "'projected_fields': '1'" in record.message
               for record in caplog.records)


def test_schema_repair_keeps_actionable_details_when_the_previous_reply_exceeds_request_budget():
    from knowledge_builder.prompts import request_fits

    valid = draft()
    large = {**deepcopy(valid), "unknown_summary_field": "这是模型返回的额外字段。" * 10_000}
    calls = []

    def call(name, payload):
        calls.append(name)
        if len(calls) == 1:
            return large
        assert request_fits(name, payload, "knowledge_tree_block")
        assert "unknown_summary_field" in str(payload["validation_errors"])
        assert payload["previous_reply"] != large
        assert "A1" in str(payload["previous_reply"])
        return valid

    result = generate(call)
    assert calls == ["block_internals", "block_internals"] and len(result["atoms"]) == 3


def test_length_truncation_generates_validated_atoms_before_requesting_plan_and_interfaces():
    valid = draft(predecessors=PREDECESSORS, atom_count=25)
    calls = []

    def call(name, payload):
        calls.append(name)
        if name == "block_internals":
            raise InvalidStructuredOutput("length", error_category="truncated_length")
        if name == "block_atoms_and_edges":
            return {key: valid[key] for key in ("atoms", "atom_edges")}
        assert name == "block_plan_and_interfaces"
        assert len(payload["atoms"]) == 25 and payload["atoms"][-1]["code"] == "B1-A25"
        assert payload["atom_edges"][0]["to_atom"] == "B1-A2"
        return {key: valid[key] for key in ("plan", "interface_bindings")}

    assert generate(call, predecessors=PREDECESSORS) == generate(lambda *_: valid, predecessors=PREDECESSORS)
    assert calls == ["block_internals", "block_atoms_and_edges", "block_plan_and_interfaces"]


@pytest.mark.django_db
def test_semantic_drafts_checkpoint_assemble_and_publish_with_the_same_ir(monkeypatch, settings, caplog):
    from ai_engine.service import AIEngine
    from knowledge_builder import mother_tree_engine, pipeline

    settings.UNIMIND_LEARNING_RUNTIME = "ulr"
    settings.UNIMIND_KB_ONLINE_AUTO_MOUNT = False
    fixture = SemanticFixture()
    requests = []
    actual_write = pipeline._write_graph

    def provider(messages, *, tools, operation, **kwargs):
        tool = tools[0]["function"]
        name = tool["name"]
        system, user = [message["content"] for message in messages]
        local = json.loads(user.split("\n", 1)[1])
        if name == "repair_block_interfaces":
            assert local["block"]["code"] == "B03"
            assert set(tool["parameters"]["properties"]) == {"interface_bindings"}
            assert any("unknown_binding_field" in issue.get("unexpected_keys", [])
                       for issue in local["validation_errors"] if isinstance(issue, dict))
            payload = {"interface_bindings": [{
                "from_atom": local["predecessors"][0]["core_atoms"][-1]["code"],
                "to_atom": local["plan"]["steps"][-1]["core_atoms"][0],
                "interface_role": "prerequisite_handoff", "bridge_explanation": "把前块能力用于后块的具体动作。",
            }]}
        else:
            payload = fixture.ai(tool_name=name, operation=operation, raise_on_error=True,
                                 system_prompt=system, user_prompt=user)
        if name == "plan_blocks":
            for row in payload["modules"]:
                del row["order"], row["depth"], row["path"]
            payload["modules"][0]["title"] = "路由 > 常规"
            for row in payload["blocks"]:
                del row["is_entry_block"], row["source_node_refs"]
        if name == "block_internals":
            payload = slim_reply(payload)
            # The provider intermittently echoes this deterministic field.
            if payload.get("interface_bindings"):
                payload["interface_bindings"][0]["to_block"] = local["block"]["code"]
                if local["block"]["code"] == "B03":
                    payload["interface_bindings"][0]["unknown_binding_field"] = "模型擅自添加"
            atom_schema = tool["parameters"]["properties"]["atoms"]["items"]["properties"]
            assert {"code", "module_code", "parent_path", "order", "evidence_chunk_keys", "evidence_roles"}.isdisjoint(
                atom_schema
            )
            assert ("interface_bindings" in tool["parameters"]["properties"]) == bool(local["predecessors"])
        requests.append(name)
        return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"id": "slim-fixture", "function": {"name": name, "arguments": json.dumps(payload)}},
        ]}}]}

    def write(build, result):
        build.refresh_from_db()
        checkpoint = build.checkpoint[mother_tree_engine.CHECKPOINT_KEY]["stages"]
        canonical = load_and_validate_canonical_ir(checkpoint["publication"])
        assert canonical.to_dict() == result.to_dict()
        for block in result.blocks:
            saved = checkpoint["block_internals"][block["code"]]
            assert all(atom["parent_path"] for atom in saved["atoms"])
            assert [step["step_index"] for step in saved["plan"]["steps"]] == [1, 2]
            assert saved["plan"]["steps"][0]["intra_lines"][0]["kind"] == "progression"
        return actual_write(build, result)

    monkeypatch.setattr(AIEngine, "call_provider", provider)
    monkeypatch.setattr(pipeline, "_write_graph", write)
    caplog.set_level("INFO", logger="ai_engine.observability")
    build = pipeline.create_build("最小草稿发布")
    result = pipeline.run_build(build.pk)
    assert result.status == "COMPLETED" and not result.checkpoint
    assert requests.count("block_internals") == result.blocks.count() == 10
    assert requests.count("repair_block_interfaces") == 1
    assert result.atoms.count() == 30 and result.atom_edges.count() == 20
    assert result.cross_block_interfaces.count() == 9
    assert any("projected_fields" in record.message for record in caplog.records)
    module = result.modules.get(code="M1")
    assert module.title == module.path == "路由 > 常规"
    assert {atom.parent_path for atom in result.atoms.filter(module=module)} == {module.path}
