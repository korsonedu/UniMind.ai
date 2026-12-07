"""Direct block-graph reduction and historical interface anchoring."""

import pytest

from knowledge_builder.exceptions import InvariantViolationError
from knowledge_builder.graph_math import derive_step_anchored_interfaces, reduce_and_layer_block_graph


def relationship(source, target, score=5, kind="unidirectional"):
    return dict(from_block=source, to_block=target, directness_score=score, edge_kind=kind)


def test_generation_order_visits_contraction_from_entry_or_directed_destination():
    blocks = [{"code": code, "is_entry_block": code == "D"} for code in "ABCFED"]
    edges = [
        relationship("A", "B", kind="bidirectional"),
        relationship("B", "C", kind="bidirectional"),
        relationship("D", "E", kind="bidirectional"),
        relationship("C", "F"),
        relationship("E", "C"),
    ]
    graph = reduce_and_layer_block_graph(blocks, edges)
    assert graph["topological_order"] == ["D", "E", "C", "B", "A", "F"]
    assert graph["topological_order"] == reduce_and_layer_block_graph(blocks, edges[::-1])["topological_order"]
    assert graph["entry_blocks"] == ["D"]
    assert graph["layers"] == {"A": 2, "B": 2, "C": 2, "F": 3, "E": 1, "D": 1}
    assert all(row["is_retained"] for row in graph["edges"])
    assert all(row["hard_net"] == row["hard_constraint_count"] == row["similarity"] == 0 for row in graph["edges"])


def test_reduction_can_restore_incoming_edge_to_another_member_of_contraction_group():
    blocks = [{"code": code, "is_entry_block": code == "A"} for code in "ABCD"]
    edges = [relationship("A", "D"), relationship("B", "C", kind="bidirectional"), relationship("D", "C", score=1)]
    graph = reduce_and_layer_block_graph(blocks, edges)
    assert graph["topological_order"] == ["A", "D", "C", "B"]
    assert graph["edges"][2]["is_retained"]


def test_cycle_through_contraction_drops_weaker_directed_relationship():
    blocks = [{"code": code, "is_entry_block": code == "A"} for code in "ABC"]
    edges = [relationship("A", "B", kind="bidirectional"), relationship("B", "C"), relationship("C", "A", score=3)]
    graph = reduce_and_layer_block_graph(blocks, edges)
    assert graph["topological_order"] == ["A", "B", "C"]
    assert graph["edges"][2]["exclusion_reason"] == "缩点有向图去环"
    assert [row["is_retained"] for row in graph["edges"]] == [True, True, False]


def test_reduction_rejects_duplicate_pairs_and_nonfinite_scores():
    blocks = [{"code": "A", "is_entry_block": True}, {"code": "B", "is_entry_block": False}]
    with pytest.raises(InvariantViolationError, match="duplicate block edge"):
        reduce_and_layer_block_graph(blocks, [relationship("A", "B"), relationship("B", "A")])
    with pytest.raises(InvariantViolationError, match="directness score"):
        reduce_and_layer_block_graph(blocks, [relationship("A", "B", score=float("nan"))])


def edge(a, b, strength="strong"):
    return {"from_atom": a, "to_atom": b, "edge_strength": strength}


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
