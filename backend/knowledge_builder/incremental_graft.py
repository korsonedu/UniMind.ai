"""Attach new source evidence and expand existing knowledge blocks."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import re
import unicodedata

import numpy as np

from .archetypes import get_profile
from .block_internals import generate_block_internals, summarize_block
from .canonical_ir import load_and_validate_canonical_ir
from .exceptions import InvariantViolationError
from .graph_math import layers_for, normalize_embeddings
from .mother_tree_engine import _call_with_transport_retry, _default_ask
from .scale import MAX_BLOCKS_HARD_CAP
from .source_corpus import SourceCorpus
from .validators import validate_edges


MATCH_MIN_COSINE = 0.88
MATCH_MIN_LEXICAL = 0.30
MATCH_MIN_MARGIN = 0.06
_WORDS = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")


@dataclass(frozen=True)
class GraftResult:
    """A portable tree snapshot and counts of the evidence/structure added.

    Modified blocks include changes to their block data or block-level links.
    """

    tree_ir: dict
    graft_diff: dict


def _cited_keys(atoms):
    return {key for atom in atoms for key in atom['evidence_chunk_keys']}


def ungrounded_sources(tree_ir, sources):
    """Select requested sources with no evidence attached to a published atom."""
    cited_keys = _cited_keys(tree_ir['atoms'])
    grounded_ids = {
        str(source['source_id']) for source in tree_ir['sources']
        if cited_keys.intersection(source['cite_keys'])
    }
    return [source for source in sources if str(source.pk) not in grounded_ids]


def _register_sources(sources, corpus, cited_keys):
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
        has_evidence = bool(registered & cited_keys)
        for chunk in document.chunks:
            key = f"{source['alias']}#C{chunk.chunk_index}"
            if not has_evidence or key not in registered:
                pending.append(replace(chunk, cite_key=key))
            if key not in registered:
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


def _embed_texts(embed_fn, texts):
    if embed_fn is None:
        from .embedding_client import _default_batch_size, _request_batch

        size = _default_batch_size()
        vectors = np.concatenate([
            _request_batch(texts[start:start + size]) for start in range(0, len(texts), size)
        ])
    else:
        vectors = embed_fn(texts)
    matrix = normalize_embeddings(vectors)
    if len(matrix) != len(texts):
        raise InvariantViolationError("embedding response must match the number of texts")
    return matrix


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


def _place_chunks(reply, blocks, modules, unmatched):
    new_blocks = {}
    for row in reply["new_blocks"]:
        code = row["code"]
        if code in blocks or code in new_blocks or row["module_code"] not in modules:
            raise InvariantViolationError(f"graft: invalid new block {code}")
        new_blocks[code] = dict(row)
    if len(blocks) + len(new_blocks) > MAX_BLOCKS_HARD_CAP:
        raise InvariantViolationError(f"graft: knowledge block count exceeds {MAX_BLOCKS_HARD_CAP}")

    assignments = defaultdict(list)
    seen = set()
    for row in reply["assignments"]:
        cite_key, block_code = row["cite_key"], row["block_code"]
        if (cite_key not in unmatched or cite_key in seen
                or (block_code and block_code not in blocks and block_code not in new_blocks)):
            raise InvariantViolationError(f"graft: invalid or duplicate chunk placement {cite_key} -> {block_code}")
        seen.add(cite_key)
        if block_code:
            assignments[block_code].append(unmatched[cite_key])
    if seen != unmatched.keys():
        raise InvariantViolationError("graft: assignments must cover every unmatched chunk exactly once")
    if new_blocks.keys() - assignments.keys():
        raise InvariantViolationError("graft: every new block needs assigned source material")
    return assignments, new_blocks


def _new_block_edges(rows, old_blocks, new_blocks):
    new_edges = []
    predecessors = defaultdict(list)
    pairs = set()
    for row in rows:
        source, target = row["from_block"], row["to_block"]
        pair = frozenset((source, target))
        if ((source not in old_blocks and source not in new_blocks) or target not in new_blocks
                or source == target or pair in pairs):
            raise InvariantViolationError(f"graft: invalid or duplicate block prerequisite {source} -> {target}")
        pairs.add(pair)
        predecessors[target].append(source)
        new_edges.append({**row, "edge_kind": "unidirectional", "is_retained": True})
    return new_edges, predecessors


def _reanchor_interfaces(interfaces, plans):
    positions = {
        code: step["step_index"]
        for plan in plans.values()
        for step in plan["steps"]
        for code in step["core_atoms"] + step["extension_atoms"]
    }
    for row in interfaces:
        row["target_step_index"] = positions[row["to_atom"]]


def _graft_edge_validator(atoms, edges, existing_codes, profile):
    outside_atoms = [atom for atom in atoms if atom['code'] not in existing_codes]
    outside_edges = [edge for edge in edges if not {edge['from_atom'], edge['to_atom']} <= existing_codes]
    # Canonical graph validation counts strong prerequisites across all blocks.
    canonical_profile = replace(profile, max_contrast_ratio=1.0)

    def validate(local_atoms, local_edges):
        return validate_edges([*outside_edges, *local_edges], [*outside_atoms, *local_atoms],
                              canonical_profile, strict_rules=True)

    return validate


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
    existing_tree_ir, new_corpus: SourceCorpus, *, ask_fn=None, embed_fn=None, requirements=None,
) -> GraftResult:
    """Attach matching evidence, then plan and generate only blocks with unmatched material."""
    original = load_and_validate_canonical_ir(existing_tree_ir)
    tree = original.to_dict()
    pending = _register_sources(tree["sources"], new_corpus, _cited_keys(tree['atoms']))
    if not pending:
        return _graft_result(original)

    atoms, blocks, edges = tree["atoms"], tree["blocks"], tree["atom_edges"]
    atoms_by_code = {atom["code"]: atom for atom in atoms}
    existing_blocks = {block["code"]: block for block in blocks}
    modules = {module["code"]: module for module in tree["modules"]}
    membership = {atom: block["code"] for block in blocks for atom in block["atom_codes"]}
    block_modules = {
        code: block.get("module_code", atoms_by_code[block["atom_codes"][0]]["module_code"])
        for code, block in existing_blocks.items()
    }
    profile = get_profile(tree["archetype"])
    call = ask_fn or _default_ask
    context = {"subject": tree["subject"], "requirements": requirements or {}, "profile": profile.as_dict()}
    added_evidence = 0
    unmatched = {}
    chunk_summaries = []
    for chunk, index, matched, peers in _alignment(atoms, pending, embed_fn):
        if matched:
            _attach_evidence(atoms[index], chunk)
            added_evidence += 1
            continue
        unmatched[chunk.cite_key] = chunk
        candidates = [atoms[peer] for peer in peers]
        chunk_summaries.append({
            "cite_key": chunk.cite_key, "source_title": chunk.source_title,
            "heading_path": chunk.heading_path, "summary": chunk.content[:600],
            "nearby_atoms": [
                {"code": atom["code"], "name": atom["name"], "module_code": atom["module_code"],
                 "block_code": membership[atom["code"]]}
                for atom in candidates
            ],
        })
    if not unmatched:
        return _graft_result(load_and_validate_canonical_ir(tree), added_evidence=added_evidence)

    reply = call("incremental_graft", {
        **context, "chunks": chunk_summaries, "modules": tree["modules"],
        "existing_blocks": [
            {"code": code, "short_title": block["short_title"], "core_question": block["core_question"],
             "module_code": block_modules[code]}
            for code, block in existing_blocks.items()
        ],
        "remaining_blocks": MAX_BLOCKS_HARD_CAP - len(blocks),
    }, "knowledge_tree_block")
    assignments, new_blocks = _place_chunks(reply, existing_blocks, modules, unmatched)
    new_edges, predecessors = _new_block_edges(reply["block_edges"], existing_blocks, new_blocks)
    by_code = {**existing_blocks, **new_blocks}
    block_edges = tree["block_edges"]
    block_edges.extend(new_edges)
    retained = {index for index, edge in enumerate(block_edges) if edge["is_retained"]}
    layers, _ = layers_for(list(by_code), block_edges, retained)
    plans, interfaces = tree["plans"], tree["interfaces"]
    next_order = max(atom["order"] for atom in atoms) + 1
    added_atoms = 0
    if tree["track"] == "canonical":
        profile = replace(profile, max_contrast_ratio=1.0)

    def call_internals(name, payload):
        return _call_with_transport_retry(call, name, payload)

    def predecessor_summary(code):
        block = by_code[code]
        return summarize_block(block, plans[code], [atoms_by_code[atom] for atom in block["atom_codes"]])

    for code in sorted((code for code in by_code if code in assignments), key=layers.__getitem__):
        block = by_code[code]
        if code in new_blocks:
            block["is_entry_block"] = not predecessors[code]
            block_modules[code] = block["module_code"]
            blocks.append(block)
        module = modules[block_modules[code]]
        existing_codes = set(block.get("atom_codes", []))
        local_edges = [edge for edge in edges if {edge["from_atom"], edge["to_atom"]} <= existing_codes]
        result = generate_block_internals(
            call_internals, context, {**block, "module_code": module["code"]}, module["path"],
            [predecessor_summary(parent) for parent in predecessors[code]],
            assignments[code], profile,
            existing_atoms=[atoms_by_code[atom] for atom in block.get("atom_codes", [])],
            existing_atom_edges=local_edges,
            validate_global_edges=_graft_edge_validator(atoms, edges, existing_codes, profile),
        )
        block["atom_codes"] = [atom["code"] for atom in result["atoms"]]
        for atom in result["atoms"]:
            if atom["code"] in existing_codes:
                continue
            atom["order"] = next_order
            next_order += 1
            atoms.append(atom)
            atoms_by_code[atom["code"]] = atom
            added_atoms += 1
            added_evidence += len(atom["evidence_chunk_keys"])
        edges.extend(
            edge for edge in result["atom_edges"]
            if not {edge["from_atom"], edge["to_atom"]} <= existing_codes
        )
        plans[code] = result["plan"]
        interfaces.extend(result["interfaces"])
    _reanchor_interfaces(interfaces, plans)
    result = load_and_validate_canonical_ir(tree)
    before = {block["code"]: block for block in original.blocks}
    modified = {
        block["code"] for block in result.blocks
        if block["code"] in before and block != before[block["code"]]
    }
    modified.update(edge["from_block"] for edge in new_edges if edge["from_block"] in existing_blocks)
    return _graft_result(
        result, added_evidence=added_evidence, added_atoms=added_atoms,
        added_blocks=new_blocks, adjusted_blocks=modified,
    )
