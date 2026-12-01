"""Run the isolated Eedi scale-curve smoke gate and full experiment."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import random
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from hashlib import sha256
from itertools import islice
from pathlib import Path
from threading import Condition, Lock
from time import monotonic

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "misconception-v2"))
from provider import CHAT_MODEL, Provider, ProviderError  # noqa: E402


SIZES = (20, 50, 100, 300, 600)
DEFAULT_ENV = HERE.parents[2] / "UniMind.ai" / "backend" / ".env"
MAX_TOKENS = 65536
REQUEST_OPTIONS = {
    "thinking": {"type": "enabled"},
    "reasoning_effort": "medium",
    "response_format": {"type": "json_object"},
    "max_tokens": MAX_TOKENS,
}
SYSTEM = """You diagnose the specific misconception behind a student's selected wrong answer to a math question. The user supplies one question and a numbered misconception catalog.
1. Work backward from the student's choice before consulting the catalog. Solve the problem correctly, then reconstruct a plausible incorrect calculation or reasoning path that gives exactly the student's answer. Check the arithmetic or logic. Briefly show the steps in error_derivation and state the generalizable mistaken operation in one sentence in error_operation.
2. Review the full catalog. Rank the entries by how well each explains the particular steps that produce this wrong answer. Put the most specific explanation of the concrete error first. Rank broad topic misunderstandings below a more precise explanation.
3. If none of the catalog entries reasonably explains the specific error, set catalog_match to false. If one or more do, set it to true. Even when false, give the closest candidates for diagnostic review and explain in reason_for_top1 why they do not explain the error.
4. Return exactly one JSON object with these keys:
- error_derivation: string with the reverse derivation and verification.
- error_operation: string with one sentence.
- ranked_indices: array of candidate numbers, in best-to-worst order. Include at least five and at most 25 unique integers, all within the displayed catalog. Include further plausible alternatives up to that limit.
- catalog_match: boolean.
- confidence: "high", "medium", or "low", for your assessment of the fit.
- reason_for_top1: string with one or two sentences explaining the first rank or why a matching entry is missing.
Use the displayed bracketed numbers in ranked_indices.

Write math in every JSON string as plain text with Unicode symbols such as ×, ÷, √, ², and 180°. For example, write (3/4 + 1/2) × 2 = 5/2 or 1 2/3 - 1/3 = 1 1/3. Rewrite math taken from the question, options, or catalog in this format. Never put LaTeX commands, math delimiters, Markdown, or literal backslashes in your response. Before sending, check that the whole response is a valid JSON object. Return JSON only."""


def json_line(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def signature(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def write_event(handle, event):
    handle.write(json_line(event) + "\n")
    handle.flush()
    os.fsync(handle.fileno())


def read_events(path):
    if not path.exists():
        return None, {}, set()
    with path.open("rb+") as handle:
        # An incomplete final append can only follow the preceding committed state.
        data = handle.read()
        if data and not data.endswith(b"\n"):
            end = data.rfind(b"\n") + 1
            handle.truncate(end)
            handle.flush()
            os.fsync(handle.fileno())
            data = data[:end]
    fingerprint = None
    completed = {}
    pending = set()
    for line in data.splitlines():
        event = json.loads(line)
        kind = event["event"]
        if kind == "manifest":
            if fingerprint is not None or completed or pending:
                raise ValueError("Checkpoint has more than one manifest event")
            fingerprint = event["fingerprint"]
            continue
        if fingerprint is None:
            raise ValueError("Checkpoint has no manifest event")
        key = event["request_key"]
        if kind == "started" and key not in pending and key not in completed:
            pending.add(key)
        elif kind in {"result", "rate_limited"} and key in pending:
            pending.remove(key)
            if kind == "result":
                completed[key] = event["trace"]
        else:
            raise ValueError(f"Invalid checkpoint transition: {kind} {key}")
    return fingerprint, completed, pending


def build_row(case, catalog, size, absent_gold):
    pool = case["base_pool"][:size + int(absent_gold)]
    if absent_gold:
        pool.remove(case["gold_id"])
    seed_text = f"scale-shuffle:{case['case_key']}:{size}"
    pool = list(pool)
    random.Random(int(sha256(seed_text.encode()).hexdigest(), 16)).shuffle(pool)
    gold_pos = None if absent_gold else pool.index(case["gold_id"]) + 1
    if gold_pos is None:
        gold_bin = None
    elif gold_pos * 3 <= size:
        gold_bin = "front"
    elif gold_pos * 3 <= 2 * size:
        gold_bin = "middle"
    else:
        gold_bin = "back"
    candidates = [
        {"index": index, "id": identifier, "text": catalog[str(identifier)]}
        for index, identifier in enumerate(pool, 1)
    ]
    question_lines = [
        f"Subject: {case['subject']}",
        f"Construct: {case['construct']}",
        f"Question: {case['question']}",
        *(f"{letter}. {case['options'][letter]}" for letter in "ABCD"),
        f"Correct option: {case['correct']}",
        f"Student's selected wrong option: {case['wrong']}",
        "",
        f"Misconception catalog, {size} entries:",
        *(f"[{candidate['index']}] {candidate['text']}" for candidate in candidates),
    ]
    case_key = case["case_key"]
    return {
        "request_key": f"{case_key}:{size}:{'absent' if absent_gold else 'present'}",
        "case_key": case_key,
        "question_id": case["question_id"],
        "N": size,
        "absent_gold": absent_gold,
        "gold_id": case["gold_id"],
        "gold_pos": gold_pos,
        "gold_bin": gold_bin,
        "shuffle_seed_text": seed_text,
        "candidates": candidates,
        "case": {key: value for key, value in case.items() if key != "base_pool"},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "\n".join(question_lines)},
        ],
        "requested_model": CHAT_MODEL,
        "request_options": REQUEST_OPTIONS,
    }


def make_plan(manifest):
    cases, catalog = manifest["cases"], manifest["catalog"]
    if len(cases) != 50 or len(catalog) != 2587:
        raise ValueError("The manifest must contain 50 cases and 2,587 catalog entries")
    if len({case["case_key"] for case in cases}) != 50:
        raise ValueError("The manifest contains duplicate case keys")
    for case in cases:
        pool = case["base_pool"]
        if len(pool) != 600 or len(set(pool)) != 600 or pool[0] != case["gold_id"]:
            raise ValueError(f"Invalid ordered 600-candidate pool for {case['case_key']}")
        if any(type(identifier) is not int or str(identifier) not in catalog for identifier in pool):
            raise ValueError(f"Unknown candidate in {case['case_key']}")
        if set(case["options"]) != set("ABCD") or (
            {case["correct"], case["wrong"]} - set("ABCD")
        ) or case["correct"] == case["wrong"]:
            raise ValueError(f"Invalid choices in {case['case_key']}")
    present = [build_row(case, catalog, size, False) for case in cases for size in SIZES]
    absent = [build_row(case, catalog, 50, True) for case in cases[:15]]
    return present[:15], present[15:] + absent


def strict_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON object key")
    return result


def invalid_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def analyze_response(row, raw_content, finish_reason):
    response = None
    errors = []
    try:
        parsed = json.loads(
            raw_content, object_pairs_hook=strict_pairs, parse_constant=invalid_constant,
        )
        if not isinstance(parsed, dict):
            raise ValueError("Expected a JSON object")
        response = parsed
    except ValueError:
        errors.append("invalid_json")

    out_of_range = 0
    duplicates = 0
    ranked_ids = []
    data = response or {}
    ranks = data.get("ranked_indices")
    text_fields = ("error_derivation", "error_operation", "reason_for_top1")
    catalog_match = data.get("catalog_match")
    confidence = data.get("confidence")
    if response is not None:
        if any(not isinstance(data.get(key), str) or not data[key].strip() for key in text_fields):
            errors.append("missing_text_field")
        if type(catalog_match) is not bool:
            errors.append("invalid_catalog_match")
        if confidence not in ("high", "medium", "low"):
            errors.append("invalid_confidence")
        if not isinstance(ranks, list) or not 5 <= len(ranks) <= min(25, row["N"]):
            errors.append("invalid_rank_length")
    if isinstance(ranks, list):
        seen = set()
        for index in ranks:
            if type(index) is not int:
                if "non_integer_rank" not in errors:
                    errors.append("non_integer_rank")
            elif index < 1 or index > row["N"]:
                out_of_range += 1
            elif index in seen:
                duplicates += 1
            else:
                seen.add(index)
                ranked_ids.append(row["candidates"][index - 1]["id"])
    if out_of_range:
        errors.append("out_of_range_rank")
    if duplicates:
        errors.append("duplicate_rank")
    return {
        "raw_content": raw_content,
        "response": response,
        "ranked_ids": ranked_ids[:25],
        "json_valid": response is not None,
        "schema_valid": response is not None and not errors,
        "out_of_range_count": out_of_range,
        "duplicate_count": duplicates,
        "truncated": finish_reason == "length",
        "catalog_match": catalog_match if type(catalog_match) is bool else None,
        "confidence": confidence if confidence in ("high", "medium", "low") else None,
        "errors": errors,
    }


def validate_usage(usage):
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    details = usage.get("completion_tokens_details", {})
    reasoning = details.get("reasoning_tokens", usage.get("reasoning_tokens"))
    cache_details = usage.get("prompt_tokens_details", {})
    cache_hit = usage.get("prompt_cache_hit_tokens", cache_details.get("cached_tokens"))
    cache_miss = usage.get("prompt_cache_miss_tokens")
    counts = [prompt, completion, total, reasoning, cache_hit, cache_miss]
    return (
        all(type(value) is int and value >= 0 for value in counts)
        and prompt > 0 and completion > 0 and reasoning <= completion
        and prompt + completion == total
        and cache_hit + cache_miss == prompt
        and cache_details.get("cached_tokens", cache_hit) == cache_hit
    )


class Chat:
    """Use the existing verified DeepSeek client, with paced, explicit 429 retries."""

    def __init__(self, env_path, workers):
        self.endpoint = Provider(
            env_path, chat_concurrency=workers, max_tokens=MAX_TOKENS,
        )._chat
        self.condition = Condition()
        self.next_start = 0.0

    def wait_turn(self):
        with self.condition:
            while True:
                now = monotonic()
                delay = self.next_start - now
                if delay <= 0:
                    self.next_start = now + 0.45
                    return
                self.condition.wait(delay)

    def request(self, row, record_attempt, record_rate_limit):
        payload = {
            "model": CHAT_MODEL,
            "messages": row["messages"],
            **REQUEST_OPTIONS,
        }
        rate_limits = []
        started = monotonic()
        for attempt in range(5):
            self.wait_turn()
            record_attempt()
            try:
                body, meta = self.endpoint.request(payload)
                return body, meta, rate_limits, monotonic() - started
            except ProviderError as exc:
                if exc.metadata.get("status_code") != 429:
                    return None, exc.metadata, rate_limits, monotonic() - started
                backoff = max(exc.retry_after or 0.0, 3.0 * 2 ** attempt + random.random())
                with self.condition:
                    self.next_start = max(self.next_start, monotonic() + backoff)
                rate_limits.append({**exc.metadata, "backoff_seconds": backoff})
                record_rate_limit(rate_limits[-1])
        return None, rate_limits[-1], rate_limits, monotonic() - started


def evaluate(row, chat, append):
    key = row["request_key"]

    def record_attempt():
        append({"event": "started", "request_key": key})

    def record_rate_limit(metadata):
        append({"event": "rate_limited", "request_key": key, "metadata": metadata})

    body, meta, rate_limits, seconds = chat.request(row, record_attempt, record_rate_limit)
    status_code = meta.get("status_code")
    if status_code == 429:
        raise RuntimeError(f"{key} was explicitly rate limited; rerun resumes it safely")
    usage = meta["usage"]
    response_content = ""
    finish_reason = None
    if body is not None:
        choices = body.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            choice = choices[0]
            finish_reason = choice.get("finish_reason")
            message = choice.get("message")
            if isinstance(message, dict) and isinstance(message.get("content"), str):
                response_content = message["content"]
    result = {
        **row,
        **analyze_response(row, response_content, finish_reason),
        "status": "ok" if body is not None else "provider_error",
        "raw_response": body,
        "usage": usage,
        "usage_valid": validate_usage(usage),
        "seconds": seconds,
        "service_seconds": meta.get("seconds"),
        "finish_reason": finish_reason,
        "provider_metadata": meta,
        "rate_limits": rate_limits,
    }
    if body is None:
        result["errors"].append("provider_error")
    elif meta.get("model") not in (CHAT_MODEL, "deepseek-flash"):
        result["errors"].append("unexpected_model")
    if finish_reason != "stop":
        result["errors"].append(f"finish_reason:{finish_reason}")
    if not result["usage_valid"]:
        result["errors"].append("invalid_usage")
    append({"event": "result", "request_key": key, "trace": result})
    return result


def run_rows(rows, chat, workers, completed, append):
    pending = iter(row for row in rows if row["request_key"] not in completed)
    total = len(rows)
    done = sum(row["request_key"] in completed for row in rows)
    problem = None
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(evaluate, row, chat, append) for row in islice(pending, workers)}
        while futures:
            finished, futures = wait(futures, return_when=FIRST_COMPLETED)
            for future in finished:
                try:
                    trace = future.result()
                except RuntimeError as exc:
                    problem = problem or str(exc)
                    continue
                key = trace["request_key"]
                completed[key] = trace
                done += 1
                print(
                    f"{done}/{total} {key} {trace['status']} "
                    f"{trace['finish_reason']} {trace['seconds']:.2f}s "
                    f"errors={','.join(trace['errors']) or 'none'}",
                    flush=True,
                )
                if trace["status"] == "provider_error":
                    problem = problem or f"{key} received no confirmed chat response"
            if not problem:
                for row in islice(pending, len(finished)):
                    futures.add(executor.submit(evaluate, row, chat, append))
    if problem:
        raise RuntimeError(problem)


def smoke_gate(rows, completed):
    failed = [
        (row["request_key"], completed[row["request_key"]]["errors"])
        for row in rows
        if (
            not completed[row["request_key"]]["schema_valid"]
            or not completed[row["request_key"]]["usage_valid"]
            or completed[row["request_key"]]["finish_reason"] != "stop"
            or completed[row["request_key"]]["provider_metadata"].get("model") not in
            (CHAT_MODEL, "deepseek-flash")
        )
    ]
    if failed:
        raise RuntimeError(f"SMOKE FAILED ({len(failed)}/15): {failed}")
    print("SMOKE PASSED (15/15 valid JSON objects, clean rankings, token accounting, stop)", flush=True)


def publish(rows, completed):
    results = HERE / "results"
    results.mkdir(exist_ok=True)
    path = results / "traces.jsonl"
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json_line(completed[row["request_key"]]) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)
    print(f"Saved {len(rows)} unique traces to {path}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("check", "smoke", "full"))
    parser.add_argument("--workers", type=int, choices=range(1, 11), default=10)
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    args = parser.parse_args()

    manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    smoke_rows, full_rows = make_plan(manifest)
    all_rows = smoke_rows + full_rows
    fingerprint = signature(all_rows)
    if args.phase == "check":
        Chat(args.env_file, args.workers)
        print(f"Validated request plan: {len(smoke_rows)} smoke, {len(all_rows)} total")
        return

    checkpoints = HERE / "checkpoints"
    checkpoints.mkdir(exist_ok=True)
    with (checkpoints / "run.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        checkpoint = checkpoints / "traces.jsonl"
        saved_fingerprint, completed, pending = read_events(checkpoint)
        if saved_fingerprint is not None and saved_fingerprint != fingerprint:
            raise RuntimeError("The request plan differs from the checkpoint")
        if pending:
            raise RuntimeError(f"Billing status is unresolved for interrupted requests: {sorted(pending)}")
        failed_transport = sorted(key for key, row in completed.items() if row["status"] == "provider_error")
        if failed_transport:
            raise RuntimeError(f"Billing status is unresolved for failed requests: {failed_transport}")
        chat = Chat(args.env_file, args.workers)
        with checkpoint.open("a", encoding="utf-8") as handle:
            if saved_fingerprint is None:
                write_event(handle, {"event": "manifest", "fingerprint": fingerprint})
            write_lock = Lock()

            def append(event):
                with write_lock:
                    write_event(handle, event)

            run_rows(smoke_rows, chat, args.workers, completed, append)
            smoke_gate(smoke_rows, completed)
            if args.phase == "full":
                run_rows(full_rows, chat, args.workers, completed, append)
                publish(all_rows, completed)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(error, file=sys.stderr, flush=True)
        raise SystemExit(1) from None
