"""Deterministic reduction and layering of the knowledge block graph."""
from collections import Counter, defaultdict, deque
from time import monotonic

import numpy as np

from .exceptions import InvariantViolationError, WorkerTimeWindowExceeded


_BACKBONE_MAX_STEPS = 8_192
_BACKBONE_SEARCH_SECONDS = 0.75


class _BackboneSearchExhausted(InvariantViolationError):
    """No backbone was found before the local search budget expired."""


def normalize_embeddings(values):
    matrix = np.asarray(values, dtype=np.float64)
    if matrix.ndim != 2 or min(matrix.shape) == 0 or not np.isfinite(matrix).all():
        raise InvariantViolationError('Embeddings must be a finite nonempty matrix')
    norms = np.linalg.norm(matrix, axis=1)
    if not np.isfinite(norms).all() or np.any(norms <= 0):
        raise InvariantViolationError('Embedding vectors must have finite positive norms')
    return matrix / norms[:, None]


def _contracted(nodes, edges, selected):
    parents = {node: node for node in nodes}
    def root(node):
        while parents[node] != node:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node
    for index in selected:
        edge = edges[index]
        if edge['edge_kind'] == 'bidirectional':
            left, right = root(edge['from_block']), root(edge['to_block'])
            parents[max(left, right)] = min(left, right)
    return {node: root(node) for node in nodes}


def _path(start, end, edges, selected, exclude=None, threshold=0, undirected=False):
    adjacent = defaultdict(list)
    for index in selected:
        edge = edges[index]
        if index == exclude or edge['directness_score'] < threshold:
            continue
        if not undirected and edge['edge_kind'] != 'unidirectional':
            continue
        adjacent[edge['from_block']].append(edge['to_block'])
        if undirected:
            adjacent[edge['to_block']].append(edge['from_block'])
    queue = deque([start])
    seen = {start}
    while queue:
        node = queue.popleft()
        if node == end:
            return True
        for target in adjacent[node]:
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return False


def _cycle(nodes, edges, selected):
    groups = _contracted(nodes, edges, selected)
    adjacent = defaultdict(list)
    for index in sorted(selected, key=lambda i: (edges[i]['from_block'], edges[i]['to_block'])):
        edge = edges[index]
        if edge['edge_kind'] == 'unidirectional':
            adjacent[groups[edge['from_block']]].append((groups[edge['to_block']], index))
    visited, visiting, stack, edge_stack = set(), set(), [], []
    def visit(node):
        visiting.add(node)
        stack.append(node)
        for target, index in adjacent[node]:
            if target in visiting:
                return edge_stack[stack.index(target):] + [index]
            if target not in visited:
                edge_stack.append(index)
                found = visit(target)
                if found:
                    return found
                edge_stack.pop()
        stack.pop()
        visiting.remove(node)
        visited.add(node)
        return []
    for node in sorted(set(groups.values())):
        if node not in visited:
            found = visit(node)
            if found:
                return found
    return []


def layers_for(nodes, edges, selected):
    groups = _contracted(nodes, edges, selected)
    incoming, outgoing = defaultdict(set), defaultdict(set)
    for index in selected:
        edge = edges[index]
        if edge['edge_kind'] == 'unidirectional':
            source, target = groups[edge['from_block']], groups[edge['to_block']]
            incoming[target].add(source)
            outgoing[source].add(target)
    degree = {group: len(incoming[group]) for group in set(groups.values())}
    queue = deque(sorted(group for group in degree if degree[group] == 0))
    levels = {group: 1 for group in degree}
    seen = 0
    while queue:
        node = queue.popleft()
        seen += 1
        for target in sorted(outgoing[node]):
            levels[target] = max(levels[target], levels[node] + 1)
            degree[target] -= 1
            if degree[target] == 0:
                queue.append(target)
    if seen != len(degree):
        raise InvariantViolationError('Contracted block graph contains a cycle')
    return {node: levels[groups[node]] for node in nodes}, groups


def _generation_order(nodes, retained_edges, levels, groups, entries):
    """Visit each contracted group from its entries and directed destinations."""
    peers = defaultdict(list)
    seeds = entries.copy()
    for edge in retained_edges:
        source, target = edge['from_block'], edge['to_block']
        if edge['edge_kind'] == 'unidirectional':
            seeds.add(target)
        else:
            peers[source].append(target)
            peers[target].append(source)

    block_order = {node: index for index, node in enumerate(nodes)}
    starts = defaultdict(list)
    for node in nodes:
        if node in seeds:
            starts[groups[node]].append(node)

    ordered = []
    visited = set(seeds)
    for group in sorted(starts, key=lambda code: (levels[code], code)):
        queue = deque(sorted(starts[group], key=lambda node: node not in entries))
        while queue:
            node = queue.popleft()
            ordered.append(node)
            for peer in sorted(peers[node], key=block_order.__getitem__):
                if peer not in visited:
                    visited.add(peer)
                    queue.append(peer)
    return ordered


def _block_neighbors(edges, selected, *, undirected=False):
    adjacent = defaultdict(list)
    for index in selected:
        edge = edges[index]
        source, target = edge['from_block'], edge['to_block']
        adjacent[source].append(target)
        if undirected or edge['edge_kind'] == 'bidirectional':
            adjacent[target].append(source)
    return adjacent


def _reachable_blocks(starts, adjacent):
    seen = set(starts)
    queue = deque(starts)
    while queue:
        for node in adjacent[queue.popleft()]:
            if node not in seen:
                seen.add(node)
                queue.append(node)
    return seen


def _connected_groups(nodes, edges, selected):
    adjacent = _block_neighbors(edges, selected, undirected=True)
    groups = {}
    for node in nodes:
        if node not in groups:
            groups.update(dict.fromkeys(_reachable_blocks([node], adjacent), node))
    return groups


def _incoming_candidates(edges):
    incoming = defaultdict(set)
    for index, edge in enumerate(edges):
        source, target = edge['from_block'], edge['to_block']
        incoming[target].add(index)
        if edge['edge_kind'] == 'bidirectional':
            incoming[source].add(index)
    return incoming


def _diagnose_infeasible_block_graph(nodes, entries, edges, edge_cap):
    candidates = range(len(edges))
    unreachable = set(nodes) - _reachable_blocks(entries, _block_neighbors(edges, candidates))
    details = ['Block graph cannot satisfy incoming reachability within the degree cap']
    if unreachable:
        details.append(f'unreachable_blocks={sorted(unreachable)} from entry_blocks={sorted(entries)}')
        trapped = [index for index in candidates
                   if {edges[index]['from_block'], edges[index]['to_block']} <= unreachable]
        groups = _contracted(sorted(unreachable), edges, trapped)
        incoming_groups = {groups[edges[index]['to_block']] for index in trapped
                           if edges[index]['edge_kind'] == 'unidirectional'
                           and groups[edges[index]['from_block']] != groups[edges[index]['to_block']]}
        if roots := sorted(node for node in unreachable if groups[node] not in incoming_groups):
            details.append(f'zero_in_degree_blocks={roots} after bidirectional contraction')
        if cycle := _cycle(sorted(unreachable), edges, trapped):
            path = [groups[edges[cycle[0]]['from_block']], *(groups[edges[index]['to_block']] for index in cycle)]
            details.append('trapped_cycle_path=' + ' -> '.join(path) + ' after bidirectional contraction')

    incoming = _incoming_candidates(edges)
    required_by = defaultdict(list)
    for node in sorted(set(nodes) - entries):
        if len(incoming[node]) == 1:
            required_by[next(iter(incoming[node]))].append(node)
    mandatory = defaultdict(list)
    for index in required_by:
        edge = edges[index]
        for endpoint in (edge['from_block'], edge['to_block']):
            mandatory[endpoint].append(index)
    bottlenecks = []
    for node, required in sorted(mandatory.items()):
        if len(required) > edge_cap:
            dependents = {dependent for index in required for dependent in required_by[index]}
            incoming_detail = '; includes its sole incoming edge' if node in dependents else ''
            bottlenecks.append(
                f'{node} (mandatory degree {len(required)} > edge_cap {edge_cap}; '
                f'sole prerequisite for {sorted(dependents - {node})}{incoming_detail})'
            )
    if bottlenecks:
        details.append(f'degree_bottlenecks={bottlenecks}')
    details.append('Connect unreachable blocks through real prerequisites, chain dependent blocks, or add independent entry_blocks.')
    return '. '.join(details)


def _feasible_backbone(nodes, entries, edges, ranked, edge_cap, *, deadline=None):
    """Find an entry-rooted spanning forest, then join components where feasible."""
    endpoints = [(edge['from_block'], edge['to_block']) for edge in edges]
    incoming, incident = _incoming_candidates(edges), defaultdict(set)
    for index, (source, target) in enumerate(endpoints):
        incident[source].add(index)
        incident[target].add(index)
    search_deadline = monotonic() + _BACKBONE_SEARCH_SECONDS
    steps = 0

    def search(component, roots, candidates, *, connected):
        # A reachable forest needs one crossing edge per unreached node. A
        # connected solution can extend such a forest by joining its roots.
        def visit(selected, available, reached, degree):
            nonlocal steps
            now = monotonic()
            if deadline is not None and now >= deadline:
                raise WorkerTimeWindowExceeded('worker time window exhausted during block graph search')
            if steps >= _BACKBONE_MAX_STEPS or now >= search_deadline:
                raise _BackboneSearchExhausted(
                    'Block graph search exceeded its budget. Simplify candidate edges while preserving entry reachability and the degree cap.'
                )
            steps += 1
            all_reached = len(reached) == len(component)
            if all_reached and (not connected or len(selected) == len(component) - 1):
                return selected

            remaining = set(available)
            # A sole option for an unreached block or isolated root in a
            # connected search already consumes degree.
            required = set()
            for node in component:
                if node not in reached:
                    options = incoming[node] & remaining
                elif connected and not degree[node]:
                    options = incident[node] & remaining
                else:
                    continue
                if not options:
                    return None
                if len(options) == 1:
                    required.update(options)
            required_degree = Counter(node for index in required for node in endpoints[index])
            if any(degree[node] + count > edge_cap for node, count in required_degree.items()):
                return None

            possible = selected | remaining
            if len(_reachable_blocks(roots, _block_neighbors(edges, possible))) != len(component):
                return None
            if connected and len(_reachable_blocks(
                component[:1], _block_neighbors(edges, possible, undirected=True),
            )) != len(component):
                return None
            groups = _connected_groups(component, edges, selected) if all_reached else None
            for index in available:
                source, target = endpoints[index]
                if groups is not None:
                    if groups[source] == groups[target]:
                        continue
                elif ((source in reached) == (target in reached)
                      or target in reached and edges[index]['edge_kind'] != 'bidirectional'):
                    continue
                # Try the highest-ranked crossing edge and leave edges outside
                # the current cut available for later choices.
                remaining.remove(index)
                extended = selected | {index}
                if _cycle(component, edges, extended):
                    continue
                new_degree = degree.copy()
                new_degree.update((source, target))
                result = visit(
                    extended,
                    tuple(item for item in available if item in remaining
                          and all(new_degree[node] < edge_cap for node in endpoints[item])),
                    reached | {source, target}, new_degree,
                )
                if result is not None:
                    return result
            return None

        return visit(set(), tuple(candidates), roots, Counter())

    if len(entries) == 1:
        return search(nodes, entries, ranked, connected=False)

    components = defaultdict(list)
    component_by_node = _connected_groups(nodes, edges, ranked)
    for node in nodes:
        components[component_by_node[node]].append(node)
    selected, bridge_searches = set(), []
    # Resolve reachability within each candidate component before spending any
    # of the shared budget on optional connectivity.
    for root, component in components.items():
        roots = entries.intersection(component)
        local_edges = [index for index in ranked if component_by_node[endpoints[index][0]] == root]
        forest = search(component, roots, local_edges, connected=False)
        if forest is None:
            return None
        selected.update(forest)
        if len(roots) > 1 and len(component) * edge_cap >= 2 * (len(component) - 1):
            bridge_searches.append((component, roots, local_edges))
    for component, roots, local_edges in bridge_searches:
        try:
            joined = search(component, roots, local_edges, connected=True)
        except _BackboneSearchExhausted:
            break  # Connectivity preference shares the budget and cannot invalidate a reachable forest.
        if joined is not None:
            selected.difference_update(local_edges)
            selected.update(joined)
    return selected


def reduce_and_layer_block_graph(blocks, edges, edge_cap=4, allow_bidirectional_contraction=True, *, deadline=None):
    """Reduce reviewed block relations to a reachable, degree-bounded contracted DAG."""
    nodes = [block['code'] for block in blocks]
    entries = {block['code'] for block in blocks if block['is_entry_block']}
    if not nodes or len(nodes) != len(set(nodes)) or edge_cap < 1:
        raise InvariantViolationError('Invalid block graph nodes or edge cap')
    if not entries:
        raise InvariantViolationError(
            f'Block graph needs an entry to establish incoming reachability. unreachable_blocks={sorted(nodes)}'
        )
    edges = [dict(edge) for edge in edges]
    pairs = set()
    for edge in edges:
        source, target = edge['from_block'], edge['to_block']
        pair = tuple(sorted((source, target)))
        if source not in nodes or target not in nodes or source == target or pair in pairs:
            raise InvariantViolationError('Invalid or duplicate block edge')
        pairs.add(pair)
        if edge['edge_kind'] not in ('unidirectional', 'bidirectional'):
            raise InvariantViolationError('Invalid block edge kind')
        if edge['edge_kind'] == 'bidirectional' and not allow_bidirectional_contraction:
            raise InvariantViolationError('Profile forbids bidirectional contraction')
        score = edge['directness_score']
        if type(score) not in (int, float) or not 0 <= score <= 5:
            raise InvariantViolationError('Invalid directness score')
        # These v1 fields describe historical atom-edge evidence, which direct
        # block planning does not produce.
        edge.update(similarity=0.0, hard_net=0, hard_constraint_count=0)

    def rank(index):
        edge = edges[index]
        return (-edge['directness_score'], edge['from_block'], edge['to_block'])

    ranked = sorted(range(len(edges)), key=rank)
    selected = _feasible_backbone(nodes, entries, edges, ranked, edge_cap, deadline=deadline)
    if selected is None:
        raise InvariantViolationError(_diagnose_infeasible_block_graph(nodes, entries, edges, edge_cap))
    degree = Counter(node for index in selected for node in (edges[index]['from_block'], edges[index]['to_block']))
    reasons = {}
    for index in ranked:
        if index in selected:
            continue
        edge = edges[index]
        source, target, score = edge['from_block'], edge['to_block'], edge['directness_score']
        if _cycle(nodes, edges, selected | {index}):
            reasons[index] = '缩点有向图去环'
        elif score < 3:
            reasons[index] = '直接性得分不足'
        elif edge['edge_kind'] == 'unidirectional' and score <= 4 and _path(
            source, target, edges, selected, threshold=score,
        ):
            reasons[index] = '同分以上替代路径'
        elif max(degree[source], degree[target]) >= edge_cap:
            reasons[index] = '保留入门可达路径和度数上限'
        else:
            selected.add(index)
            degree.update((source, target))

    for index in reversed(ranked):
        edge = edges[index]
        score = edge['directness_score']
        if (index in selected and edge['edge_kind'] == 'unidirectional' and 3 <= score <= 4
                and _path(edge['from_block'], edge['to_block'], edges, selected, exclude=index, threshold=score)):
            selected.remove(index)
            reasons[index] = '同分以上替代路径'
    levels, groups = layers_for(nodes, edges, selected)
    if any(edge['edge_kind'] == 'unidirectional' and levels[edge['from_block']] >= levels[edge['to_block']] for index, edge in enumerate(edges) if index in selected):
        raise InvariantViolationError('Final graph violates strict directed layers')
    shapes = {}
    for node in nodes:
        ins = [edges[index]['from_block'] for index in selected if edges[index]['edge_kind'] == 'unidirectional' and edges[index]['to_block'] == node]
        outs = [edges[index]['to_block'] for index in selected if edges[index]['edge_kind'] == 'unidirectional' and edges[index]['from_block'] == node]
        merge = any(not _path(left, right, edges, selected) and not _path(right, left, edges, selected) for offset, left in enumerate(ins) for right in ins[offset + 1:])
        shapes[node] = {'entry': node in entries, 'overview': len(outs) >= 3, 'merge': merge, 'start': not ins, 'end': not outs}
    for index, edge in enumerate(edges):
        edge['is_retained'] = index in selected
        edge['exclusion_reason'] = '' if index in selected else reasons[index]
    ordered = _generation_order(nodes, (edges[index] for index in selected), levels, groups, entries)
    return {'edges': edges, 'layers': levels, 'contraction_groups': groups, 'node_shapes': shapes,
            'topological_order': ordered, 'entry_blocks': [node for node in ordered if node in entries]}


def derive_step_anchored_interfaces(blocks, plans, atom_edges, block_edges):
    """Materialize step destinations for historical cross-block strong edges."""
    block_codes = {block["code"] for block in blocks}
    for edge in block_edges:
        if edge["from_block"] not in block_codes or edge["to_block"] not in block_codes:
            raise InvariantViolationError("Interface block graph references an unknown block")
    placement = {}
    for block in blocks:
        code = block["code"]
        planned = set()
        if code not in plans:
            raise InvariantViolationError(f"{code}: missing block steps")
        for index, step in enumerate(plans[code]["steps"], 1):
            if step.get("step_index", index) != index:
                raise InvariantViolationError(f"{code}: nonconsecutive step index")
            for atom in step["core_atoms"] + step["extension_atoms"]:
                if atom in placement:
                    raise InvariantViolationError(f"{atom}: duplicate step membership")
                placement[atom] = (code, index)
                planned.add(atom)
        if planned != set(block["atom_codes"]):
            raise InvariantViolationError(f"{code}: steps must cover block atoms exactly once")

    interfaces = []
    for edge in atom_edges:
        if edge["edge_strength"] != "strong":
            continue
        source, target = edge["from_atom"], edge["to_atom"]
        if source not in placement or target not in placement:
            raise InvariantViolationError("Interface prerequisite has an unmapped atom")
        start, _ = placement[source]
        end, index = placement[target]
        if start != end:
            interfaces.append(dict(from_block=start, to_block=end, from_atom=source,
                                   to_atom=target, target_step_index=index))
    return sorted(interfaces, key=lambda row: (
        row["from_block"], row["to_block"], row["target_step_index"], row["from_atom"], row["to_atom"],
    ))
