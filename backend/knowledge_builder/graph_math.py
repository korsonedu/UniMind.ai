"""Numerical kernels, bounded clustering and deterministic learning-graph reduction."""
from collections import Counter, defaultdict, deque
import math
import re

import numpy as np
from scipy.cluster.hierarchy import cut_tree, fcluster, linkage
from scipy.spatial.distance import squareform
from scipy.stats import rankdata

from .exceptions import InvariantViolationError


def normalize_embeddings(values):
    matrix = np.asarray(values, dtype=np.float64)
    if matrix.ndim != 2 or min(matrix.shape) == 0 or not np.isfinite(matrix).all():
        raise InvariantViolationError('Embeddings must be a finite nonempty matrix')
    norms = np.linalg.norm(matrix, axis=1)
    if not np.isfinite(norms).all() or np.any(norms <= 0):
        raise InvariantViolationError('Embedding vectors must have finite positive norms')
    return matrix / norms[:, None]


def _square(matrix, name):
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1] or not matrix.size:
        raise InvariantViolationError(f'{name} must be a nonempty square matrix')
    if not np.isfinite(matrix).all() or not np.allclose(matrix, matrix.T):
        raise InvariantViolationError(f'{name} must be finite and symmetric')
    return matrix


def normalize_kernel(kernel):
    kernel = _square(kernel, 'Kernel')
    diagonal = np.diag(kernel)
    if np.any(diagonal <= 0):
        raise InvariantViolationError('Kernel diagonal must be positive')
    result = kernel / np.sqrt(diagonal[:, None] * diagonal[None, :])
    result = (result + result.T) / 2
    np.fill_diagonal(result, 1.0)
    return result


def compute_semantic_kernel(views, view_weights=(0.5, 0.3, 0.2)):
    matrices = [views[name] for name in ('parent', 'point', 'namegoal')] if isinstance(views, dict) else list(views)
    if len(matrices) != len(view_weights) or not matrices:
        raise InvariantViolationError('Semantic views and weights must match')
    weights = np.asarray(view_weights, dtype=float)
    if not np.isfinite(weights).all() or np.any(weights < 0) or not np.isclose(weights.sum(), 1):
        raise InvariantViolationError('Semantic weights must be nonnegative and sum to one')
    matrices = [normalize_embeddings(matrix) for matrix in matrices]
    if len({matrix.shape for matrix in matrices}) != 1:
        raise InvariantViolationError('All embedding views must have equal dynamic dimensions')
    count = len(matrices[0])
    if count < 2:
        raise InvariantViolationError('Semantic ranking requires at least two atoms')
    semantic = np.zeros((count, count))
    for weight, matrix in zip(weights, matrices):
        cosine = matrix @ matrix.T
        ranks = np.eye(count)
        for index in range(count):
            mask = np.arange(count) != index
            ranks[index, mask] = rankdata(cosine[index, mask], method='average') / (count - 1)
        semantic += weight * (ranks + ranks.T) / 2
    values, vectors = np.linalg.eigh(semantic)
    positive = values > 1e-10
    if not positive.any():
        raise InvariantViolationError('Semantic kernel has no positive spectrum')
    return normalize_kernel((vectors[:, positive] * values[positive]) @ vectors[:, positive].T)


def compute_diffusion_kernel(weights, alpha=0.5):
    weights = _square(weights, 'Diffusion signal')
    if np.any(weights < 0) or not 0 <= alpha < 1:
        raise InvariantViolationError('Diffusion requires nonnegative weights and alpha in [0, 1)')
    degree = weights.sum(axis=1)
    scale = np.zeros(len(weights))
    nonzero = degree > 0
    scale[nonzero] = 1 / np.sqrt(degree[nonzero])
    graph = weights * scale[:, None] * scale[None, :]
    identity = np.eye(len(weights))
    return normalize_kernel(np.linalg.solve(identity - alpha * graph, identity))


def fuse_kernels(kernels, weights):
    """Omitted/zero sparse signals receive no mass. Semantic signal is mandatory."""
    if 'semantic' not in kernels or not np.any(kernels['semantic']):
        raise InvariantViolationError('Semantic kernel is required')
    active = {name: _square(value, name) for name, value in kernels.items() if np.any(value)}
    if len({value.shape for value in active.values()}) != 1:
        raise InvariantViolationError('Kernel shapes differ')
    if any(name not in weights or not math.isfinite(weights[name]) or weights[name] < 0 for name in active):
        raise InvariantViolationError('Invalid fusion weights')
    total = sum(weights[name] for name in active)
    if total <= 0:
        raise InvariantViolationError('Active kernel weight must be positive')
    return normalize_kernel(sum(weights[name] / total * value for name, value in active.items()))


def kernel_distance(kernel):
    kernel = normalize_kernel(kernel)
    distance = np.sqrt(np.maximum(0.0, 2.0 - 2.0 * kernel))
    distance = (distance + distance.T) / 2
    np.fill_diagonal(distance, 0.0)
    return distance


def silhouette_score(distance, labels):
    groups = [np.flatnonzero(labels == label) for label in np.unique(labels)]
    if len(groups) < 2 or len(groups) == len(labels):
        return 0.0
    scores = np.zeros(len(labels))
    for group in groups:
        if len(group) == 1:
            continue
        for index in group:
            within = distance[index, group].sum() / (len(group) - 1)
            nearest = min(distance[index, other].mean() for other in groups if other[0] != group[0])
            denominator = max(within, nearest)
            scores[index] = (nearest - within) / denominator if denominator > 0 else 0.0
    return float(scores.mean())


def cluster_atoms(kernel, block_size_range):
    kernel = normalize_kernel(kernel)
    distance = kernel_distance(kernel)
    count = len(kernel)
    minimum, maximum = block_size_range
    if minimum < 1 or maximum < minimum or count < 2:
        raise InvariantViolationError('Invalid clustering size bounds')
    tree = linkage(squareform(distance, checks=False), method='average')
    lower = min(count, max(2, math.ceil(count / maximum)))
    upper = min(count, max(lower, count // max(2, minimum)))
    candidates = []
    for requested in range(lower, upper + 1):
        labels = fcluster(tree, t=requested, criterion='maxclust')
        sizes = Counter(labels)
        penalty = sum(max(0, minimum - size) + max(0, size - maximum) for size in sizes.values()) / count
        score = silhouette_score(distance, labels)
        candidates.append((score - penalty, score, requested, labels))
    _, score, requested, labels = max(candidates, key=lambda item: (item[0], -item[2]))
    pending = [list(np.flatnonzero(labels == label)) for label in np.unique(labels)]
    groups = []
    while pending:
        members = pending.pop(0)
        if len(members) <= maximum:
            groups.append(members)
            continue
        subtree = linkage(squareform(distance[np.ix_(members, members)], checks=False), method='average')
        split = cut_tree(subtree, n_clusters=2).ravel()
        pending.extend([[members[index] for index in np.flatnonzero(split == label)] for label in np.unique(split)])
    changed = True
    while changed:
        changed = False
        for index in sorted(range(len(groups)), key=lambda item: (len(groups[item]), groups[item][0])):
            members = groups[index]
            if len(members) >= minimum:
                continue
            targets = [other for other in range(len(groups)) if other != index and len(groups[other]) + len(members) <= maximum]
            if not targets:
                continue
            target = max(targets, key=lambda other: (kernel[np.ix_(members, groups[other])].mean(), -other))
            groups[target].extend(members)
            groups.pop(index)
            changed = True
            break
    groups = sorted([sorted(group) for group in groups], key=lambda group: group[0])
    undersized = [group for group in groups if len(group) < minimum]
    if any(len(group) == 1 for group in undersized):
        raise InvariantViolationError('Clustering cannot place singleton within block bounds')
    return groups, {'selected_k': requested, 'block_count': len(groups), 'silhouette': score,
                    'undersized_blocks': [len(group) for group in undersized]}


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
    for index in sorted(selected):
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


def reduce_and_layer_block_graph(blocks, edges, edge_cap=4, allow_bidirectional_contraction=True):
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
        if not math.isfinite(edge['similarity']) or not -1 <= edge['similarity'] <= 1:
            raise InvariantViolationError('Invalid block similarity')
        if edge['hard_net'] < 0 or edge['hard_constraint_count'] < edge['hard_net']:
            raise InvariantViolationError('Invalid block hard evidence counts')
        if not math.isfinite(edge['directness_score']) or not 0 <= edge['directness_score'] <= 5:
            raise InvariantViolationError('Invalid directness score')
    selected = set(range(len(edges)))
    reasons = {}
    def rank(index):
        edge = edges[index]
        return (-edge['directness_score'], -edge['hard_constraint_count'], -edge['similarity'], edge['from_block'], edge['to_block'])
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
        index = max(cycle, key=lambda item: (edges[item]['hard_net'] < 2, -edges[item]['directness_score'], -edges[item]['hard_constraint_count'], item))
        remove(index, '缩点有向图去环')
        cycle = _cycle(nodes, edges, selected)
    for node in nodes:
        if node in entries or incoming(node, selected):
            continue
        candidates = sorted([index for index, edge in enumerate(edges) if edge['edge_kind'] == 'unidirectional' and edge['to_block'] == node and index not in selected], key=rank)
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
    for _ in range(len(edges)):
        levels, groups = layers_for(nodes, edges, selected)
        changed = False
        for index in sorted(set(range(len(edges))) - selected, key=rank):
            edge = edges[index]
            degree = degrees()
            if edge['edge_kind'] != 'unidirectional' or edge['hard_net'] < 2 or levels[edge['from_block']] < levels[edge['to_block']]:
                continue
            if max(degree[edge['from_block']], degree[edge['to_block']]) < edge_cap + 1 and not _cycle(nodes, edges, selected | {index}):
                selected.add(index)
                changed = True
        if not changed:
            break
    while max(degrees().values(), default=0) > edge_cap + 1:
        degree = degrees()
        candidates = sorted([index for index in selected if max(degree[edges[index]['from_block']], degree[edges[index]['to_block']]) > edge_cap + 1 and edges[index]['hard_net'] < 2], key=rank, reverse=True)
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
    return {'edges': edges, 'layers': levels, 'contraction_groups': groups, 'node_shapes': shapes}


def _rank_signal(values):
    ranked = np.zeros_like(values)
    upper = np.triu(values, 1)
    mask = upper > 0
    if mask.any():
        ranked[mask] = rankdata(upper[mask], method="average") / mask.sum()
    return ranked + ranked.T


def _pair_signal(atoms, pairs):
    index = {atom["code"]: i for i, atom in enumerate(atoms)}
    matrix = np.zeros((len(index), len(index)))
    if len(index) != len(atoms):
        raise InvariantViolationError("Signal atoms must have unique codes")
    for source, target, value in pairs:
        if source not in index or target not in index or source == target or not math.isfinite(value) or value < 0:
            raise InvariantViolationError(f"Invalid signal pair {source!r}, {target!r}, {value!r}")
        i, j = index[source], index[target]
        matrix[i, j] = matrix[j, i] = max(matrix[i, j], value)
    return matrix


def build_edge_signal(atoms, edges):
    weights = {"strong": 1.0, "weak": 0.5}
    return _rank_signal(_pair_signal(atoms, (
        (edge["from_atom"], edge["to_atom"], weights[edge["edge_strength"]])
        for edge in edges if edge["edge_strength"] in weights
    )))


def build_contrast_signal(atoms, edges):
    return _pair_signal(atoms, (
        (edge["from_atom"], edge["to_atom"], 1.0) for edge in edges if edge["edge_strength"] == "contrast"
    ))


def _pairs_matrix(atoms, score):
    matrix = np.zeros((len(atoms), len(atoms)))
    for i in range(len(atoms)):
        for j in range(i + 1, len(atoms)):
            matrix[i, j] = matrix[j, i] = score(i, j)
    return matrix


def _chunk_sets(atom):
    sources = defaultdict(set)
    for key in atom.get("evidence_chunk_keys", []):
        alias, index = key.split("#C", 1)
        sources[alias].add(int(index))
    return sources


def build_document_structure_signal(atoms):
    chunk_sets = [_chunk_sets(atom) for atom in atoms]
    paths = []
    for atom, chunks in zip(atoms, chunk_sets):
        section_paths = defaultdict(set)
        for entry in atom.get("section_paths", []):
            if isinstance(entry, dict):
                section_paths[entry["source_alias"]].add(tuple(entry["heading_path"]))
            elif isinstance(entry, str) and len(chunks) == 1:
                section_paths[next(iter(chunks))].add(tuple(entry.split(" > ")))
        paths.append(section_paths)

    def adjacent(a, b):
        if len(a) != len(b) or a[:-1] != b[:-1] or not a:
            return False
        first = re.search(r"([0-9]+)\D*$", a[-1])
        second = re.search(r"([0-9]+)\D*$", b[-1])
        return bool(first and second and abs(int(first[1]) - int(second[1])) == 1
                    and a[-1][:first.start()] == b[-1][:second.start()])

    def score(i, j):
        present_i, present_j = chunk_sets[i].keys() | paths[i].keys(), chunk_sets[j].keys() | paths[j].keys()
        total = 0.0
        for source in present_i & present_j:
            a, b = chunk_sets[i][source], chunk_sets[j][source]
            p, q = paths[i][source], paths[j][source]
            if a & b or p & q:
                total += 1.0
            elif any(x - 1 in b or x + 1 in b for x in a) or any(adjacent(x, y) for x in p for y in q):
                total += 0.4
        return total / max(len(present_i | present_j), 1)

    return _pairs_matrix(atoms, score)


def build_temporal_adjacency_signal(atoms, chunk_index_map):
    chunk_index_map = chunk_index_map or {}

    def attr(chunk, name):
        return chunk.get(name) if isinstance(chunk, dict) else getattr(chunk, name, None)

    timed_chunks = []
    for atom in atoms:
        timed = []
        for key in atom.get("evidence_chunk_keys", []):
            chunk = chunk_index_map.get(key)
            start = attr(chunk, "start_seconds")
            end = attr(chunk, "end_seconds")
            if not isinstance(start, (int, float)) or not math.isfinite(start):
                continue
            source, index = key.split("#C", 1)
            timed.append((source, int(index), start, start if end is None else end))
        timed_chunks.append(timed)

    def score(i, j):
        first, second = timed_chunks[i], timed_chunks[j]
        shared = set(first) & set(second)
        adjacent_first, adjacent_second = set(), set()
        for a in first:
            for b in second:
                if a[0] == b[0] and a != b and (abs(a[1] - b[1]) == 1 or max(b[2] - a[3], a[2] - b[3]) <= 300):
                    adjacent_first.add(a)
                    adjacent_second.add(b)
        jaccard = len(shared) / max(len(set(first) | set(second)), 1)
        coverage = (len(adjacent_first) + len(adjacent_second)) / max(len(first) + len(second), 1)
        return (jaccard + 0.5 * coverage) / 1.5

    return _pairs_matrix(atoms, score)


def build_concept_jaccard_signal(atoms):
    concepts = [set(atom.get("covered_concepts", [])) for atom in atoms]

    def score(i, j):
        return len(concepts[i] & concepts[j]) / max(len(concepts[i] | concepts[j]), 1)

    return _pairs_matrix(atoms, score)


def build_exam_cooccurrence_signal(atoms, exam_cooccurrence_pairs=None):
    if isinstance(exam_cooccurrence_pairs, dict):
        pairs = [(a, b, weight) for (a, b), weight in exam_cooccurrence_pairs.items()]
    else:
        pairs = []
        for pair in exam_cooccurrence_pairs or ():
            if isinstance(pair, dict):
                pairs.append((pair["from_atom"], pair["to_atom"], pair.get("weight", 1.0)))
            else:
                a, b, *weights = pair
                pairs.append((a, b, weights[0] if weights else 1.0))
    return _pair_signal(atoms, pairs)


def compute_multisignal_fused_kernel(views, atoms, edges, *, chunk_index_map=None, exam_pairs=None, alpha=0.5):
    if not atoms or not 0 <= alpha < 1:
        raise InvariantViolationError("Kernel fusion requires atoms and alpha in [0, 1)")
    signals = {
        "edge": build_edge_signal(atoms, edges),
        "contrast": build_contrast_signal(atoms, edges),
        "document_structure": build_document_structure_signal(atoms),
        "temporal_adjacency": build_temporal_adjacency_signal(atoms, chunk_index_map),
        "concept_jaccard": build_concept_jaccard_signal(atoms),
        "exam_cooccurrence": build_exam_cooccurrence_signal(atoms, exam_pairs),
    }
    if len(atoms) == 1:
        matrices = [views[key] for key in ("parent", "point", "namegoal")] if isinstance(views, dict) else views
        shapes = [normalize_embeddings(matrix).shape for matrix in matrices]
        if len(shapes) != 3 or len(set(shapes)) != 1 or shapes[0][0] != 1:
            raise InvariantViolationError("Embedding views do not match atom count")
        semantic = np.ones((1, 1))
    else:
        semantic = compute_semantic_kernel(views)
    if len(semantic) != len(atoms):
        raise InvariantViolationError("Embedding views do not match atom count")
    kernels = {"semantic": semantic}
    counts = {"semantic": len(atoms) * (len(atoms) - 1) // 2}
    for name, signal in signals.items():
        counts[name] = int(np.count_nonzero(np.triu(signal, 1)))
        if counts[name]:
            weights = signal if name == "edge" else _rank_signal(signal)
            kernels[name] = compute_diffusion_kernel(weights, alpha)
    weight = 1.0 / len(kernels)
    report = {
        name: {
            "active": name in kernels, "edge_count": count,
            "contribution": weight if name in kernels else 0.0,
            "off_diagonal_contribution": (
                weight * float(np.triu(kernels[name], 1).sum()) / counts["semantic"]
                if name in kernels and counts["semantic"] else 0.0
            ),
        }
        for name, count in counts.items()
    }
    return fuse_kernels(kernels, dict.fromkeys(kernels, 1.0)), report


def find_transitive_strong_edges(edges):
    strong = [edge for edge in edges if edge["edge_strength"] == "strong"]
    neighbors = defaultdict(set)
    for edge in strong:
        neighbors[edge["from_atom"]].add(edge["to_atom"])
    shortcuts = []
    for edge in strong:
        source, target = edge["from_atom"], edge["to_atom"]
        pending = list(neighbors[source] - {target})
        visited = {source}
        while pending:
            node = pending.pop()
            if node == target:
                shortcuts.append(edge)
                break
            if node not in visited:
                visited.add(node)
                pending.extend(neighbors[node] - visited)
    return shortcuts


def adaptive_block_bounds(atom_count, track="full"):
    if type(atom_count) is not int or atom_count < 1 or track not in ("fast", "full", "ungrounded"):
        raise InvariantViolationError("Adaptive block bounds require a positive atom count and valid track")
    if atom_count < 4:
        return dict(min_blocks=1, max_blocks=1, min_size=min(atom_count, 2), max_size=8, target_blocks=1)
    if atom_count <= 35 or (track == "fast" and atom_count <= 64):
        minimum = max(2, math.ceil(atom_count / 8))
        maximum = min(8, atom_count // 2)
        target = min(maximum, max(minimum, round(atom_count / 5)))
        return dict(min_blocks=minimum, max_blocks=maximum, min_size=2, max_size=8, target_blocks=target)
    minimum = math.ceil(atom_count / 12)
    maximum = atom_count // 3
    target = min(maximum, max(minimum, min(28, round(atom_count / 7))))
    return dict(min_blocks=minimum, max_blocks=maximum, min_size=3, max_size=12, target_blocks=target)


def cluster_atoms_bounded(kernel, bounds):
    """Cut an average-linkage tree, then move the nearest members into feasible blocks."""
    distance = kernel_distance(kernel)
    count = len(distance)
    k = bounds["target_blocks"]
    lo, hi = bounds["min_size"], bounds["max_size"]
    if not bounds["min_blocks"] <= k <= bounds["max_blocks"] or not 1 <= lo <= hi or not k * lo <= count <= k * hi:
        raise InvariantViolationError("Adaptive clustering size bounds are infeasible")
    if k == 1:
        return [list(range(count))], {"selected_k": 1, "block_count": 1, "silhouette": 0.0}
    tree = linkage(squareform(distance, checks=False), method="average")
    labels = cut_tree(tree, n_clusters=k).ravel()
    sizes = np.bincount(labels, minlength=k)
    if not sizes.all():
        raise InvariantViolationError("Average linkage did not produce the requested block count")
    distance_sums = np.column_stack([distance[:, labels == label].sum(axis=1) for label in range(k)])

    def transfer(donors, can_receive):
        points = np.flatnonzero(donors[labels])
        receivers = np.flatnonzero(can_receive)
        movement_cost = distance_sums[np.ix_(points, receivers)] / sizes[receivers]
        row, column = np.unravel_index(movement_cost.argmin(), movement_cost.shape)
        point, target = points[row], receivers[column]
        source = labels[point]
        sizes[source] -= 1
        sizes[target] += 1
        distance_sums[:, source] -= distance[:, point]
        distance_sums[:, target] += distance[:, point]
        labels[point] = target

    while sizes.max() > hi:
        transfer(sizes > hi, sizes < hi)
    while sizes.min() < lo:
        transfer(sizes > lo, sizes < lo)
    groups = sorted(
        (list(map(int, np.flatnonzero(labels == label))) for label in range(k)),
        key=lambda group: group[0],
    )
    return groups, {"selected_k": k, "block_count": k, "silhouette": silhouette_score(distance, labels)}


def derive_step_anchored_interfaces(blocks, plans, atom_edges, block_edges):
    """Materialize the step destination of each cross-block strong dependency."""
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
