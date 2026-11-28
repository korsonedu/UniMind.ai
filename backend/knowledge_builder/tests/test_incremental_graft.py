"""Exercise evidence-only and structural grafts through the portable IR boundary."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from knowledge_builder.canonical_ir import load_and_validate_canonical_ir
from knowledge_builder.exceptions import InvariantViolationError, PipelineRepairExhaustedError
from knowledge_builder.incremental_graft import plan_and_apply_incremental_graft
from knowledge_builder.source_corpus import build_corpus_from_project_sources


NAMES = {
    "MBK-0001": "抵押贷款价值",
    "MBK-0002": "债券久期",
    "MBK-0003": "存款保险",
    "MBK-0004": "终值折算",
}
NEW_NAMES = ("场景现金流", "连续折现")


def _step(codes):
    return {
        "step_title": "完成计算",
        "step_role": "运用规则",
        "branch_condition": "",
        "core_atoms": codes,
        "extension_atoms": [],
        "intra_lines": [],
    }


def _plan(groups, names):
    return {
        "steps": [_step(group) for group in groups],
        "narrative_summary": "、".join(names[code] for group in groups for code in group),
    }


def _atom(code, name, module="M1", cite_key=None):
    return {
        "code": code, "module_code": module, "name": name,
        "goal_statement": f"说明{name}", "parent_path": "基础",
        "kind": "概念", "overview_role": "concrete",
        "point_question": f"如何解释{name}？", "parent_question": "如何应用金融规则？",
        "covered_concepts": [name], "goal_type": "概念辨析", "cognitive_level": "理解",
        "granularity_minutes": 4, "key_elements": [name],
        "prerequisites_hint": [], "common_misconceptions": [], "branch_condition": "", "order": 0,
        "evidence_chunk_keys": [cite_key] if cite_key else [],
        "evidence_roles": [{"cite_key": cite_key, "role": "primary"}] if cite_key else [],
    }


def _edge(source, target):
    return {
        "from_atom": source, "to_atom": target, "edge_strength": "strong",
        "relation_label": "直接输入", "rationale": "直接使用前者的结论", "confidence": .92,
    }


def _block(code, title, atoms, entry):
    return {
        "code": code, "short_title": title, "core_question": f"如何学会{title}？",
        "atom_codes": atoms, "is_entry_block": entry,
    }


@pytest.fixture
def tree_ir():
    first, second, third, fourth = NAMES
    atoms = [_atom(code, name, cite_key="S1#C0" if code == first else None)
             for code, name in NAMES.items()]
    return load_and_validate_canonical_ir({
        "version": 1, "subject": "金融基础", "archetype": "institution_mechanism_theory",
        "modules": [{"code": "M1", "title": "基础", "parent_code": ""}],
        "atoms": atoms,
        "atom_edges": [{**_edge(first, fourth), "similarity": .4}],
        "blocks": [
            _block("B1", "债务工具", [first, second], True),
            _block("B2", "资金运用", [third, fourth], False),
        ],
        "block_edges": [{
            "from_block": "B1", "to_block": "B2", "edge_kind": "unidirectional",
            "directness_score": 4, "hard_net": 1, "hard_constraint_count": 1,
        }],
        "plans": {"B1": _plan([[first], [second]], NAMES), "B2": _plan([[third], [fourth]], NAMES)},
        "interfaces": [{
            "from_block": "B1", "to_block": "B2", "from_atom": first, "to_atom": fourth,
            "target_step_index": 2, "interface_role": "prerequisite_handoff",
            "bridge_explanation": "沿用抵押贷款价值作为终值折算的输入。",
        }],
        "sources": [{
            "source_id": "book", "alias": "S1", "title": "原教材", "source_type": "pdf",
            "cite_keys": ["S1#C0"],
        }],
    }).to_dict()


def _source(source_id, content, index=0, heading=""):
    return SimpleNamespace(
        pk=source_id, source_type="pdf", title=f"资料 {source_id}",
        chunks=[SimpleNamespace(chunk_index=index, content=content, heading=heading)],
    )


def _embed(texts):
    distinct = [*NAMES.values(), *NEW_NAMES, "版权说明"]
    result = []
    for text in texts:
        index = next(i for i, name in enumerate(distinct) if name in text)
        result.append([int(i == index) for i in range(len(distinct))])
    return result


def _unexpected(*args):
    pytest.fail(f"unexpected call: {args[0]!r}")


def test_evidence_matching_rebases_aliases_and_is_idempotent(tree_ir):
    original = deepcopy(tree_ir)
    title = NAMES["MBK-0001"]
    corpus = build_corpus_from_project_sources([
        _source("handout", f"{title} 说明{title}", heading=title),
        _source("book", f"{title} 说明{title}", index=1),
    ])

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=_unexpected, embed_fn=_embed)

    assert tree_ir == original
    assert graft.graft_diff == {
        "added_evidence_count": 2, "added_atom_count": 0, "added_blocks": [], "modified_blocks": [],
    }
    atom = graft.tree_ir["atoms"][0]
    assert atom["evidence_chunk_keys"] == ["S1#C0", "S2#C0", "S1#C1"]
    assert atom["source_support_count"] == 2
    assert atom["section_paths"] == [{"source_alias": "S2", "heading_path": [title]}]
    assert graft.tree_ir["sources"][0]["cite_keys"] == ["S1#C0", "S1#C1"]
    for field in ("modules", "blocks", "atom_edges", "block_edges", "plans", "interfaces"):
        assert graft.tree_ir[field] == original[field]
    repeated = plan_and_apply_incremental_graft(
        graft.tree_ir, corpus, ask_fn=_unexpected, embed_fn=_unexpected,
    )
    assert repeated.tree_ir == graft.tree_ir
    assert repeated.graft_diff["added_evidence_count"] == 0


def test_graft_replans_only_changed_block_and_refreshes_its_interfaces(tree_ir):
    corpus = build_corpus_from_project_sources([_source("handout", NEW_NAMES[0])])
    old = deepcopy(tree_ir)
    seen = []

    def ask(name, payload, _operation):
        seen.append(name)
        if name == "source_atom_extract":
            chunk, = payload["chunks"]
            assert chunk["anchor"] == "[S2#C0]"
            assert payload["allow_empty"]
            return {"atoms": [_atom("MBK-0001", NEW_NAMES[0], cite_key=chunk["cite_key"])]}
        if name == "incremental_graft":
            new, = [row["code"] for row in payload["new_atoms"]]
            return {
                "assignments": [{"atom_code": new, "block_code": "B2"}], "new_blocks": [],
                "atom_edges": [_edge("MBK-0001", new)],
            }
        if name == "r1_shortcut_audit":
            candidates = payload["candidates"]
            return {"decisions": [{
                "from_atom": row["from_atom"], "to_atom": row["to_atom"], "keep": True,
                "reason": "直接使用抵押贷款价值。",
            } for row in candidates]}
        if name == "intrablock_steps":
            assert payload["block"]["code"] == "B2"
            local = {atom["code"]: atom["name"] for atom in payload["block"]["atoms"]}
            new, = local.keys() - NAMES.keys()
            return _plan([["MBK-0003"], [new], ["MBK-0004"]], local)
        pytest.fail(f"unexpected prompt {name}")

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)

    assert tree_ir == old
    assert seen.count("intrablock_steps") == 1
    assert graft.graft_diff == {
        "added_evidence_count": 1, "added_atom_count": 1, "added_blocks": [], "modified_blocks": ["B1", "B2"],
    }
    result = graft.tree_ir
    assert result["plans"]["B1"] == old["plans"]["B1"]
    assert result["blocks"][0] == old["blocks"][0]
    new_code = result["atoms"][-1]["code"]
    assert new_code == "GRAFT-0001"
    assert result["block_edges"][0]["hard_net"] == 2
    links = {row["to_atom"]: row for row in result["interfaces"]}
    assert links[new_code]["target_step_index"] == 2
    assert links["MBK-0004"]["target_step_index"] == 3
    assert links["MBK-0004"]["bridge_explanation"] == old["interfaces"][0]["bridge_explanation"]


def test_new_block_and_out_of_scope_chunk(tree_ir):
    source = _source("new-book", NEW_NAMES[0])
    source.chunks.append(SimpleNamespace(chunk_index=1, content=NEW_NAMES[1]))
    source.chunks.append(SimpleNamespace(chunk_index=2, content="版权说明"))
    corpus = build_corpus_from_project_sources([source])

    def ask(name, payload, _operation):
        if name == "source_atom_extract":
            return {"atoms": [
                _atom(f"new-{index}", chunk["content"], cite_key=chunk["cite_key"])
                for index, chunk in enumerate(payload["chunks"])
                if chunk["content"] in NEW_NAMES
            ]}
        if name == "incremental_graft":
            return {
                "assignments": [{"atom_code": row["code"], "block_code": "B3"} for row in payload["new_atoms"]],
                "new_blocks": [{
                    "code": "B3", "short_title": "折现应用", "core_question": "如何配置折现方法？",
                    "is_entry_block": True,
                }],
                "atom_edges": [],
            }
        if name == "intrablock_steps":
            assert payload["block"]["code"] == "B3"
            local = {atom["code"]: atom["name"] for atom in payload["block"]["atoms"]}
            return _plan([[code] for code in local], local)
        pytest.fail(f"unexpected prompt {name}")

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert graft.graft_diff == {
        "added_evidence_count": 2, "added_atom_count": 2, "added_blocks": ["B3"], "modified_blocks": [],
    }
    assert all(graft.tree_ir["plans"][code] == plan for code, plan in tree_ir["plans"].items())
    assert graft.tree_ir["block_edges"] == tree_ir["block_edges"]
    assert graft.tree_ir["sources"][-1]["cite_keys"] == ["S2#C0", "S2#C1", "S2#C2"]


def test_illegal_graft_rejects_existing_atom_reassignment_without_mutating_ir(tree_ir):
    old = deepcopy(tree_ir)
    corpus = build_corpus_from_project_sources([_source("handout", NEW_NAMES[0])])

    def ask(name, payload, _operation):
        if name == "source_atom_extract":
            return {"atoms": [_atom("N1", NEW_NAMES[0], cite_key=payload["chunks"][0]["cite_key"])]}
        if name == "incremental_graft":
            return {
                "assignments": [{"atom_code": "MBK-0001", "block_code": "B2"}],
                "new_blocks": [], "atom_edges": [],
            }
        pytest.fail(f"unexpected prompt {name}")

    with pytest.raises(InvariantViolationError, match="placement"):
        plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert tree_ir == old


def test_unmatched_chunk_without_new_knowledge_needs_no_structural_call(tree_ir):
    corpus = build_corpus_from_project_sources([_source("handout", "版权说明")])

    def ask(name, payload, _operation):
        assert name == "source_atom_extract"
        assert payload["allow_empty"]
        return {"atoms": []}

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert graft.graft_diff["added_evidence_count"] == graft.graft_diff["added_atom_count"] == 0
    assert graft.tree_ir["atoms"] == tree_ir["atoms"]
    assert graft.tree_ir["plans"] == tree_ir["plans"]
    assert graft.tree_ir["sources"][-1]["cite_keys"] == ["S2#C0"]


def test_graft_cannot_cite_a_registered_chunk_not_in_the_extraction_batch(tree_ir):
    old = deepcopy(tree_ir)
    corpus = build_corpus_from_project_sources([_source("handout", NEW_NAMES[0])])
    attempts = []

    def ask(name, payload, _operation):
        assert name == "source_atom_extract"
        attempts.append(payload)
        return {"atoms": [_atom("N1", NEW_NAMES[0], cite_key="S1#C0")]}

    with pytest.raises(PipelineRepairExhaustedError, match="S1#C0"):
        plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert len(attempts) == 2
    assert tree_ir == old
