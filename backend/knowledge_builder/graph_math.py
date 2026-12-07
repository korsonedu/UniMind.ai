"""Deterministic reduction and layering of the knowledge block graph."""
from collections import Counter, defaultdict, deque

import numpy as np

from .exceptions import InvariantViolationError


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


def reduce_and_layer_block_graph(blocks, edges, edge_cap=4, allow_bidirectional_contraction=True):
    """Reduce reviewed block relations to a connected DAG after contraction."""
    nodes = [block['code'] for block in blocks]
    entries = {block['code'] for block in blocks if block['is_entry_block']}
    if not nodes or len(nodes) != len(set(nodes)) or edge_cap < 1:
        raise InvariantViolationError('Invalid block graph nodes or edge cap')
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
    selected = set(range(len(edges)))
    reasons = {}
    def rank(index):
        edge = edges[index]
        return (-edge['directness_score'], edge['from_block'], edge['to_block'])
    def remove(index, reason):
        selected.remove(index)
        reasons[index] = reason
    def incoming(node, subset):
        groups = _contracted(nodes, edges, subset)
        entry_groups = {groups[entry] for entry in entries}
        return groups[node] in entry_groups or any(edges[index]['edge_kind'] == 'unidirectional' and groups[edges[index]['to_block']] == groups[node] for index in subset)
    def connected(subset):
        return all(_path(nodes[0], node, edges, subset, undirected=True) for node in nodes)
    def degrees():
        return Counter(node for index in selected for node in (edges[index]['from_block'], edges[index]['to_block']))
    for index in sorted(list(selected), key=rank):
        edge = edges[index]
        if edge['edge_kind'] == 'unidirectional' and 3 <= edge['directness_score'] <= 4 and _path(edge['from_block'], edge['to_block'], edges, selected, exclude=index, threshold=edge['directness_score']):
            remove(index, '同分以上替代路径')
    for index in list(selected):
        if edges[index]['directness_score'] < 3:
            remove(index, '直接性得分不足')
    top = {node: set(sorted([index for index in selected if node in (edges[index]['from_block'], edges[index]['to_block'])], key=rank)[:edge_cap]) for node in nodes}
    for index in list(selected):
        edge = edges[index]
        if index not in top[edge['from_block']] or index not in top[edge['to_block']]:
            remove(index, '未进入两端最高排名')
    for node in nodes:
        candidates = sorted([index for index, edge in enumerate(edges) if node in (edge['from_block'], edge['to_block'])], key=rank)
        if candidates:
            selected.add(candidates[0])
    cycle = _cycle(nodes, edges, selected)
    while cycle:
        remove(max(cycle, key=rank), '缩点有向图去环')
        cycle = _cycle(nodes, edges, selected)
    groups = _contracted(nodes, edges, selected)
    for node in nodes:
        if node in entries or incoming(node, selected):
            continue
        candidates = sorted(
            (index for index, edge in enumerate(edges)
             if index not in selected and edge['edge_kind'] == 'unidirectional'
             and groups[edge['to_block']] == groups[node]),
            key=rank,
        )
        choice = next((index for index in candidates if not _cycle(nodes, edges, selected | {index})), None)
        if choice is None:
            raise InvariantViolationError(f'Non-entry block {node} has no acyclic incoming candidate')
        selected.add(choice)
    while not connected(selected):
        candidates = sorted([index for index, edge in enumerate(edges) if index not in selected and not _path(edge['from_block'], edge['to_block'], edges, selected, undirected=True)], key=rank)
        choice = next((index for index in candidates if not _cycle(nodes, edges, selected | {index})), None)
        if choice is None:
            raise InvariantViolationError('Block graph cannot be connected without a cycle')
        selected.add(choice)
    while max(degrees().values(), default=0) > edge_cap + 1:
        degree = degrees()
        candidates = sorted([index for index in selected if max(degree[edges[index]['from_block']], degree[edges[index]['to_block']]) > edge_cap + 1], key=rank, reverse=True)
        choice = next((index for index in candidates if connected(selected - {index}) and all(node in entries or incoming(node, selected - {index}) for node in nodes)), None)
        if choice is None:
            raise InvariantViolationError('Mandatory block graph exceeds the degree cap')
        remove(choice, '恢复连线后修整度数')
    levels, groups = layers_for(nodes, edges, selected)
    if not connected(selected) or any(not incoming(node, selected) for node in nodes):
        raise InvariantViolationError('Final graph lacks connectivity or non-entry incoming edges')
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
