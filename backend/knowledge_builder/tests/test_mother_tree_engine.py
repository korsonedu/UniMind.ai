"""Block-First generation, grounded source boundaries, and per-block resume."""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from knowledge_builder.exceptions import AIResponseError, InvariantViolationError, PipelineRepairExhaustedError
from knowledge_builder.mother_tree_engine import CHECKPOINT_KEY, run_mother_tree_pipeline
from knowledge_builder.scale import MAX_BLOCKS_HARD_CAP
from knowledge_builder.source_corpus import build_corpus_from_project_sources, select_build_track


PROFILE = "institution_mechanism_theory"
STAGES = ["dispatch", "blocks_and_graph", "block_internals", "publication"]
INTERNAL_PROMPTS = {"block_internals", "grounded_block_internals"}


def source(pk, chunks, **kwargs):
    return SimpleNamespace(pk=pk, source_type="text", title=f"资料{pk}", chunks=chunks, **kwargs)


def chunk(index=0, content="资料原文", **kwargs):
    return SimpleNamespace(chunk_index=index, content=content, **kwargs)


def sample_corpus(text="第一段原文"):
    return build_corpus_from_project_sources([
        source(1, [
            chunk(0, text, section_node_id="one"),
            chunk(1, "同一节的另一段", section_node_id="one"),
            chunk(2, "第二节正文", section_node_id="two"),
        ], toc_tree=[{"node_id": "one", "title": "第一节"}, {"node_id": "two", "title": "第二节"}]),
        source(2, [chunk(0, "另一份资料正文", heading="补充说明")]),
    ])


def block_plan(module_count, block_count, source_nodes=()):
    roots = [
        {"code": f"M{i}", "title": f"主题{i}", "parent_code": "", "path": f"主题{i}", "depth": 1, "order": i - 1}
        for i in range(1, module_count + 1)
    ]
    child = {
        "code": "M1A", "title": "基础", "parent_code": "M1",
        "path": "主题1 > 基础", "depth": 2, "order": module_count,
    }
    leaves = [child, *roots[1:]]
    blocks = [
        {
            "code": f"B{i + 1:02d}", "short_title": f"概念组{i + 1}", "core_question": f"如何解释概念组{i + 1}？",
            "module_code": leaves[i % len(leaves)]["code"], "is_entry_block": i in (1, 2) or block_count == 1,
            "source_node_refs": [node["source_node_ref"] for node in source_nodes[i::block_count]],
        }
        for i in range(block_count)
    ]
    return {"modules": [*roots, child], "blocks": blocks}


def relation(source_code, target_code):
    return {
        "from_block": source_code, "to_block": target_code, "edge_kind": "unidirectional",
        "directness_score": 4, "rationale": "先掌握基本概念，再展开下一组问题",
    }


def point(block, path, index, cite_keys):
    code = f"{block['code']}-A{index}"
    name = f"{block['short_title']}的细点{index}"
    return {
        "code": code, "module_code": block["module_code"], "name": name, "goal_statement": f"解释{name}",
        "parent_path": path, "goal_type": "概念辨析", "granularity_minutes": 4, "cognitive_level": "理解",
        "key_elements": [name], "prerequisites_hint": [], "common_misconceptions": [],
        "branch_condition": "", "order": index - 1, "kind": "概念", "overview_role": "concrete",
        "point_question": f"{name}是什么？", "parent_question": block["core_question"],
        "covered_concepts": [name], "evidence_chunk_keys": cite_keys,
        "evidence_roles": [{"cite_key": key, "role": "primary"} for key in cite_keys],
    }


def local_edge(source_code, target_code):
    return {
        "from_atom": source_code, "to_atom": target_code, "edge_strength": "strong",
        "relation_label": "直接使用", "rationale": "后一细点使用前一细点的定义", "confidence": 0.9,
    }


class BlockFirstModel:
    def __init__(self, *, atom_counts=None):
        self.calls = []
        self.atom_counts = atom_counts or {}

    def __call__(self, prompt, payload, operation):
        self.calls.append((prompt, deepcopy(payload)))
        if prompt == "archetype_classify":
            assert operation == "knowledge_tree_dispatch"
            return {"archetype": PROFILE}
        if prompt in {"plan_blocks", "plan_source_blocks"}:
            budget = payload["scale_budget"]
            return block_plan(budget["min_top_level_modules"], budget["min_blocks"], payload.get("source_nodes", []))
        if prompt == "interblock_review":
            first, second, *rest = [block["code"] for block in payload["blocks"]]
            entry_codes = [second, *rest[:1]]
            chain = [first, *rest[1:]]
            return {
                "entry_blocks": entry_codes,
                "edges": [*(relation(code, first) for code in entry_codes),
                          *(relation(left, right) for left, right in zip(chain, chain[1:]))],
            }
        if prompt in INTERNAL_PROMPTS:
            block = payload["block"]
            keys = [row["cite_key"] for row in payload.get("chunks", [])]
            count = self.atom_counts.get(block["code"], 3)
            atoms = [point(block, payload["module_path"], i, keys) for i in range(1, count + 1)]
            codes = [atom["code"] for atom in atoms]
            first_group_size = min(4, max(1, len(codes) - 1))
            buckets = [codes[:first_group_size]]
            buckets.extend(codes[start:start + 4] for start in range(first_group_size, len(codes), 4))
            steps = [
                {
                    "step_title": f"回答第{i}问", "step_role": "核心概念", "branch_condition": "",
                    "core_atoms": bucket, "extension_atoms": [], "intra_lines": [],
                }
                for i, bucket in enumerate(buckets, 1)
            ]
            edges = [local_edge(*codes[:2])] if count > 1 else []
            if len(buckets[0]) >= 2:
                steps[0]["intra_lines"] = [{
                    "from_atom_code": codes[0], "to_atom_code": codes[1],
                    "kind": "progression", "reason": "使用前一点的定义",
                }]
            return {
                "atoms": atoms,
                "atom_edges": edges,
                "plan": {"steps": steps, "narrative_summary": "、".join(atom["name"] for atom in atoms)},
                "interface_bindings": [
                    {
                        "from_block": predecessor["code"], "from_atom": predecessor["core_atoms"][0]["code"],
                        "target_step_index": len(steps), "to_atom": steps[-1]["core_atoms"][0],
                        "interface_role": "application_transfer", "bridge_explanation": "将前一组的定义用于本步的分析",
                    }
                    for predecessor in payload["predecessors"]
                ],
            }
        raise AssertionError(f"unexpected prompt: {prompt}")

    @property
    def generated_blocks(self):
        return [payload["block"]["code"] for prompt, payload in self.calls if prompt in INTERNAL_PROMPTS]


def build(model, *, corpus=None, **kwargs):
    return run_mother_tree_pipeline(subject="货币银行学", corpus=corpus, ask_fn=model, **kwargs)


@pytest.mark.parametrize("node_count", [5, 400])
def test_source_plan_fits_request_budget_and_keeps_every_directory_reference(node_count):
    from ai_assistant.services.ulr_structured import _within_request_budget
    from ai_engine.service import AIEngine
    from knowledge_builder.archetypes import get_profile
    from knowledge_builder.block_planning import plan_block_graph
    from knowledge_builder.prompts import render_messages
    from knowledge_builder.scale import derive_scale_budget
    from knowledge_builder.schemas import SCHEMAS

    text = ("这一节以资本成本、市场与决策环境为例解释估值相关因素。" * 10)[:200]
    corpus = build_corpus_from_project_sources([source(1, [
        chunk(index, text, heading_path=["金融课程", "投资与估值", f"主题{index}"])
        for index in range(node_count)
    ])])
    model = BlockFirstModel()
    profile = get_profile(PROFILE)
    context = {"subject": "公司金融", "track": "full", "requirements": {},
               "profile": profile.as_dict(), "scale_budget": derive_scale_budget({})}

    def call(name, payload):
        if name == "plan_source_blocks":
            system, user = render_messages(name, payload)
            messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            tool = AIEngine._tool_def(name, "提交本次结构化结果", SCHEMAS[name])
            assert _within_request_budget(messages, [tool], "knowledge_tree_decompose")
            assert {node["source_node_ref"] for node in payload["source_nodes"]} == set(corpus.chunk_index_map)
            assert all(text.startswith(node["summary"]) for node in payload["source_nodes"])
            assert all(node["summary"] == text for node in payload["source_nodes"]) is (node_count == 5)
        return model(name, payload, "knowledge_tree_decompose")

    graph = plan_block_graph(call, context, corpus, "full", profile)
    assert sorted(key for block in graph["blocks"] for key in block["chunk_keys"]) == sorted(corpus.chunk_index_map)


def test_project_source_duck_typing_and_track_cutoffs():
    manager = SimpleNamespace(all=lambda: [
        chunk(2, heading_path=["章", "节"], section_node_id="n2", page_number=3),
        chunk(0, heading="旧标题", locator_label="第 1 页", start_seconds=0, end_seconds=12),
        chunk(1, content=" "),
    ])
    corpus = build_corpus_from_project_sources([
        source(4, manager, toc_tree=[{"node_id": "n2", "title": "节"}]),
    ])
    first, second = corpus.chunks
    assert (first.cite_key, first.section_node_id, first.heading_path) == ("S1#C0", "0", ("旧标题",))
    assert (second.cite_key, second.section_node_id, second.heading_path) == ("S1#C2", "n2", ("章", "节"))
    assert first.start_seconds == 0 and second.page_number == 3
    assert list(corpus.chunk_index_map) == ["S1#C0", "S1#C2"]
    assert select_build_track(corpus) == "fast"
    assert select_build_track(corpus, "full") == "full"
    assert select_build_track(build_corpus_from_project_sources([]), "full") == "ungrounded"
    for sources in (
        [source(1, [chunk(i) for i in range(31)])],
        [source(i, [chunk()]) for i in range(3)],
        [source(1, [chunk(content="a" * 25_001)])],
    ):
        assert select_build_track(build_corpus_from_project_sources(sources)) == "full"
    with pytest.raises(InvariantViolationError, match="unsupported requested track"):
        select_build_track(corpus, "invalid")


@pytest.mark.parametrize("track", ["ungrounded", "fast", "full"])
def test_four_stages_build_local_graph_and_bind_all_incoming_blocks(track):
    grounded = track != "ungrounded"
    corpus = sample_corpus() if grounded else None
    model, stages = BlockFirstModel(), []
    result = build(model, corpus=corpus, requested_track="full" if track == "full" else "auto", on_stage=stages.append)

    assert stages == STAGES
    assert result.version == 1 and result.track == track
    names = [name for name, _ in model.calls]
    internal_prompt = "grounded_block_internals" if grounded else "block_internals"
    assert names == ["archetype_classify", "plan_source_blocks" if grounded else "plan_blocks", "interblock_review",
                     *([internal_prompt] * len(result.blocks))]
    graph_payload = model.calls[2][1]
    assert "atoms" not in graph_payload
    assert all("atom_codes" not in block for block in graph_payload["blocks"])
    assert model.generated_blocks.index("B01") > model.generated_blocks.index("B02")
    assert model.generated_blocks.index("B01") > model.generated_blocks.index("B03")

    blocks = {block["code"]: block for block in result.blocks}
    members = {atom: code for code, block in blocks.items() for atom in block["atom_codes"]}
    assert len(result.atom_edges) == len(blocks)
    assert all(edge["edge_strength"] == "strong" and members[edge["from_atom"]] == members[edge["to_atom"]]
               for edge in result.atom_edges)
    assert all(len(plan["steps"]) == 2 and plan["steps"][0]["intra_lines"] for plan in result.plans.values())

    block_inputs = {payload["block"]["code"]: payload for prompt, payload in model.calls if prompt == internal_prompt}
    first = block_inputs["B01"]
    assert first["module_path"] == "主题1 > 基础"
    predecessors = {row["code"]: row for row in first["predecessors"]}
    assert set(predecessors) == {"B02", "B03"}
    atom_names = {atom["code"]: atom["name"] for atom in result.atoms}
    for code, summary in predecessors.items():
        assert summary["short_title"] == blocks[code]["short_title"]
        assert summary["core_question"] == blocks[code]["core_question"]
        assert summary["core_atoms"]
        assert all(members[atom["code"]] == code and atom_names[atom["code"]] == atom["name"]
                   for atom in summary["core_atoms"])
    retained = {(edge["from_block"], edge["to_block"]) for edge in result.block_edges
                if edge["is_retained"] and edge["edge_kind"] == "unidirectional"}
    assert retained == {(row["from_block"], row["to_block"]) for row in result.interfaces}
    for row in result.interfaces:
        step = result.plans[row["to_block"]]["steps"][row["target_step_index"] - 1]
        assert row["target_step_index"] == 2 and row["to_atom"] in step["core_atoms"]
        assert members[row["from_atom"]] == row["from_block"]
        assert row["interface_role"] == "application_transfer"
        assert row["bridge_explanation"] == "将前一组的定义用于本步的分析"

    if grounded:
        assert {code: [row["cite_key"] for row in payload["chunks"]] for code, payload in block_inputs.items()} == {
            "B01": ["S1#C0", "S1#C1"], "B02": ["S1#C2"], "B03": ["S2#C0"],
        }
        for payload in block_inputs.values():
            for row in payload["chunks"]:
                assert row["anchor"] == f"[{row['cite_key']}]"
                assert row["content"] == corpus.chunk_index_map[row["cite_key"]].content
        for atom in result.atoms:
            expected = [row["cite_key"] for row in block_inputs[members[atom["code"]]]["chunks"]]
            assert atom["grounding_mode"] == "source_grounded" and atom["evidence_chunk_keys"] == expected
            assert atom["evidence_roles"] == [{"cite_key": key, "role": "primary"} for key in expected]
    else:
        assert all(atom["grounding_mode"] == "ungrounded" and not atom["evidence_chunk_keys"] for atom in result.atoms)
    json.dumps(result.to_dict(), allow_nan=False)


def test_deep_blocks_do_not_hit_global_or_proportional_atom_limits():
    model = BlockFirstModel(atom_counts={"B01": 25, **{f"B{i:02d}": 9 for i in range(2, 11)}})
    result = build(model)
    first = next(block for block in result.blocks if block["code"] == "B01")
    assert len(result.blocks) == 10
    assert len(first["atom_codes"]) == 25 and len(result.atoms) == 106
    assert len(result.plans["B01"]["steps"]) >= 7


def test_oversized_planning_uses_one_repair_and_never_generates_atoms():
    model = BlockFirstModel()
    planner_inputs = []

    def oversized(prompt, payload, operation):
        if prompt == "plan_blocks":
            planner_inputs.append(payload)
            return block_plan(4, MAX_BLOCKS_HARD_CAP + 1)
        assert prompt == "archetype_classify"
        return model(prompt, payload, operation)

    with pytest.raises(PipelineRepairExhaustedError, match=r"(?i)block"):
        build(oversized, requirements={
            "scope_inclusions": ["回购利率"], "depth_preference": "进阶",
            "scale_budget": {"preset": "standard", "max_blocks": 100},
        })
    assert len(planner_inputs) == 2
    assert planner_inputs[0]["scale_budget"]["max_blocks"] == 36
    assert planner_inputs[1]["validation_errors"]


def test_planning_repairs_normalized_module_path_that_cannot_be_persisted():
    model = BlockFirstModel()

    def long_module_titles(prompt, payload, operation):
        result = model(prompt, payload, operation)
        if prompt == "plan_blocks" and not payload.get("validation_errors"):
            for module in result["modules"]:
                if module["code"] in {"M1", "M1A"}:
                    module["title"] = "长期资金成本" * 30
            result["modules"].append({
                "code": "M1AA", "title": "现金流量预测" * 30, "parent_code": "M1A",
                "path": "模型提交的短路径", "depth": 3, "order": len(result["modules"]),
            })
            for block in result["blocks"]:
                if block["module_code"] == "M1A":
                    block["module_code"] = "M1AA"
        return result

    result = build(long_module_titles)
    planning = [payload for prompt, payload in model.calls if prompt == "plan_blocks"]
    assert len(planning) == 2
    assert planning[1]["validation_errors"][0] == {
        "path": "$.modules", "rule": "maxLength", "message": "normalized module paths must be at most 500 characters",
    }
    assert all(len(module["path"]) <= 500 for module in result.modules)


def test_planning_repairs_orphan_and_duplicate_source_nodes_before_generating_atoms():
    model = BlockFirstModel()
    planner_controls = []

    def omit_node(prompt, payload, operation):
        result = model(prompt, payload, operation)
        if prompt == "plan_source_blocks":
            planner_controls.append(payload)
            if len(planner_controls) == 1:
                blocks = result["blocks"]
                blocks[-1]["source_node_refs"] = blocks[0]["source_node_refs"]
        return result

    result = build(omit_node, corpus=sample_corpus())
    assert len(planner_controls) == 2
    assert planner_controls[1]["validation_errors"]
    assert len(model.generated_blocks) == 3
    assert {key for atom in result.atoms for key in atom["evidence_chunk_keys"]} == {"S1#C0", "S1#C1", "S1#C2", "S2#C0"}


def test_graph_review_repairs_disconnection_and_reduces_cycle_before_block_generation():
    model = BlockFirstModel()
    reviews = []

    def review(prompt, payload, operation):
        if prompt != "interblock_review":
            return model(prompt, payload, operation)
        reviews.append(payload)
        edges = [relation("B02", "B03")]
        if len(reviews) == 2:
            edges.extend([relation("B03", "B01"), {**relation("B01", "B02"), "directness_score": 3}])
        return {"entry_blocks": ["B02"], "edges": edges}

    result = build(review, corpus=sample_corpus())
    assert len(reviews) == 2
    assert reviews[1]["validation_errors"] and reviews[1]["previous_graph"]["entry_blocks"] == ["B02"]
    assert model.generated_blocks == ["B02", "B03", "B01"]
    rejected, = [edge for edge in result.block_edges if not edge["is_retained"]]
    assert (rejected["from_block"], rejected["to_block"]) == ("B01", "B02")
    assert rejected["exclusion_reason"]
    assert {(row["from_block"], row["to_block"]) for row in result.interfaces} == {("B02", "B03"), ("B03", "B01")}


def test_bidirectional_block_relation_hands_off_from_already_generated_peer():
    model = BlockFirstModel()

    def review(prompt, payload, operation):
        if prompt != "interblock_review":
            return model(prompt, payload, operation)
        return {"entry_blocks": ["B01"], "edges": [
            relation("B01", "B02"), {**relation("B03", "B02"), "edge_kind": "bidirectional"},
        ]}

    result = build(review, corpus=sample_corpus())
    by_code = {block["code"]: block for block in result.blocks}
    assert model.generated_blocks == ["B01", "B02", "B03"]
    assert by_code["B01"]["layer"] < by_code["B02"]["layer"] == by_code["B03"]["layer"]
    assert by_code["B02"]["contraction_group"] == by_code["B03"]["contraction_group"]
    assert {(row["from_block"], row["to_block"]) for row in result.interfaces} == {("B01", "B02"), ("B02", "B03")}


@pytest.mark.parametrize("failure", ["foreign_citation", "missing_role", "cross_block_edge", "local_cycle", "missing_binding"])
def test_single_block_repairs_structural_or_grounding_errors_once(failure):
    model = BlockFirstModel()
    target_calls = []
    original = None

    def invalid_first_reply(prompt, payload, operation):
        nonlocal original
        if prompt == 'repair_block_interfaces':
            assert failure == 'missing_binding'
            target_calls.append(payload)
            return {'interface_bindings': original['interface_bindings']}
        if prompt == 'repair_block_edges':
            target_calls.append(payload)
            assert failure in {'cross_block_edge', 'local_cycle'}
            source = 'B02-A1' if failure == 'cross_block_edge' else 'B01-A2'
            return {'remove': [{'from_atom': source, 'to_atom': 'B01-A1'}], 'upsert': []}
        result = model(prompt, payload, operation)
        if prompt == "grounded_block_internals" and payload["block"]["code"] == "B01":
            target_calls.append(payload)
            if len(target_calls) == 1:
                original = deepcopy(result)
                atom = result["atoms"][0]
                if failure == "foreign_citation":
                    atom["evidence_chunk_keys"] = ["S1#C2"]
                    atom["evidence_roles"] = [{"cite_key": "S1#C2", "role": "primary"}]
                elif failure == "missing_role":
                    atom["evidence_roles"] = []
                elif failure == "cross_block_edge":
                    result["atom_edges"].append(local_edge("B02-A1", atom["code"]))
                elif failure == "local_cycle":
                    result["atom_edges"].append(local_edge("B01-A2", atom["code"]))
                else:
                    result["interface_bindings"].pop()
        return result

    build(invalid_first_reply, corpus=sample_corpus())
    assert model.generated_blocks.count("B01") == (2 if failure in {'foreign_citation', 'missing_role'} else 1)
    assert model.generated_blocks.count("B02") == model.generated_blocks.count("B03") == 1
    assert len(target_calls) == 2 and target_calls[1]["validation_errors"]


def test_schema_failure_uses_same_retry_budget_as_validation():
    model = BlockFirstModel()
    attempts = []

    def broken(prompt, payload, operation):
        if prompt == "grounded_block_internals":
            attempts.append(payload)
            if len(attempts) == 1:
                raise AIResponseError("malformed output")
            result = model(prompt, payload, operation)
            result["atoms"][0]["evidence_chunk_keys"] = ["S9#C9"]
            result["atoms"][0]["evidence_roles"] = [{"cite_key": "S9#C9", "role": "primary"}]
            return result
        return model(prompt, payload, operation)

    corpus = build_corpus_from_project_sources([source(1, [chunk()])])
    with pytest.raises(PipelineRepairExhaustedError, match="S9#C9"):
        build(broken, corpus=corpus)
    assert len(attempts) == 2 and "malformed output" in str(attempts[1]["validation_errors"])


def test_one_grounded_atom_forms_one_step_without_graph_review():
    corpus = build_corpus_from_project_sources([source(1, [chunk()])])
    model = BlockFirstModel(atom_counts={"B01": 1})
    result = build(model, corpus=corpus, archetype=PROFILE)
    block, = result.blocks
    assert block["is_entry_block"]
    assert len(result.plans[block["code"]]["steps"]) == 1
    assert [name for name, _ in model.calls] == ["plan_source_blocks", "grounded_block_internals"]
    assert result.atom_edges == result.block_edges == result.interfaces == []


def test_checkpoint_persists_each_block_before_continuing_and_fingerprints_source_content():
    checkpoint = {}
    corpus, model = sample_corpus(), BlockFirstModel()
    first_two = []

    def interrupt(prompt, payload, operation):
        if prompt == "grounded_block_internals":
            code = payload["block"]["code"]
            saved = checkpoint[CHECKPOINT_KEY]["stages"].get("block_internals", {})
            assert list(saved) == first_two
            if len(first_two) == 2:
                raise TimeoutError("worker timed out on the next block")
            first_two.append(code)
        return model(prompt, payload, operation)

    with pytest.raises(TimeoutError, match="worker timed out"):
        build(interrupt, corpus=corpus, checkpoint_store=checkpoint)
    checkpoint = json.loads(json.dumps(checkpoint, allow_nan=False))
    assert set(first_two) == {"B02", "B03"}
    stages = checkpoint[CHECKPOINT_KEY]["stages"]
    assert list(stages) == STAGES[:3]
    assert list(stages["block_internals"]) == first_two
    assert all({"atoms", "atom_edges", "plan", "interfaces"} <= saved.keys() for saved in stages["block_internals"].values())
    old_fingerprint = checkpoint[CHECKPOINT_KEY]["fingerprint"]

    resumed, resumed_stages = BlockFirstModel(), []
    result = build(resumed, corpus=corpus, checkpoint_store=checkpoint, on_stage=resumed_stages.append)
    assert resumed_stages == STAGES
    assert [name for name, _ in resumed.calls] == ["grounded_block_internals"]
    assert resumed.generated_blocks == ["B01"]
    assert {row["code"] for row in resumed.calls[0][1]["predecessors"]} == set(first_two)

    completed = BlockFirstModel()
    assert build(completed, corpus=corpus, checkpoint_store=checkpoint).to_dict() == result.to_dict()
    assert not completed.calls

    changed = BlockFirstModel()
    build(changed, corpus=sample_corpus(text="原文修改后"), checkpoint_store=checkpoint)
    assert changed.calls[0][0] == "archetype_classify"
    assert set(changed.generated_blocks) == {"B01", "B02", "B03"}
    assert checkpoint[CHECKPOINT_KEY]["fingerprint"] != old_fingerprint
