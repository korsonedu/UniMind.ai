"""Provider calls, transport retries and model escalation for knowledge builds."""

import logging
from random import uniform
from time import monotonic, sleep

from ai_engine.config import get_model_for_task
from ai_engine.observability import MODEL_TIMEOUT_CATEGORIES, log_ai_operation
from ai_engine.transport import MAX_PROVIDER_RETRY_WAIT_SECONDS, current_provider_scope

from .exceptions import WorkerTimeWindowExceeded


PROMPT_OPERATIONS = {
    "streaming_seed": "knowledge_tree_dispatch",
    "streaming_entry": "knowledge_tree_dispatch",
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

    attempts = 2 if name in ("incremental_graft", "adjust_streaming_graph") else 1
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
    # Check provider ownership while waiting for a retry.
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


def _error_detail(error, field, default=None):
    while error is not None:
        if (value := getattr(error, field, None)) is not None:
            return value
        error = error.__cause__
    return default


def make_fallback_caller(fallback_model):
    """Return the block model escalation callback when a fallback is configured."""
    if not fallback_model:
        return None

    def escalate(name, payload, error):
        operation = PROMPT_OPERATIONS[name]
        reason = _error_detail(error, 'error_category', 'validation_failed')
        block_code = payload['block']['code']
        started = monotonic()
        _check_scope()
        succeeded = False
        try:
            result = _default_ask(name, payload, operation, model_override=fallback_model)
            _check_scope()
            succeeded = True
            return result
        finally:
            log_ai_operation(
                'knowledge_tree.model_escalation', succeeded, (monotonic() - started) * 1000, reason,
                metadata={
                    'escalated': True, 'tool': name, 'block_code': block_code,
                    'from_model': get_model_for_task(operation)['model'],
                    'to_model': fallback_model, 'reason': reason,
                    'request_id': _error_detail(error, 'request_id'),
                },
            )

    return escalate
