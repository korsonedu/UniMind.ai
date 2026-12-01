"""Resume the whole-question, fixed-prefix Eedi evaluation and its reversal."""

from __future__ import annotations

import argparse
from collections import defaultdict
import fcntl
from hashlib import sha256
from itertools import combinations
import json
import os
from pathlib import Path
import sys
from threading import Lock

HERE = Path(__file__).resolve().parent
SCALE = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCALE))
import full_catalog
import run
from datasets import DATASET_SHA256, DEFAULT_EEDI_SOURCE, SEED, _sort_key, load_eedi

TARGET = 200
N = full_catalog.CATALOG_SIZE
PILOT_PATH = SCALE / "results" / "full_catalog_traces.jsonl"
ASCENDING_SHA256 = "91884c84b6851d029785a52a9d24a33698c2554d571cfcd2d138000299e83fbb"
BASELINE_PATH = SCALE.parent / "misconception-v2" / "results" / "traces.jsonl"
RANKINGS_PATH = SCALE.parent / "eedi" / "official-r6" / "rankings.jsonl"


def read_records(path, key):
    result = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            identity = record[key]
            if identity in result:
                raise ValueError(f"Duplicate {identity} in {path}")
            result[identity] = record, line
    return result


def save_json(path, record):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def store_manifest(path, record):
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8")) != record:
            raise ValueError(f"The sample definition differs from {path}")
    else:
        save_json(path, record)


def sample(source):
    entries, holdout, _ = load_eedi(source)
    groups = defaultdict(list)
    for case in holdout:
        groups[case.question_id].append(case)
    selected = []
    different_gold_pairs = 0
    selected_questions = []
    for question_id in sorted(groups, key=lambda value: _sort_key(int(value))):
        group = groups[question_id]
        selected_questions.append(question_id)
        different_gold_pairs += sum(a.gold_id != b.gold_id for a, b in combinations(group, 2))
        selected.extend(group)
        if len(selected) >= TARGET:
            break
    catalog = {item.id: item.text for item in entries}
    cases = [
        {
            "case_key": case.key,
            "question_id": case.question_id,
            "subject": case.item.subject,
            "construct": case.item.construct,
            "question": case.item.question,
            "options": case.item.options,
            "correct": case.item.correct_answer,
            "wrong": case.item.student_answer,
            "gold_id": int(case.gold_id),
        }
        for case in selected
    ]
    return catalog, cases, selected_questions, different_gold_pairs


def bucket(position):
    if position * 3 <= N:
        return "front"
    if position * 3 <= 2 * N:
        return "middle"
    return "back"


def question_message(case):
    return {"role": "user", "content": "\n".join([
        f"Subject: {case['subject']}",
        f"Construct: {case['construct']}",
        f"Question: {case['question']}",
        *(f"{letter}. {case['options'][letter]}" for letter in "ABCD"),
        f"Correct option: {case['correct']}",
        f"Student's selected wrong option: {case['wrong']}",
    ])}


def rows_from_prefix(cases, anchor, *, direction):
    descending = direction == "reverse"
    if descending:
        candidates = [
            {**candidate, "index": index}
            for index, candidate in enumerate(reversed(anchor["candidates"]), 1)
        ]
        catalog_text = "\n".join([
            f"Misconception catalog, {N} entries:",
            *(f"[{item['index']}] {item['text']}" for item in candidates),
        ])
        message = {"role": "system", "content": catalog_text + "\n\n" + run.SYSTEM}
        catalog_bytes = catalog_text.encode("utf-8")
        prefix_bytes = message["content"].encode("utf-8")
        prefix_info = {
            "prefix_sha256": sha256(prefix_bytes).hexdigest(),
            "prefix_bytes": len(prefix_bytes),
            "catalog_sha256": sha256(catalog_bytes).hexdigest(),
            "catalog_bytes": len(catalog_bytes),
        }
    else:
        candidates = anchor["candidates"]
        message = anchor["messages"][0]
        prefix_info = {field: anchor[field] for field in
                       ("prefix_sha256", "prefix_bytes", "catalog_sha256", "catalog_bytes")}
    rows = []
    for order, case in enumerate(cases):
        position = N - case["gold_id"] if descending else case["gold_id"] + 1
        key = case["case_key"]
        rows.append({
            "request_key": f"{key}:{N}:reverse" if descending else f"{key}:{N}:present",
            "phase": f"full200_{direction}",
            "warmup_request": order == 0,
            "case_key": key,
            "question_id": case["question_id"],
            "N": N,
            "absent_gold": False,
            "gold_id": case["gold_id"],
            "gold_pos": position,
            "gold_bin": bucket(position),
            "shuffle_seed_text": None,
            "candidates": candidates,
            "case": case,
            "messages": [message, question_message(case)],
            "requested_model": anchor["requested_model"],
            "request_options": anchor["request_options"],
            **prefix_info,
        })
    return rows


def prepare(source):
    catalog, cases, questions, pair_count = sample(source)
    old_manifest = json.loads((SCALE / "manifest.json").read_text(encoding="utf-8"))
    if old_manifest["catalog"] != catalog:
        raise ValueError("Pilot catalog differs from the official catalog")
    old_plan = full_catalog.make_plan(old_manifest)
    anchor = old_plan[0]
    if anchor["prefix_sha256"] != ASCENDING_SHA256:
        raise ValueError(f"Pilot prefix differs from required {ASCENDING_SHA256}")

    pilot = read_records(PILOT_PATH, "case_key")
    if list(pilot) != [row["case_key"] for row in old_plan]:
        raise ValueError("Pilot trace does not contain the expected 20 cases in order")
    case_by_key = {case["case_key"]: case for case in cases}
    response_ids = set()
    for row in old_plan:
        key = row["case_key"]
        actual = pilot[key][0]
        case = case_by_key[key]
        if any(actual[field] != value for field, value in row.items()):
            raise ValueError(f"Pilot differs from its original plan at {key}")
        if any(actual["case"][field] != value for field, value in case.items()):
            raise ValueError(f"Pilot input differs from the official data at {key}")
        if question_message(case) != actual["messages"][1]:
            raise ValueError(f"Pilot user message differs at {key}")
        if actual["status"] != "ok" or not run.validate_usage(actual["usage"]):
            raise ValueError(f"Pilot result is incomplete for {key}")
        response_ids.add(actual["raw_response"]["id"])
    if len(response_ids) != len(pilot):
        raise ValueError("Pilot response IDs are not unique")

    baseline = read_records(BASELINE_PATH, "key")
    labels = read_records(RANKINGS_PATH, "question_choice_id")
    by_case = []
    for case in cases:
        key = case["case_key"]
        gold = case["gold_id"]
        original = baseline[key][0]
        seen = labels[key][0]
        if int(original["gold_id"]) != gold or int(seen["gold_id"]) != gold:
            raise ValueError(f"Reference gold label differs for {key}")
        if type(seen["label_seen_in_development"]) is not bool:
            raise ValueError(f"Invalid Seen/Unseen flag for {key}")
        position = gold + 1
        by_case.append({**case, "gold_pos": position, "gold_bin": bucket(position),
                        "label_seen_in_development": seen["label_seen_in_development"],
                        "reused_pilot": key in pilot})
    manifest = {
        "sampling": {"seed": SEED, "holdout_cases": 887, "requested_minimum": TARGET,
                     "dataset_sha256": DATASET_SHA256},
        "case_count": len(cases),
        "question_count": len(questions),
        "different_gold_pair_count": pair_count,
        "question_ids": questions,
        "pilot_count": len(pilot),
        "new_forward_count": len(cases) - len(pilot),
        "ascending_prefix_sha256": ASCENDING_SHA256,
        "ascending_prefix_bytes": anchor["prefix_bytes"],
        "pilot_source": str(PILOT_PATH),
        "baseline_source": str(BASELINE_PATH),
        "seen_flag_source": str(RANKINGS_PATH),
        "cases": by_case,
    }
    rows = rows_from_prefix([case for case in cases if case["case_key"] not in pilot],
                            anchor, direction="forward")
    return anchor, manifest, cases, rows, pilot


def validate_completed(rows, completed):
    expected = {row["request_key"]: row for row in rows}
    for key, trace in completed.items():
        if trace["status"] != "ok":
            metadata = trace["provider_metadata"]
            raise RuntimeError(f"Billing status is unresolved for {key}: {metadata}")
        if key not in expected or any(trace[field] != value for field, value in expected[key].items()):
            raise ValueError(f"Checkpoint result differs from its request plan at {key}")


def submit(rows, direction, env, workers):
    checkpoint = HERE / "checkpoints" / f"{direction}.jsonl"
    checkpoint.parent.mkdir(exist_ok=True)
    identity = run.signature([{key: value for key, value in row.items() if key != "candidates"}
                              for row in rows])
    prior, completed, pending = run.read_events(checkpoint)
    if prior is not None and prior != identity:
        raise ValueError(f"The {direction} request plan differs from its checkpoint")
    if pending:
        raise RuntimeError(f"Billing status is unresolved for interrupted requests: {sorted(pending)}")
    validate_completed(rows, completed)
    if len(completed) == len(rows):
        return completed
    chat = run.Chat(env, workers)
    with checkpoint.open("a", encoding="utf-8") as handle:
        if prior is None:
            run.write_event(handle, {"event": "manifest", "fingerprint": identity})
        write_lock = Lock()

        def append(event):
            with write_lock:
                run.write_event(handle, event)

        first = rows[0]["request_key"]
        if first not in completed:
            run.run_rows(rows[:1], chat, 1, completed, append)
            print(f"{direction} first API cache-hit count: "
                  f"{completed[first]['usage'].get('prompt_cache_hit_tokens')}", flush=True)
        run.run_rows(rows[1:], chat, workers, completed, append)
    validate_completed(rows, completed)
    return completed


def publish(path, lines):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def forward(cases, rows, pilot, env, workers):
    completed = submit(rows, "forward", env, workers)
    new_by_case = {trace["case_key"]: trace for trace in completed.values()}
    response_ids = {record[0]["raw_response"]["id"] for record in pilot.values()}
    response_ids.update(trace["raw_response"]["id"] for trace in new_by_case.values())
    if len(response_ids) != len(cases):
        raise ValueError("Duplicate API response ID in the forward traces")
    keys = [case["case_key"] for case in cases]
    publish(HERE / "traces.jsonl", (
        pilot[key][1] if key in pilot else run.json_line(new_by_case[key]) + "\n" for key in keys
    ))
    return {key: (pilot[key][0] if key in pilot else new_by_case[key]) for key in keys}


def select_reverse(cases, forward_rows):
    winners, misses, eligible = [], [], []
    for case in cases:
        gold = case["gold_id"]
        if gold + 1 <= 862:
            continue
        eligible.append(case)
        ranking = forward_rows[case["case_key"]]["ranked_ids"]
        (winners if ranking and ranking[0] == gold else misses).append(case)
    selected = {case["case_key"] for case in winners[:10] + misses[:10]}
    for case in eligible:
        if len(selected) == 20:
            break
        selected.add(case["case_key"])
    if len(selected) != 20:
        raise ValueError("Fewer than 20 eligible middle/back cases")
    return [case for case in eligible if case["case_key"] in selected]


def reverse(anchor, cases, forward_rows, env, workers):
    selected = select_reverse(cases, forward_rows)
    rows = rows_from_prefix(selected, anchor, direction="reverse")
    store_manifest(HERE / "reverse20_manifest.json", {
        "case_keys": [row["case_key"] for row in rows],
        "selection": "First 10 forward misses and first 10 forward hits from gold positions 863–2587. Fill from remaining eligible cases and present in forward sample order.",
        "ascending_prefix_sha256": ASCENDING_SHA256,
        "descending_prefix_sha256": rows[0]["prefix_sha256"],
        "cases": [{field: row[field] for field in ("case_key", "gold_id", "gold_pos", "gold_bin")}
                  | {"forward_gold_pos": forward_rows[row["case_key"]]["gold_pos"],
                     "forward_top1": forward_rows[row["case_key"]]["ranked_ids"][:1]}
                  for row in rows],
    })
    completed = submit(rows, "reverse", env, workers)
    response_ids = {trace["raw_response"]["id"] for trace in forward_rows.values()}
    response_ids.update(trace["raw_response"]["id"] for trace in completed.values())
    if len(response_ids) != len(forward_rows) + len(rows):
        raise ValueError("Duplicate API response ID across the forward and reverse traces")
    publish(HERE / "reverse20_traces.jsonl", (
        run.json_line(completed[row["request_key"]]) + "\n" for row in rows
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("check", "forward", "reverse", "all"))
    parser.add_argument("--source", type=Path, default=DEFAULT_EEDI_SOURCE)
    parser.add_argument("--env-file", type=Path, default=run.DEFAULT_ENV)
    parser.add_argument("--workers", type=int)
    args = parser.parse_args()
    max_workers = 3 if args.phase == "reverse" else 5
    workers = args.workers if args.workers is not None else max_workers
    if not 1 <= workers <= max_workers:
        parser.error(f"--workers must be within 1–{max_workers}")

    anchor, manifest, cases, rows, pilot = prepare(args.source)
    with (HERE / "run.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        store_manifest(HERE / "manifest.json", manifest)
        if args.phase == "check":
            run.Chat(args.env_file, workers)
            probe = rows_from_prefix(cases[:1], anchor, direction="reverse")[0]
            if (probe["prefix_sha256"] == ASCENDING_SHA256 or
                    probe["candidates"][0]["id"] != N - 1 or probe["candidates"][-1]["id"] != 0):
                raise ValueError("The reversed prefix order is invalid")
            print(f"External requests: 0. {len(cases)} cases, {manifest['question_count']} questions, "
                  f"{len(pilot)} reused, {len(rows)} new. Fixed prefix: {ASCENDING_SHA256}")
            return
        if args.phase in {"forward", "all"}:
            forward_rows = forward(cases, rows, pilot, args.env_file, workers)
            print(f"Saved {len(forward_rows)} ascending traces, including {len(pilot)} original lines.")
        else:
            stored = read_records(HERE / "traces.jsonl", "case_key")
            if list(stored) != [case["case_key"] for case in cases]:
                raise ValueError("Forward sample must be complete before the reversed run")
            forward_rows = {key: record for key, (record, _) in stored.items()}
        if args.phase in {"reverse", "all"}:
            reverse(anchor, cases, forward_rows, args.env_file, workers if args.phase == "reverse" else 3)
            print("Saved 20 descending traces.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(error, file=sys.stderr, flush=True)
        raise SystemExit(1) from None
