"""Run the fixed diagnosis benchmark and publish verified evaluation artifacts."""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import asdict, fields
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from threading import Condition
from time import monotonic

from datasets import DATASET_SHA256, SEED, load_chinese, load_eedi
from engine import Engine
from provider import CHAT_MODEL, RERANK_MODEL, Provider, ProviderError
from reporting import build_summary, check_dev_gate, write_bad_cases
from retrieval import Retriever


HERE = Path(__file__).resolve().parent
DEFAULT_ENV = Path(__file__).resolve().parents[3] / "backend" / ".env"
ENGINE_FILES = (
    "contracts.py", "datasets.py", "engine.py", "llm_layers.py",
    "provider.py", "retrieval.py",
)
CHECKPOINT_SCHEMA_VERSION = 1
CHINESE_DERIVATIONS = {
    "gen_order_of_operations": "(1/2 + 1/3) × 3 = (5/6) × 3 = 5/2",
    "gen_fraction_add_denom": "1/3 × 3 = 1 = 1/1；(1 + 1)/(2 + 1) = 2/3",
}
MAX_CONSECUTIVE_FAILURES = 3
CHAT_INTERVAL = 0.45
CHAT_RATE_LIMIT_COOLDOWN = 3.0


class _PacedProvider:
    """Space DeepSeek chat starts across workers while requests remain concurrent."""

    def __init__(self, provider, interval):
        self._provider = provider
        self._interval = interval
        self._condition = Condition()
        self._next_start = 0.0

    def _wait_for_start(self):
        with self._condition:
            while True:
                now = monotonic()
                delay = self._next_start - now
                if delay <= 0:
                    self._next_start = now + self._interval
                    return
                self._condition.wait(delay)

    def _cool_down(self, metadata, retry_after=None):
        status = metadata.get("status_code")
        failures = metadata.get("transport_failures", ())
        if status != 429 and not any(attempt.get("status_code") == 429 for attempt in failures):
            return
        cooldown = max(CHAT_RATE_LIMIT_COOLDOWN, retry_after or 0.0)
        with self._condition:
            self._next_start = max(self._next_start, monotonic() + cooldown)

    def chat(self, messages):
        queued_at = monotonic()
        self._wait_for_start()
        queue_seconds = monotonic() - queued_at
        try:
            raw, metadata = self._provider.chat(messages)
        except ProviderError as error:
            self._cool_down(error.metadata, error.retry_after)
            error.metadata["pacing_wait_seconds"] = queue_seconds
            raise
        self._cool_down(metadata)
        return raw, {**metadata, "pacing_wait_seconds": queue_seconds}

    def rerank(self, query, documents, top_n):
        return self._provider.rerank(query, documents, top_n)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _sha(value):
    return sha256(_json(value).encode("utf-8")).hexdigest()


def _file_hashes(names):
    return {name: sha256((HERE / name).read_bytes()).hexdigest() for name in names}


@contextmanager
def _lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "run.lock").open("a") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"Another evaluation owns {directory}") from None
        yield


@contextmanager
def _atomic_target(path):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    os.close(fd)
    temporary = Path(name)
    try:
        yield temporary
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_json(path, payload):
    with _atomic_target(path) as temporary:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )


def _write_rows(path, rows):
    with _atomic_target(path) as temporary:
        with temporary.open("w", encoding="utf-8") as stream:
            for row in rows:
                stream.write(_json(row) + "\n")


def _append(path, row):
    data = (_json(row) + "\n").encode("utf-8")
    with path.open("ab") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _journal_entries(path):
    if not path.exists():
        return
    with path.open("r+b") as stream:
        while True:
            offset = stream.tell()
            line = stream.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                # An interrupted append can leave one unterminated tail. Earlier rows are durable.
                stream.seek(offset)
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
                break
            yield json.loads(line)


def _read_journal(path):
    rows = {}
    for row in _journal_entries(path):
        key = row["key"]
        if key in rows:
            raise ValueError(f"Duplicate checkpoint key {key!r} in {path}")
        rows[key] = row
    return rows


def _input_payload(item, catalog_reference):
    payload = {field.name: getattr(item, field.name) for field in fields(item) if field.name != "catalog"}
    payload["catalog"] = catalog_reference
    return payload


def _case_info(case, catalog_reference):
    return {
        "key": case.key,
        "question_id": case.question_id,
        "option": case.option,
        "gold_id": case.gold_id,
        "input": _input_payload(case.item, catalog_reference),
    }


def _checkpoint(output, directory, dataset, catalog, cases, dev):
    catalog_data = [asdict(entry) for entry in catalog]
    catalog_hash = _sha(catalog_data)
    catalog_file = output / "catalogs" / f"{catalog_hash}.json"
    catalog_file.parent.mkdir(parents=True, exist_ok=True)
    if catalog_file.exists():
        stored = json.loads(catalog_file.read_text(encoding="utf-8"))
        if _sha(stored) != catalog_hash:
            raise ValueError(f"Catalog snapshot no longer matches {catalog_file.name}")
    else:
        _write_json(catalog_file, catalog_data)
    catalog_reference = {
        "path_from_output_root": catalog_file.relative_to(output).as_posix(),
        "sha256": catalog_hash,
        "entries": len(catalog),
        "hash_format": "UTF-8 JSON, ensure_ascii=false, sorted object keys",
    }
    details = {case.key: _case_info(case, catalog_reference) for case in cases}
    if len(details) != len(cases):
        raise ValueError("Duplicate case keys")
    identity = {
        "checkpoint_schema_version": CHECKPOINT_SCHEMA_VERSION,
        "dataset": dataset,
        "catalog": catalog_reference,
        "cases_sha256": _sha(list(details.values())),
        "dev_keys_sha256": _sha([case.key for case in dev]),
        "code_sha256": _file_hashes(ENGINE_FILES),
    }
    if dataset == "eedi":
        identity["dataset_sha256"] = DATASET_SHA256
        identity["split_seed"] = SEED
    manifest = {"fingerprint": _sha(identity), **identity}
    manifest_file = directory / "manifest.json"
    if manifest_file.exists():
        if json.loads(manifest_file.read_text(encoding="utf-8")) != manifest:
            raise ValueError(f"Checkpoint fingerprint differs in {directory}. Use a new output directory.")
    else:
        _write_json(manifest_file, manifest)
    return details, manifest


def _rank(ids, gold_id):
    return ids.index(gold_id) + 1 if gold_id in ids else None


def _evaluate(engine, case, details, ids):
    result = asdict(engine.diagnose(case.item))
    ranked = result["ranked_ids"]
    if (
        len(ranked) != min(25, len(ids))
        or len(set(ranked)) != len(ranked)
        or not set(ranked) <= ids
        or result["top1_id"] != ranked[0]
    ):
        raise ValueError(f"Invalid final rankings for {case.key}")
    traces = result["stage_traces"]
    return {
        **details,
        "result": result,
        "gold_ranks": {
            "l2": _rank(traces["l2"]["ids"], case.gold_id),
            "l3": _rank(traces["l3"]["ids"], case.gold_id),
            "l4": _rank(ranked, case.gold_id),
        },
    }


def _error_details(error):
    details = {"type": type(error).__name__, "message": str(error)}
    stage_traces = getattr(error, "stage_traces", None)
    trace = getattr(error, "trace", None)
    if stage_traces is not None:
        details["stage_traces"] = stage_traces
    elif trace is not None:
        details["trace"] = trace
    if isinstance(error, ProviderError):
        details["provider"] = error.metadata
    return details


def _log(phase, **details):
    print(_json({"phase": phase, **details}), flush=True)


def _fill(phase, cases, details, rows, catalog, provider, retriever, directory, workers):
    pending = iter(case for case in cases if case.key not in rows)
    trace_path = directory / "traces.jsonl"
    error_path = directory / "errors.jsonl"
    engine = Engine(provider, retriever, catalog)
    ids = {entry.id for entry in catalog}
    target_keys = {case.key for case in cases}
    completed = len(target_keys & rows.keys())
    failures = 0
    consecutive_failures = 0
    stop = False

    with ThreadPoolExecutor(max_workers=workers) as pool:
        active = {}

        def submit_next():
            case = next(pending, None)
            if case is not None:
                future = pool.submit(_evaluate, engine, case, details[case.key], ids)
                active[future] = case

        for _ in range(workers):
            submit_next()

        while active:
            finished, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in finished:
                case = active.pop(future)
                try:
                    row = future.result()
                except Exception as error:
                    failures += 1
                    consecutive_failures += 1
                    _append(error_path, {**details[case.key], "error": _error_details(error)})
                    _log(phase, event="case_error", key=case.key, error=str(error))
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        stop = True
                else:
                    _append(trace_path, row)
                    rows[case.key] = row
                    completed += 1
                    consecutive_failures = 0
                    if completed % 10 == 0 or completed == len(cases):
                        _log(phase, event="progress", completed=completed, expected=len(cases), failures=failures)
            if not stop:
                for _ in finished:
                    submit_next()

    return [rows[case.key] for case in cases if case.key in rows]


def _pairs(cases):
    groups = defaultdict(list)
    for case in cases:
        groups[case.question_id].append(case)
    return sum(left.gold_id != right.gold_id for group in groups.values() for left, right in combinations(group, 2))


def _provider_evidence(path):
    if not path.is_file():
        return {"available": False, "reasoning_verified": False, "rerank_verified": False}
    evidence = json.loads(path.read_text(encoding="utf-8"))
    chat = evidence.get("chat", {})
    params = chat.get("request_options", {})
    rerank = evidence.get("rerank", {})
    return {
        "available": True,
        "reasoning_verified": (
            chat.get("ok") is True
            and chat.get("requested_model") == CHAT_MODEL
            and chat.get("reasoning_content_present") is True
            and params.get("thinking") == {"type": "enabled"}
            and params.get("reasoning_effort") == "medium"
            and params.get("max_tokens", 0) >= 4096
        ),
        "rerank_verified": (
            rerank.get("ok") is True and rerank.get("requested_model") == RERANK_MODEL
        ),
        "preflight": evidence,
    }


def _dev_approved(output, fingerprint):
    dev_summary = output / "dev" / "summary.json"
    if not dev_summary.is_file():
        return False
    summary = json.loads(dev_summary.read_text(encoding="utf-8"))
    return summary.get("fingerprint") == fingerprint and summary.get("dev_gate", {}).get("passed") is True


def _publish_eedi(phase, output, rows, cases, catalog, manifest, cache_stats, evidence):
    phase_dir = output / "dev" if phase == "dev" else output
    phase_dir.mkdir(exist_ok=True)
    expected_rows = len(cases)
    progress_file = phase_dir / "progress.json"
    progress = {
        "complete": len(rows) == expected_rows,
        "fingerprint": manifest["fingerprint"],
        "completed": len(rows),
        "expected": expected_rows,
    }
    if not rows or (phase == "full" and len(rows) != expected_rows):
        _write_json(progress_file, progress)
        return False
    target_keys = {case.key for case in cases}
    error_path = output / "checkpoints" / "eedi" / "errors.jsonl"
    failed_stage_traces = [
        row["error"].get("stage_traces", {})
        for row in _journal_entries(error_path)
        if row["key"] in target_keys
    ]
    summary = build_summary(
        rows,
        catalog,
        expected_rows=expected_rows,
        expected_pairs=_pairs(cases),
        failed_stage_traces=failed_stage_traces,
    )
    summary["coverage"]["expected_questions"] = len({case.question_id for case in cases})
    summary.update(
        phase=phase,
        complete=len(rows) == expected_rows,
        fingerprint=manifest["fingerprint"],
        reporting_code_sha256=_file_hashes(("evaluate.py", "reporting.py")),
        source={"seed": SEED, "dataset_sha256": DATASET_SHA256},
        catalog_cache=cache_stats,
        provider_evidence=evidence,
    )
    if phase == "dev":
        summary["dev_gate"] = check_dev_gate(
            summary,
            reasoning_verified=evidence["reasoning_verified"],
            rerank_verified=evidence["rerank_verified"],
        )
    _write_rows(phase_dir / "traces.jsonl", rows)
    with _atomic_target(phase_dir / "bad_cases.md") as temporary:
        write_bad_cases(temporary, rows, catalog)
    _write_json(phase_dir / "summary.json", summary)
    if progress_file.is_file():
        _write_json(progress_file, progress)
    return summary["dev_gate"]["passed"] if phase == "dev" else True


def _publish_chinese(output, rows, cases, catalog, manifest, cache_stats, evidence):
    for row in rows:
        row["matched_gold_at_1"] = row["result"]["top1_id"] == row["gold_id"]
        row["reference_error_derivation"] = CHINESE_DERIVATIONS[row["gold_id"]]
    complete = len(rows) == len(cases)
    passed = complete and all(
        row["matched_gold_at_1"] and row["result"]["catalog_match"] for row in rows
    )
    payload = {
        "fingerprint": manifest["fingerprint"],
        "reporting_code_sha256": _file_hashes(("evaluate.py", "reporting.py")),
        "complete": complete,
        "passed": passed,
        "correct_derivation": "1/2 + (1/3 × 3) = 1/2 + 1 = 3/2",
        "catalog": [asdict(entry) for entry in catalog],
        "ranking_limit": min(25, len(catalog)),
        "catalog_cache": cache_stats,
        "provider_evidence": evidence,
        "cases": rows,
    }
    _write_json(output / "chinese_check.json", payload)
    return passed


def _run(args):
    dataset = "chinese" if args.phase == "chinese" else "eedi"
    if dataset == "eedi":
        catalog, cases, dev = load_eedi(args.eedi_source)
    else:
        catalog, cases = load_chinese()
        dev = []
    targets = dev if args.phase == "dev" else cases
    checkpoint = args.output / "checkpoints" / dataset
    with _lock(checkpoint):
        details, manifest = _checkpoint(args.output, checkpoint, dataset, catalog, cases, dev)
        if args.phase == "full" and not _dev_approved(args.output, manifest["fingerprint"]):
            raise RuntimeError("A passing Dev gate for this exact dataset and engine is required")
        rows = _read_journal(checkpoint / "traces.jsonl")
        for key, row in rows.items():
            if key not in details or any(row.get(field) != value for field, value in details[key].items()):
                raise ValueError(f"Checkpoint row {key!r} differs from the fixed input")
        evidence = _provider_evidence(args.preflight)
        target_keys = {case.key for case in targets}
        completed = len(target_keys & rows.keys())
        _log(
            args.phase,
            event="start",
            completed=completed,
            expected=len(targets),
            workers=args.workers,
            chat_interval_seconds=args.chat_interval,
        )
        cache_file = checkpoint / "catalog_cache.json"
        if cache_file.is_file():
            cache_stats = json.loads(cache_file.read_text(encoding="utf-8"))
        else:
            cache_stats = {}
        if completed < len(targets):
            provider = Provider(
                args.env,
                chat_concurrency=args.workers,
                embed_concurrency=min(args.workers, 16),
                rerank_concurrency=min(args.workers, 16),
            )
            retriever = Retriever(provider, catalog, args.output / "cache")
            cache_stats = retriever.catalog_cache
            _write_json(cache_file, cache_stats)
            paced_provider = _PacedProvider(provider, args.chat_interval)
            result_rows = _fill(
                args.phase, targets, details, rows, catalog, paced_provider, retriever, checkpoint, args.workers,
            )
        else:
            result_rows = [rows[case.key] for case in targets]
        publish = _publish_chinese if dataset == "chinese" else _publish_eedi
        params = (args.output, result_rows, targets, catalog, manifest, cache_stats, evidence)
        passed = publish(*params) if dataset == "chinese" else publish(args.phase, *params)
        _log(args.phase, event="finish", completed=len(result_rows), expected=len(targets), passed=passed)
        return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("dev", "full", "chinese"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--preflight", type=Path, default=HERE / "preflight.json")
    parser.add_argument("--eedi-source", type=Path, help="Official Eedi ZIP or its extracted directory")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument(
        "--chat-interval",
        type=float,
        default=CHAT_INTERVAL,
        help="Minimum seconds between new DeepSeek chat requests across all workers (default: %(default)s)",
    )
    args = parser.parse_args()
    if not 1 <= args.workers <= 64:
        parser.error("--workers must be between 1 and 64")
    if not math.isfinite(args.chat_interval) or args.chat_interval < 0:
        parser.error("--chat-interval must be a finite nonnegative number")
    args.output = args.output.resolve()
    try:
        return _run(args)
    except (OSError, ValueError, RuntimeError) as error:
        _log(args.phase, event="error", **_error_details(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
