"""Plan the block graph first, then build its internals for publication as IR v1."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict
from functools import partial
import hashlib
import json

from .archetypes import get_profile
from .block_internals import generate_block_internals, summarize_block
from .block_planning import plan_block_graph
from .canonical_ir import IR_VERSION, MotherTreeResult, load_and_validate_canonical_ir
from .exceptions import InvariantViolationError
from .scale import derive_scale_budget
from .source_corpus import SourceCorpus, select_build_track


CHECKPOINT_KEY = "mother_tree_v1"
CHECKPOINT_REVISION = "block_first_v1"
STAGE_NAMES = ("dispatch", "blocks_and_graph", "block_internals", "publication")
PROMPT_OPERATIONS = {
    "archetype_classify": "knowledge_tree_dispatch",
    "plan_blocks": "knowledge_tree_decompose",
    "plan_source_blocks": "knowledge_tree_decompose",
    "interblock_review": "knowledge_tree_edges",
    "block_internals": "knowledge_tree_block",
    "grounded_block_internals": "knowledge_tree_block",
    "block_evidence_window": "knowledge_tree_block",
}


def _default_ask(name, payload, operation):
    from .prompts import ask

    attempts = 2 if name in {"archetype_classify", "incremental_graft"} else 1
    return ask(name, payload, operation, max_attempts=attempts)


def _predecessors(graph):
    positions = {code: index for index, code in enumerate(graph["generation_order"])}
    incoming = defaultdict(list)
    for edge in graph["block_edges"]:
        if not edge["is_retained"]:
            continue
        source, target = edge["from_block"], edge["to_block"]
        if positions[source] > positions[target]:
            if edge["edge_kind"] != "bidirectional":
                raise InvariantViolationError(f"{source} must precede {target} in block generation order")
            source, target = target, source
        incoming[target].append(source)
    return {code: sorted(sources, key=positions.__getitem__) for code, sources in incoming.items()}


def _assemble(context, graph, internals, corpus):
    blocks = []
    atoms, atom_edges, interfaces = [], [], []
    plans = {}
    for block in graph["blocks"]:
        code = block["code"]
        generated = internals[code]
        block_atoms = generated["atoms"]
        blocks.append({
            **{key: value for key, value in block.items() if key not in ("source_node_refs", "chunk_keys")},
            "atom_codes": [row["code"] for row in block_atoms],
        })
        atoms.extend(block_atoms)
        atom_edges.extend(generated["atom_edges"])
        interfaces.extend(generated["interfaces"])
        plans[code] = generated["plan"]
    return {
        "version": IR_VERSION,
        "subject": context["subject"],
        "track": context["track"],
        "archetype": context["profile"]["archetype"],
        "modules": graph["modules"],
        "atoms": atoms,
        "atom_edges": atom_edges,
        "blocks": blocks,
        "block_edges": graph["block_edges"],
        "plans": plans,
        "interfaces": interfaces,
        "sources": [document.to_ref_dict() for document in corpus.documents if document.chunks],
    }


def run_mother_tree_pipeline(
    *, subject, corpus=None, requirements=None, archetype="auto", requested_track="auto",
    ask_fn=None, checkpoint_store=None, on_stage=None, on_block=None,
) -> MotherTreeResult:
    """Build a portable mother tree with a durable checkpoint after every completed block."""
    if not isinstance(subject, str) or not subject.strip() or len(subject.strip()) > 200:
        raise InvariantViolationError("subject must contain 1..200 characters")
    if requirements is not None and not isinstance(requirements, dict):
        raise InvariantViolationError("requirements must be an object")
    corpus = SourceCorpus() if corpus is None else corpus
    requirements = requirements or {}
    track = select_build_track(corpus, requested_track)
    context = {
        "subject": subject.strip(),
        "requirements": requirements,
        "track": track,
        "scale_budget": derive_scale_budget(requirements),
    }
    ask = _default_ask if ask_fn is None else ask_fn

    def call(name, payload):
        return ask(name, payload, PROMPT_OPERATIONS[name])

    stages = {}
    fingerprint = None
    if checkpoint_store is not None:
        encoded = json.dumps(
            {**context, "revision": CHECKPOINT_REVISION, "archetype": archetype, "corpus": asdict(corpus)},
            sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        saved = checkpoint_store.get(CHECKPOINT_KEY, {})
        if saved.get("fingerprint") == fingerprint:
            stages = deepcopy(saved["stages"])

    def save():
        if checkpoint_store is not None:
            checkpoint_store[CHECKPOINT_KEY] = {"fingerprint": fingerprint, "stages": deepcopy(stages)}

    def stage(name):
        if on_stage is not None:
            on_stage(name)

    stage("dispatch")
    if "dispatch" not in stages:
        chosen = call("archetype_classify", context)["archetype"] if archetype == "auto" else archetype
        stages["dispatch"] = {"archetype": get_profile(chosen).archetype}
        save()
    profile = get_profile(stages["dispatch"]["archetype"])
    context["profile"] = profile.as_dict()

    stage("blocks_and_graph")
    if "blocks_and_graph" not in stages:
        stages["blocks_and_graph"] = plan_block_graph(call, context, corpus, track, profile)
        save()
    graph = stages["blocks_and_graph"]

    stage("block_internals")
    internals = stages.setdefault("block_internals", {})
    incoming = _predecessors(graph)
    block_by_code = {block["code"]: block for block in graph["blocks"]}
    module_paths = {module["code"]: module["path"] for module in graph["modules"]}
    chunk_index = corpus.chunk_index_map
    for code in graph["generation_order"]:
        if code in internals:
            continue
        block = block_by_code[code]
        prerequisites = [
            summarize_block(block_by_code[source], internals[source]["plan"], internals[source]["atoms"])
            for source in incoming.get(code, ())
        ]
        generate = partial(
            generate_block_internals,
            call, context, block, module_paths[block["module_code"]],
            prerequisites, [chunk_index[key] for key in block["chunk_keys"]], profile,
        )
        if on_block is None:
            internals[code] = generate()
            save()
        else:
            internals[code] = on_block(fingerprint, code, generate)

    stage("publication")
    if "publication" in stages:
        return load_and_validate_canonical_ir(stages["publication"])
    result = load_and_validate_canonical_ir(_assemble(context, graph, internals, corpus))
    stages["publication"] = result.to_dict()
    save()
    return result
