"""Plan knowledge blocks and their prerequisite graph before generating atoms."""

from collections import Counter, defaultdict
import logging

from jsonschema import ValidationError

from ai_assistant.services.ulr_structured import StructuredProviderFailure
from ai_engine.service import AICallError
from ai_engine.transport import current_provider_scope

from .canonical_ir import normalize_modules, validate_graph_storage
from .draft_compiler import normalize_draft
from .exceptions import AIResponseError, InvariantViolationError, PipelineRepairExhaustedError
from .graph_math import reduce_and_layer_block_graph
from .scale import MAX_BLOCKS_HARD_CAP


logger = logging.getLogger(__name__)


def _source_nodes(corpus):
    nodes = {}
    for document in corpus.documents:
        toc = {}
        fallback_refs = {}

        def visit(children, path):
            for row in children:
                heading_path = (*path, row["title"])
                node_id = str(row["node_id"])
                toc[node_id] = (heading_path, row.get("summary", ""))
                visit(row.get("children") or [], heading_path)

        visit(document.toc_tree, ())
        toc_by_path = {path: node for node, (path, _) in toc.items()}
        for chunk in document.chunks:
            path = tuple(chunk.heading_path)
            summary = ""
            node_id = chunk.section_node_id if chunk.section_node_id in toc else toc_by_path.get(path)
            if node_id in toc:
                ref = f"{document.alias}#N:{node_id}"
                path, summary = toc[node_id]
            elif path:
                ref = fallback_refs.setdefault(path, chunk.cite_key)
            else:
                ref = chunk.cite_key
            node = nodes.setdefault(ref, {
                "source_node_ref": ref,
                "source_id": document.source_id,
                "title": path[-1] if path else chunk.locator_label,
                "heading_path": list(path),
                "summary": (summary or chunk.content)[:200],
                "cite_keys": [],
            })
            node["cite_keys"].append(chunk.cite_key)
    return nodes


def _request_with_repair(call, name, payload, validate, previous_key, *, fallback_call=None):
    repair = {}
    last_error = None
    attempts = 3 if fallback_call is not None else 2
    for attempt in range(attempts):
        reply = None
        request = {**payload, **repair}
        if name == "plan_source_blocks":
            from .prompts import fit_request_text

            request = fit_request_text(name, request, "knowledge_tree_decompose", "source_nodes", "summary")
        try:
            reply = call(name, request) if attempt < 2 else fallback_call(name, request, last_error)
            return validate(reply)
        except (AICallError, StructuredProviderFailure) as error:
            if attempt < 2:
                raise
            raise PipelineRepairExhaustedError(f"{name}: fallback request failed: {error}") from error
        except (AIResponseError, InvariantViolationError, ValidationError) as error:
            if attempt + 1 == attempts:
                raise PipelineRepairExhaustedError(f"{name}: {error}") from error
            last_error = error
            if isinstance(error, ValidationError):
                detail = {"path": error.json_path, "rule": error.validator, "message": error.message}
            else:
                detail = {"path": "$", "rule": getattr(error, "error_category", "invariant"), "message": str(error)}
            issues = getattr(error, "issues", ()) or [detail]
            repair["validation_errors"] = issues
            if (previous := reply if reply is not None else getattr(error, "parsed_payload", None)) is not None:
                repair[previous_key] = previous
            if name == "interblock_review":
                logger.warning("interblock_review draft rejected attempt=%d/%d validation_errors=%s",
                               attempt + 1, attempts, issues)


def _validate_plan(reply, budget, nodes, corpus, *, name, context):
    reply = normalize_draft(name, reply, context)
    modules = normalize_modules(reply["modules"])
    if any(len(module["path"]) > 500 for module in modules):
        raise InvariantViolationError("normalized module paths must be at most 500 characters")
    blocks = [{"source_node_refs": [], **block} for block in reply["blocks"]]
    root_count = sum(not module["parent_code"] for module in modules)
    max_blocks = min(budget["max_blocks"], MAX_BLOCKS_HARD_CAP)
    if not budget["min_blocks"] <= len(blocks) <= max_blocks:
        raise InvariantViolationError(
            f"knowledge block count {len(blocks)} must be in [{budget['min_blocks']}, {max_blocks}]"
        )
    if not budget["min_top_level_modules"] <= root_count <= budget["max_top_level_modules"]:
        raise InvariantViolationError(
            f"top-level module count {root_count} must be in "
            f"[{budget['min_top_level_modules']}, {budget['max_top_level_modules']}]"
        )

    parents = {module["parent_code"] for module in modules}
    leaves = {module["code"] for module in modules if module["code"] not in parents}
    block_codes = set()
    block_modules = set()
    assigned_refs = defaultdict(list)
    for block in blocks:
        code = block["code"]
        if not code or code != code.strip() or len(code) > 30 or code in block_codes:
            raise InvariantViolationError(f"invalid or duplicate knowledge block code {code!r}")
        block_codes.add(code)
        module_code = block["module_code"]
        if module_code not in leaves:
            raise InvariantViolationError(f"{code}: must belong to a known leaf module, got {module_code!r}")
        block_modules.add(module_code)
        for field in ("short_title", "core_question"):
            if not block[field].strip():
                raise InvariantViolationError(f"{code}: {field} must contain text")
        refs = block["source_node_refs"]
        if nodes and not refs:
            raise InvariantViolationError(f"{code}: grounded block must claim at least one source node")
        unknown = set(refs) - nodes.keys()
        if unknown:
            raise InvariantViolationError(f"{code}: unknown source_node_refs {sorted(unknown)}")
        assigned_refs[module_code].extend(refs)

    if missing_leaves := leaves - block_modules:
        raise InvariantViolationError(f"leaf modules have no planned blocks: {sorted(missing_leaves)}")
    if nodes:
        assignments = Counter(ref for refs in assigned_refs.values() for ref in refs)
        missing = nodes.keys() - assignments.keys()
        duplicates = sorted(ref for ref, count in assignments.items() if count > 1)
        if missing or duplicates:
            raise InvariantViolationError(
                f"blocks must partition source_node_refs exactly once; missing={sorted(missing)}, duplicates={duplicates}"
            )
        for module in modules:
            module["source_node_refs"] = assigned_refs[module["code"]]

    result = [
        {
            **block,
            "order": index,
            "chunk_keys": [key for ref in block["source_node_refs"] for key in nodes[ref]["cite_keys"]],
        }
        for index, block in enumerate(blocks)
    ]
    if Counter(key for block in result for key in block["chunk_keys"]) != Counter(corpus.chunk_index_map.keys()):
        raise InvariantViolationError("blocks must partition all source chunk keys exactly once")
    validate_graph_storage({"modules": modules, "blocks": result, "block_edges": []})
    return modules, result


def _review_block_graph(call, context, modules, blocks, profile, *, fallback_call=None):
    def validate(reply):
        entries = reply["entry_blocks"]
        known_codes = {block["code"] for block in blocks}
        if not entries or len(entries) != len(set(entries)) or set(entries) - known_codes:
            raise InvariantViolationError("entry_blocks must be unique, known knowledge block codes")
        entries = set(entries)
        reviewed = [{**block, "is_entry_block": block["code"] in entries} for block in blocks]
        graph = reduce_and_layer_block_graph(
            reviewed, reply["edges"], profile.edge_cap, profile.allow_bidirectional_contraction,
            deadline=current_provider_scope()[0],
        )
        validate_graph_storage({"modules": modules, "blocks": reviewed, "block_edges": graph["edges"]})
        return reviewed, graph

    if len(blocks) == 1:
        return validate({"entry_blocks": [blocks[0]["code"]], "edges": []})
    return _request_with_repair(
        call,
        "interblock_review",
        {
            **context,
            "modules": [{key: value for key, value in module.items() if key != "source_node_refs"} for module in modules],
            "blocks": [
                {key: value for key, value in block.items() if key not in ("source_node_refs", "chunk_keys")}
                for block in blocks
            ],
        },
        validate,
        "previous_graph",
        fallback_call=fallback_call,
    )


def plan_block_graph(call, context, corpus, track, profile, *, fallback_call=None):
    nodes = _source_nodes(corpus) if track != "ungrounded" else {}
    budget = context["scale_budget"]
    payload = context
    name = "plan_blocks"
    if nodes:
        # A grounded block needs its own source material. A short corpus can have fewer nodes than the preset minimum.
        budget = {
            **budget,
            "min_top_level_modules": min(budget["min_top_level_modules"], len(nodes)),
            "min_blocks": min(budget["min_blocks"], len(nodes)),
        }
        name = "plan_source_blocks"
        payload = {
            **context,
            "scale_budget": budget,
            "sources": [
                {"source_id": doc.source_id, "alias": doc.alias, "title": doc.title,
                 "source_type": doc.source_type, "summary": doc.summary[:200]}
                for doc in corpus.documents if doc.chunks
            ],
            "source_nodes": [
                {key: value for key, value in node.items() if key != "cite_keys"}
                for node in nodes.values()
            ],
        }

    modules, blocks = _request_with_repair(
        call, name, payload, lambda reply: _validate_plan(reply, budget, nodes, corpus, name=name, context=payload),
        "previous_plan", fallback_call=fallback_call,
    )
    blocks, graph = _review_block_graph(call, context, modules, blocks, profile, fallback_call=fallback_call)
    for block in blocks:
        code = block["code"]
        block["layer"] = graph["layers"][code]
        block["contraction_group"] = graph["contraction_groups"][code]
        block["node_shape"] = graph["node_shapes"][code]
    return {
        "modules": modules,
        "blocks": blocks,
        "block_edges": graph["edges"],
        "entry_blocks": graph["entry_blocks"],
        "generation_order": graph["topological_order"],
    }
