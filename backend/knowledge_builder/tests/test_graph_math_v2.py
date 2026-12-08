"""Direct block-graph reduction and historical interface anchoring."""

from collections import Counter
from itertools import combinations, product
from time import monotonic

import pytest

from knowledge_builder import graph_math
from knowledge_builder.canonical_ir import load_and_validate_canonical_ir
from knowledge_builder.exceptions import InvariantViolationError, WorkerTimeWindowExceeded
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


def test_reducer_preserves_entry_reachability_when_the_weakest_edge_is_required():
    blocks = [{"code": code, "is_entry_block": code == "A"} for code in "ABC"]
    edges = [relationship("B", "C", 5), relationship("C", "A", 4), relationship("A", "B", 2)]

    graph = reduce_and_layer_block_graph(blocks, edges, edge_cap=2)

    assert graph['topological_order'] == ["A", "B", "C"]
    assert [row['is_retained'] for row in graph['edges']] == [True, False, True]


def test_reducer_swaps_a_preferred_edge_to_obey_degree_and_reachability():
    blocks = [{"code": code, "is_entry_block": code == "A"} for code in "ABCDE"]
    edges = [relationship("A", "B", 5), relationship("A", "C", 5), relationship("A", "D", 4),
             relationship("B", "C", 4), relationship("C", "E", 4)]

    graph = reduce_and_layer_block_graph(blocks, edges, edge_cap=2)

    assert [row['is_retained'] for row in graph['edges']] == [True, False, True, True, True]


def test_408_independent_subjects_publish_as_an_entry_rooted_forest():
    titles = {'DS': '数据结构', 'CN': '计算机网络'}
    topics = ('线性表', '树', '图', '分层协议', '网络层', '传输层')
    codes = [f'{module}{index:02}' for module in titles for index in range(1, 4)]
    blocks = [
        {'code': code, 'module_code': code[:2], 'short_title': topic, 'core_question': f'如何理解{topic}？',
         'is_entry_block': code.endswith('01')}
        for code, topic in zip(codes, topics, strict=True)
    ]
    edges = [relationship(f'{module}{index:02}', f'{module}{index + 1:02}')
             for module in titles for index in range(1, 3)]

    graph = reduce_and_layer_block_graph(blocks, edges, edge_cap=3)

    assert graph['entry_blocks'] == ['CN01', 'DS01']
    assert graph['topological_order'] == ['CN01', 'DS01', 'CN02', 'DS02', 'CN03', 'DS03']
    assert graph['layers'] == {code: int(code[-2:]) for code in codes}
    result = load_and_validate_canonical_ir({
        'version': 1, 'subject': '408考研', 'track': 'ungrounded', 'archetype': 'formula_derivation_chain',
        'modules': [{'code': code, 'title': title} for code, title in titles.items()],
        'blocks': blocks, 'block_edges': graph['edges'],
        'atoms': [{'code': f'{code}-A1', 'name': topic, 'kind': '概念', 'module_code': code[:2]}
                  for code, topic in zip(codes, topics, strict=True)],
        'plans': {block['code']: [{'step_title': block['short_title'], 'core_atoms': [f"{block['code']}-A1"]}]
                  for block in blocks},
    })
    assert result.stats['layers'] == graph['layers']
    assert len(result.block_edges) == 4 and all(row['is_retained'] for row in result.block_edges)


@pytest.mark.parametrize('cap,bridge_retained', [(2, False), (3, True)])
def test_real_low_score_bridge_is_preferred_when_its_degree_is_available(cap, bridge_retained):
    blocks = [{'code': code, 'is_entry_block': code in 'AD'} for code in 'ABCDEF']
    edges = [relationship('A', 'B'), relationship('B', 'C'), relationship('D', 'E'), relationship('D', 'F'),
             relationship('B', 'D', score=1)]

    graph = reduce_and_layer_block_graph(blocks, edges, edge_cap=cap)

    assert [edge['is_retained'] for edge in graph['edges']] == [True] * 4 + [bridge_retained]
    assert graph['layers']['D'] == (3 if bridge_retained else 1)


def test_bridge_preference_can_swap_a_rooted_edge_to_free_degree():
    blocks = [{'code': code, 'is_entry_block': code in 'AC'} for code in 'ABCDE']
    edges = [relationship('A', 'B'), relationship('A', 'D'), relationship('B', 'E'),
             relationship('C', 'B', score=2), relationship('C', 'A', score=1)]

    graph = reduce_and_layer_block_graph(blocks, edges, edge_cap=2)

    assert [edge['is_retained'] for edge in graph['edges']] == [False, True, True, True, True]


def test_optional_bridge_budget_exhaustion_keeps_a_reachable_forest(monkeypatch):
    blocks = [{'code': code, 'is_entry_block': True} for code in 'AB']
    monkeypatch.setattr(graph_math, '_BACKBONE_MAX_STEPS', 1)

    graph = reduce_and_layer_block_graph(blocks, [relationship('A', 'B', score=1)], edge_cap=1)

    assert not graph['edges'][0]['is_retained']
    assert graph['entry_blocks'] == graph['topological_order'] == ['A', 'B']


def test_degree_cap_diagnostic_names_hub_and_its_sole_dependents():
    blocks = [{'code': code, 'is_entry_block': code == 'A'} for code in 'ABCDE']
    edges = [relationship('A', target) for target in 'BCDE']

    with pytest.raises(InvariantViolationError, match='degree cap') as error:
        reduce_and_layer_block_graph(blocks, edges, edge_cap=3)

    assert "A (mandatory degree 4 > edge_cap 3; sole prerequisite for ['B', 'C', 'D', 'E'])" in str(error.value)
    assert 'chain dependent blocks' in str(error.value) and 'add independent entry_blocks' in str(error.value)


def test_incoming_diagnostic_names_unreachable_blocks_and_trap():
    blocks = [{'code': code, 'is_entry_block': code == 'A'} for code in 'ABCDEF']
    edges = [relationship('A', 'B'), relationship('C', 'D'), relationship('D', 'E'), relationship('E', 'C')]

    with pytest.raises(InvariantViolationError, match='incoming') as error:
        reduce_and_layer_block_graph(blocks, edges)

    assert "unreachable_blocks=['C', 'D', 'E', 'F']" in str(error.value)
    assert "zero_in_degree_blocks=['F']" in str(error.value)
    assert 'trapped_cycle_path=C -> D -> E -> C' in str(error.value)


def _dense_graph_with_late_bottleneck(*, feasible):
    nodes = [f'B{index:02}' for index in range(24)]
    blocks = [{'code': code, 'is_entry_block': code == nodes[0]} for code in nodes]
    # All of the early choices are equally ranked, and none can fix the late hub.
    early = [(start, start + span) for span in (1, 2, 3, 4) for start in range(18 - span)][:49]
    leaf_parents = [18, 18, 18, 15, 16] if feasible else [18] * 5
    late = [(17, 18), *zip(leaf_parents, range(19, 24), strict=True)]
    edges = [relationship(nodes[a], nodes[b], 5) for a, b in early]
    edges.extend(relationship(nodes[a], nodes[b], 3) for a, b in late)
    return blocks, edges


def test_dense_infeasible_graph_rejects_late_degree_bottleneck_promptly():
    blocks, edges = _dense_graph_with_late_bottleneck(feasible=False)
    assert (len(blocks), len(edges)) == (24, 55)

    started = monotonic()
    with pytest.raises(InvariantViolationError, match='degree cap'):
        reduce_and_layer_block_graph(blocks, edges)
    assert monotonic() - started < 1.5


def test_dense_feasible_graph_preserves_reachability_and_degree_cap():
    blocks, edges = _dense_graph_with_late_bottleneck(feasible=True)

    graph = reduce_and_layer_block_graph(blocks, edges)

    retained = [row for row in graph['edges'] if row['is_retained']]
    degrees = Counter(row[key] for row in retained for key in ('from_block', 'to_block'))
    assert max(degrees.values()) <= 4
    assert {row['to_block'] for row in retained} == {block['code'] for block in blocks[1:]}
    assert all(graph['layers'][row['from_block']] < graph['layers'][row['to_block']] for row in retained)


@pytest.mark.parametrize('limit', ['steps', 'clock'])
def test_backbone_search_budget_is_distinct_from_proven_infeasibility(monkeypatch, limit):
    blocks = [{'code': node, 'is_entry_block': node == 'A'} for node in 'ABC']
    edges = [relationship('A', 'B'), relationship('B', 'C')]
    if limit == 'steps':
        monkeypatch.setattr(graph_math, '_BACKBONE_MAX_STEPS', 1)
    else:
        clock = iter((0.0, 0.0, 1.0))
        monkeypatch.setattr(graph_math, 'monotonic', lambda: next(clock))

    with pytest.raises(InvariantViolationError, match='search exceeded its budget'):
        reduce_and_layer_block_graph(blocks, edges)


def test_backbone_search_stops_at_worker_deadline_during_recursion(monkeypatch):
    blocks = [{'code': node, 'is_entry_block': node == 'A'} for node in 'ABC']
    edges = [relationship('A', 'B'), relationship('B', 'C')]
    clock = iter((0.0, 0.0, 0.2))
    monkeypatch.setattr(graph_math, 'monotonic', lambda: next(clock))

    with pytest.raises(WorkerTimeWindowExceeded, match='during block graph search'):
        reduce_and_layer_block_graph(blocks, edges, deadline=0.1)


def _oracle_feasible(nodes, entries, subset, cap, *, connected=False):
    directional = set()
    peers = {(a, a) for a in nodes}
    degree = Counter()
    for source, target, kind in subset:
        degree.update((source, target))
        if kind == 'bidirectional':
            peers.add((source, target))
            peers.add((target, source))
        else:
            directional.add((source, target))
    if max(degree.values(), default=0) > cap:
        return False

    def closure(relations):
        return relations | {(a, c) for a, b in relations for k, c in relations if b == k}

    for _ in nodes:
        peers = closure(peers)
    groups = {a: min(b for c, b in peers if a == c) for a in nodes}
    order = {(groups[a], groups[b]) for a, b in directional}
    for _ in nodes:
        order = closure(order)
    if any(a == b for a, b in order):
        return False
    entry_groups = {groups[a] for a in entries}
    if set(groups.values()) != entry_groups | {b for a, b in order if a in entry_groups}:
        return False
    undirected = peers | directional | {(b, a) for a, b in directional}
    for _ in nodes:
        undirected = closure(undirected)
    if connected:
        return len(undirected) == len(nodes) ** 2
    return all(any((node, entry) in undirected for entry in entries) for node in nodes)


@pytest.mark.parametrize('entries,cap', [('A', 2), ('AD', 3)])
def test_reduction_matches_exhaustive_four_node_subset_oracle(entries, cap):
    nodes = 'ABCD'
    pairs = list(combinations(nodes, 2))
    blocks = [{'code': node, 'is_entry_block': node in entries} for node in nodes]
    choices = [
        [None, (a, b, 'unidirectional'), (b, a, 'unidirectional'), (a, b, 'bidirectional')]
        for a, b in pairs
    ]
    for model in product(*choices):
        candidates = [edge for edge in model if edge is not None]
        feasible = [
            subset
            for count in range(len(nodes) - len(entries), len(candidates) + 1)
            for subset in combinations(candidates, count)
            if _oracle_feasible(nodes, entries, subset, cap)
        ]
        edges = [relationship(a, b, index % 5 + 1, kind) for index, (a, b, kind) in enumerate(candidates)]
        try:
            graph = reduce_and_layer_block_graph(blocks, edges, edge_cap=cap)
        except InvariantViolationError:
            assert not feasible, f'missed feasible candidate graph: {model!r}'
        else:
            assert feasible, f'accepted infeasible candidate graph: {model!r}'
            retained = [edge for edge, row in zip(candidates, graph['edges'], strict=True) if row['is_retained']]
            assert _oracle_feasible(nodes, entries, retained, cap)
            if any(_oracle_feasible(nodes, entries, subset, cap, connected=True) for subset in feasible):
                assert _oracle_feasible(nodes, entries, retained, cap, connected=True), model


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
