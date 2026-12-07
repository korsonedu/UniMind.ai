"""Six resumable stages for building a portable mother tree from sources or an outline.

ask_fn(name, context, operation) returns a structured response. embed_fn(texts)
returns one vector per input text. A checkpoint store is a mutable JSON mapping.
"""

from collections import Counter, defaultdict, deque
from copy import deepcopy
from dataclasses import asdict
import hashlib
from itertools import combinations
import json
from graphlib import TopologicalSorter

import numpy as np

from .archetypes import get_profile
from .canonical_ir import IR_VERSION, MotherTreeResult, load_and_validate_canonical_ir, normalize_modules
from .exceptions import AIResponseError, InvariantViolationError, PipelineRepairExhaustedError
from .graph_math import (
    adaptive_block_bounds, cluster_atoms_bounded, compute_multisignal_fused_kernel,
    derive_step_anchored_interfaces, find_transitive_strong_edges, normalize_embeddings,
    reduce_and_layer_block_graph,
)
from .schemas import EDGE_CLASSIFY_BATCH_SIZE, EDGE_REPAIR_BATCH_SIZE
from .scale import derive_scale_budget
from .source_corpus import FAST_MAX_CHARS, FAST_MAX_CHUNKS, SourceCorpus, select_build_track
from .validators import (
    BLOCK_COUNT_OUTSIDE_BOUNDS,
    edge_pair_key, find_edge_conflicts, flag_tool_cross_module_strong_edges,
    validate_atoms, validate_block_repair_plan, validate_grounded_citations, validate_steps,
)


CHECKPOINT_KEY = "mother_tree_v1"
OUTPUT_CONTRACT = "mother_tree_v1"
PAIR_BATCH_SIZE = 20
DEDUP_MIN_COSINE = 0.88
EXTRACTION_MAX_CHUNKS = 6
EXTRACTION_MAX_CHARS = 8_000
UNGROUNDED_MIN_ATOMS = 6


def _default_ask(name, context, operation):
    from .prompts import ask

    if name == "source_atom_extract":
        return ask(name, context, operation, max_attempts=1)
    return ask(name, context, operation)


def _embed_texts(embed_fn, texts):
    if embed_fn is None:
        from .embedding_client import _default_batch_size, _request_batch

        size = _default_batch_size()
        values = np.concatenate([_request_batch(texts[i:i + size]) for i in range(0, len(texts), size)])
    else:
        values = embed_fn(texts)
    matrix = normalize_embeddings(values)
    if len(matrix) != len(texts):
        raise InvariantViolationError("embedding response must match the number of texts")
    return matrix


def _embed_atoms(embed_fn, atoms):
    texts = ([a["parent_question"] for a in atoms]
             + [a["point_question"] for a in atoms]
             + [f"{a['name']}：{a['goal_statement']}" for a in atoms])
    return dict(zip(("parent", "point", "namegoal"), np.split(_embed_texts(embed_fn, texts), 3)))


def _exact_rows(rows, expected, key, label):
    keys = [key(row) for row in rows]
    if set(keys) != set(expected) or len(keys) != len(set(keys)):
        raise InvariantViolationError(f"{label} must return exactly one row for each supplied item")
    return dict(zip(keys, rows))


def _pair(row):
    return row["from_atom"], row["to_atom"]


def _chunk_batches(chunks, *, max_chunks=FAST_MAX_CHUNKS, max_chars=FAST_MAX_CHARS):
    batch = []
    chars = 0
    for chunk in chunks:
        if batch and (len(batch) >= max_chunks or chars + chunk.char_count > max_chars):
            yield batch
            batch, chars = [], 0
        batch.append(chunk)
        chars += chunk.char_count
    if batch:
        yield batch


def _source_nodes(corpus):
    nodes = {}
    for doc in corpus.documents:
        toc = {}
        fallback_refs = {}

        def visit(children, path, ancestors):
            for row in children:
                heading_path = (*path, row["title"])
                node_id = str(row["node_id"])
                node_path = (*ancestors, node_id)
                toc[node_id] = (heading_path, node_path, row.get("summary", ""))
                visit(row.get("children") or [], heading_path, node_path)

        visit(doc.toc_tree, (), ())
        toc_by_path = {path: node for node, (path, _, _) in toc.items()}
        for chunk in doc.chunks:
            path = tuple(chunk.heading_path)
            node_path = ()
            summary = ""
            node_id = chunk.section_node_id if chunk.section_node_id in toc else toc_by_path.get(path)
            if node_id in toc:
                ref = f"{doc.alias}#N:{node_id}"
                path, node_path, summary = toc[node_id]
            elif path:
                ref = fallback_refs.setdefault(path, chunk.cite_key)
            else:
                ref = chunk.cite_key
            row = nodes.setdefault(ref, {
                "source_node_ref": ref, "source_id": doc.source_id,
                "title": path[-1] if path else chunk.locator_label,
                "heading_path": list(path), "node_path": list(node_path),
                "summary": summary or chunk.content[:200], "cite_keys": [],
            })
            row["cite_keys"].append(chunk.cite_key)
    return nodes


def _leaves(modules):
    parents = {module["parent_code"] for module in modules}
    return [module for module in modules if module["code"] not in parents]


def _skeleton_scale_errors(modules, budget, track):
    root_count = sum(not module["parent_code"] for module in modules)
    leaf_count = len(_leaves(modules))
    errors = [
        f"{label}: {count} exceeds scale limit {budget[key]}"
        for label, count, key in (
            ("top-level modules", root_count, "max_top_level_modules"),
            ("leaf modules", leaf_count, "max_leaf_modules"),
        )
        if count > budget[key]
    ]
    if track == "ungrounded" and leaf_count * budget["max_atoms_per_leaf"] < UNGROUNDED_MIN_ATOMS:
        errors.append(f"leaf modules: need enough sections for {UNGROUNDED_MIN_ATOMS} atoms within the per-leaf budget")
    return errors


def _bounded_modules(call, name, payload):
    modules = normalize_modules(call(name, payload, "knowledge_tree_decompose")["modules"])
    errors = _skeleton_scale_errors(modules, payload["scale_budget"], payload["track"])
    if errors:
        modules = normalize_modules(call(name, {**payload, "errors": errors}, "knowledge_tree_decompose")["modules"])
        errors = _skeleton_scale_errors(modules, payload["scale_budget"], payload["track"])
        if errors:
            raise PipelineRepairExhaustedError(f"{name}: " + " | ".join(errors))
    return modules


def _build_skeleton(call, context, corpus, track):
    if track == "ungrounded":
        modules = _bounded_modules(call, "outline_decompose", context)
        return {"modules": modules, "chunk_keys_by_module": {}}

    nodes = _source_nodes(corpus)
    if track == "fast":
        modules = normalize_modules([{
            "code": "M01", "title": context["subject"], "parent_code": "",
            "source_node_refs": list(nodes), "order": 0,
        }])
    else:
        modules = _bounded_modules(call, "source_skeleton_merge", {
            **context, "sources": [
                {**doc.to_ref_dict(), "summary": doc.summary} for doc in corpus.documents if doc.chunks
            ],
            "source_nodes": list(nodes.values()),
        })
    for module in modules:
        unknown = set(module["source_node_refs"]) - nodes.keys()
        if unknown:
            raise InvariantViolationError(f"{module['code']}: unknown source_node_refs {sorted(unknown)}")
    leaves = _leaves(modules)
    leaf_codes = {module["code"] for module in leaves}
    if any(module["source_node_refs"] for module in modules if module["code"] not in leaf_codes):
        raise InvariantViolationError("only leaf modules can claim source_node_refs")
    refs = [ref for module in leaves for ref in module["source_node_refs"]]
    if Counter(refs) != Counter(nodes.keys()) or any(not module["source_node_refs"] for module in leaves):
        raise InvariantViolationError("leaf modules must partition all supplied source node refs exactly once")
    return {
        "modules": modules,
        "chunk_keys_by_module": {
            module["code"]: [key for ref in module["source_node_refs"] for key in nodes[ref]["cite_keys"]]
            for module in leaves
        },
    }


def _source_aliases(atom):
    return {key.split("#", 1)[0] for key in atom["evidence_chunk_keys"]}


def _attach_source_metadata(atom, chunks):
    paths = sorted({
        (key.split("#", 1)[0], tuple(chunks[key].heading_path))
        for key in atom["evidence_chunk_keys"] if chunks[key].heading_path
    })
    atom["section_paths"] = [{"source_alias": alias, "heading_path": list(path)} for alias, path in paths]
    atom["source_support_count"] = len(_source_aliases(atom))
    atom["grounding_mode"] = "source_grounded"
    return atom


def _extract_atoms(call, context, module, chunks, *, allow_empty=False):
    by_key = {chunk.cite_key: chunk for chunk in chunks}
    payload = {
        **context, "module": module, "allow_empty": allow_empty,
        "chunks": [{**asdict(chunk), "anchor": f"[{chunk.cite_key}]"} for chunk in chunks],
    }
    for attempt in range(2):
        try:
            atoms = call("source_atom_extract", payload, "knowledge_tree_decompose")["atoms"]
        except AIResponseError as exc:
            if attempt:
                raise
            payload = {**payload, "errors": [str(exc)]}
            continue
        errors = validate_grounded_citations(atoms, by_key)
        if not atoms and not allow_empty:
            errors.append("source extraction must return at least one teaching atom")
        for atom in atoms:
            if atom["module_code"] != module["code"]:
                errors.append(f"{atom['code']}: extraction must use module {module['code']}")
            if "evidence_roles" not in atom:
                errors.append(f"{atom['code']}: every evidence key needs exactly one valid role")
        if not errors:
            return [_attach_source_metadata({**atom, "parent_path": module["path"]}, by_key) for atom in atoms]
        if not attempt:
            payload = {**payload, "errors": errors}
    raise PipelineRepairExhaustedError("source_atom_extract: " + " | ".join(errors))


def _deduplicate(call, context, atoms, chunk_index, embed_fn):
    if len(atoms) < 2 or len({a for atom in atoms for a in _source_aliases(atom)}) < 2:
        return atoms
    vectors = _embed_texts(embed_fn, [f"{a['name']}：{a['point_question']} {a['goal_statement']}" for a in atoms])
    similarity = np.clip(vectors @ vectors.T, -1.0, 1.0)
    sources = [_source_aliases(atom) for atom in atoms]
    catalog = {atom["code"]: atom for atom in atoms}
    similar_pairs = set()
    for i, aliases in enumerate(sources):
        neighbors = [int(j) for j in np.argsort(-similarity[i], kind="stable")
                     if j != i and len(aliases | sources[j]) > 1 and similarity[i, j] >= DEDUP_MIN_COSINE]
        similar_pairs.update(tuple(sorted((i, j))) for j in neighbors[:4])
    candidates = [
        {"left_atom": atoms[i]["code"], "right_atom": atoms[j]["code"], "cosine": float(similarity[i, j])}
        for i, j in sorted(similar_pairs)
    ]
    confirmed = set()

    def key(row):
        return frozenset((row["left_atom"], row["right_atom"]))

    for i in range(0, len(candidates), PAIR_BATCH_SIZE):
        batch = candidates[i:i + PAIR_BATCH_SIZE]
        codes = {code for row in batch for code in key(row)}
        result = call("atom_dedup_merge", {
            **context, "candidates": batch, "atoms": [catalog[code] for code in sorted(codes)],
        }, "knowledge_tree_decompose")
        decisions = _exact_rows(result["decisions"], map(key, batch), key, "atom_dedup_merge")
        confirmed.update(pair for pair, row in decisions.items() if row["merge"])

    # Merge only when every member of a duplicate group was explicitly approved.
    groups = []
    for atom in atoms:
        code = atom["code"]
        group = next((g for g in groups if all(frozenset((code, other)) in confirmed for other in g)), None)
        if group is None:
            groups.append([code])
        else:
            group.append(code)
    merged = []
    for group in groups:
        atom = dict(catalog[group[0]])
        atom["covered_concepts"] = list(dict.fromkeys(
            concept for code in group for concept in catalog[code]["covered_concepts"]
        ))
        roles = {}
        priority = {"primary": 0, "derivation": 1, "example": 2, "extension": 3}
        for code in group:
            for row in catalog[code]["evidence_roles"]:
                cite_key, role = row["cite_key"], row["role"]
                if cite_key not in roles or priority[role] < priority[roles[cite_key]]:
                    roles[cite_key] = role
        atom["evidence_chunk_keys"] = list(roles)
        atom["evidence_roles"] = [{"cite_key": key, "role": role} for key, role in roles.items()]
        merged.append(_attach_source_metadata(atom, chunk_index))
    return merged


def _atom_limits(modules, budget, track):
    leaves = _leaves(modules)
    if track == "fast":
        # The fast path's one synthetic module stands for the entire corpus.
        return {leaves[0]["code"]: budget["max_atoms"]}
    per_leaf, extra = divmod(budget["max_atoms"], len(leaves))
    return {
        module["code"]: min(budget["max_atoms_per_leaf"], per_leaf + (index < extra))
        for index, module in enumerate(leaves)
    }


def _atom_scale_errors(atoms, limits):
    counts = Counter(atom["module_code"] for atom in atoms)
    return [
        f"{code}: {count} atoms exceeds leaf budget {limits[code]}"
        if code in limits else f"{code}: atoms must belong to a leaf module"
        for code, count in counts.items()
        if code not in limits or count > limits[code]
    ]


def _selected_chunk_keys(source_nodes, requirements):
    selected = requirements.get("scope_source_nodes")
    if not isinstance(selected, list):
        return set()
    paths = defaultdict(list)
    for item in selected:
        if not isinstance(item, dict) or not isinstance(item.get("heading_path"), list):
            continue
        if item["heading_path"] and all(isinstance(part, str) for part in item["heading_path"]):
            path = " > ".join(item["heading_path"])
            paths[str(item.get("source_id"))].append((str(item.get("source_node_id")), path))

    def matches(row, node_id, path):
        if row["node_path"]:
            return node_id in row["node_path"]
        heading = " > ".join(row["heading_path"])
        return heading == path or heading.startswith(f"{path} > ")

    return {
        key for row in source_nodes.values()
        if any(matches(row, node_id, path) for node_id, path in paths.get(row["source_id"], ()))
        for key in row["cite_keys"]
    }


def _build_atoms(call, context, corpus, track, skeleton, profile, embed_fn):
    modules = skeleton["modules"]
    leaves = _leaves(modules)
    budget = context["scale_budget"]
    limits = _atom_limits(modules, budget, track)
    atoms = []
    if track == "ungrounded":
        target, extra = divmod(budget["min_atoms"], len(leaves))
        for index, module in enumerate(leaves):
            limit = limits[module["code"]]
            generated = call("atom_generate", {
                **context, "outline": modules, "module": module,
                "target_atoms_for_module": min(limit, max(budget["min_atoms_per_leaf"], target + (index < extra))),
                "max_atoms_for_module": limit,
                "existing_names": [atom["name"] for atom in atoms],
            }, "knowledge_tree_decompose")["atoms"]
            atoms.extend(generated[:limit])
        for attempt in range(3):
            errors = validate_atoms(atoms, modules, profile, min_atoms=UNGROUNDED_MIN_ATOMS, require_rich=True)
            errors += _atom_scale_errors(atoms, limits)
            if not errors:
                return {"modules": modules, "atoms": [
                    {**atom, "grounding_mode": "ungrounded", "evidence_chunk_keys": [],
                     "evidence_roles": [], "section_paths": [], "source_support_count": 0}
                    for atom in atoms
                ]}
            if attempt < 2:
                atoms = call("atom_repair", {
                    **context, "modules": modules, "current": atoms, "errors": errors, "atom_limits_by_module": limits,
                }, "knowledge_tree_repair")["atoms"]
        raise PipelineRepairExhaustedError("atom_repair: " + " | ".join(errors))

    chunk_index = corpus.chunk_index_map
    source_nodes = _source_nodes(corpus)
    selected_keys = _selected_chunk_keys(source_nodes, context["requirements"])

    def outside_focus(atom):
        return selected_keys.isdisjoint(atom["evidence_chunk_keys"])

    for module in leaves:
        code = module["code"]
        # The single fast-track module spans the corpus, but one call can only
        # emit a small batch of rich atom records within the output budget.
        batch_limit = min(limits[code], 6) if track == "fast" else limits[code]
        chunks = [chunk_index[key] for key in skeleton["chunk_keys_by_module"][code]]
        for batch in _chunk_batches(chunks, max_chunks=EXTRACTION_MAX_CHUNKS, max_chars=EXTRACTION_MAX_CHARS):
            extracted = _extract_atoms(call, {
                **context, "max_atoms_for_module": batch_limit,
                "preferred_chunk_keys": [chunk.cite_key for chunk in batch if chunk.cite_key in selected_keys],
            }, module, batch, allow_empty=track == "full")
            atoms.extend(sorted(extracted, key=outside_focus)[:batch_limit])
    if selected_keys:
        # Dedup uses the first member's module when a selected and unselected
        # section contain equivalent goals. Prefer ownership by the selection.
        atoms.sort(key=outside_focus)
    for index, atom in enumerate(atoms, 1):
        atom["code"] = f"A{index:04d}"
        atom["order"] = index - 1
    if track == "full":
        atoms = _deduplicate(call, context, atoms, chunk_index, embed_fn)

    # Keep selected evidence first, then the model's ranking within each batch.
    retained = []
    retained_counts = Counter()
    for atom in atoms:
        code = atom["module_code"]
        if retained_counts[code] < limits[code]:
            retained.append(atom)
            retained_counts[code] += 1
    atoms = retained

    # A fully redundant leaf can disappear when all its atoms merge into another leaf.
    refs_by_chunk = {key: ref for ref, row in source_nodes.items() for key in row["cite_keys"]}
    cited_refs = defaultdict(dict)
    for atom in atoms:
        cited_refs[atom["module_code"]].update(
            dict.fromkeys(refs_by_chunk[key] for key in atom["evidence_chunk_keys"])
        )
    used = {atom["module_code"] for atom in atoms}
    for module in reversed(modules):
        if module["code"] in used:
            used.add(module["parent_code"])
    modules = [
        {**module, "source_node_refs": list(dict.fromkeys(
            [*module["source_node_refs"], *cited_refs[module["code"]]]
        ))}
        for module in modules if module["code"] in used
    ]
    errors = (validate_atoms(atoms, modules, profile, min_atoms=1, require_rich=True)
              + validate_grounded_citations(atoms, chunk_index))
    if errors:
        raise InvariantViolationError("source atoms: " + " | ".join(errors))
    return {"modules": modules, "atoms": atoms}


def _candidate_pairs(atoms, cosine, track):
    pairs = set()
    for i, atom in enumerate(atoms):
        peers = [int(j) for j in np.argsort(-cosine[i], kind="stable") if j != i]
        neighbors = peers[:4 if track == "fast" else 6]
        if track != "fast":
            neighbors += [j for j in peers if atoms[j]["module_code"] != atom["module_code"]][:2]
        if atom["overview_role"] == "synthesis":
            neighbors += [j for j in peers if atoms[j]["overview_role"] != "synthesis"][:4]
        if i + 1 < len(atoms):
            neighbors.append(i + 1)
        names = atom["prerequisites_hint"]
        neighbors += [j for j in peers if any(
            hint in atoms[j]["name"] or atoms[j]["name"] in hint for hint in names
        )]
        pairs.update(tuple(sorted((i, j))) for j in neighbors)
    return sorted(pairs)


def _edge_atom_view(atom):
    keys = ("code", "name", "goal_statement", "parent_path", "key_elements", "prerequisites_hint",
            "kind", "overview_role", "point_question", "parent_question", "module_code")
    return {key: atom[key] for key in keys}


def _edge_review_atom(atom):
    row = {
        "code": atom["code"], "module_code": atom["module_code"],
        "name": atom["name"][:64], "goal_statement": atom["goal_statement"][:96],
        "key_elements": [item[:28] for item in atom["key_elements"][:2]],
    }
    if atom["prerequisites_hint"]:
        row["prerequisites_hint"] = [item[:28] for item in atom["prerequisites_hint"][:2]]
    if atom["kind"] != "概念":
        row["kind"] = atom["kind"]
    if atom["overview_role"] != "concrete":
        row["overview_role"] = atom["overview_role"]
    return row


def audit_strong_edges(call, context, atoms, edges, *, adversarial=False, eligible=None):
    def review(candidates, current):
        removed = set()
        for start in range(0, len(candidates), PAIR_BATCH_SIZE):
            batch = candidates[start:start + PAIR_BATCH_SIZE]
            codes = {code for row in batch for code in row.get("alternative_path", _pair(row))}
            result = call("r1_shortcut_audit", {
                **context, "candidates": batch,
                "atoms": [_edge_atom_view(atom) for atom in atoms if atom["code"] in codes],
            }, "knowledge_tree_edges")
            decisions = _exact_rows(result["decisions"], map(_pair, batch), _pair, "r1_shortcut_audit")
            removed.update(pair for pair, row in decisions.items() if not row["keep"])
        return [edge for edge in current if _pair(edge) not in removed]

    def reviewable(edge):
        return edge["edge_strength"] == "strong" and (eligible is None or _pair(edge) in eligible)

    r5 = {_pair(edge) for edge in flag_tool_cross_module_strong_edges(edges, atoms)}
    direct = [
        {**edge, "review_rules": (["direct_dependency"] if adversarial else [])
                                + (["r5_tool"] if _pair(edge) in r5 else [])}
        for edge in edges if reviewable(edge) and (adversarial or _pair(edge) in r5)
    ]
    retained = review(direct, edges)

    # Recompute alternate routes after directness review removes false links.
    shortcuts = [edge for edge in find_transitive_strong_edges(retained) if reviewable(edge)]
    if not shortcuts:
        return retained
    outgoing = defaultdict(list)
    for edge in retained:
        if edge["edge_strength"] == "strong":
            outgoing[edge["from_atom"]].append(edge["to_atom"])

    def alternative_path(source, target):
        queue = deque([(source,)])
        visited = {source}
        while queue:
            path = queue.popleft()
            for successor in outgoing[path[-1]]:
                if (path[-1], successor) == (source, target) or successor in visited:
                    continue
                next_path = (*path, successor)
                if successor == target:
                    return list(next_path)
                visited.add(successor)
                queue.append(next_path)
        raise InvariantViolationError("R1 shortcut has no alternative path")

    return review([
        {**edge, "review_rules": ["r1_shortcut"], "alternative_path": alternative_path(*_pair(edge))}
        for edge in shortcuts
    ], retained)


def _conflict_pairs(conflict, current, allowed, atom_index):
    target = conflict.synthesis_target
    if target is None:
        return conflict.pairs & allowed
    candidates = set()
    for pair in allowed:
        if target not in pair:
            continue
        source = pair[1] if target == pair[0] else pair[0]
        if atom_index[source]["overview_role"] == "synthesis":
            continue
        edge = current.get(pair)
        if edge and edge["edge_strength"] == "strong" and edge["to_atom"] == target:
            continue
        candidates.add(pair)
    return candidates


def _conflict_pair_batches(pairs):
    adjacent = defaultdict(list)
    for pair in sorted(pairs):
        for code in pair:
            adjacent[code].append(pair)
    seen = set()
    for seed in adjacent:
        if seed in seen:
            continue
        queue = deque([seed])
        seen.add(seed)
        component = {}
        while queue:
            code = queue.popleft()
            for pair in adjacent[code]:
                component[pair] = None
                for peer in pair:
                    if peer not in seen:
                        queue.append(peer)
                        seen.add(peer)
        ordered = list(component)
        for start in range(0, len(ordered), EDGE_REPAIR_BATCH_SIZE):
            yield ordered[start:start + EDGE_REPAIR_BATCH_SIZE]


def _repair_edge_conflicts(call, context, edges, conflicts, allowed, atom_index, profile, stamp_similarity):
    current = {edge_pair_key(edge): edge for edge in edges}

    def conflict_scopes():
        return [(conflict, _conflict_pairs(conflict, current, allowed, atom_index)) for conflict in conflicts]

    scopes = conflict_scopes()
    pairs = set().union(*(scope for _, scope in scopes))
    for batch in _conflict_pair_batches(pairs):
        batch_pairs = set(batch)
        relevant = [(conflict, scope) for conflict, scope in scopes if scope & batch_pairs]
        if not relevant:
            continue
        editable = batch_pairs.intersection(set().union(*(scope for _, scope in relevant)))
        batch = [pair for pair in batch if pair in editable]
        codes = set().union(*batch)
        neighbors = [edge for pair, edge in current.items() if pair not in editable and codes.intersection(pair)]
        # Context can inform the decision, but does not expand the writable batch.
        neighbors.sort(key=lambda edge: edge["edge_strength"] != "strong")
        neighbors = neighbors[:EDGE_REPAIR_BATCH_SIZE]
        codes.update(code for edge in neighbors for code in _pair(edge))
        result = call("edge_cycle_resolve", {
            **context, "atoms": [_edge_review_atom(atom_index[code]) for code in sorted(codes)],
            "current": [current[pair] for pair in batch if pair in current],
            "neighbors": [{key: edge[key] for key in ("from_atom", "to_atom", "edge_strength")} for edge in neighbors],
            "errors": [conflict.message for conflict, _ in relevant],
            "candidate_pairs": [list(pair) for pair in batch],
            "contrast_count": sum(edge["edge_strength"] == "contrast" for edge in current.values()),
            "edge_count": len(current),
        }, "knowledge_tree_repair")
        returned = set()
        for edge in result["edges"]:
            pair = edge_pair_key(edge)
            if pair not in editable or pair in returned:
                raise InvariantViolationError("edge_cycle_resolve must return unique pairs from the local candidate batch")
            returned.add(pair)
            if edge["edge_strength"] == "none":
                current.pop(pair, None)
            else:
                current[pair] = stamp_similarity(edge)
        if returned:
            conflicts = find_edge_conflicts(list(current.values()), list(atom_index.values()), profile, strict_rules=True)
            scopes = conflict_scopes()
    return list(current.values())


def _review_synthesis_roles(call, context, edges, conflicts, allowed, atom_index, similarity):
    concrete_codes = set()
    for conflict in conflicts:
        code = conflict.synthesis_target
        incoming = [edge for edge in edges if edge["to_atom"] == code and edge["edge_strength"] == "strong"]
        accepted = {edge["from_atom"] for edge in incoming}
        peers = {
            peer for pair in allowed if code in pair for peer in pair
            if peer != code and atom_index[peer]["overview_role"] != "synthesis"
        }
        nearest = sorted(peers, key=lambda peer: (peer not in accepted, -similarity(peer, code), peer))[:12]
        atom = atom_index[code]
        decision = call("synthesis_role_review", {
            **{key: context[key] for key in ("subject", "profile", "output_contract") if key in context},
            "target": {
                **_edge_review_atom(atom), "point_question": atom["point_question"][:160],
                "goal_statement": atom["goal_statement"][:240],
                "key_elements": [item[:80] for item in atom["key_elements"][:4]],
            },
            "accepted_incoming": incoming,
            "candidates": [_edge_review_atom(atom_index[peer]) for peer in nearest],
        }, "knowledge_tree_repair")
        if decision["code"] != code or not decision["rationale"].strip():
            raise InvariantViolationError("synthesis_role_review must name the target and give a reason")
        if decision["overview_role"] == "concrete":
            concrete_codes.add(code)
    return concrete_codes


def _apply_synthesis_role_reviews(atoms, concrete_codes):
    codes = set(concrete_codes)
    if not codes <= {atom["code"] for atom in atoms if atom["overview_role"] == "synthesis"}:
        raise InvariantViolationError("synthesis role review references an unknown or non-synthesis atom")
    return [{**atom, "overview_role": "concrete"} if atom["code"] in codes else atom for atom in atoms]


def _classify_edges(call, context, atoms, views, profile, track):
    """Return audited edges and apply any accepted role reviews to the working atom list."""
    context = {key: context[key] for key in ("subject", "requirements", "profile", "track", "output_contract") if key in context}
    vectors = views["namegoal"]
    cosine = np.clip(vectors @ vectors.T, -1.0, 1.0)
    pairs = _candidate_pairs(atoms, cosine, track)
    atom_index = {atom["code"]: atom for atom in atoms}
    catalog = [_edge_review_atom(atom) for atom in atoms]
    index = {atom["code"]: i for i, atom in enumerate(atoms)}

    def similarity(source, target):
        return float(cosine[index[source], index[target]])

    def stamp_similarity(edge):
        return {**edge, "similarity": similarity(*_pair(edge))}

    allowed = {tuple(sorted((atoms[i]["code"], atoms[j]["code"]))) for i, j in pairs}
    edges = []
    for start in range(0, len(pairs), EDGE_CLASSIFY_BATCH_SIZE):
        indices = pairs[start:start + EDGE_CLASSIFY_BATCH_SIZE]
        batch = [[{"code": catalog[i]["code"]} for i in pair] for pair in indices]
        neighborhood = sorted({i for pair in indices for i in pair})
        result = call("edge_classify", {
            **context, "atom_catalog": [catalog[i] for i in neighborhood], "pairs": batch,
        }, "knowledge_tree_edges")
        expected = (tuple(sorted(atom["code"] for atom in pair)) for pair in batch)
        rows = _exact_rows(result["edges"], expected, edge_pair_key, "edge_classify")
        edges.extend(stamp_similarity(row) for row in rows.values() if row["edge_strength"] != "none")

    for attempt in range(3):
        conflicts = find_edge_conflicts(edges, atoms, profile, strict_rules=True)
        audited = False
        if not conflicts:
            edges = audit_strong_edges(call, context, atoms, edges, adversarial=track != "fast")
            audited = True
            conflicts = find_edge_conflicts(edges, atoms, profile, strict_rules=True)
            if not conflicts:
                return edges
        if attempt < 2:
            edges = _repair_edge_conflicts(call, context, edges, conflicts, allowed, atom_index, profile, stamp_similarity)
    if all(conflict.synthesis_target is not None for conflict in conflicts) and not audited:
        edges = audit_strong_edges(call, context, atoms, edges, adversarial=track != "fast")
        conflicts = find_edge_conflicts(edges, atoms, profile, strict_rules=True)
    if conflicts and all(conflict.synthesis_target is not None for conflict in conflicts):
        concrete_codes = _review_synthesis_roles(call, context, edges, conflicts, allowed, atom_index, similarity)
        reviewed_atoms = _apply_synthesis_role_reviews(atoms, concrete_codes)
        conflicts = find_edge_conflicts(edges, reviewed_atoms, profile, strict_rules=True)
        if not conflicts:
            atoms[:] = reviewed_atoms
            return edges
    raise PipelineRepairExhaustedError("atom_edges: " + " | ".join(conflict.message for conflict in conflicts))


def _name_blocks(call, context, blocks, atom_index):
    named = []
    for start in range(0, len(blocks), 12):
        batch = blocks[start:start + 12]
        result = call("block_naming", {
            **context, "blocks": [
                {"code": block["code"], "atoms": [_edge_atom_view(atom_index[code]) for code in block["atom_codes"]]}
                for block in batch
            ],
        }, "knowledge_tree_block")
        by_code = _exact_rows(result["blocks"], [block["code"] for block in batch],
                              lambda row: row["code"], "block_naming")
        named.extend({**by_code[block["code"]], **block} for block in batch)
    return named


def _scaled_block_bounds(atom_count, track, budget):
    bounds = adaptive_block_bounds(atom_count, track)
    bounds["max_blocks"] = min(bounds["max_blocks"], budget["max_blocks"])
    if atom_count >= budget["min_atoms"]:
        bounds["min_blocks"] = max(bounds["min_blocks"], min(budget["min_blocks"], bounds["max_blocks"]))
    bounds["target_blocks"] = min(bounds["max_blocks"], max(bounds["min_blocks"], bounds["target_blocks"]))
    return bounds


def _build_blocks(call, context, atoms, atom_edges, views, corpus, track, bounds):
    kernel, signals = compute_multisignal_fused_kernel(
        views, atoms, atom_edges, chunk_index_map=corpus.chunk_index_map,
    )
    groups, stats = cluster_atoms_bounded(kernel, bounds)
    blocks = [{"code": f"B{i:02d}", "atom_codes": [atoms[j]["code"] for j in group]}
              for i, group in enumerate(groups, 1)]
    index = {atom["code"]: atom for atom in atoms}
    final = None
    if track != "fast":
        payload = {
            **context, "blocks": blocks, "size_bounds": bounds,
            "atoms": [{key: atom[key] for key in
                       ("code", "name", "goal_statement", "kind", "point_question", "parent_question")}
                      for atom in atoms],
        }
        for attempt in range(2):
            result = call("block_semantic_repair", payload, "knowledge_tree_block")
            errors = validate_block_repair_plan(result, blocks, index, bounds)
            if not errors:
                final = result["blocks"]
                stats["block_repair_actions"] = result["actions"]
                break
            if attempt and errors == [BLOCK_COUNT_OUTSIDE_BOUNDS]:
                stats["block_repair_actions"] = []
                break
            if not attempt:
                payload = {**payload, "errors": errors, "previous_result": result}
        else:
            raise PipelineRepairExhaustedError("block_semantic_repair: " + " | ".join(errors))
    if final is None:
        final = _name_blocks(call, context, blocks, index)
        errors = validate_block_repair_plan({"blocks": final}, blocks, index, bounds)
        if errors:
            raise InvariantViolationError("block_naming: " + " | ".join(errors))
    return {"blocks": final, "stats": {**stats, "signal_report": signals, "size_bounds": bounds}}


def _build_block_graph(call, context, blocks, atoms, atom_edges, views, profile):
    if len(blocks) == 1:
        blocks[0]["is_entry_block"] = True
        return reduce_and_layer_block_graph(blocks, [], profile.edge_cap, profile.allow_bidirectional_contraction)

    membership = {code: block["code"] for block in blocks for code in block["atom_codes"]}
    cross = defaultdict(list)
    for edge in atom_edges:
        a, b = (membership[code] for code in _pair(edge))
        if a != b:
            cross[frozenset((a, b))].append(edge)

    atom_index = {atom["code"]: i for i, atom in enumerate(atoms)}
    vectors = views["parent"]
    centers = np.array([vectors[[atom_index[c] for c in block["atom_codes"]]].mean(axis=0) for block in blocks])
    norms = np.linalg.norm(centers, axis=1)
    centers[norms > 0] /= norms[norms > 0, None]
    cosine = np.clip(centers @ centers.T, -1.0, 1.0)
    candidate_indices = {
        tuple(sorted((i, int(j)))) for i in range(len(blocks))
        for j in [j for j in np.argsort(-cosine[i], kind="stable") if j != i][:3]
    }
    candidate_indices.update((i, i + 1) for i in range(len(blocks) - 1))
    evidence = []
    block_codes = [block["code"] for block in blocks]
    for i, j in combinations(range(len(blocks)), 2):
        a, b = block_codes[i], block_codes[j]
        edges = cross[frozenset((a, b))]
        if not edges and (i, j) not in candidate_indices:
            continue
        hard = Counter(membership[edge["from_atom"]] for edge in edges if edge["edge_strength"] == "strong")
        evidence.append({
            "from_block": a, "to_block": b, "a_to_b": hard[a], "b_to_a": hard[b],
            "hard_net": abs(hard[a] - hard[b]), "hard_constraint_count": hard[a] + hard[b],
            "weak_contrast_count": len(edges) - hard[a] - hard[b], "similarity": float(cosine[i, j]),
            "atom_edges": [{key: edge[key] for key in ("from_atom", "to_atom", "edge_strength")} for edge in edges],
        })

    def key(row):
        return frozenset((row["from_block"], row["to_block"]))

    by_pair = {key(row): row for row in evidence}
    names = {atom["code"]: atom["name"] for atom in atoms}
    summaries = [{**block, "atom_names": [names[code] for code in block["atom_codes"]]} for block in blocks]
    repair_reason = ""
    for attempt in range(2):
        entries = set()
        reviewed = {}
        for start in range(0, len(evidence), PAIR_BATCH_SIZE):
            batch = evidence[start:start + PAIR_BATCH_SIZE]
            payload = {
                **context, "blocks": summaries, "evidence": batch,
                **({"repair_reason": repair_reason} if attempt else {}),
            }
            expected = set(map(key, batch))
            result = call("interblock_review", payload, "knowledge_tree_block")
            supplied = Counter(map(key, result["edges"]))
            if supplied != Counter(expected):
                result = call("interblock_review", {
                    **payload,
                    "pair_coverage_error": {
                        "expected_row_count": len(expected),
                        "missing_pairs": sorted(sorted(pair) for pair in expected - supplied.keys()),
                        "unexpected_pairs": sorted(sorted(pair) for pair in supplied.keys() - expected),
                        "duplicate_pairs": sorted(sorted(pair) for pair, count in supplied.items() if count > 1),
                    },
                }, "knowledge_tree_block")
            entries.update(result["entry_blocks"])
            reviewed.update(_exact_rows(result["edges"], expected, key, "interblock_review"))
        if entries - set(block_codes):
            raise InvariantViolationError("interblock_review returned unknown entry block")
        for block in blocks:
            block["is_entry_block"] = block["code"] in entries
        edges = []
        for pair, row in reviewed.items():
            proof = by_pair[pair]
            if proof["hard_net"] >= 2:
                source, target = proof["from_block"], proof["to_block"]
                if proof["b_to_a"] > proof["a_to_b"]:
                    source, target = target, source
                row = {**row, "from_block": source, "to_block": target, "edge_kind": "unidirectional"}
            if row["edge_kind"] != "none":
                edges.append({**row, **{field: proof[field] for field in
                                      ("hard_net", "hard_constraint_count", "similarity")}})
        try:
            return reduce_and_layer_block_graph(blocks, edges, profile.edge_cap, profile.allow_bidirectional_contraction)
        except InvariantViolationError as exc:
            if attempt:
                raise
            repair_reason = str(exc)


def _plan_block(call, context, block, atoms, atom_edges):
    codes = block["atom_codes"]
    member_codes = set(codes)
    local_atoms = [atom for atom in atoms if atom["code"] in member_codes]
    local_edges = [edge for edge in atom_edges if set(_pair(edge)) <= member_codes]
    strong = [_pair(edge) for edge in local_edges if edge["edge_strength"] == "strong"]
    sorter = TopologicalSorter()
    for code in codes:
        sorter.add(code)
    for source, target in strong:
        sorter.add(target, source)
    ordered = list(sorter.static_order())
    bucket_count = min(5, len(ordered))
    buckets = [list(bucket) for bucket in np.array_split(ordered, bucket_count)]
    profile = get_profile(context["profile"]["archetype"])
    payload = {
        **context, "block": {**block, "atoms": local_atoms}, "atom_codes": codes,
        "suggested_step_buckets": buckets, "topological_order": ordered,
        "strong_edges": strong, "max_intra_lines": len(codes) // 2, "atom_edges": local_edges,
    }
    plan = call("intrablock_steps", payload, "knowledge_tree_block")
    for attempt in range(3):
        errors = validate_steps(plan, local_atoms, local_edges, profile)
        if len(codes) >= 2 and len(plan["steps"]) < 2:
            errors.append("7A v3: a block with multiple atoms needs at least two answering steps")
        if not errors:
            return {**plan, "steps": [{**step, "step_index": i} for i, step in enumerate(plan["steps"], 1)]}
        if attempt < 2:
            plan = call("intrablock_repair", {**payload, "current": plan, "errors": errors}, "knowledge_tree_repair")
    raise PipelineRepairExhaustedError(f"{block['code']} intrablock_steps: " + " | ".join(errors))


def run_mother_tree_pipeline(
    *, subject, corpus=None, requirements=None, archetype="auto", requested_track="auto",
    ask_fn=None, embed_fn=None, checkpoint_store=None, on_stage=None,
) -> MotherTreeResult:
    """Build and validate IR v1. Each stage saves its JSON output after success.

    The store owns one `mother_tree_v1` entry keyed to the exact build inputs.
    Changing those inputs invalidates the saved stages. `on_stage(name)` runs
    when entering each stage, including stages restored from a checkpoint.
    """
    if not isinstance(subject, str) or not subject.strip() or len(subject.strip()) > 200:
        raise InvariantViolationError("subject must contain 1..200 characters")
    if requirements is not None and not isinstance(requirements, dict):
        raise InvariantViolationError("requirements must be an object")
    subject = subject.strip()
    corpus = SourceCorpus() if corpus is None else corpus
    track = select_build_track(corpus, requested_track)
    call = ask_fn if ask_fn is not None else _default_ask
    context = {
        "subject": subject, "requirements": requirements or {}, "track": track,
        "output_contract": OUTPUT_CONTRACT,
    }

    # Build inputs are fingerprinted, but the source texts themselves are not stored.
    snapshots = {}
    fingerprint = None
    if checkpoint_store is not None:
        encoded = json.dumps(
            {**context, "archetype": archetype, "corpus": asdict(corpus)},
            sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        existing = checkpoint_store.get(CHECKPOINT_KEY, {})
        if existing.get("fingerprint") == fingerprint:
            snapshots = existing["stages"]
    # The scale policy does not change the fingerprint of an existing build.
    budget = derive_scale_budget(context["requirements"])
    context["scale_budget"] = budget
    completed = {}
    resume = True

    def stage(name, action, *, validate=None, accepts_snapshot=None):
        nonlocal resume
        if on_stage is not None:
            on_stage(name)
        resume = resume and name in snapshots
        if resume and accepts_snapshot is not None:
            resume = accepts_snapshot(snapshots[name])
        if resume:
            value = deepcopy(snapshots[name])
        else:
            value = action()
        result = validate(value) if validate is not None else value
        if checkpoint_store is not None:
            completed[name] = deepcopy(value)
            if not resume:
                checkpoint_store[CHECKPOINT_KEY] = {"fingerprint": fingerprint, "stages": deepcopy(completed)}
        return result

    def dispatch():
        chosen = archetype
        if chosen == "auto":
            chosen = call("archetype_classify", context, "knowledge_tree_dispatch")["archetype"]
        return {"archetype": get_profile(chosen).archetype}

    profile = get_profile(stage("dispatch", dispatch)["archetype"])
    context["profile"] = profile.as_dict()
    skeleton = stage(
        "skeleton", lambda: _build_skeleton(call, context, corpus, track),
        accepts_snapshot=lambda value: not _skeleton_scale_errors(value["modules"], budget, track),
    )
    extracted = stage(
        "atoms", lambda: _build_atoms(call, context, corpus, track, skeleton, profile, embed_fn),
        accepts_snapshot=lambda value: not _atom_scale_errors(
            value["atoms"], _atom_limits(skeleton["modules"], budget, track),
        ),
    )
    atoms = extracted["atoms"]

    def classify_and_embed():
        vectors = _embed_atoms(embed_fn, atoms)
        reviewed_atoms = list(atoms)
        edges = _classify_edges(call, context, reviewed_atoms, vectors, profile, track)
        return {
            "edges": edges,
            "views": {key: values.tolist() for key, values in vectors.items()},
            "concrete_atom_codes": [after["code"] for before, after in zip(atoms, reviewed_atoms)
                                    if before["overview_role"] != after["overview_role"]],
        }

    classified = stage("atom_edges", classify_and_embed)
    edges = classified["edges"]
    atoms = _apply_synthesis_role_reviews(atoms, classified.get("concrete_atom_codes", ()))
    views = {key: np.asarray(values) for key, values in classified["views"].items()}
    bounds = _scaled_block_bounds(len(atoms), track, budget)
    clustered = stage(
        "blocks", lambda: _build_blocks(call, context, atoms, edges, views, corpus, track, bounds),
        accepts_snapshot=lambda value: bounds["min_blocks"] <= len(value["blocks"]) <= bounds["max_blocks"],
    )

    def plan_learning_graph():
        blocks = deepcopy(clustered["blocks"])
        graph = _build_block_graph(call, context, blocks, atoms, edges, views, profile)
        plans = {block["code"]: _plan_block(call, context, block, atoms, edges) for block in blocks}
        block_edges = graph["edges"]
        interfaces = derive_step_anchored_interfaces(blocks, plans, edges, block_edges)
        return {"blocks": blocks, "block_edges": block_edges, "plans": plans, "interfaces": interfaces}

    def validate_tree(learned):
        return load_and_validate_canonical_ir({
            "version": IR_VERSION, "subject": subject, "track": track, "archetype": profile.archetype,
            "modules": extracted["modules"], "atoms": atoms, "atom_edges": edges,
            **learned, "stats": clustered["stats"],
            "sources": [document.to_ref_dict() for document in corpus.documents if document.chunks],
        })

    return stage("learning_graph", plan_learning_graph, validate=validate_tree)
