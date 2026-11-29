"""Mathematical signal, bounded partition, and strict invariant regressions."""

import numpy as np
import pytest

from knowledge_builder.archetypes import get_profile
from knowledge_builder.exceptions import InvariantViolationError
from knowledge_builder.graph_math import (
    adaptive_block_bounds,
    build_concept_jaccard_signal,
    build_contrast_signal,
    build_document_structure_signal,
    build_edge_signal,
    build_exam_cooccurrence_signal,
    build_temporal_adjacency_signal,
    cluster_atoms_bounded,
    compute_multisignal_fused_kernel,
    compute_semantic_kernel,
    derive_step_anchored_interfaces,
    find_transitive_strong_edges,
)
from knowledge_builder.validators import (
    flag_tool_cross_module_strong_edges,
    validate_block_repair_plan,
    validate_edges,
    validate_grounded_citations,
)


def edge(a, b, strength="strong"):
    return {"from_atom": a, "to_atom": b, "edge_strength": strength, "rationale": "具体的教学关系",
            "relation_label": "", "confidence": 0.9, "similarity": 0.1}


def test_prerequisite_rank_and_contrast_are_separate_symmetric_signals():
    atoms = [{"code": code} for code in "ABCD"]
    edges = [edge("B", "A"), edge("C", "A", "weak"), edge("D", "B", "contrast")]
    prerequisite = build_edge_signal(atoms, edges)
    contrast = build_contrast_signal(atoms, edges)
    assert prerequisite[0, 1] == prerequisite[1, 0] == 1
    assert prerequisite[0, 2] == prerequisite[2, 0] == 0.5
    assert prerequisite[1, 3] == 0
    assert contrast[1, 3] == contrast[3, 1] == 1
    assert contrast[0, 2] == 0
    for matrix in (prerequisite, contrast):
        assert not np.diag(matrix).any()
        assert (matrix >= 0).all()


def test_document_temporal_concept_and_optional_exam_signals():
    def item(code, keys, concepts, section=None):
        rows = [{"source_alias": "S1", "heading_path": ["篇", section]}] if section else []
        return {"code": code, "evidence_chunk_keys": keys, "covered_concepts": concepts, "section_paths": rows}

    atoms = [
        item("A", ["S1#C0", "S2#C1"], ["余额", "期限"], "第1节"),
        item("B", ["S1#C0", "S2#C2"], ["余额", "流动性"], "第1节"),
        item("C", ["S1#C7"], [], "第2节"),
        item("D", ["S3#C0"], ["余额"], "第8节"),
    ]
    times = {
        "S1#C0": {"start_seconds": 0, "end_seconds": 15},
        "S1#C7": {"start_seconds": 250, "end_seconds": 280},
        "S3#C0": {"start_seconds": 0, "end_seconds": 15},
    }
    doc = build_document_structure_signal(atoms)
    assert doc[0, 1] == pytest.approx(0.7)
    assert doc[0, 2] == pytest.approx(0.2)
    assert doc[0, 3] == 0
    temporal = build_temporal_adjacency_signal(atoms, times)
    assert temporal[0, 1] > temporal[0, 2] > 0
    assert temporal[0, 3] == 0
    assert not build_temporal_adjacency_signal(atoms, {}).any()
    assert build_concept_jaccard_signal(atoms)[0, 1] == pytest.approx(1 / 3)
    assert not build_exam_cooccurrence_signal(atoms).any()
    assert build_exam_cooccurrence_signal(atoms, [("B", "C", 0.4)])[2, 1] == pytest.approx(0.4)


def test_fusion_skips_empty_signals_and_smooths_along_multi_hop_path():
    atoms = [{"code": code} for code in "ABC"]
    views = {key: np.eye(3) for key in ("parent", "point", "namegoal")}
    semantic, base_report = compute_multisignal_fused_kernel(views, atoms, [])
    np.testing.assert_allclose(semantic, compute_semantic_kernel(views))
    assert sum(row["active"] for row in base_report.values()) == 1
    fused, report = compute_multisignal_fused_kernel(views, atoms, [edge("A", "B"), edge("B", "C")])
    diffused = 2 * fused - semantic
    assert diffused[0, 2] > 0
    assert report["edge"]["edge_count"] == 2
    assert report["edge"]["contribution"] == report["semantic"]["contribution"] == 0.5
    assert report["exam_cooccurrence"]["contribution"] == 0.0
    np.testing.assert_allclose(fused, fused.T)
    np.testing.assert_allclose(np.diag(fused), 1.0)
    assert np.linalg.eigvalsh(fused).min() >= -1e-10


@pytest.mark.parametrize("track,count", [
    ("fast", 1), ("fast", 3), ("fast", 6), ("fast", 35), ("fast", 81),
    ("full", 36), ("full", 198), ("full", 325), ("ungrounded", 6),
])
def test_adaptive_clustering_covers_atoms_with_feasible_size_bounds(track, count):
    kernel = 0.3 * np.ones((count, count)) + 0.7 * np.eye(count)
    bounds = adaptive_block_bounds(count, track)
    groups, stats = cluster_atoms_bounded(kernel, bounds)
    assert sorted(atom for group in groups for atom in group) == list(range(count))
    assert bounds["min_blocks"] <= len(groups) <= bounds["max_blocks"]
    assert all(bounds["min_size"] <= len(group) <= bounds["max_size"] for group in groups)
    assert stats["selected_k"] == stats["block_count"] == len(groups)
    if track == "full" and count == 198:
        assert 25 <= len(groups) <= 30


def test_transitive_candidate_requires_a_distinct_all_strong_path():
    chain = [edge("A", "B"), edge("B", "C"), edge("C", "D")]
    shortcut = edge("A", "D")
    weak_leg = edge("G", "H", "weak")
    no_alternative = edge("F", "H")
    assert find_transitive_strong_edges([*chain, shortcut, edge("F", "G"), weak_leg, no_alternative]) == [shortcut]


def test_precise_interface_anchors_even_if_macro_edge_is_missing_or_reversed():
    blocks = [
        {"code": "X", "atom_codes": ["A", "B"]},
        {"code": "Y", "atom_codes": ["C", "D", "E"]},
    ]
    plans = {
        "X": {"steps": [{"core_atoms": ["A"], "extension_atoms": []}, {"core_atoms": ["B"], "extension_atoms": []}]},
        "Y": {"steps": [
            {"core_atoms": ["C"], "extension_atoms": []}, {"core_atoms": ["D"], "extension_atoms": ["E"]},
        ]},
    }
    edges = [edge("B", "E"), edge("A", "D", "weak"), edge("C", "D")]
    expected = [{"from_block": "X", "to_block": "Y", "from_atom": "B", "to_atom": "E", "target_step_index": 2}]
    assert derive_step_anchored_interfaces(blocks, plans, edges, []) == expected
    assert derive_step_anchored_interfaces(blocks, plans, edges, [{"from_block": "Y", "to_block": "X"}]) == expected
    plans["Y"]["steps"][1]["extension_atoms"].clear()
    with pytest.raises(InvariantViolationError, match="cover block atoms"):
        derive_step_anchored_interfaces(blocks, plans, edges, [])


def test_strict_r3_exclusivity_and_cross_module_tool_audit_candidates():
    profile = get_profile("institution_mechanism_theory")
    atoms = [
        {"code": "A", "kind": "公式计算", "module_code": "M1"},
        {"code": "B", "overview_role": "intro", "module_code": "M2"},
        {"code": "C", "overview_role": "synthesis", "module_code": "M2"},
        {"code": "D", "module_code": "M2"},
    ]
    ac, bc = edge("A", "C"), edge("B", "C")
    assert validate_edges([ac, bc], atoms, profile, strict_rules=True) == []
    assert flag_tool_cross_module_strong_edges([ac, bc], atoms) == [ac]
    errors = validate_edges([ac, edge("C", "A", "contrast"), edge("C", "D")], atoms, profile, strict_rules=True)
    assert any("mutually exclusive" in error for error in errors)
    assert any("requires at least 2" in error for error in errors)
    assert any("cannot be a strong prerequisite source" in error for error in errors)


def test_citations_and_semantic_repair_must_use_the_supplied_ids():
    cite = {"code": "A", "evidence_chunk_keys": ["S1#C0"]}
    assert not validate_grounded_citations([cite], {"S1#C0"})
    assert validate_grounded_citations([{**cite, "evidence_roles": None}], {"S1#C0"})
    assert validate_grounded_citations([cite], {"S2#C0"})
    members = ["A", "B", "C", "D"]
    blocks = [
        {"code": f"B{i}", "atom_codes": list(pair), "short_title": f"学习问题{i}",
         "core_question": f"如何回答第{i}问？", "is_entry_block": i == 1}
        for i, pair in enumerate((members[:2], members[2:]), 1)
    ]
    bounds = adaptive_block_bounds(4, "fast")
    assert validate_block_repair_plan({"blocks": blocks}, blocks, members, bounds) == []
    repaired = [blocks[0], {**blocks[1], "atom_codes": ["A", "D"], "core_question": ""}]
    failures = validate_block_repair_plan({"blocks": repaired}, blocks, members, bounds)
    assert any("core_question" in error for error in failures)
    assert any("duplicate=['A']" in error and "missing=['C']" in error for error in failures)
