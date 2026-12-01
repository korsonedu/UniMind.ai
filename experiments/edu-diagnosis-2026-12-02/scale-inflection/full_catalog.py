"""Run the Eedi full-catalog extension with a fixed, cacheable prompt prefix."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from hashlib import sha256
from pathlib import Path
from threading import Lock

sys.dont_write_bytecode = True
import run  # noqa: E402


CATALOG_SIZE = 2587
CASE_COUNT = 20
CHECKPOINT = run.HERE / "checkpoints" / "full_catalog.traces.jsonl"
RESULT = run.HERE / "results" / "full_catalog_traces.jsonl"


def make_plan(manifest):
    catalog = manifest["catalog"]
    cases = manifest["cases"][:CASE_COUNT]
    if len(cases) != CASE_COUNT or len({case["case_key"] for case in cases}) != CASE_COUNT:
        raise ValueError("The manifest must provide 20 distinct initial cases")
    official_ids = sorted(map(int, catalog))
    if official_ids != list(range(CATALOG_SIZE)):
        raise ValueError("Expected all 2,587 official misconception IDs")
    candidates = [
        {"index": index, "id": identifier, "text": catalog[str(identifier)]}
        for index, identifier in enumerate(official_ids, 1)
    ]
    catalog_text = "\n".join([
        f"Misconception catalog, {CATALOG_SIZE} entries:",
        *(f"[{candidate['index']}] {candidate['text']}" for candidate in candidates),
    ])
    system_text = catalog_text + "\n\n" + run.SYSTEM
    catalog_utf8 = catalog_text.encode("utf-8")
    prefix_utf8 = system_text.encode("utf-8")
    prefix_metadata = {
        "prefix_sha256": sha256(prefix_utf8).hexdigest(),
        "prefix_bytes": len(prefix_utf8),
        "catalog_sha256": sha256(catalog_utf8).hexdigest(),
        "catalog_bytes": len(catalog_utf8),
    }
    system_message = {"role": "system", "content": system_text}

    rows = []
    for order, case in enumerate(cases, 1):
        identifier = case["gold_id"]
        if type(identifier) is not int or not 0 <= identifier < CATALOG_SIZE:
            raise ValueError(f"Invalid official gold ID for {case['case_key']}")
        position = identifier + 1
        if position * 3 <= CATALOG_SIZE:
            bin_name = "front"
        elif position * 3 <= 2 * CATALOG_SIZE:
            bin_name = "middle"
        else:
            bin_name = "back"
        case_text = "\n".join([
            f"Subject: {case['subject']}",
            f"Construct: {case['construct']}",
            f"Question: {case['question']}",
            *(f"{letter}. {case['options'][letter]}" for letter in "ABCD"),
            f"Correct option: {case['correct']}",
            f"Student's selected wrong option: {case['wrong']}",
        ])
        rows.append({
            "request_key": f"{case['case_key']}:{CATALOG_SIZE}:present",
            "phase": "full_catalog",
            "warmup_request": order == 1,
            "case_key": case["case_key"],
            "question_id": case["question_id"],
            "N": CATALOG_SIZE,
            "absent_gold": False,
            "gold_id": identifier,
            "gold_pos": position,
            "gold_bin": bin_name,
            "shuffle_seed_text": None,
            "candidates": candidates,
            "case": {key: value for key, value in case.items() if key != "base_pool"},
            "messages": [system_message, {"role": "user", "content": case_text}],
            "requested_model": run.CHAT_MODEL,
            "request_options": run.REQUEST_OPTIONS,
            **prefix_metadata,
        })
    return rows


def publish(rows, completed):
    RESULT.parent.mkdir(exist_ok=True)
    temporary = RESULT.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for row in rows:
            trace = completed[row["request_key"]]
            handle.write(run.json_line(trace) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(RESULT)
    print(f"Saved {len(rows)} unique full-catalog traces to {RESULT}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("check", "run"))
    parser.add_argument("--workers", type=int, choices=range(1, 4), default=3)
    parser.add_argument("--env-file", type=Path, default=run.DEFAULT_ENV)
    args = parser.parse_args()

    manifest = json.loads((run.HERE / "manifest.json").read_text(encoding="utf-8"))
    rows = make_plan(manifest)
    fingerprint = run.signature(rows)
    if args.phase == "check":
        run.Chat(args.env_file, args.workers)
        print(
            f"Validated {len(rows)} full-catalog requests with a common "
            f"{rows[0]['prefix_bytes']}-byte system prefix "
            f"({rows[0]['prefix_sha256']})",
        )
        return

    CHECKPOINT.parent.mkdir(exist_ok=True)
    with CHECKPOINT.with_name("full_catalog.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        saved_fingerprint, completed, pending = run.read_events(CHECKPOINT)
        if saved_fingerprint is not None and saved_fingerprint != fingerprint:
            raise RuntimeError("The full-catalog request plan differs from the checkpoint")
        if pending:
            raise RuntimeError(f"Billing status is unresolved for interrupted requests: {sorted(pending)}")
        failed = sorted(key for key, row in completed.items() if row["status"] == "provider_error")
        if failed:
            raise RuntimeError(f"Billing status is unresolved for failed requests: {failed}")
        chat = run.Chat(args.env_file, args.workers)
        with CHECKPOINT.open("a", encoding="utf-8") as handle:
            if saved_fingerprint is None:
                run.write_event(handle, {"event": "manifest", "fingerprint": fingerprint})
            write_lock = Lock()

            def append(event):
                with write_lock:
                    run.write_event(handle, event)

            if rows[0]["request_key"] not in completed:
                run.run_rows(rows[:1], chat, 1, completed, append)
                first = completed[rows[0]["request_key"]]
                hit = first["usage"].get("prompt_cache_hit_tokens")
                print(f"Warm-up request saved with reported cache hit tokens {hit}", flush=True)
            run.run_rows(rows[1:], chat, args.workers, completed, append)
            publish(rows, completed)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(error, file=sys.stderr, flush=True)
        raise SystemExit(1) from None
