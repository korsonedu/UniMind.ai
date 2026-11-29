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
from .source_corpus import FAST_MAX_CHARS, FAST_MAX_CHUNKS, SourceCorpus, select_build_track
from .validators import (
    flag_tool_cross_module_strong_edges, validate_atoms, validate_block_repair_plan,
    validate_edges, validate_grounded_citations, validate_steps,
)


CHECKPOINT_KEY = "mother_tree_v1"
OUTPUT_CONTRACT = "mother_tree_v1"
PAIR_BATCH_SIZE = 20
DEDUP_MIN_COSINE = 0.88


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


def _chunk_batches(chunks):
    batch = []
    chars = 0
    for chunk in chunks:
        if batch and (len(batch) >= FAST_MAX_CHUNKS or chars + chunk.char_count > FAST_MAX_CHARS):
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

        def visit(children, path):
            for row in children:
                heading_path = (*path, row["title"])
                toc[str(row["node_id"])] = (heading_path, row.get("summary", ""))
                visit(row.get("children") or [], heading_path)

        visit(doc.toc_tree, ())
        toc_by_path = {path: node for node, (path, _) in toc.items()}
        for chunk in doc.chunks:
            path = tuple(chunk.heading_path)
            summary = ""
            node_id = chunk.section_node_id if chunk.section_node_id in toc else toc_by_path.get(path)
            if node_id in toc:
                ref = f"{doc.alias}#N:{node_id}"
                path, summary = toc[node_id]
            elif path:
                ref = fallback_refs.setdefault(path, chunk.cite_key)
            else:
                ref = chunk.cite_key
            row = nodes.setdefault(ref, {
                "source_node_ref": ref, "source_id": doc.source_id,
                "title": path[-1] if path else chunk.locator_label,
                "heading_path": list(path), "summary": summary or chunk.content[:200], "cite_keys": [],
            })
            row["cite_keys"].append(chunk.cite_key)
    return nodes


def _leaves(modules):
    parents = {module["parent_code"] for module in modules}
    return [module for module in modules if module["code"] not in parents]


def _build_skeleton(call, context, corpus, track):
    if track == "ungrounded":
        modules = normalize_modules(call("outline_decompose", context, "knowledge_tree_decompose")["modules"])
        return {"modules": modules, "chunk_keys_by_module": {}}

    nodes = _source_nodes(corpus)
    if track == "fast":
        raw_modules = [{
            "code": "M01", "title": context["subject"], "parent_code": "",
            "source_node_refs": list(nodes), "order": 0,
        }]
    else:
        raw_modules = call("source_skeleton_merge", {
            **context, "sources": [
                {**doc.to_ref_dict(), "summary": doc.summary} for doc in corpus.documents if doc.chunks
            ],
            "source_nodes": list(nodes.values()),
        }, "knowledge_tree_decompose")["modules"]
    modules = normalize_modules(raw_modules)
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


def _build_atoms(call, context, corpus, track, skeleton, profile, embed_fn):
    modules = skeleton["modules"]
    atoms = []
    if track == "ungrounded":
        for module in _leaves(modules):
            atoms.extend(call("atom_generate", {
                **context, "outline": modules, "module": module,
                "existing_names": [atom["name"] for atom in atoms],
            }, "knowledge_tree_decompose")["atoms"])
        for attempt in range(3):
            errors = validate_atoms(atoms, modules, profile, require_rich=True)
            if not errors:
                return {"modules": modules, "atoms": [
                    {**atom, "grounding_mode": "ungrounded", "evidence_chunk_keys": [],
                     "evidence_roles": [], "section_paths": [], "source_support_count": 0}
                    for atom in atoms
                ]}
            if attempt < 2:
                atoms = call("atom_repair", {
                    **context, "modules": modules, "current": atoms, "errors": errors,
                }, "knowledge_tree_repair")["atoms"]
        raise PipelineRepairExhaustedError("atom_repair: " + " | ".join(errors))

    chunk_index = corpus.chunk_index_map
    for module in _leaves(modules):
        chunks = [chunk_index[key] for key in skeleton["chunk_keys_by_module"][module["code"]]]
        for batch in _chunk_batches(chunks):
            atoms.extend(_extract_atoms(call, context, module, batch, allow_empty=track == "full"))
    for index, atom in enumerate(atoms, 1):
        atom["code"] = f"A{index:04d}"
        atom["order"] = index - 1
    if track == "full":
        atoms = _deduplicate(call, context, atoms, chunk_index, embed_fn)

    # A fully redundant leaf can disappear when all its atoms merge into another leaf.
    refs_by_chunk = {key: ref for ref, row in _source_nodes(corpus).items() for key in row["cite_keys"]}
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


def _classify_edges(call, context, atoms, views, profile, track):
    vectors = views["namegoal"]
    cosine = np.clip(vectors @ vectors.T, -1.0, 1.0)
    pairs = _candidate_pairs(atoms, cosine, track)
    catalog = [_edge_atom_view(atom) for atom in atoms]
    edges = []
    for start in range(0, len(pairs), PAIR_BATCH_SIZE):
        indices = pairs[start:start + PAIR_BATCH_SIZE]
        batch = [[{key: atoms[i][key] for key in ("code", "name")} for i in pair] for pair in indices]
        result = call("edge_classify", {**context, "atom_catalog": catalog, "pairs": batch},
                      "knowledge_tree_edges")
        rows = _exact_rows(result["edges"], (frozenset(atom["code"] for atom in pair) for pair in batch),
                           lambda row: frozenset(_pair(row)), "edge_classify")
        edges.extend(row for row in rows.values() if row["edge_strength"] != "none")

    index = {atom["code"]: i for i, atom in enumerate(atoms)}
    allowed = {frozenset((atoms[i]["code"], atoms[j]["code"])) for i, j in pairs}
    for attempt in range(3):
        if any(frozenset(_pair(edge)) not in allowed for edge in edges):
            raise InvariantViolationError("edge repair returned a pair outside candidate recall")
        edges = [
            {**edge, "similarity": float(cosine[index[edge["from_atom"]], index[edge["to_atom"]]])}
            for edge in edges
        ]
        errors = validate_edges(edges, atoms, profile, strict_rules=True)
        if not errors:
            edges = audit_strong_edges(call, context, atoms, edges, adversarial=track != "fast")
            errors = validate_edges(edges, atoms, profile, strict_rules=True)
            if not errors:
                return edges
        if attempt < 2:
            edges = [edge for edge in call("edge_cycle_resolve", {
                **context, "atoms": catalog, "current": edges, "errors": errors,
                "candidate_pairs": [[atoms[i]["code"], atoms[j]["code"]] for i, j in pairs],
            }, "knowledge_tree_repair")["edges"] if edge["edge_strength"] != "none"]
    raise PipelineRepairExhaustedError("atom_edges: " + " | ".join(errors))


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


def _build_blocks(call, context, atoms, atom_edges, views, corpus, track):
    kernel, signals = compute_multisignal_fused_kernel(
        views, atoms, atom_edges, chunk_index_map=corpus.chunk_index_map,
    )
    bounds = adaptive_block_bounds(len(atoms), track)
    groups, stats = cluster_atoms_bounded(kernel, bounds)
    blocks = [{"code": f"B{i:02d}", "atom_codes": [atoms[j]["code"] for j in group]}
              for i, group in enumerate(groups, 1)]
    index = {atom["code"]: atom for atom in atoms}
    if track == "fast":
        final = _name_blocks(call, context, blocks, index)
        errors = validate_block_repair_plan({"blocks": final}, blocks, index, bounds)
        if errors:
            raise InvariantViolationError("block_naming: " + " | ".join(errors))
    else:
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
            if not attempt:
                payload = {**payload, "errors": errors, "previous_result": result}
        else:
            raise PipelineRepairExhaustedError("block_semantic_repair: " + " | ".join(errors))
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
            result = call("interblock_review", {
                **context, "blocks": summaries, "evidence": batch,
                **({"repair_reason": repair_reason} if attempt else {}),
            }, "knowledge_tree_block")
            entries.update(result["entry_blocks"])
            reviewed.update(_exact_rows(result["edges"], map(key, batch), key, "interblock_review"))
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
    completed = {}
    resume = True

    def stage(name, action, *, validate=None):
        nonlocal resume
        if on_stage is not None:
            on_stage(name)
        resume = resume and name in snapshots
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
    skeleton = stage("skeleton", lambda: _build_skeleton(call, context, corpus, track))
    extracted = stage("atoms", lambda: _build_atoms(call, context, corpus, track, skeleton, profile, embed_fn))
    atoms = extracted["atoms"]

    def classify_and_embed():
        vectors = _embed_atoms(embed_fn, atoms)
        return {
            "edges": _classify_edges(call, context, atoms, vectors, profile, track),
            "views": {key: values.tolist() for key, values in vectors.items()},
        }

    classified = stage("atom_edges", classify_and_embed)
    edges = classified["edges"]
    views = {key: np.asarray(values) for key, values in classified["views"].items()}
    clustered = stage("blocks", lambda: _build_blocks(call, context, atoms, edges, views, corpus, track))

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
