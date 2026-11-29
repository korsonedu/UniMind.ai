"""Attach new source evidence and teaching atoms to an existing canonical tree."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import re
import unicodedata

import numpy as np

from .archetypes import get_profile
from .canonical_ir import load_and_validate_canonical_ir
from .exceptions import InvariantViolationError
from .graph_math import adaptive_block_bounds, derive_step_anchored_interfaces, layers_for
from .mother_tree_engine import (
    _chunk_batches,
    _default_ask,
    _embed_texts,
    _extract_atoms,
    _plan_block,
    audit_strong_edges,
)
from .source_corpus import SourceCorpus
from .validators import validate_edges


MATCH_MIN_COSINE = 0.88
MATCH_MIN_LEXICAL = 0.30
MATCH_MIN_MARGIN = 0.06
_ATOM_CONTEXT_FIELDS = (
    "code", "module_code", "name", "goal_statement", "kind", "overview_role",
    "point_question", "parent_question", "covered_concepts",
)
_WORDS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")


@dataclass(frozen=True)
class GraftResult:
    """A portable tree snapshot and counts of the evidence/structure added.

    Modified blocks include changes to their block data or block-level links.
    """

    tree_ir: dict
    graft_diff: dict


def _register_sources(sources, corpus):
    """Rebase snapshot-local S-numbers onto the existing registry by source ID."""
    by_id = {str(source["source_id"]): source for source in sources}
    next_alias = max((int(source["alias"][1:]) for source in sources), default=0) + 1
    pending = []
    for document in corpus.documents:
        if not document.chunks:
            continue
        source_id = str(document.source_id)
        if source_id not in by_id:
            source = document.to_ref_dict()
            source.update(alias=f"S{next_alias}", cite_keys=[])
            next_alias += 1
            sources.append(source)
            by_id[source_id] = source
        source = by_id[source_id]
        registered = set(source["cite_keys"])
        for chunk in document.chunks:
            key = f"{source['alias']}#C{chunk.chunk_index}"
            if key not in registered:
                pending.append(replace(chunk, cite_key=key))
                source["cite_keys"].append(key)
                registered.add(key)
    return pending


def _lexical_tokens(text):
    words = _WORDS.findall(unicodedata.normalize("NFKC", text).casefold())
    tokens = set()
    for word in words:
        if word.isascii() or len(word) == 1:
            tokens.add(word)
        else:
            tokens.update(word[index:index + 2] for index in range(len(word) - 1))
    return tokens


def _atom_text(atom):
    return " ".join([atom["name"], atom["goal_statement"], *atom["covered_concepts"]])


def _alignment(atoms, chunks, embed_fn):
    atom_texts = [_atom_text(atom) for atom in atoms]
    chunk_texts = ["\n".join([*chunk.heading_path, chunk.content]) for chunk in chunks]
    vectors = _embed_texts(embed_fn, atom_texts + chunk_texts)
    atom_vectors = vectors[:len(atoms)]
    cosines = np.clip(vectors[len(atoms):] @ atom_vectors.T, -1, 1)
    atom_tokens = [_lexical_tokens(text) for text in atom_texts]
    for chunk, text, cosine in zip(chunks, chunk_texts, cosines, strict=True):
        terms = _lexical_tokens(text)
        lexical = np.array([
            len(terms & tokens) / len(tokens) if tokens else 0.0
            for tokens in atom_tokens
        ])
        scores = 0.72 * cosine + 0.28 * lexical
        peers = np.argsort(-scores, kind="stable")
        index = int(peers[0])
        margin = scores[index] - scores[peers[1]] if len(peers) > 1 else 1.0
        matched = (
            cosine[index] >= MATCH_MIN_COSINE and lexical[index] >= MATCH_MIN_LEXICAL
            and margin >= MATCH_MIN_MARGIN
        )
        yield chunk, index, matched, [int(peer) for peer in peers[:8]]


def _attach_evidence(atom, chunk):
    keys = atom["evidence_chunk_keys"]
    if "evidence_roles" in atom:
        atom["evidence_roles"].append({"cite_key": chunk.cite_key, "role": "primary"})
    keys.append(chunk.cite_key)
    if chunk.heading_path:
        paths = atom.setdefault("section_paths", [])
        path = {"source_alias": chunk.cite_key.split("#", 1)[0], "heading_path": list(chunk.heading_path)}
        if path not in paths:
            paths.append(path)
    atom["source_support_count"] = len({key.split("#", 1)[0] for key in keys})
    atom["grounding_mode"] = "source_grounded"


def _atom_context(atom):
    return {key: atom[key] for key in _ATOM_CONTEXT_FIELDS}


def _place_atoms(reply, blocks, new_atoms, bounds):
    by_code = {block["code"]: block for block in blocks}
    new_blocks = {}
    for row in reply["new_blocks"]:
        code = row["code"]
        if code in by_code or code in new_blocks:
            raise InvariantViolationError(f"graft: duplicate or existing new block code {code}")
        new_blocks[code] = {**row, "atom_codes": []}
    by_code.update(new_blocks)

    seen = set()
    adjusted = set()
    new_codes = {atom["code"] for atom in new_atoms}
    for assignment in reply["assignments"]:
        atom, block = assignment["atom_code"], assignment["block_code"]
        if atom not in new_codes or atom in seen or block not in by_code:
            raise InvariantViolationError(f"graft: invalid or duplicate placement {atom} -> {block}")
        seen.add(atom)
        adjusted.add(block)
        by_code[block]["atom_codes"].append(atom)
    if seen != new_codes:
        raise InvariantViolationError("graft: assignments must cover every new atom exactly once")
    for code in adjusted | new_blocks.keys():
        size = len(by_code[code]["atom_codes"])
        if not bounds["min_size"] <= size <= bounds["max_size"]:
            raise InvariantViolationError(f"graft: block {code} has {size} atoms outside its size bounds")
    blocks.extend(new_blocks.values())
    return set(new_blocks), adjusted


def _new_atom_edges(reply, atoms, new_atoms, embed_fn):
    atom_index = {atom["code"]: atom for atom in atoms}
    new_codes = {atom["code"] for atom in new_atoms}
    pairs = set()
    additions = []
    for row in reply["atom_edges"]:
        source, target = row["from_atom"], row["to_atom"]
        pair = frozenset((source, target))
        if (source not in atom_index or target not in atom_index or source == target or pair in pairs
                or not {source, target} & new_codes or row["edge_strength"] not in {"strong", "weak", "contrast"}):
            raise InvariantViolationError(f"graft: invalid or duplicate new atom edge {source} -> {target}")
        pairs.add(pair)
        additions.append(dict(row))
    if additions:
        codes = sorted(set().union(*pairs))
        vectors = dict(zip(codes, _embed_texts(embed_fn, [_atom_text(atom_index[code]) for code in codes])))
        for row in additions:
            row["similarity"] = float(np.clip(vectors[row["from_atom"]] @ vectors[row["to_atom"]], -1, 1))
    return additions


def _patch_block_edges(blocks, block_edges, atom_edges, new_edges, new_blocks):
    """Recompute hard evidence on changed block pairs and preserve other rows."""
    membership = {atom: block["code"] for block in blocks for atom in block["atom_codes"]}
    affected = set(new_blocks)
    changed_pairs = defaultdict(list)
    for edge in new_edges:
        source, target = membership[edge["from_atom"]], membership[edge["to_atom"]]
        if source != target:
            changed_pairs[tuple(sorted((source, target)))].append(edge)
            affected.update((source, target))
    if not affected:
        return set()
    hard = Counter(
        (membership[edge["from_atom"]], membership[edge["to_atom"]])
        for edge in atom_edges if edge["edge_strength"] == "strong"
    )
    by_pair = {tuple(sorted((edge["from_block"], edge["to_block"]))): edge for edge in block_edges}
    updated = set()
    for (left, right), evidence in sorted(changed_pairs.items()):
        forward, backward = hard[left, right], hard[right, left]
        net = forward - backward
        edge = by_pair.get((left, right))
        previous = dict(edge) if edge is not None else None
        if edge is None:
            # An isolated prerequisite already has a step interface. A new
            # block-level direction needs enough evidence to satisfy 6C.
            if abs(net) < 2:
                continue
            edge = {
                "directness_score": 3.0, "is_retained": True, "exclusion_reason": "",
                "similarity": sum(row["similarity"] for row in evidence) / len(evidence),
                "rationale": "由新增教学细点的直接硬前置连接",
            }
            block_edges.append(edge)
        if abs(net) >= 2:
            source, target = (left, right) if net > 0 else (right, left)
            edge.update(from_block=source, to_block=target, edge_kind="unidirectional")
        edge.update(hard_net=abs(net), hard_constraint_count=forward + backward)
        if edge != previous:
            updated.update((left, right))

    # Changing a nearby arrow can also change incoming status for bidirectionally
    # contracted neighbors. Set an entry only where the revised graph needs it.
    retained = {index for index, edge in enumerate(block_edges) if edge.get("is_retained", True)}
    _, groups = layers_for([block["code"] for block in blocks], block_edges, retained)
    incoming = {
        groups[edge["to_block"]] for index, edge in enumerate(block_edges)
        if index in retained and edge["edge_kind"] == "unidirectional"
    }
    entry_groups = {groups[block["code"]] for block in blocks if block["is_entry_block"]}
    by_code = {block["code"]: block for block in blocks}
    for code in sorted(affected):
        group = groups[code]
        if group not in incoming and group not in entry_groups:
            by_code[code]["is_entry_block"] = True
            entry_groups.add(group)
    return updated


def _patch_interfaces(tree):
    def key(row):
        return row["from_atom"], row["to_atom"]

    previous = {key(row): row for row in tree["interfaces"]}
    rows = derive_step_anchored_interfaces(
        tree["blocks"], tree["plans"], tree["atom_edges"], tree["block_edges"],
    )
    anchored = {key(row): row for row in rows}
    for identity, row in previous.items():
        row["target_step_index"] = anchored[identity]["target_step_index"]
    tree["interfaces"].extend(row for row in rows if key(row) not in previous)


def _graft_result(tree, *, added_evidence=0, added_atoms=0, added_blocks=(), adjusted_blocks=()):
    return GraftResult(
        tree.to_dict(),
        {
            "added_evidence_count": added_evidence,
            "added_atom_count": added_atoms,
            "added_blocks": sorted(added_blocks),
            "modified_blocks": sorted(set(adjusted_blocks) - set(added_blocks)),
        },
    )


def plan_and_apply_incremental_graft(
    existing_tree_ir, new_corpus: SourceCorpus, *, ask_fn=None, embed_fn=None,
) -> GraftResult:
    """Return a validated IR snapshot and local diff without mutating either input.

    New atoms inherit the nearest existing atom's outline module. The model
    decides how they fit the learning blocks and which direct relations apply.
    Input source IDs and chunk indices identify chunks across graft calls.
    """
    original = load_and_validate_canonical_ir(existing_tree_ir)
    tree = original.to_dict()
    pending = _register_sources(tree["sources"], new_corpus)
    if not pending:
        return _graft_result(original)

    atoms, blocks, edges = tree["atoms"], tree["blocks"], tree["atom_edges"]
    profile = get_profile(tree["archetype"])
    call = ask_fn or _default_ask
    context = {"subject": tree["subject"], "profile": profile.as_dict()}
    added_evidence = 0
    unmatched = defaultdict(list)
    nearby = {}
    for chunk, index, matched, peers in _alignment(atoms, pending, embed_fn):
        atom = atoms[index]
        if matched:
            _attach_evidence(atom, chunk)
            added_evidence += 1
        else:
            unmatched[atom["module_code"]].append(chunk)
            nearby[chunk.cite_key] = peers

    new_atoms = []
    by_module = {module["code"]: module for module in tree["modules"]}
    taken_codes = {atom["code"] for atom in atoms}
    counter = 1
    next_order = max(atom["order"] for atom in atoms) + 1
    for module_code, chunks in unmatched.items():
        for batch in _chunk_batches(chunks):
            peer_indices = sorted({peer for chunk in batch for peer in nearby[chunk.cite_key]})
            extraction_context = {**context, "existing_atoms": [_atom_context(atoms[peer]) for peer in peer_indices]}
            for atom in _extract_atoms(call, extraction_context, by_module[module_code], batch, allow_empty=True):
                while f"GRAFT-{counter:04d}" in taken_codes:
                    counter += 1
                atom = {**atom, "code": f"GRAFT-{counter:04d}", "order": next_order}
                counter += 1
                next_order += 1
                new_atoms.append(atom)
                added_evidence += len(atom["evidence_chunk_keys"])

    if not new_atoms:
        return _graft_result(load_and_validate_canonical_ir(tree), added_evidence=added_evidence)

    track = "fast" if tree["track"] == "fast" else "full"
    bounds = adaptive_block_bounds(len(atoms) + len(new_atoms), track=track)
    reply = call("incremental_graft", {
        **context,
        "existing_atoms": [_atom_context(atom) for atom in atoms],
        "new_atoms": new_atoms,
        "existing_blocks": blocks,
        "existing_atom_edges": edges,
        "block_size_bounds": bounds,
    }, "knowledge_tree_block")
    new_blocks, changed_memberships = _place_atoms(reply, blocks, new_atoms, bounds)
    atoms.extend(new_atoms)
    additions = _new_atom_edges(reply, atoms, new_atoms, embed_fn)
    pairs = {(row["from_atom"], row["to_atom"]) for row in additions}
    tree["atom_edges"] = audit_strong_edges(
        call, context, atoms, edges + additions, adversarial=True, eligible=pairs,
    )
    # Curated canonical trees may use a different contrast mix than generated trees.
    errors = validate_edges(
        tree["atom_edges"], atoms, replace(profile, max_contrast_ratio=1.0), strict_rules=True,
    )
    if errors:
        raise InvariantViolationError("graft: " + " | ".join(errors))
    retained_additions = [
        edge for edge in tree["atom_edges"] if (edge["from_atom"], edge["to_atom"]) in pairs
    ]
    changed_links = _patch_block_edges(
        blocks, tree["block_edges"], tree["atom_edges"], retained_additions, new_blocks,
    )
    for block in blocks:
        if block["code"] in changed_memberships:
            tree["plans"][block["code"]] = _plan_block(
                call, context, block, atoms, tree["atom_edges"],
            )
    _patch_interfaces(tree)
    result = load_and_validate_canonical_ir(tree)
    before = {block["code"]: block for block in original.blocks}
    modified = changed_links | {
        block["code"] for block in result.blocks
        if block["code"] in before and block != before[block["code"]]
    }
    return _graft_result(
        result,
        added_evidence=added_evidence, added_atoms=len(new_atoms),
        added_blocks=new_blocks, adjusted_blocks=modified,
    )
