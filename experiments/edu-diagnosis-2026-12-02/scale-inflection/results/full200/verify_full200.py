"""Independent, offline audit of the Eedi full-catalog expansion."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from itertools import combinations
import json
from math import fsum, isclose
from pathlib import Path
import random
import re
import sys


RESULTS = Path(__file__).resolve().parent
SCALE = RESULTS.parents[1]
DIAGNOSIS = SCALE.parent
OLD_RESULTS = RESULTS.parent
BASELINE = DIAGNOSIS / "misconception-v2"
R6 = DIAGNOSIS / "eedi" / "official-r6" / "rankings.jsonl"
PILOT = OLD_RESULTS / "full_catalog_traces.jsonl"
FORWARD_PREFIX = "91884c84b6851d029785a52a9d24a33698c2554d571cfcd2d138000299e83fbb"
PROTECTED_TREES = {
    "misconception-v2/results": "a73950617dc74da603205b5b8ddb5df7c17c5fe1225fd42d3d1ad215386e03dc",
    "scale-inflection/results": "0aec5a8de8a5624999565455eebb46b7e7dc1b8590fe72c55b4059f1b00cef7a",
    "eedi/official-r6": "bb4b54615815f8bc2698cc8c967f51ef45aa8ecb7365c164efa6c7fc895753fb",
}
BINS = ["front", "middle", "back"]
CATALOG_SIZE = 2587

sys.dont_write_bytecode = True
sys.path.insert(0, str(BASELINE))
from datasets import DEFAULT_EEDI_SOURCE, SEED, load_eedi


def require(condition, message):
    if not condition:
        raise ValueError(message)


def json_lines(path):
    with path.open("rb") as stream:
        for line in stream:
            yield line, json.loads(line)


def by_key(path, field):
    rows = {}
    for _, row in json_lines(path):
        key = row[field]
        require(key not in rows, f"Duplicate key {key} in {path}")
        rows[key] = row
    return rows


def digest(path):
    signature = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            signature.update(block)
    return signature.hexdigest()


def protected_trees():
    for subtree, expected in PROTECTED_TREES.items():
        files = [path for path in (DIAGNOSIS / subtree).rglob("*")
                 if path.is_file() and RESULTS not in path.parents]
        entries = [f"{path.relative_to(DIAGNOSIS)}\0{digest(path)}\n" for path in files]
        actual = sha256("".join(sorted(entries)).encode()).hexdigest()
        require(actual == expected, f"Protected tree changed: {subtree}, SHA-256 {actual}")


def assemble(source):
    entries, holdout, _ = load_eedi(source)
    require(len(holdout) == 887, "Holdout size changed")
    catalog = {int(entry.id): entry.text for entry in entries}
    pilot = {row["case_key"]: (raw, row) for raw, row in json_lines(PILOT)}
    official = {case.key: case for case in holdout}
    ranking = by_key(R6, "question_choice_id")
    baseline = by_key(BASELINE / "results" / "traces.jsonl", "key")
    require(official.keys() == ranking.keys() == baseline.keys(), "Holdout inputs differ by case key")
    groups = defaultdict(list)
    for case in holdout:
        row = ranking[case.key]
        before = baseline[case.key]
        require(row["gold_id"] == before["gold_id"] == case.gold_id and
                str(row["question_id"]) == str(before["question_id"]) == case.question_id and
                type(row["label_seen_in_development"]) is bool, f"Invalid holdout join for {case.key}")
        groups[case.question_id].append(case)
    selected = {}
    for question_id in sorted(groups, key=lambda key: sha256(f"{SEED}:{key}".encode()).digest()):
        selected.update((case.key, case) for case in sorted(groups[question_id], key=lambda case: case.option))
        if len(selected) >= 200:
            break
    require(len(selected) == 201 and len({case.question_id for case in selected.values()}) == 86,
            "Unexpected size for the first complete-question sample with 200 or more options")
    require(len(pilot) == 20 and pilot.keys() <= selected.keys(), "Pilot cases missing from full sample")
    vocabulary = {
        "subject": "subject", "construct": "construct", "question": "question",
        "options": "options", "correct": "correct_answer", "wrong": "student_answer",
    }
    for key, case in selected.items():
        historical_input = baseline[key]["input"]
        fields = case_fields(case)
        require(all(fields[field] == historical_input[original] for field, original in vocabulary.items()),
                f"Historical prompt differs from the official input for {key}")

    _, first = next(iter(pilot.values()))
    system = first["messages"][0]["content"]
    ascending = [catalog[index] for index in range(CATALOG_SIZE)]
    printed = catalog_text(ascending)
    require(system.startswith(printed + "\n\n") and
            sha256(system.encode()).hexdigest() == FORWARD_PREFIX, "Original system prefix differs")
    for _, row in pilot.values():
        require(row["messages"][0]["content"] == system, "Pilot uses multiple prefixes")
    reverse = catalog_text(list(reversed(ascending))) + system[len(printed):]
    seen = {key: ranking[key]["label_seen_in_development"] for key in selected}
    baseline = {key: baseline[key] for key in selected}
    print(f"Sample {len(selected)} options in 86 questions. Seen {sum(seen.values())}, "
          f"Unseen {len(selected) - sum(seen.values())}. Old paid traces reused {len(pilot)}.")
    return selected, pilot, catalog, baseline, seen, (system, reverse)


def catalog_text(descriptions):
    return f"Misconception catalog, {CATALOG_SIZE} entries:\n" + "\n".join(
        f"[{number}] {description}" for number, description in enumerate(descriptions, 1)
    )


def request_prompt(case):
    item = case.item
    return "\n".join([
        f"Subject: {item.subject}", f"Construct: {item.construct}", f"Question: {item.question}",
        *(f"{option}. {item.options[option]}" for option in "ABCD"),
        f"Correct option: {item.correct_answer}", f"Student's selected wrong option: {item.student_answer}",
    ])


def case_fields(case):
    item = case.item
    return {
        "case_key": case.key, "question_id": case.question_id, "subject": item.subject,
        "construct": item.construct, "question": item.question, "options": item.options,
        "correct": item.correct_answer, "wrong": item.student_answer, "gold_id": int(case.gold_id),
    }


def position_bin(position):
    return BINS[(position > 862) + (position > 1724)]


def strict_json(content):
    def pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate field")
        return result

    def invalid_constant(value):
        raise ValueError(value)

    try:
        result = json.loads(content, object_pairs_hook=pairs, parse_constant=invalid_constant)
    except ValueError:
        return None
    return result if isinstance(result, dict) else None


def audit_response(row, candidate_ids):
    key = row["case_key"]
    response = row["raw_response"]
    require(row["status"] == "ok" and row["seconds"] >= 0 and response["id"],
            f"Missing provider response or invalid duration for {key}")
    choice = response["choices"][0]
    content = choice["message"].get("content") or ""
    require(choice["finish_reason"] == row["finish_reason"] and content == row["raw_content"],
            f"Raw response content differs for {key}")
    parsed = strict_json(content)
    require(row["response"] == parsed and row["json_valid"] is (parsed is not None),
            f"JSON parser result differs for {key}")
    parsed = parsed or {}
    indices = parsed.get("ranked_indices")
    valid_type = isinstance(indices, list)
    provided = indices if valid_type else []
    valid = [index for index in provided if type(index) is int and 1 <= index <= CATALOG_SIZE]
    unique = list(dict.fromkeys(valid))
    ranked_ids = [candidate_ids[index - 1] for index in unique][:25]
    out = sum(type(index) is int and not 1 <= index <= CATALOG_SIZE for index in provided)
    duplicates = len(valid) - len(unique)
    require(row["ranked_ids"] == ranked_ids and row["out_of_range_count"] == out and
            row["duplicate_count"] == duplicates, f"Rank mapping or invalid indices differ for {key}")
    confidence = parsed.get("confidence") in {"high", "medium", "low"} if isinstance(parsed.get("confidence"), str) else False
    valid_text = all(isinstance(parsed.get(field), str) and parsed[field].strip()
                     for field in ("error_derivation", "error_operation", "reason_for_top1"))
    schema = bool(confidence and valid_text and type(parsed.get("catalog_match")) is bool and
                  valid_type and 5 <= len(provided) <= 25 and len(unique) == len(provided))
    require(row["schema_valid"] == schema and row["truncated"] is (choice["finish_reason"] == "length"),
            f"Schema or truncation count differs for {key}")
    usage = response["usage"]
    require(row["usage"] == usage and row["usage_valid"], f"Provider token record differs for {key}")
    hit, miss, prompt, completion, total = (usage[field] for field in (
        "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "prompt_tokens", "completion_tokens", "total_tokens"
    ))
    reasoning = usage["completion_tokens_details"]["reasoning_tokens"]
    require(hit + miss == prompt and prompt + completion == total and 0 <= reasoning <= completion and
            usage["prompt_tokens_details"]["cached_tokens"] == hit, f"Token accounting differs for {key}")
    return {
        field: row[field] for field in ("seconds", "usage", "gold_id", "gold_pos", "gold_bin",
                                       "json_valid", "schema_valid", "truncated", "duplicate_count",
                                       "out_of_range_count", "request_key", "question_id", "case_key",
                                       "rate_limits", "warmup_request")
    } | {"ranked_ids": ranked_ids, "response_id": response["id"], "created": response["created"]}


def verify_trace(path, cases, catalog, system, pilot, reverse=False):
    candidate_ids = sorted(catalog, reverse=reverse)
    candidates = [{"index": index, "id": identifier, "text": catalog[identifier]}
                  for index, identifier in enumerate(candidate_ids, 1)]
    config = next(iter(pilot.values()))[1]
    static = system.encode()
    static_digest = sha256(static).hexdigest()
    printed = catalog_text([catalog[identifier] for identifier in candidate_ids]).encode()
    printed_digest = sha256(printed).hexdigest()
    rows = {}
    signatures = {}
    phase_count = 0
    for raw, row in json_lines(path):
        key = row["case_key"]
        require(key in cases and key not in rows, f"Wrong or repeated case {key} in {path.name}")
        case = cases[key]
        if not reverse and key in pilot:
            require(raw == pilot[key][0], f"Pilot trace for {key} changed")
        else:
            phase = "full200_reverse" if reverse else "full200_forward"
            suffix = "reverse" if reverse else "present"
            require(row["request_key"] == f"{key}:{CATALOG_SIZE}:{suffix}" and row["phase"] == phase
                    and row["warmup_request"] is (phase_count == 0), f"Request identity differs for {key}")
            phase_count += 1
        expected_pos = candidate_ids.index(int(case.gold_id)) + 1
        require(row["N"] == CATALOG_SIZE and row["absent_gold"] is False and row["candidates"] == candidates and
                row["gold_id"] == int(case.gold_id) and str(row["question_id"]) == case.question_id and
                row["gold_pos"] == expected_pos and row["gold_bin"] == position_bin(expected_pos),
                f"Catalog, gold, or position differs for {key} in {path.name}")
        expected_prompt = [{"role": "system", "content": system},
                           {"role": "user", "content": request_prompt(case)}]
        require(row["messages"] == expected_prompt and row["prefix_sha256"] == static_digest
                and row["prefix_bytes"] == len(static) and row["catalog_sha256"] == printed_digest and
                row["catalog_bytes"] == len(printed), f"Prompt or prefix differs for {key}")
        require(all(row["case"][field] == value for field, value in case_fields(case).items()),
                f"Case snapshot differs for {key}")
        require(row["request_options"] == config["request_options"] and
                row["requested_model"] == config["requested_model"] and
                row["raw_response"]["model"] == config["raw_response"]["model"],
                f"Model configuration differs for {key}")
        signatures[row["request_key"]] = sha256(raw.rstrip(b"\n")).digest()
        rows[key] = audit_response(row, candidate_ids)
    require(list(rows) == list(cases), f"Published case order differs in {path.name}")
    return rows, signatures


def journal(path, signatures, gate, maximum):
    pending = set()
    settled = set()
    rate_limits = Counter()
    peak = 0
    events = iter(json_lines(path))
    require(next(events)[1]["event"] == "manifest", f"Missing checkpoint header in {path.name}")
    for _, event in events:
        key = event["request_key"]
        require(key in signatures, f"Unexpected paid request {key}")
        action = event["event"]
        if action == "started":
            require(key not in pending and key not in settled and (key == gate or gate in settled),
                    f"Request repeated or started before the first response: {key}")
            pending.add(key)
            peak = max(peak, len(pending))
            require(peak <= maximum, f"Exceeded {maximum} concurrent requests")
            continue
        require(key in pending, f"No active request for {key}")
        pending.remove(key)
        if action == "rate_limited":
            require(event["metadata"]["status_code"] == 429, f"Retry without a confirmed 429: {key}")
            rate_limits[key] += 1
            continue
        require(action == "result" and event["trace"]["request_key"] == key, f"Unexpected event {key}")
        trace = json.dumps(event["trace"], ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        require(sha256(trace).digest() == signatures[key], f"Journal and published response differ for {key}")
        require(len(event["trace"]["rate_limits"]) <= rate_limits[key], f"Unlogged retry for {key}")
        settled.add(key)
    require(not pending and settled == signatures.keys(), f"Checkpoint incomplete: {path.name}")
    print(f"{path.name}: {len(settled)} results, peak {peak} concurrent, {sum(rate_limits.values())} HTTP 429.")


def ranks(row):
    gold = row["gold_id"]
    ranked_ids = row["ranked_ids"]
    return ranked_ids.index(gold) + 1 if gold in ranked_ids else 0


def reciprocal(rank):
    return 1 / rank if 1 <= rank <= 25 else 0


def reverse_selection(rows):
    candidates = [key for key, row in rows.items() if row["gold_pos"] >= 863]
    losers = [key for key in candidates if ranks(rows[key]) != 1][:10]
    winners = [key for key in candidates if ranks(rows[key]) == 1][:10]
    picked = set(losers + winners)
    if len(picked) < 20:
        picked.update([key for key in candidates if key not in picked][:20 - len(picked)])
    require(len(picked) == 20, "Insufficient reverse controls")
    return [key for key in candidates if key in picked]


def adjacent_pairs(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[str(row["question_id"])].append(row)
    return [(left, right) for question in groups.values() for left, right in combinations(question, 2)
            if left["gold_id"] != right["gold_id"]]


def scalar(actual, expected, label):
    require(isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12), f"{label}: {actual} differs from {expected}")


def rate(observed, count, total, label):
    require((observed["count"], observed["denominator"]) == (count, total), f"{label} count differs")
    if total:
        scalar(observed["rate"], count / total, label)
    else:
        require(observed["rate"] is None, f"{label} should have no proportion")


def scores(observed, rows, label):
    ordinal = [ranks(row) for row in rows]
    for cutoff in (1, 5, 25):
        field = f"recall_at_{cutoff}"
        if field in observed:
            rate(observed[field], sum(0 < rank <= cutoff for rank in ordinal), len(rows), f"{label} {field}")
    if rows:
        scalar(observed["map_at_25"], fsum(map(reciprocal, ordinal)) / len(rows), f"{label} MAP@25")
    else:
        require(observed["map_at_25"] is None, f"{label} should have no MAP@25")
    if "different_gold_pairs" in observed:
        group = adjacent_pairs(rows)
        same = sum(bool(left["ranked_ids"] and right["ranked_ids"]) and
                   left["ranked_ids"][0] == right["ranked_ids"][0] for left, right in group)
        both = sum(ranks(left) == ranks(right) == 1 for left, right in group)
        rate(observed["different_gold_pairs"]["same_top1"], same, len(group), f"{label} same_top1")
        rate(observed["different_gold_pairs"]["both_correct_at_1"], both, len(group),
             f"{label} both_correct_at_1")


def percentile(ordered, proportion):
    index = (len(ordered) - 1) * proportion
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def verify_bootstrap(observed, left, right, label):
    groups = defaultdict(list)
    for key, row in left.items():
        a, b = ranks(row), ranks(right[key])
        groups[str(row["question_id"])].append((int(a == 1) - int(b == 1), reciprocal(a) - reciprocal(b)))
    strata = [groups[key] for key in sorted(groups)]
    require(observed["seed"] == 20261202 and observed["resamples"] == 5000 and
            observed["questions"] == len(groups),
            f"{label} bootstrap sample count differs")
    rng = random.Random(observed["seed"])
    distribution = ([], [])
    for _ in range(5000 if strata else 0):
        sampled = [item for group in rng.choices(strata, k=len(strata)) for item in group]
        for index, dimension in enumerate(distribution):
            dimension.append(fsum(item[index] for item in sampled) / len(sampled))
    for field, draws in zip(("delta_recall_at_1_ci_95", "delta_map_at_25_ci_95"), distribution):
        draws.sort()
        if not draws:
            require(observed[field] is None, f"{label} empty bootstrap is not null")
            continue
        for recorded, proportion in zip(observed[field], (0.025, 0.975)):
            scalar(recorded, percentile(draws, proportion), f"{label} {field}")


def price(rows):
    amounts = []
    for row in rows:
        usage = row["usage"]
        amounts.append((Decimal("0.02") * usage["prompt_cache_hit_tokens"] +
                        usage["prompt_cache_miss_tokens"] + 4 * usage["completion_tokens"]) / 1_000_000)
    return sum(amounts, Decimal(0))


def audit_engineering(observed, rows, label):
    tokens = [row["usage"] for row in rows]
    hit = sum(usage["prompt_cache_hit_tokens"] for usage in tokens)
    prompt = sum(usage["prompt_tokens"] for usage in tokens)
    cache = observed["cache"]
    require(cache["cache_hit_tokens"] == hit and cache["prompt_tokens"] == prompt, f"{label} cache tokens differ")
    scalar(cache["weighted_hit_rate"], hit / prompt, f"{label} weighted cache rate")
    rate(observed["with_cache_hits"], sum(usage["prompt_cache_hit_tokens"] > 0 for usage in tokens),
         len(rows), f"{label} requests with cache hits")
    durations = sorted(row["seconds"] for row in rows)
    scalar(observed["efficiency"]["seconds"]["mean"], fsum(durations) / len(rows),
           f"{label} average latency")
    for field, fraction in (("p50", 0.50), ("p95", 0.95), ("p99", 0.99), ("max", 1.00)):
        scalar(observed["latency_percentiles_seconds"][field], percentile(durations, fraction),
               f"{label} {field} latency")
    reported_price = observed["chat_list_price_cny"]
    total = float(price(rows))
    scalar(reported_price["total"], total, f"{label} total list price")
    scalar(reported_price["mean"], total / len(rows), f"{label} average list price")
    for field, getter in {
        "prompt_tokens": lambda usage: usage["prompt_tokens"],
        "reasoning_tokens": lambda usage: usage["completion_tokens_details"]["reasoning_tokens"],
        "completion_tokens": lambda usage: usage["completion_tokens"],
    }.items():
        scalar(observed["efficiency"]["tokens"][field]["mean"], fsum(map(getter, tokens)) / len(tokens),
               f"{label} {field}")
    require(observed["rate_limits"]["attempts"] == sum(len(row["rate_limits"]) for row in rows)
            and observed["rate_limits"]["affected_cases"] == sum(bool(row["rate_limits"]) for row in rows),
            f"{label} recorded rate limits differ")


def verify_manifest(cases, pilot, seen):
    manifest = json.loads((RESULTS / "manifest.json").read_text(encoding="utf-8"))
    require(manifest["case_count"] == len(cases) and manifest["question_count"] == 86 and
            manifest["pilot_count"] == 20 and manifest["new_forward_count"] == 181 and
            manifest["ascending_prefix_sha256"] == FORWARD_PREFIX, "Manifest coverage differs")
    require([item["case_key"] for item in manifest["cases"]] == list(cases), "Manifest case order differs")
    for item in manifest["cases"]:
        key = item["case_key"]
        original = cases[key]
        position = int(original.gold_id) + 1
        require(item["label_seen_in_development"] is seen[key] and item["reused_pilot"] is (key in pilot)
                and item["gold_pos"] == position and item["gold_bin"] == position_bin(position)
                and all(item[field] == value for field, value in case_fields(original).items()),
                f"Manifest source labels differ for {key}")


def historical_rows(baseline):
    rows = {}
    for key, row in baseline.items():
        ranking = [int(identifier) for identifier in row["result"]["ranked_ids"]]
        gold = int(row["gold_id"])
        require((ranking.index(gold) + 1 if gold in ranking else None) == row["gold_ranks"]["l4"],
                f"Historical terminal rank differs from saved ranking for {key}")
        rows[key] = {
            "case_key": key,
            "gold_id": gold,
            "question_id": str(row["question_id"]),
            "ranked_ids": ranking,
            "stage_traces": row["result"]["stage_traces"],
        }
    return rows


def verify_baseline_engineering(observed, rows):
    chatbot = Counter()
    quality = Counter()
    overall_seconds = []
    for row in rows:
        stage_records = row["stage_traces"]
        active = [stage_records]
        if stage_records.get("rescue"):
            active.append(stage_records["rescue"])
        elapsed = []
        for stage in ("l1", "l2", "l3", "l4"):
            for attempt_record in active:
                if stage not in attempt_record:
                    continue
                record = attempt_record[stage]
                elapsed.append(record["seconds"])
                if stage not in ("l1", "l4"):
                    continue
                for run in record["attempts"]:
                    units = run.get("usage", {})
                    chatbot.update({field: units.get(field, 0) for field in (
                        "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens", "prompt_tokens",
                    )})
                    chatbot["reasoning_tokens"] += units.get("completion_tokens_details", {}).get("reasoning_tokens", 0)
                    run_text = run.get("raw")
                    if not isinstance(run_text, str):
                        continue
                    quality["responses"] += 1
                    quality["schema"] += run.get("parse_error") is None
                    quality["truncated"] += run.get("finish_reason") in {"length", "max_tokens", "max_output_tokens"}
                    try:
                        payload = json.loads(run_text)
                    except json.JSONDecodeError:
                        continue
                    quality["json"] += 1
                    if stage != "l4" or not isinstance(payload, dict):
                        continue
                    indices = payload.get("ranked_indices")
                    if isinstance(indices, list):
                        size = len(record["candidate_ids"])
                        valid = [j for j in indices if type(j) is int and 1 <= j <= size]
                        quality["out_of_range"] += sum(type(j) is int and not 1 <= j <= size for j in indices)
                        quality["duplicates"] += len(valid) - len(set(valid))
        overall_seconds.append(fsum(elapsed))
    mean_time = fsum(overall_seconds) / len(rows)
    scalar(observed["efficiency"]["seconds"]["mean"], mean_time, "Historical whole-case latency")
    hit = chatbot["prompt_cache_hit_tokens"]
    miss = chatbot["prompt_cache_miss_tokens"]
    prompt = chatbot["prompt_tokens"]
    prices = float((Decimal("0.02") * hit + miss + 4 * chatbot["completion_tokens"]) / 1_000_000)
    scalar(observed["chat_list_price_cny"]["total"], prices, "Historical total off-peak LLM fee")
    scalar(observed["chat_list_price_cny"]["mean"], prices / len(rows), "Historical mean off-peak LLM fee")
    scalar(observed["cache"]["weighted_hit_rate"], hit / prompt, "Historical cache rate")
    require(observed["cache"]["cache_hit_tokens"] == hit and observed["cache"]["prompt_tokens"] == prompt,
            "Historical cache totals differ")
    for metric in ("prompt_tokens", "reasoning_tokens", "completion_tokens"):
        scalar(observed["efficiency"]["tokens"][metric]["mean"], chatbot[metric] / len(rows),
               f"Historical {metric}")
    reliability = observed["reliability"]
    rate(reliability["json_valid"], quality["json"], quality["responses"], "Historical JSON parse rate")
    rate(reliability["schema_valid"], quality["schema"], quality["responses"], "Historical schema rate")
    for raw, reported in (("truncated", "returns_truncated"), ("out_of_range", "out_of_range_indices"),
                          ("duplicates", "duplicate_indices")):
        require(reliability[reported] == quality[raw], f"Historical {reported} differs")


def pair_comparison(observed, left, right, label, bootstrap=False):
    require(left.keys() == right.keys(), f"{label} is not paired")
    positions = [(ranks(left[key]), ranks(right[key])) for key in left]
    values = {
        "cases": len(positions),
        "direct_only_at_1": sum(a == 1 and b != 1 for a, b in positions),
        "baseline_only_at_1": sum(a != 1 and b == 1 for a, b in positions),
        "both_at_1": sum(a == b == 1 for a, b in positions),
        "neither_at_1": sum(a != 1 and b != 1 for a, b in positions),
    }
    for field, value in values.items():
        require(observed[field] == value, f"{label} {field} differs")
    for cutoff in (1, 5, 25):
        delta = sum(int(0 < a <= cutoff) - int(0 < b <= cutoff) for a, b in positions) / len(positions)
        scalar(observed[f"delta_recall_at_{cutoff}"], delta, f"{label} paired R@{cutoff}")
    delta = fsum(reciprocal(a) - reciprocal(b) for a, b in positions) / len(positions)
    scalar(observed["delta_map_at_25"], delta, f"{label} paired MAP@25")
    if bootstrap:
        verify_bootstrap(observed["question_bootstrap"], left, right, label)


def verify_quality(summary, rows, label):
    for field in ("json_valid", "schema_valid"):
        rate(summary[field], sum(row[field] for row in rows), len(rows), f"{label} {field}")
    for reported, raw in (("returns_truncated", "truncated"), ("out_of_range_indices", "out_of_range_count"),
                          ("duplicate_indices", "duplicate_count")):
        require(summary[reported] == sum(row[raw] for row in rows), f"{label} {reported} differs")


def verify_summary(forward, reverse, baseline, pilot, seen):
    summary = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    coverage = summary["coverage"]
    counts = {"cases": 201, "questions": 86, "same_question_different_gold_pairs": 117,
              "reused_forward": 20, "new_forward": 181, "reverse": 20, "paid_new": 201}
    require(all(coverage[field] == count for field, count in counts.items()) and
            coverage["case_keys"] == list(forward), "Summary coverage differs")
    scores(summary["forward"]["scores"], list(forward.values()), "Ascending")
    scores(summary["baseline"]["scores"], list(baseline.values()), "Four-layer baseline")
    verify_baseline_engineering(summary["baseline"], list(baseline.values()))
    verify_quality(summary["forward"]["reliability"], list(forward.values()), "Ascending")
    audit_engineering(summary["forward"], list(forward.values()), "Ascending")
    pair_comparison(summary["baseline_paired"], forward, baseline, "Ascending minus baseline", bootstrap=True)

    for label, condition in (("seen", True), ("unseen", False)):
        section = summary["strata"][label]
        keys = [key for key in forward if seen[key] is condition]
        forward_slice = {key: forward[key] for key in keys}
        baseline_slice = {key: baseline[key] for key in keys}
        require(section["cases"] == len(keys), f"{label} case count differs")
        scores(section["forward"], list(forward_slice.values()), f"{label} ascending")
        scores(section["baseline"], list(baseline_slice.values()), f"{label} baseline")
        pair_comparison(section["paired"], forward_slice, baseline_slice, label, bootstrap=True)

    for label, number in zip(BINS, (73, 70, 58)):
        section = summary["lost_in_middle"][label]
        keys = [key for key, row in forward.items() if row["gold_bin"] == label]
        forward_slice = {key: forward[key] for key in keys}
        baseline_slice = {key: baseline[key] for key in keys}
        require(section["cases"] == len(keys) == number, f"{label} case count differs")
        scores(section["forward"], list(forward_slice.values()), f"{label} ascending")
        scores(section["baseline"], list(baseline_slice.values()), f"{label} baseline")
        pair_comparison(section["paired"], forward_slice, baseline_slice, label, bootstrap=True)

    forward_controls = {key: forward[key] for key in reverse}
    observed = summary["reverse20"]
    require(observed["cases"] == 20 and observed["case_keys"] == list(reverse), "Reverse summary sample differs")
    scores(observed["forward"]["scores"], list(forward_controls.values()), "Ascending reverse controls")
    scores(observed["reverse"]["scores"], list(reverse.values()), "Descending reverse controls")
    verify_quality(observed["reverse"]["reliability"], list(reverse.values()), "Descending")
    audit_engineering(observed["reverse"], list(reverse.values()), "Descending")
    pair_comparison(observed["paired"], reverse, forward_controls, "Descending minus ascending", bootstrap=True)
    transitions = Counter((forward[key]["gold_bin"], row["gold_bin"]) for key, row in reverse.items())
    forward_hits = sum(ranks(row) == 1 for row in forward_controls.values())
    require(observed["selection"] == {"forward_hits": forward_hits, "forward_misses": 20 - forward_hits},
            "Reverse selection outcome counts differ")
    require([change["case_key"] for change in observed["rank_changes"]] == list(reverse),
            "Reverse individual rank change rows differ")
    for change in observed["rank_changes"]:
        key = change["case_key"]
        old = forward_controls[key]
        new = reverse[key]
        before = ranks(old)
        after = ranks(new)
        require((change["forward_rank"], change["reverse_rank"], change["rank_gain"]) ==
                (before or None, after or None, (before or 26) - (after or 26)),
                f"Reverse individual rank change differs for {key}")
        require((change["forward_position"], change["reverse_position"]) == (old["gold_pos"], new["gold_pos"]),
                f"Reverse individual location change differs for {key}")

    for (original, new), count in transitions.items():
        group = observed["by_transition"][f"{original}_to_{new}"]
        keys = [key for key, row in reverse.items()
                if (forward[key]["gold_bin"], row["gold_bin"]) == (original, new)]
        require(group["cases"] == count == len(keys), "Reverse transition group count differs")
        scores(group["forward"], [forward[key] for key in keys], f"{original} to {new} ascending")
        scores(group["reverse"], [reverse[key] for key in keys], f"{original} to {new} descending")
    print("Reverse transition counts:", dict(transitions))

    paid = [row for key, row in forward.items() if key not in pilot]
    reverse_rows = list(reverse.values())
    engineering = summary["engineering"]
    for label, rows in (
        ("reused_forward", [row for key, row in forward.items() if key in pilot]),
        ("new_forward", paid), ("new_forward_first", paid[:1]), ("new_forward_followups", paid[1:]),
        ("reverse_first", reverse_rows[:1]), ("reverse_followups", reverse_rows[1:]),
    ):
        audit_engineering(engineering[label], rows, label)
    for field, rows in (("new_forward_cny", paid), ("new_reverse_cny", reverse_rows),
                        ("new_paid_total_cny", paid + reverse_rows),
                        ("forward_including_reused_cny", list(forward.values()))):
        scalar(engineering[field], float(price(rows)), field)
    for length, batch in enumerate(engineering["forward_followup_batches"]):
        subset = paid[1 + length * 30:1 + (length + 1) * 30]
        require(batch["batch"] == length + 1 and batch["first_case"] == subset[0]["case_key"] and
                batch["last_case"] == subset[-1]["case_key"], "Engineering batch cases differ")
        audit_engineering(batch, subset, f"Forward batch {length + 1}")
    print(f"Off-peak list-price estimate for all {len(paid) + len(reverse_rows)} new calls: "
          f"CNY {price(paid + reverse_rows)}.")

    for name in ("report.md", "bad_cases.md"):
        contents = (RESULTS / name).read_text(encoding="utf-8")
        require(len(contents.strip()) > 100, f"Incomplete {name}")
        for target in re.findall(r"\]\(([^)]+)\)", contents):
            if (target.endswith((".md", ".json", ".jsonl")) and not target.startswith(("http:", "https:"))):
                require((RESULTS / target).is_file(), f"Broken relative deliverable link in {name}: {target}")
    examples = (RESULTS / "bad_cases.md").read_text(encoding="utf-8")
    example_keys = re.findall(r"^### (\d+_[ABCD])$", examples, re.MULTILINE)
    require(len(example_keys) == len(set(example_keys)) == 10, "Expected 10 unique example sections")
    for index, key in enumerate(example_keys):
        a, b = ranks(forward[key]), ranks(baseline[key])
        require((a == 1 and b != 1) if index < 5 else (b == 1 and a != 1),
                f"Example belongs to the wrong disagreement group: {key}")


def verify_reverse_manifest(reverse, forward, system):
    mirror = json.loads((RESULTS / "reverse20_manifest.json").read_text(encoding="utf-8"))
    require(mirror["case_keys"] == list(reverse) and mirror["ascending_prefix_sha256"] == FORWARD_PREFIX and
            mirror["descending_prefix_sha256"] == sha256(system.encode()).hexdigest(),
            "Reverse manifest case keys or prefix fingerprints differ")
    for item in mirror["cases"]:
        row = reverse[item["case_key"]]
        old = forward[item["case_key"]]
        require(row["gold_pos"] == CATALOG_SIZE + 1 - old["gold_pos"] and
                item["forward_gold_pos"] == old["gold_pos"] and
                item["forward_top1"] == old["ranked_ids"][:1] and
                all(item[field] == row[field] for field in ("gold_id", "gold_pos", "gold_bin")),
                f"Reverse manifest gold position differs for {item['case_key']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "forward", "traces", "full"))
    parser.add_argument("--source", type=Path, default=DEFAULT_EEDI_SOURCE)
    args = parser.parse_args()
    protected_trees()
    cases, pilot, catalog, historical, seen, systems = assemble(args.source)
    verify_manifest(cases, pilot, seen)
    print(f"Protected results unchanged. Full-catalog descending prefix {sha256(systems[1].encode()).hexdigest()}.")
    if args.phase == "plan":
        return
    forward, signatures = verify_trace(RESULTS / "traces.jsonl", cases, catalog, systems[0], pilot)
    paid = {row["request_key"]: signatures[row["request_key"]]
            for key, row in forward.items() if key not in pilot}
    journal(RESULTS / "checkpoints" / "forward.jsonl", paid, next(iter(paid)), 5)
    require(len({row["response_id"] for row in forward.values()}) == 201, "Duplicate ascending response ID")
    if args.phase == "forward":
        return

    reverse_cases = {key: cases[key] for key in reverse_selection(forward)}
    reverse, signatures = verify_trace(RESULTS / "reverse20_traces.jsonl", reverse_cases, catalog,
                                       systems[1], pilot, reverse=True)
    verify_reverse_manifest(reverse, forward, systems[1])
    journal(RESULTS / "checkpoints" / "reverse.jsonl", signatures, next(iter(signatures)), 3)
    require(min(row["created"] for row in reverse.values()) >= max(row["created"] for row in forward.values()),
            "A descending request was accepted before the ascending batch ended")
    combined = list(forward.values()) + list(reverse.values())
    require(len({row["response_id"] for row in combined}) == 221, "Duplicate paid response ID")
    if args.phase == "full":
        verify_summary(forward, reverse, historical_rows(historical), pilot, seen)
    print(f"Audit completed for {args.phase}.")


if __name__ == "__main__":
    main()
