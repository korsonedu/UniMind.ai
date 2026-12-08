"""Exercise evidence-only and structural grafts through the portable IR boundary."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from ai_engine.service import AICallError
from knowledge_builder import mother_tree_engine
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


def _placement(payload, block_code, *, new_blocks=(), block_edges=()):
    return {
        "assignments": [{"cite_key": chunk["cite_key"], "block_code": block_code} for chunk in payload["chunks"]],
        "new_blocks": list(new_blocks), "block_edges": list(block_edges),
    }


def _internals(atoms, plan, *, edges=(), bindings=()):
    return {"atoms": atoms, "atom_edges": list(edges), "plan": plan, "interface_bindings": list(bindings)}


@pytest.mark.parametrize("original_handoff", ["explicit", "historical", "historical_synthesis"])
def test_graft_replans_only_changed_block_and_reanchors_existing_interfaces(tree_ir, original_handoff):
    if original_handoff == "explicit":
        tree_ir["atom_edges"] = []
        tree_ir["block_edges"][0].update(hard_net=0, hard_constraint_count=0)
    if original_handoff == "historical_synthesis":
        tree_ir["atoms"][-1]["overview_role"] = "synthesis"
        tree_ir["atom_edges"].append({**_edge("MBK-0002", "MBK-0004"), "similarity": .4})
        tree_ir["block_edges"][0].update(hard_net=2, hard_constraint_count=2)
        tree_ir["interfaces"].append({**tree_ir["interfaces"][0], "from_atom": "MBK-0002"})
    corpus = build_corpus_from_project_sources([_source("handout", NEW_NAMES[0])])
    old = deepcopy(tree_ir)
    seen = []
    new_code = "B2-A1"

    def ask(name, payload, _operation):
        seen.append(name)
        if name == "incremental_graft":
            assert payload["chunks"][0]["cite_key"] == "S2#C0"
            return _placement(payload, "B2")
        if name == "grounded_block_internals":
            chunk, = payload["chunks"]
            assert chunk["anchor"] == "[S2#C0]"
            assert payload["block"]["code"] == "B2"
            assert {atom["code"] for atom in payload["existing_atoms"]} == {"MBK-0003", "MBK-0004"}
            assert not payload["existing_atom_edges"]
            local = {**NAMES, new_code: NEW_NAMES[0]}
            return _internals(
                [_atom(new_code, NEW_NAMES[0], cite_key=chunk["cite_key"])],
                _plan([["MBK-0003"], [new_code], ["MBK-0004"]], local),
                edges=[_edge("MBK-0003", new_code)],
            )
        pytest.fail(f"unexpected prompt {name}")

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)

    assert tree_ir == old
    assert seen == ["incremental_graft", "grounded_block_internals"]
    assert graft.graft_diff == {
        "added_evidence_count": 1, "added_atom_count": 1, "added_blocks": [], "modified_blocks": ["B2"],
    }
    result = graft.tree_ir
    assert result["plans"]["B1"] == old["plans"]["B1"]
    assert result["blocks"][0] == old["blocks"][0]
    assert result["atoms"][-1]["code"] == new_code
    assert result["block_edges"] == old["block_edges"]
    assert result["atom_edges"] == [*old["atom_edges"], {**_edge("MBK-0003", new_code), "similarity": 0.0}]
    assert result["interfaces"] == [{**row, "target_step_index": 3} for row in old["interfaces"]]


def test_graft_preserves_imported_short_code_alongside_new_full_code(tree_ir):
    old_code, new_code = "A1", "B1-A1"
    tree_ir["atoms"][0]["code"] = old_code
    tree_ir["blocks"][0]["atom_codes"][0] = old_code
    tree_ir["plans"]["B1"]["steps"][0]["core_atoms"] = [old_code]
    tree_ir["atom_edges"][0]["from_atom"] = old_code
    tree_ir["interfaces"][0]["from_atom"] = old_code
    existing_atom = deepcopy(tree_ir["atoms"][0])
    corpus = build_corpus_from_project_sources([_source("new-book", NEW_NAMES[0])])
    names = {**NAMES, old_code: existing_atom["name"], new_code: NEW_NAMES[0]}
    prompts = []

    def ask(name, payload, _operation):
        prompts.append(name)
        if name == "incremental_graft":
            return _placement(payload, "B1")
        assert name == "grounded_block_internals"
        assert payload["existing_atoms"][0]["code"] == old_code
        point = _atom(new_code, names[new_code], cite_key=payload["chunks"][0]["cite_key"])
        return _internals([point], _plan([[old_code], [new_code], ["MBK-0002"]], names),
                          edges=[_edge(old_code, new_code)])

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)

    assert prompts == ["incremental_graft", "grounded_block_internals"]
    assert graft.graft_diff["added_atom_count"] == 1
    assert graft.tree_ir["atoms"][0] == existing_atom
    assert graft.tree_ir["atoms"][-1]["code"] == new_code
    assert [step["core_atoms"] for step in graft.tree_ir["plans"]["B1"]["steps"]] == [[old_code], [new_code], ["MBK-0002"]]
    assert graft.tree_ir["atom_edges"][-1] == {**_edge(old_code, new_code), "similarity": 0.0}


def test_new_block_uses_explicit_predecessor_and_local_evidence(tree_ir):
    source = _source("new-book", NEW_NAMES[0])
    source.chunks.append(SimpleNamespace(chunk_index=1, content=NEW_NAMES[1]))
    source.chunks.append(SimpleNamespace(chunk_index=2, content="版权说明"))
    corpus = build_corpus_from_project_sources([source])
    codes = ["B3-A1", "B3-A2"]

    def ask(name, payload, _operation):
        if name == "incremental_graft":
            reply = _placement(payload, "B3", new_blocks=[{
                "code": "B3", "short_title": "折现应用", "core_question": "如何配置折现方法？",
                "module_code": "M1",
            }], block_edges=[{
                "from_block": "B2", "to_block": "B3", "directness_score": 4, "rationale": "终值折算用于情景计算",
            }])
            reply["assignments"][-1]["block_code"] = ""
            return reply
        if name == "grounded_block_internals":
            assert payload["block"]["code"] == "B3"
            predecessor, = payload["predecessors"]
            assert predecessor["code"] == "B2"
            assert predecessor["core_atoms"] == [{"code": code, "name": NAMES[code]} for code in list(NAMES)[2:]]
            assert [chunk["cite_key"] for chunk in payload["chunks"]] == ["S2#C0", "S2#C1"]
            names = dict(zip(codes, NEW_NAMES, strict=True))
            return _internals(
                [_atom(code, names[code], cite_key=chunk["cite_key"])
                 for code, chunk in zip(codes, payload["chunks"], strict=True)],
                _plan([[code] for code in codes], names), edges=[_edge(*codes)],
                bindings=[{
                    "from_block": "B2", "from_atom": "MBK-0004", "to_atom": codes[1],
                    "target_step_index": 2, "interface_role": "application_transfer",
                    "bridge_explanation": "用已掌握的终值折算构造连续折现的等值关系。",
                }],
            )
        pytest.fail(f"unexpected prompt {name}")

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert graft.graft_diff == {
        "added_evidence_count": 2, "added_atom_count": 2, "added_blocks": ["B3"], "modified_blocks": ["B2"],
    }
    result = graft.tree_ir
    assert all(result["plans"][code] == plan for code, plan in tree_ir["plans"].items())
    assert result["block_edges"][0] == tree_ir["block_edges"][0]
    assert result["block_edges"][-1]["hard_net"] == 0
    assert result["interfaces"][-1] == {
        "from_block": "B2", "to_block": "B3", "from_atom": "MBK-0004", "to_atom": "B3-A2",
        "target_step_index": 2, "interface_role": "application_transfer",
        "bridge_explanation": "用已掌握的终值折算构造连续折现的等值关系。",
    }
    assert result["sources"][-1]["cite_keys"] == ["S2#C0", "S2#C1", "S2#C2"]


def test_illegal_graft_rejects_reassigning_registered_evidence(tree_ir):
    old = deepcopy(tree_ir)
    corpus = build_corpus_from_project_sources([_source("handout", NEW_NAMES[0])])

    def ask(name, payload, _operation):
        assert name == "incremental_graft"
        reply = _placement(payload, "B2")
        reply["assignments"][0]["cite_key"] = "S1#C0"
        return reply

    with pytest.raises(InvariantViolationError, match="placement"):
        plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert tree_ir == old


def test_unmatched_chunk_without_new_knowledge_is_registered_without_block_generation(tree_ir):
    corpus = build_corpus_from_project_sources([_source("handout", "版权说明")])

    def ask(name, payload, _operation):
        assert name == "incremental_graft"
        return _placement(payload, "")

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert graft.graft_diff["added_evidence_count"] == graft.graft_diff["added_atom_count"] == 0
    assert graft.tree_ir["atoms"] == tree_ir["atoms"]
    assert graft.tree_ir["plans"] == tree_ir["plans"]
    assert graft.tree_ir["sources"][-1]["cite_keys"] == ["S2#C0"]


def test_registered_source_without_grounded_evidence_can_be_grafted(tree_ir):
    title = NAMES["MBK-0001"]
    tree_ir['atoms'][0].update(evidence_chunk_keys=[], evidence_roles=[], grounding_mode='ungrounded')
    corpus = build_corpus_from_project_sources([_source('book', f'{title} 说明{title}')])

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=_unexpected, embed_fn=_embed)

    assert graft.graft_diff['added_evidence_count'] == 1
    assert graft.tree_ir['atoms'][0]['evidence_chunk_keys'] == ['S1#C0']
    assert graft.tree_ir['sources'][0]['cite_keys'] == ['S1#C0']
    repeated = plan_and_apply_incremental_graft(graft.tree_ir, corpus, ask_fn=_unexpected, embed_fn=_unexpected)
    assert repeated.tree_ir == graft.tree_ir


def test_graft_block_uses_the_shared_transport_retry(tree_ir, monkeypatch):
    corpus = build_corpus_from_project_sources([_source('handout', NEW_NAMES[0])])
    waits = []
    monkeypatch.setattr(mother_tree_engine, '_wait_for_retry', waits.append)
    attempts = []
    new_code = 'B2-A1'

    def ask(name, payload, _operation):
        if name == 'incremental_graft':
            return _placement(payload, 'B2')
        assert name == 'grounded_block_internals'
        assert 'validation_errors' not in payload
        attempts.append(name)
        if len(attempts) == 1:
            raise AICallError('rate limited', retryable=True, upstream_status=429, retry_after=1.25)
        names = {**NAMES, new_code: NEW_NAMES[0]}
        return _internals([_atom(new_code, names[new_code], cite_key='S2#C0')],
                          _plan([['MBK-0003'], [new_code], ['MBK-0004']], names))

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)

    assert len(attempts) == 2
    assert waits == [1.25]
    assert graft.graft_diff['added_atom_count'] == 1


@pytest.mark.parametrize('defect', ['cycle', 'strong prerequisite count exceeds 4'])
def test_graft_repairs_local_edges_that_break_historical_global_constraints(tree_ir, defect):
    first, second, third, fourth = NAMES
    names = dict(NAMES)
    tree_ir.pop('interfaces')  # The canonical loader reconstructs historical interfaces.
    if defect == 'cycle':
        tree_ir['atom_edges'].append(_edge(fourth, second))
        tree_ir['block_edges'][0].update(hard_net=0, hard_constraint_count=2)
        block_code, existing_first, existing_second = 'B1', second, first
    else:
        extra_names = {'EXTRA1': '利率期限', 'EXTRA2': '票面利息'}
        names.update(extra_names)
        tree_ir['atoms'].extend(_atom(code, name) for code, name in extra_names.items())
        tree_ir['blocks'][0]['atom_codes'].extend(extra_names)
        tree_ir['plans']['B1'] = _plan([[first, 'EXTRA1'], [second, 'EXTRA2']], names)
        tree_ir['atom_edges'].extend(_edge(code, fourth) for code in (second, *extra_names))
        tree_ir['block_edges'][0].update(hard_net=4, hard_constraint_count=4)
        block_code, existing_first, existing_second = 'B2', third, fourth

    new_code = f'{block_code}-A1'
    names[new_code] = NEW_NAMES[0]
    corpus = build_corpus_from_project_sources([_source('handout', NEW_NAMES[0])])
    bad_edge = _edge(new_code, existing_second)
    keep_edge = _edge(existing_first, new_code)
    requested = []

    def ask(name, payload, _operation):
        requested.append(name)
        if name == 'incremental_graft':
            return _placement(payload, block_code)
        if name == 'grounded_block_internals':
            return _internals([_atom(new_code, names[new_code], cite_key='S2#C0')],
                              _plan([[existing_first], [new_code], [existing_second]], names),
                              edges=[keep_edge, bad_edge])
        assert name == 'repair_block_edges'
        assert defect in str(payload['validation_errors'])
        return {'remove': [{key: bad_edge[key] for key in ('from_atom', 'to_atom')}], 'upsert': []}

    def unmatched(texts):
        return [[int(index == item) for item in range(len(texts))] for index in range(len(texts))]

    graft = plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=unmatched)

    assert requested == ['incremental_graft', 'grounded_block_internals', 'repair_block_edges']
    assert graft.tree_ir['atom_edges'][-1] == {**keep_edge, 'similarity': 0.0}
    assert graft.tree_ir['plans'][block_code]['steps'][1]['core_atoms'] == [new_code]


def test_graft_cannot_cite_a_registered_chunk_outside_the_block(tree_ir):
    old = deepcopy(tree_ir)
    corpus = build_corpus_from_project_sources([_source("handout", NEW_NAMES[0])])
    attempts = []

    def ask(name, payload, _operation):
        if name == "incremental_graft":
            return _placement(payload, "B2")
        assert name == "grounded_block_internals"
        attempts.append(payload)
        new_code = "B2-A1"
        return _internals(
            [_atom(new_code, NEW_NAMES[0], cite_key="S1#C0")],
            _plan([["MBK-0003"], [new_code], ["MBK-0004"]], {**NAMES, new_code: NEW_NAMES[0]}),
        )

    with pytest.raises(PipelineRepairExhaustedError, match="S1#C0"):
        plan_and_apply_incremental_graft(tree_ir, corpus, ask_fn=ask, embed_fn=_embed)
    assert len(attempts) == 2
    assert tree_ir == old
