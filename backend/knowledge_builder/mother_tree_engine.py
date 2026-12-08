"""Plan the block graph first, then build its internals for publication as IR v1."""

from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from copy import deepcopy
from dataclasses import asdict
from functools import partial
import hashlib
import json
import logging
from random import uniform
from threading import Event
from time import monotonic, sleep

from django.conf import settings
from django.db import connections

from ai_engine.observability import MODEL_TIMEOUT_CATEGORIES, runtime_observation
from ai_engine.transport import MAX_PROVIDER_RETRY_WAIT_SECONDS, current_provider_scope, provider_scope

from .archetypes import get_profile
from .block_internals import generate_block_internals, summarize_block
from .block_planning import plan_block_graph
from .canonical_ir import (
    IR_VERSION, MotherTreeResult, load_and_validate_canonical_ir, validate_checkpoint_block,
    validate_graph_storage, validate_result_storage,
)
from .exceptions import InvariantViolationError, StaleBuildAttempt, WorkerTimeWindowExceeded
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
    "repair_block_interfaces": "knowledge_tree_block",
    "repair_block_edges": "knowledge_tree_block",
    "block_atoms_and_edges": "knowledge_tree_block",
    "block_plan_and_interfaces": "knowledge_tree_block",
}
RETRYABLE_STATUS = frozenset({408, 409, 425, 429})
RETRYABLE_CATEGORIES = MODEL_TIMEOUT_CATEGORIES | {"network", "network_error"}
TRANSPORT_ATTEMPTS = 3
logger = logging.getLogger(__name__)


def _default_ask(name, payload, operation, *, model_override=None):
    from .prompts import ask

    attempts = 2 if name in {"archetype_classify", "incremental_graft"} else 1
    return ask(name, payload, operation, max_attempts=attempts, model_override=model_override)


def _check_scope():
    deadline, check_active = current_provider_scope()
    if check_active is not None:
        check_active()
    if deadline is not None and monotonic() >= deadline:
        raise WorkerTimeWindowExceeded("worker time window exhausted")


def _transient_error(exc):
    while exc is not None:
        status = getattr(exc, "upstream_status", 0) or 0
        category = getattr(exc, "error_category", "")
        if (status in RETRYABLE_STATUS or 500 <= status <= 599
                or not status and category in RETRYABLE_CATEGORIES):
            return exc
        if status or category == "circuit_open":
            break
        exc = exc.__cause__
    return None


def _wait_for_retry(delay):
    deadline, check_active = current_provider_scope()
    if deadline is not None and (delay > MAX_PROVIDER_RETRY_WAIT_SECONDS or delay >= deadline - monotonic()):
        raise WorkerTimeWindowExceeded("transport retry exceeds the worker's wait budget", retry_delay=delay)
    # Check provider ownership and sibling cancellation while waiting.
    while check_active is not None and delay > .25:
        _check_scope()
        sleep(.25)
        delay -= .25
    _check_scope()
    sleep(delay)


def _call_with_transport_retry(ask, name, payload, *, model_override=None):
    operation = PROMPT_OPERATIONS[name]
    overrides = {"model_override": model_override} if model_override is not None else {}
    for attempt in range(TRANSPORT_ATTEMPTS):
        _check_scope()
        try:
            result = ask(name, payload, operation, **overrides)
        except Exception as exc:
            failure = _transient_error(exc)
            if attempt == TRANSPORT_ATTEMPTS - 1 or failure is None:
                raise
            delay = max(getattr(failure, "retry_after", None) or 0, .25 * 2 ** attempt * uniform(.5, 1.5))
            if current_provider_scope()[0] is None:
                from ai_engine.config import get_timeout_policy

                timeout = get_timeout_policy(operation, streaming=True, structured=True).attempt_hard_timeout
                if delay > MAX_PROVIDER_RETRY_WAIT_SECONDS or delay >= timeout:
                    raise
            logger.info("Retrying knowledge builder request operation=%s tool=%s request_id=%s delay=%.3f reason=%s",
                        operation, name, getattr(failure, "request_id", None), delay,
                        getattr(failure, "error_category", ""))
            _wait_for_retry(delay)
        else:
            _check_scope()
            return result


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


def _run_blocks(order, incoming, internals, generate, complete, reserve, concurrency):
    if concurrency == 1:
        for code in order:
            if code not in internals:
                _check_scope()
                attempt = reserve(code)
                complete(code, attempt, generate(code, attempt))
        return

    cancelled = Event()
    deadline, _ = current_provider_scope()

    def check_siblings():
        if cancelled.is_set():
            raise StaleBuildAttempt("another block stopped this build run")

    def worker(code, attempt):
        try:
            with provider_scope(deadline=deadline, check_active=check_siblings):
                return generate(code, attempt)
        finally:
            connections.close_all()

    positions = {code: i for i, code in enumerate(order)}
    pending = [code for code in order if code not in internals]
    active = {}
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="knowledge-block") as pool:
        try:
            while pending or active:
                _check_scope()
                ready = [code for code in pending if all(source in internals for source in incoming.get(code, ()))]
                for code in ready[:concurrency - len(active)]:
                    attempt = reserve(code)
                    pending.remove(code)
                    future = pool.submit(copy_context().run, worker, code, attempt)
                    active[future] = (code, attempt)
                if not active:
                    raise InvariantViolationError("no block can satisfy its generation prerequisites")
                finished, _ = wait(active, timeout=.25, return_when=FIRST_COMPLETED)
                failure = None
                for future in sorted(finished, key=lambda item: positions[active[item][0]]):
                    code, attempt = active.pop(future)
                    try:
                        complete(code, attempt, future.result())
                    except Exception as exc:
                        if failure is None:
                            failure = exc
                if failure is not None:
                    raise failure
        finally:
            cancelled.set()
            for future in active:
                future.cancel()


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
    on_block_start=None, on_block_complete=None, block_concurrency=None, fallback_model=None,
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
    if block_concurrency is None:
        block_concurrency = getattr(settings, "KNOWLEDGE_TREE_BLOCK_CONCURRENCY", 2) if ask_fn is None else 1
    if type(block_concurrency) is not int or block_concurrency < 1:
        raise ValueError("block_concurrency must be a positive integer")
    if on_block is not None:
        if on_block_start is not None or on_block_complete is not None:
            raise ValueError("use on_block or the separate block checkpoint callbacks")
        block_concurrency = 1
    if (on_block_start is None) != (on_block_complete is None):
        raise ValueError("block checkpoint callbacks must be supplied together")
    if fallback_model is None and ask_fn is None:
        from ai_engine.config import knowledge_tree_fallback_model

        fallback_model = knowledge_tree_fallback_model()

    def call(name, payload):
        return _call_with_transport_retry(ask, name, payload)

    def escalate(name, payload, error):
        from ai_engine.config import get_model_for_task
        from ai_engine.observability import log_ai_operation

        operation = PROMPT_OPERATIONS[name]
        detail = error
        while detail.__cause__ is not None and not getattr(detail, "error_category", None):
            detail = detail.__cause__
        reason = getattr(detail, "error_category", "validation_failed")
        started = monotonic()
        _check_scope()
        succeeded = False
        try:
            result = ask(name, payload, operation, model_override=fallback_model)
            _check_scope()
            succeeded = True
            return result
        finally:
            block = {"block_code": payload["block"]["code"]} if "block" in payload else {}
            log_ai_operation("knowledge_tree.model_escalation", succeeded, (monotonic() - started) * 1000,
                             reason, metadata={"escalated": True, "tool": name, **block,
                                               "from_model": get_model_for_task(operation)["model"],
                                               "to_model": fallback_model, "reason": reason,
                                               "request_id": getattr(detail, "request_id", None)})

    fallback_call = escalate if fallback_model else None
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
    if "blocks_and_graph" in stages:
        try:
            validate_graph_storage(stages["blocks_and_graph"])
        except InvariantViolationError:
            for name in STAGE_NAMES[1:]:
                stages.pop(name, None)
    if "blocks_and_graph" not in stages:
        graph = plan_block_graph(call, context, corpus, track, profile, fallback_call=fallback_call)
        validate_graph_storage(graph)
        stages["blocks_and_graph"] = graph
        save()
    graph = stages["blocks_and_graph"]

    stage("block_internals")
    internals = stages.setdefault("block_internals", {})
    incoming = _predecessors(graph)
    block_by_code = {block["code"]: block for block in graph["blocks"]}
    modules = {module["code"]: module for module in graph["modules"]}
    chunk_index = corpus.chunk_index_map
    order = graph["generation_order"]

    def block_context(code):
        block = block_by_code[code]
        prerequisites = [
            summarize_block(block_by_code[source], internals[source]["plan"], internals[source]["atoms"])
            for source in incoming.get(code, ())
        ]
        return {
            "block": block, "module": modules[block["module_code"]], "predecessors": prerequisites,
            "chunks": [chunk_index[key] for key in block["chunk_keys"]], "profile": profile,
        }

    removed = set(internals) - set(order)
    for code in order:
        if code not in internals:
            continue
        if any(source in removed or source not in internals for source in incoming.get(code, ())):
            removed.add(code)
            continue
        try:
            validate_checkpoint_block(internals[code], **block_context(code))
        except InvariantViolationError as exc:
            logger.warning("Invalid knowledge builder checkpoint block_code=%s error=%s", code, exc)
            removed.add(code)
    if removed:
        for code in removed:
            del internals[code]
        stages.pop("publication", None)
        save()
    elif "publication" in stages and len(internals) != len(order):
        stages.pop("publication")
        save()

    def reserve(code):
        return on_block_start(fingerprint, code) if on_block_start is not None else None

    def generate(code, attempt):
        inputs = block_context(code)
        check = partial(validate_checkpoint_block, **inputs)

        def build_block():
            generated = generate_block_internals(
                call, context, inputs["block"], inputs["module"]["path"], inputs["predecessors"],
                inputs["chunks"], profile, validate_checkpoint=check,
                fallback_call=fallback_call,
            )
            check(generated)
            _check_scope()
            return generated

        if on_block is not None:
            return on_block(fingerprint, code, build_block)
        observation = {**runtime_observation.get(), "block_code": code}
        if attempt is not None:
            observation["block_attempt_id"] = attempt
        token = runtime_observation.set(observation)
        try:
            return build_block()
        finally:
            runtime_observation.reset(token)

    def complete(code, attempt, generated):
        if on_block_complete is not None:
            on_block_complete(fingerprint, code, attempt, generated)
        internals[code] = generated
        if on_block is None and on_block_complete is None:
            save()

    _run_blocks(order, incoming, internals, generate, complete, reserve, block_concurrency)

    stage("publication")
    result = load_and_validate_canonical_ir(_assemble(context, graph, internals, corpus))
    validate_result_storage(result)
    publication = result.to_dict()
    if stages.get("publication") != publication:
        stages["publication"] = publication
        save()
    return result
