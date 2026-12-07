"""The three build tracks, citation boundaries and resumable stage contracts."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from knowledge_builder.archetypes import get_profile
from knowledge_builder.exceptions import AIResponseError, InvariantViolationError, PipelineRepairExhaustedError
from knowledge_builder.mother_tree_engine import (
    CHECKPOINT_KEY, _build_block_graph, audit_strong_edges, run_mother_tree_pipeline,
)
from knowledge_builder.source_corpus import build_corpus_from_project_sources, select_build_track


PROFILE = "institution_mechanism_theory"
NAMES = ["流动性定义", "期限定义", "票据市场", "回购机制", "中央银行资产", "银行负债"]


def source(pk, chunks, **kwargs):
    return SimpleNamespace(pk=pk, source_type="text", title=f"资料{pk}", chunks=chunks, **kwargs)


def chunk(index=0, content="资料原文", **kwargs):
    return SimpleNamespace(chunk_index=index, content=content, **kwargs)


def atom(name, module, key=None):
    return {
        "code": name, "module_code": module["code"], "name": name,
        "goal_statement": f"解释{name}的定义与用途", "parent_path": module.get("path", "目录"),
        "goal_type": "概念辨析", "granularity_minutes": 4, "cognitive_level": "理解",
        "key_elements": [name], "prerequisites_hint": [], "common_misconceptions": [],
        "branch_condition": "", "order": 0, "kind": "概念", "overview_role": "concrete",
        "point_question": f"{name}是什么？", "parent_question": f"如何理解{name}？",
        "covered_concepts": [name],
        "evidence_chunk_keys": [key] if key else [],
        "evidence_roles": [{"cite_key": key, "role": "primary"}] if key else [],
    }


def model_edge(source, target, strength):
    return {"from_atom": source, "to_atom": target, "edge_strength": strength,
            "relation_label": "直接使用", "rationale": "后一个目标直接用到前一个点的定义", "confidence": 0.9}


def embed(texts):
    return [np.eye(len(NAMES) + 1)[next((i for i, name in enumerate(NAMES) if name in text), len(NAMES))]
            for text in texts]


class MockModel:
    def __init__(self, *, first_bad_citation=False, repair_blocks=False):
        self.calls = []
        self.first_bad_citation = first_bad_citation
        self.repair_blocks = repair_blocks

    def __call__(self, prompt, payload, operation):
        self.calls.append((prompt, payload))
        if prompt == "archetype_classify":
            assert operation == "knowledge_tree_dispatch"
            return {"archetype": PROFILE}
        if prompt == "source_skeleton_merge":
            return {"modules": [
                {"code": f"M{i}", "title": row["title"], "parent_code": "", "path": row["title"],
                 "depth": 1, "order": i - 1, "source_node_refs": [row["source_node_ref"]]}
                for i, row in enumerate(payload["source_nodes"], 1)
            ]}
        if prompt == "outline_decompose":
            return {"modules": [
                {"code": "M1", "title": "目录", "parent_code": "", "path": "目录", "depth": 1, "order": 0},
                {"code": "M2", "title": "市场基础", "parent_code": "M1", "path": "目录 > 市场基础", "depth": 2, "order": 1},
                {"code": "M3", "title": "银行业务", "parent_code": "M1", "path": "目录 > 银行业务", "depth": 2, "order": 2},
            ]}
        if prompt == "atom_generate":
            assert payload["output_contract"] == "mother_tree_v1"
            names = {"M2": NAMES[:3], "M3": NAMES[3:]}[payload["module"]["code"]]
            return {"atoms": [atom(name, payload["module"]) for name in names]}
        if prompt == "source_atom_extract":
            key = payload["chunks"][0]["cite_key"]
            assert payload["chunks"][0]["anchor"] == f"[{key}]"
            names = {"M1": NAMES[:3], "M2": [NAMES[0], *NAMES[3:]]}.get(payload["module"]["code"], NAMES)
            if self.first_bad_citation and "errors" not in payload:
                key = "S999#C0"
            atoms = [atom(name, payload["module"], key) for name in names]
            if payload["module"]["code"] == "M2":
                atoms[0]["covered_concepts"].append("第二份教材术语")
            return {"atoms": atoms}
        if prompt == "atom_dedup_merge":
            names = {row["code"]: row["name"] for row in payload["atoms"]}
            return {"decisions": [
                {"left_atom": row["left_atom"], "right_atom": row["right_atom"],
                 "merge": names[row["left_atom"]] == names[row["right_atom"]], "reason": "学习目标核对"}
                for row in payload["candidates"]
            ]}
        if prompt == "edge_classify":
            catalog = {row["code"]: row for row in payload["atom_catalog"]}
            strong = {(NAMES[0], NAMES[1]), (NAMES[1], NAMES[2]), (NAMES[0], NAMES[2])}
            result = []
            for pair in payload["pairs"]:
                first, second = (catalog[row["code"]] for row in pair)
                if (second["name"], first["name"]) in strong:
                    first, second = second, first
                strength = "strong" if (first["name"], second["name"]) in strong else "none"
                result.append(model_edge(first["code"], second["code"], strength))
            return {"edges": result}
        if prompt == "r1_shortcut_audit":
            return {"decisions": [
                {"from_atom": edge["from_atom"], "to_atom": edge["to_atom"],
                 "keep": "r1_shortcut" not in edge["review_rules"], "reason": "核对直接前置"}
                for edge in payload["candidates"]
            ]}
        if prompt in ("block_naming", "block_semantic_repair"):
            blocks = [
                {"code": block["code"], "short_title": f"知识问题{i}",
                 "core_question": f"如何解释第{i}组学习目标？", "is_entry_block": i == 1,
                 **({"atom_codes": list(block["atom_codes"])} if "atom_codes" in block else {"rationale": "目标相近"})}
                for i, block in enumerate(payload["blocks"], 1)
            ]
            if prompt == "block_semantic_repair" and self.repair_blocks and "errors" not in payload:
                blocks[0]["atom_codes"].append(blocks[0]["atom_codes"][0])
            return {"blocks": blocks, **({"actions": []} if prompt == "block_semantic_repair" else {})}
        if prompt == "interblock_review":
            return {
                "entry_blocks": [payload["blocks"][0]["code"]],
                "edges": [{"from_block": proof["from_block"], "to_block": proof["to_block"],
                           "edge_kind": "unidirectional", "directness_score": 4, "rationale": "依次学习"}
                          for proof in payload["evidence"]],
            }
        if prompt == "intrablock_steps":
            atoms = payload["block"]["atoms"]
            steps = [
                {"step_title": f"回答第{i}问", "step_role": "回答", "branch_condition": "",
                 "core_atoms": codes, "extension_atoms": [], "intra_lines": [
                     {"from_atom_code": src, "to_atom_code": dst, "kind": "progression", "reason": "使用定义"}
                     for src, dst in payload["strong_edges"] if src in codes and dst in codes
                 ]}
                for i, codes in enumerate(payload["suggested_step_buckets"], 1)
            ]
            return {"steps": steps, "narrative_summary": "、".join(a["name"] for a in atoms)}
        raise AssertionError(prompt)


def build(corpus, ask, **kwargs):
    return run_mother_tree_pipeline(subject="货币银行学", corpus=corpus, ask_fn=ask, embed_fn=embed, **kwargs)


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


@pytest.mark.parametrize("track", ["fast", "full", "ungrounded"])
def test_three_tracks_converge_into_valid_ir(track):
    if track == "ungrounded":
        corpus = None
    else:
        corpus = build_corpus_from_project_sources([
            source(i, [chunk(heading=f"章节{i}", start_seconds=0, end_seconds=10)])
            for i in range(1, 3 if track == "full" else 2)
        ])
    model = MockModel(first_bad_citation=track == "fast", repair_blocks=track == "full")
    stages = []
    result = build(corpus, model, requested_track=track if track != "ungrounded" else "auto",
                   on_stage=stages.append)
    calls = [name for name, _ in model.calls]
    assert stages == ["dispatch", "skeleton", "atoms", "atom_edges", "blocks", "learning_graph"]
    assert result.track == track and len(result.atoms) == 6
    assert len(result.atom_edges) == 2
    audited = [edge for prompt, data in model.calls if prompt == "r1_shortcut_audit" for edge in data["candidates"]]
    assert any(len(edge.get("alternative_path", [])) == 3 for edge in audited)
    assert all(atom["point_question"].endswith("？") for atom in result.atoms)
    assert all(block["core_question"] for block in result.blocks)
    assert all(len(plan["steps"]) >= 2 for plan in result.plans.values())
    assert ({"source_skeleton_merge", "atom_dedup_merge", "block_semantic_repair"} <= set(calls)) == (track == "full")
    if track == "fast":
        assert calls.count("source_atom_extract") == 2 and "block_naming" in calls
    if track == "full":
        assert calls.count("block_semantic_repair") == 2
        merged = next(atom for atom in result.atoms if atom["name"] == NAMES[0])
        assert merged["source_support_count"] == 2
        assert merged["evidence_chunk_keys"] == ["S1#C0", "S2#C0"]
        assert "第二份教材术语" in merged["covered_concepts"]
    if track == "ungrounded":
        assert "outline_decompose" in calls and "atom_generate" in calls
        assert all(atom["grounding_mode"] == "ungrounded" and not atom["evidence_chunk_keys"] for atom in result.atoms)
    for interface in result.interfaces:
        step = result.plans[interface["to_block"]]["steps"][interface["target_step_index"] - 1]
        assert interface["to_atom"] in step["core_atoms"] + step["extension_atoms"]
    json.dumps(result.to_dict(), allow_nan=False)


def test_source_citation_retry_has_shared_budget_for_structure_and_grounding():
    calls = []

    def broken(prompt, payload, operation):
        if prompt != "source_atom_extract":
            raise AssertionError(prompt)
        calls.append(payload)
        if len(calls) == 1:
            raise AIResponseError("malformed output")
        return {"atoms": [atom(NAMES[0], payload["module"], "S9#C9")]}

    corpus = build_corpus_from_project_sources([source(1, [chunk()])])
    with pytest.raises(PipelineRepairExhaustedError, match=r"S9#C9"):
        build(corpus, broken, archetype=PROFILE)
    assert len(calls) == 2
    assert calls[1]["errors"] == ["malformed output"]


def test_fast_accepts_a_single_teaching_atom():
    class OneAtomModel(MockModel):
        def __call__(self, prompt, payload, operation):
            if prompt == "source_atom_extract":
                return {"atoms": [atom(NAMES[0], payload["module"], payload["chunks"][0]["cite_key"])]}
            return super().__call__(prompt, payload, operation)

    corpus = build_corpus_from_project_sources([source(1, [chunk()])])
    result = build(corpus, OneAtomModel(), archetype=PROFILE)
    block, = result.blocks
    assert block["is_entry_block"]
    assert len(result.plans[block["code"]]["steps"]) == 1
    assert result.atom_edges == result.block_edges == result.interfaces == []


def test_full_skeleton_cannot_invent_refs():
    corpus = build_corpus_from_project_sources([source(1, [chunk()])])

    def invent(prompt, payload, operation):
        assert prompt == "source_skeleton_merge"
        return {"modules": [{"code": "M1", "title": "不存在", "source_node_refs": ["S9#C9"]}]}

    with pytest.raises(InvariantViolationError, match="unknown source_node_refs"):
        build(corpus, invent, archetype=PROFILE, requested_track="full")


def test_checkpoint_resume_and_input_invalidates_saved_stages():
    checkpoint = {}
    corpus = build_corpus_from_project_sources([source(1, [chunk()])])
    model = MockModel()

    def interrupt(name):
        if name == "learning_graph":
            raise RuntimeError("worker stopped")

    with pytest.raises(RuntimeError, match="worker stopped"):
        build(corpus, model, checkpoint_store=checkpoint, on_stage=interrupt)
    checkpoint = json.loads(json.dumps(checkpoint, allow_nan=False))
    assert list(checkpoint[CHECKPOINT_KEY]["stages"]) == ["dispatch", "skeleton", "atoms", "atom_edges", "blocks"]
    resumed = MockModel()
    result = build(corpus, resumed, checkpoint_store=checkpoint)
    assert set(prompt for prompt, _ in resumed.calls) == {"interblock_review", "intrablock_steps"}

    def should_not_call(*args):
        raise AssertionError("checkpoint must reuse all completed stages")

    assert build(corpus, should_not_call, checkpoint_store=checkpoint).to_dict() == result.to_dict()
    changed = MockModel()
    build(corpus, changed, checkpoint_store=checkpoint, requirements={"learning_goal": "补充概念"})
    assert changed.calls[0][0] == "archetype_classify"


def test_net_hard_direction_overrides_model_vote():
    atoms = [{"code": code, "name": code} for code in "ABCD"]
    blocks = [{"code": "X", "atom_codes": ["A", "B"]}, {"code": "Y", "atom_codes": ["C", "D"]}]
    edges = [model_edge("A", "C", "strong"), model_edge("B", "D", "strong")]

    def opposite(prompt, payload, operation):
        return {"entry_blocks": ["X"], "edges": [
            {"from_block": "Y", "to_block": "X", "edge_kind": "bidirectional",
             "directness_score": 5, "rationale": "模型误判"}
        ]}

    graph = _build_block_graph(opposite, {}, blocks, atoms, edges, {"parent": np.eye(4)}, get_profile(PROFILE))
    edge, = graph["edges"]
    assert (edge["from_block"], edge["to_block"], edge["edge_kind"], edge["hard_net"]) == ("X", "Y", "unidirectional", 2)
    assert graph["layers"]["X"] < graph["layers"]["Y"]


def test_r1_checks_the_path_after_false_direct_edges_are_removed():
    atoms = [atom(code, {"code": module}) for code, module in zip("ABC", ("M1", "M2", "M2"))]
    atoms[0]["kind"] = "公式计算"
    edges = [model_edge(a, b, "strong") for a, b in ("AB", "BC", "AC")]
    reviewed = []

    def check(prompt, payload, operation):
        reviewed.extend(payload["candidates"])
        return {"decisions": [
            {"from_atom": edge["from_atom"], "to_atom": edge["to_atom"],
             "keep": (edge["from_atom"], edge["to_atom"]) != ("A", "B"), "reason": "直接使用复核"}
            for edge in payload["candidates"]
        ]}

    kept = audit_strong_edges(check, {}, atoms, edges, adversarial=True)
    assert [(edge["from_atom"], edge["to_atom"]) for edge in kept] == [("B", "C"), ("A", "C")]
    assert "r5_tool" in reviewed[0]["review_rules"]
    assert not any("r1_shortcut" in row["review_rules"] for row in reviewed)
