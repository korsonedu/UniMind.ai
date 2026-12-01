"""Score matched Eedi full-catalog trials from persisted source data."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import fsum
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

from analyze import (
    BASELINE, BINS, average, baseline_rounds, baseline_rows, baseline_stage_data,
    baseline_summary, direct_response_stats, efficiency, extract_tokens,
    paired_comparison, percentile, rank, rate, read_jsonl, same_question_pairs, scores,
)
from full_catalog_analysis import (
    COMMON_FIELDS, FULL_N, PRICE_CNY_PER_MILLION, cache_statistics, list_price, write_json,
)
from run import CHAT_MODEL, REQUEST_OPTIONS, SYSTEM, analyze_response
from datasets import DEFAULT_EEDI_SOURCE, _sort_key, load_eedi


SEEN_RANKINGS = ROOT.parent / "eedi" / "official-r6" / "rankings.jsonl"
PILOT = ROOT / "results" / "full_catalog_traces.jsonl"
EXPECTED_PREFIX = "91884c84b6851d029785a52a9d24a33698c2554d571cfcd2d138000299e83fbb"
SHANGHAI = timezone(timedelta(hours=8))


def unique_index(rows, key, label):
    indexed = {row[key]: row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError(f"Duplicate {key} in {label}")
    return indexed


def position_bin(position):
    return BINS[sum(3 * position > factor * FULL_N for factor in (1, 2))]


def verify_sample(cases, source):
    official_catalog, holdout, development = load_eedi(source)
    groups = defaultdict(list)
    for case in holdout:
        groups[case.question_id].append(case)
    expected = []
    for question_id in sorted(groups, key=lambda key: _sort_key(int(key))):
        expected.extend(groups[question_id])
        if len(expected) >= 200:
            break
    if [case.key for case in expected] != list(cases):
        raise ValueError("The manifest differs from the first whole-question sample of at least 200 cases")
    for source_case in expected:
        current = cases[source_case.key]
        if str(current["gold_id"]) != source_case.gold_id or (
            str(current["question_id"]) != source_case.question_id
        ):
            raise ValueError(f"The manifest disagrees with the official Eedi gold for {source_case.key}")
    return {row.id: row.text for row in official_catalog}, {row.question_id for row in development}


def read_seen(path, cases):
    official_rows = unique_index(read_jsonl(path), "question_choice_id", "official-r6 rankings")
    if len(official_rows) != 887:
        raise ValueError("Expected 887 unique official-r6 rankings")
    seen = {}
    for key, case in cases.items():
        official = official_rows[key]
        flag = official["label_seen_in_development"]
        if (str(official["question_id"]), str(official["gold_id"])) != (
            str(case["question_id"]), str(case["gold_id"])
        ) or type(flag) is not bool:
            raise ValueError(f"Official-r6 question, gold ID, or development flag differs for {key}")
        seen[key] = flag
    return seen


def catalog_prefix(catalog, *, reverse):
    ids = list(range(FULL_N))
    if reverse:
        ids.reverse()
    candidates = [
        {"index": position, "id": gold_id, "text": catalog[str(gold_id)]}
        for position, gold_id in enumerate(ids, 1)
    ]
    catalog_text = "\n".join([
        f"Misconception catalog, {FULL_N} entries:",
        *(f"[{row['index']}] {row['text']}" for row in candidates),
    ])
    catalog_bytes = catalog_text.encode("utf-8")
    prefix = catalog_text + "\n\n" + SYSTEM
    prefix_bytes = prefix.encode("utf-8")
    expected = {
        "prefix_sha256": sha256(prefix_bytes).hexdigest(),
        "prefix_bytes": len(prefix_bytes),
        "catalog_sha256": sha256(catalog_bytes).hexdigest(),
        "catalog_bytes": len(catalog_bytes),
    }
    if not reverse and expected["prefix_sha256"] != EXPECTED_PREFIX:
        raise ValueError("The input text differs from the pilot's fixed static prefix")
    return ids, candidates, prefix, expected


def valid_usage(trial):
    original = trial["raw_response"]["usage"]
    usage = trial["usage"]
    for key in ("prompt_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
                "completion_tokens", "total_tokens"):
        if type(original[key]) is not int or original[key] < 0 or original[key] != usage[key]:
            raise ValueError(f"Missing or inconsistent DeepSeek usage field {key}")
    if original["prompt_tokens"] != (
        original["prompt_cache_hit_tokens"] + original["prompt_cache_miss_tokens"]
    ) or original["total_tokens"] != original["prompt_tokens"] + original["completion_tokens"]:
        raise ValueError("DeepSeek token accounting differs from its component counts")
    clean = extract_tokens(original)
    if clean != extract_tokens(usage) or "reasoning_tokens" not in clean:
        raise ValueError("DeepSeek usage and recorded usage disagree on reasoning tokens")
    return clean


def score_trials(raw_rows, cases, catalog, *, reverse):
    by_key = unique_index(raw_rows, "case_key", "reverse traces" if reverse else "forward traces")
    if by_key.keys() != cases.keys():
        raise ValueError("Trace keys differ from the expected scored cases")
    ids, candidates, prefix, metadata = catalog_prefix(catalog, reverse=reverse)
    rows = {}
    for key, case in cases.items():
        trial = by_key[key]
        labels = ("subject", "construct", "question", "options", "correct", "wrong")
        if any(trial["case"][label] != case[label] for label in labels) or (
            str(trial["question_id"]), str(trial["gold_id"])
        ) != (str(case["question_id"]), str(case["gold_id"])):
            raise ValueError(f"Gold or question differs for {key}")
        position = ids.index(int(case["gold_id"])) + 1
        if trial["gold_pos"] != position or trial["gold_bin"] != position_bin(position):
            raise ValueError(f"The stored gold position differs for {key}")
        if trial["candidates"] != candidates or trial["messages"][0] != {"role": "system", "content": prefix}:
            raise ValueError(f"Pinned candidate sequence or prefix differs for {key}")
        question = "\n".join([
            f"Subject: {case['subject']}",
            f"Construct: {case['construct']}",
            f"Question: {case['question']}",
            *(f"{letter}. {case['options'][letter]}" for letter in "ABCD"),
            f"Correct option: {case['correct']}",
            f"Student's selected wrong option: {case['wrong']}",
        ])
        if trial["messages"][1:] != [{"role": "user", "content": question}]:
            raise ValueError(f"The question prompt differs for {key}")
        if any(trial[field] != metadata[field] for field in COMMON_FIELDS):
            raise ValueError(f"Static prefix hash/length differs for {key}")
        if (trial["N"] != FULL_N or trial["absent_gold"] or trial["requested_model"] != CHAT_MODEL
                or trial["request_options"] != REQUEST_OPTIONS or trial["status"] != "ok"):
            raise ValueError(f"Unexpected generation settings or failed request for {key}")
        ranking = [str(identifier) for identifier in trial["ranked_ids"]]
        if len(ranking) > 25 or len(set(ranking)) != len(ranking) or not set(ranking) <= catalog.keys():
            raise ValueError(f"Invalid filtered ranking for {key}")
        choices = trial["raw_response"].get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        content = content if isinstance(content, str) else ""
        if choice.get("finish_reason") != trial["finish_reason"] or content != trial["raw_content"]:
            raise ValueError(f"Raw response differs from its normalized form for {key}")
        recomputed = analyze_response(trial, content, trial["finish_reason"])
        fields = ("ranked_ids", "json_valid", "schema_valid", "out_of_range_count", "duplicate_count")
        if any(trial[field] != recomputed[field] for field in fields):
            raise ValueError(f"Saved filtered response disagrees with the original response for {key}")
        rows[key] = {
            **trial, "rank": rank(str(case["gold_id"]), ranking),
            "top1": ranking[0] if ranking else None, "tokens": valid_usage(trial),
        }
    return rows


def unique_response_ids(rows):
    identifiers = [row["raw_response"]["id"] for row in rows]
    if any(not isinstance(value, str) or not value for value in identifiers):
        raise ValueError("A trace has no DeepSeek response ID")
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("Some traces contain the same DeepSeek response ID")


def include_checkpoint_rate_limits(rows, checkpoint):
    counts = Counter()
    with checkpoint.open(encoding="utf-8") as stream:
        for line in stream:
            if '"event":"rate_limited"' in line:
                event = json.loads(line)
                if event["event"] == "rate_limited":
                    counts[event["request_key"]] += 1
    valid = {row["request_key"] for row in rows}
    if not counts.keys() <= valid:
        raise ValueError("The rate-limit log contains an unexpected request")
    for row in rows:
        count = counts[row["request_key"]]
        if count < len(row["rate_limits"]):
            raise ValueError("The saved response reports more 429s than the checkpoint")
        row["checkpoint_rate_limits"] = count


def baseline_engineering(rows):
    aggregate = []
    retries = 0
    duplicate_ranks = 0
    duplicate_cases = 0
    for row in rows:
        trace = row["trace"]
        llm_tokens = Counter()
        case_repeated = False
        for stage in ("l1", "l4"):
            llm_tokens.update(baseline_stage_data(trace, stage)["tokens"])
            for episode in baseline_rounds(trace, stage):
                for attempt in episode["attempts"]:
                    retries += sum(
                        failure.get("status_code") == 429 for failure in attempt.get("transport_failures", [])
                    )
                    if stage != "l4" or not isinstance(attempt.get("raw"), str):
                        continue
                    try:
                        payload = json.loads(attempt["raw"])
                    except json.JSONDecodeError:
                        continue
                    indices = payload.get("ranked_indices") if isinstance(payload, dict) else None
                    if isinstance(indices, list):
                        indices = [index for index in indices if type(index) is int
                                   and 1 <= index <= len(episode["candidate_ids"])]
                        duplicates = len(indices) - len(set(indices))
                        duplicate_ranks += duplicates
                        case_repeated |= bool(duplicates)
        duplicate_cases += case_repeated
        aggregate.append({"tokens": dict(llm_tokens)})
    cost = list_price(aggregate, use_api_timestamps=False)
    cost["basis"] = "DeepSeek L1/L4 token usage valued at off-peak list rates, including rescue. Embedding and reranking excluded."
    return {
        "cache": cache_statistics(aggregate), "chat_list_price_cny": cost,
        "rate_limits": {"attempts": retries},
        "duplicate_indices": duplicate_ranks, "cases_with_duplicate_indices": duplicate_cases,
    }


def direct_engineering(rows):
    ordered = sorted(row["seconds"] for row in rows)
    tokens = [row["tokens"]["prompt_tokens"] for row in rows]
    provider_times = [datetime.fromtimestamp(row["raw_response"]["created"], SHANGHAI) for row in rows]
    retries = [row.get("checkpoint_rate_limits", len(row["rate_limits"])) for row in rows]
    price = list_price(rows, use_api_timestamps=False)
    price["basis"] = "Common off-peak list rates as requested, applied to measured token usage."
    return {
        "cases": len(rows), "efficiency": efficiency(rows), "cache": cache_statistics(rows),
        "chat_list_price_cny": price,
        "reliability": {
            **direct_response_stats(rows),
            "cases_with_duplicate_indices": sum(row["duplicate_count"] > 0 for row in rows),
            "valid_usage": rate(sum(row["usage_valid"] is True for row in rows), len(rows)),
            "finish_reasons": dict(Counter(row["finish_reason"] for row in rows)),
        },
        "latency_percentiles_seconds": {
            "p50": percentile(ordered, 0.50), "p95": percentile(ordered, 0.95),
            "p99": percentile(ordered, 0.99), "max": ordered[-1],
        },
        "provider_service_seconds": average([row["service_seconds"] for row in rows]),
        "prompt_tokens_min": min(tokens), "prompt_tokens_max": max(tokens),
        "with_cache_hits": rate(sum(row["tokens"]["cached_prompt_tokens"] > 0 for row in rows), len(rows)),
        "rate_limits": {
            "attempts": sum(retries),
            "affected_cases": sum(count > 0 for count in retries),
        },
        "first_api_timestamp": min(provider_times).isoformat(),
        "last_api_timestamp": max(provider_times).isoformat(),
        "returned_models": dict(Counter(row["raw_response"]["model"] for row in rows)),
        "returned_system_fingerprints": dict(Counter(
            row["raw_response"].get("system_fingerprint") or "missing" for row in rows
        )),
    }


def comparison(rows, old, *, bootstrap=False):
    return {
        "cases": len(rows),
        "questions": len({str(row["question_id"]) for row in rows}),
        "forward": scores(rows),
        "baseline": scores([old[row["case_key"]] for row in rows]),
        "paired": paired_comparison(rows, old, bootstrap=bootstrap),
    }


def reverse_selection(rows):
    groups = {"forward_miss": [], "forward_hit": []}
    for row in rows:
        if row["gold_bin"] in ("middle", "back"):
            groups["forward_hit" if row["rank"] == 1 else "forward_miss"].append(row["case_key"])
    chosen = set(groups["forward_miss"][:10] + groups["forward_hit"][:10])
    if len(chosen) < 20:
        rest = [
            row["case_key"] for row in rows
            if row["gold_bin"] in ("middle", "back") and row["case_key"] not in chosen
        ]
        chosen.update(rest[:20 - len(chosen)])
    if len(chosen) != 20:
        raise ValueError("Fewer than 20 eligible middle/back cases")
    return chosen


def reverse_comparison(reverse, forward, *, bootstrap=False):
    group = comparison(reverse, forward, bootstrap=bootstrap)
    group["reverse"], group["forward"] = group["forward"], group.pop("baseline")
    return group


def reverse_results(reverse_by_key, forward_by_key, flags):
    reverse = list(reverse_by_key.values())
    selected_forward = [forward_by_key[key] for key in reverse_by_key]
    transitions = defaultdict(list)
    changes = []
    for before, after in zip(selected_forward, reverse):
        if before["messages"][1:] != after["messages"][1:] or (
            before["gold_pos"] + after["gold_pos"] != FULL_N + 1
        ):
            raise ValueError(f"Reverse input or mirrored position differs for {before['case_key']}")
        transitions[f"{before['gold_bin']}_to_{after['gold_bin']}"].append(after)
        changes.append({
            "case_key": before["case_key"], "question_id": before["question_id"],
            "gold_id": int(before["gold_id"]), "label_seen_in_development": flags[before["case_key"]],
            "forward_position": before["gold_pos"], "reverse_position": after["gold_pos"],
            "forward_bin": before["gold_bin"], "reverse_bin": after["gold_bin"],
            "forward_rank": before["rank"], "reverse_rank": after["rank"],
            "forward_top1": before["top1"], "reverse_top1": after["top1"],
            "rank_gain": (before["rank"] or 26) - (after["rank"] or 26),
        })
    gains = [change["rank_gain"] for change in changes]
    original_positions = {
        bucket: [row for row in reverse if forward_by_key[row["case_key"]]["gold_bin"] == bucket]
        for bucket in ("middle", "back")
    }
    return {
        "cases": len(reverse), "case_keys": list(reverse_by_key),
        "selection": {
            "forward_misses": sum(row["rank"] != 1 for row in selected_forward),
            "forward_hits": sum(row["rank"] == 1 for row in selected_forward),
        },
        "forward": {"scores": scores(selected_forward), **direct_engineering(selected_forward)},
        "reverse": {"scores": scores(reverse), **direct_engineering(reverse)},
        "paired": paired_comparison(reverse, forward_by_key, bootstrap=True),
        "by_original_position": {
            bucket: reverse_comparison(rows, forward_by_key, bootstrap=True)
            for bucket, rows in original_positions.items()
        },
        "by_transition": {
            path: reverse_comparison(rows, forward_by_key, bootstrap=True)
            for path, rows in sorted(transitions.items())
        },
        "rank_changes": changes,
        "rank_change_summary": {
            "mean_rank_gain": average(gains)["mean"],
            "median_rank_gain": percentile(sorted(gains), 0.50),
            "improved": sum(gain > 0 for gain in gains),
            "worsened": sum(gain < 0 for gain in gains),
            "unchanged": sum(gain == 0 for gain in gains),
            "null_rank_encoding": 26,
        },
        **{field: reverse[0][field] for field in COMMON_FIELDS},
    }


def engineering_summary(forward, reused, new, reverse):
    paid_forward, paid_reverse = direct_engineering(new), direct_engineering(reverse)
    size = 30
    followups = new[1:]
    windows = [followups[index:index + size] for index in range(0, len(followups), size)]
    reused_keys = {row["case_key"] for row in reused}

    def per_trial(row, *, reused_pilot):
        tokens = row["tokens"]
        cost = fsum(tokens[key] * price for key, price in PRICE_CNY_PER_MILLION.items()) / 1_000_000
        return {
            "case_key": row["case_key"], "reused_pilot": reused_pilot,
            "seconds": row["seconds"], "prompt_tokens": tokens["prompt_tokens"],
            "prompt_cache_hit_tokens": tokens["cached_prompt_tokens"],
            "reasoning_tokens": tokens["reasoning_tokens"],
            "completion_tokens": tokens["completion_tokens"], "chat_list_price_cny": cost,
        }

    return {
        "reused_forward": direct_engineering(reused),
        "new_forward": paid_forward,
        "new_forward_first": direct_engineering(new[:1]),
        "new_forward_followups": direct_engineering(followups),
        "forward_followup_batches": [
            {"batch": index, "first_case": rows[0]["case_key"], "last_case": rows[-1]["case_key"],
             **direct_engineering(rows)}
            for index, rows in enumerate(windows, 1)
        ],
        "reverse_first": direct_engineering(reverse[:1]),
        "reverse_followups": direct_engineering(reverse[1:]),
        "new_forward_cny": paid_forward["chat_list_price_cny"]["total"],
        "new_reverse_cny": paid_reverse["chat_list_price_cny"]["total"],
        "new_paid_total_cny": fsum(g["chat_list_price_cny"]["total"] for g in (paid_forward, paid_reverse)),
        "forward_including_reused_cny": list_price(forward, use_api_timestamps=False)["total"],
        "per_request": {
            "forward": [per_trial(row, reused_pilot=row["case_key"] in reused_keys) for row in forward],
            "reverse": [per_trial(row, reused_pilot=False) for row in reverse],
        },
    }


def build_summary(manifest, raw_forward, raw_reverse, pilot, baseline_path, seen_path,
                  source=DEFAULT_EEDI_SOURCE, checkpoint_dir=None):
    cases = unique_index(manifest["cases"], "case_key", "manifest")
    catalog, development_questions = verify_sample(cases, source)
    counts = Counter(str(case["question_id"]) for case in cases.values())
    old_by_key = unique_index(pilot, "case_key", "pilot traces")
    if len(old_by_key) != 20 or not old_by_key.keys() <= cases.keys():
        raise ValueError("The complete set of 20 pilot cases is required")
    raw_forward_by_key = unique_index(raw_forward, "case_key", "forward traces")
    for key, original in old_by_key.items():
        if raw_forward_by_key[key] != original:
            raise ValueError(f"The reused pilot trace changed for {key}")
    forward_by_key = score_trials(raw_forward, cases, catalog, reverse=False)
    forward = list(forward_by_key.values())
    reverse_keys = reverse_selection(forward)
    actual_reverse_keys = [row["case_key"] for row in raw_reverse]
    if actual_reverse_keys != [key for key in cases if key in reverse_keys]:
        raise ValueError("Reverse trace keys do not match the deterministic middle/back selection")
    reverse_by_key = score_trials(
        raw_reverse, {key: cases[key] for key in actual_reverse_keys}, catalog, reverse=True,
    )
    reverse = list(reverse_by_key.values())
    unique_response_ids(forward + reverse)

    seen = read_seen(seen_path, cases)
    if any(seen[key] is not case["label_seen_in_development"] for key, case in cases.items()):
        raise ValueError("Manifest development flags disagree with the official-r6 ranking")
    baseline = baseline_rows(baseline_path, cases)
    base_rows = list(baseline.values())
    base = baseline_summary(base_rows, {}, baseline_path)
    base_budget = baseline_engineering(base_rows)
    base["reliability"].update({name: base_budget.pop(name) for name in (
        "duplicate_indices", "cases_with_duplicate_indices",
    )})
    base.update(base_budget)
    reused = [row for row in forward if row["case_key"] in old_by_key]
    new = [row for row in forward if row["case_key"] not in old_by_key]
    if checkpoint_dir is not None:
        include_checkpoint_rate_limits(new, checkpoint_dir / "forward.jsonl")
        include_checkpoint_rate_limits(reverse, checkpoint_dir / "reverse.jsonl")
    return {
        "coverage": {
            "cases": len(forward), "questions": len(counts), "case_keys": list(cases),
            "same_question_different_gold_pairs": len(same_question_pairs(forward)),
            "reused_forward": len(reused), "new_forward": len(new), "reverse": len(reverse),
            "paid_new": len(new) + len(reverse),
        },
        "baseline": base,
        "forward": {
            "scores": scores(forward), **direct_engineering(forward),
            **{field: forward[0][field] for field in COMMON_FIELDS},
        },
        "baseline_paired": paired_comparison(forward, baseline, bootstrap=True),
        "strata": {
            name: comparison([row for row in forward if seen[row["case_key"]] is flag], baseline, bootstrap=True)
            for name, flag in (("seen", True), ("unseen", False))
        },
        "lost_in_middle": {
            bucket: comparison([row for row in forward if row["gold_bin"] == bucket], baseline, bootstrap=True)
            for bucket in BINS
        },
        "sensitivity": {
            "new_forward_only": comparison(new, baseline, bootstrap=True),
            "outside_baseline_development": comparison(
                [row for row in forward if str(row["question_id"]) not in development_questions],
                baseline, bootstrap=True,
            ),
        },
        "reverse20": reverse_results(reverse_by_key, forward_by_key, seen),
        "engineering": engineering_summary(forward, reused, new, reverse),
        "methodology": {
            "sampling": "Whole questions in the existing seeded QuestionId SHA-256 order through the first cumulative count at least 200.",
            "strata_source": str(seen_path),
            "strata": "Official-r6 label_seen_in_development is matched by question_choice_id, with question and gold ID verified.",
            "sensitivity": "Repeat the paired comparison on new forward trials only and, separately, outside the earlier four-layer development questions.",
            "positions": {"front": [1, 862], "middle": [863, 1724], "back": [1725, 2587]},
            "scoring": "Single Eedi gold per wrong option. MAP@25 equals the mean reciprocal rank through position 25. Missing gold in ranking contributes zero.",
            "paired_intervals": "5,000 paired percentile bootstrap replicates sample whole QuestionId clusters with replacement. Each replicate scores wrong options equally.",
            "reverse_selection": "Within original middle/back, take the first ten misses and first ten hits by deterministic sample order, then fill any shortage in sample order.",
            "reverse_interpretation": "Reversal reflects position p to 2588 - p. Original middle mostly remains middle. Rank gain uses rank 26 for unreturned gold. Post-outcome sampling bounds the inference to selected cases.",
            "cost": "DeepSeek monitored usage valued at off-peak yuan list rates. Completion includes reasoning. Historic four-layer embedding and reranking usage are separate.",
            "cache": "Weighted hit rate is the sum of API prompt_cache_hit_tokens divided by the sum of prompt_tokens.",
            "latency": "Direct seconds include local pacing/retry waits. Baseline sums the stage timings including rescue.",
            "batching": "Forward follow-ups are shown in 30-case windows of the deterministic submission queue. API timestamps are in Asia/Shanghai.",
            "rate_limits": "New 429 counts use the append-only event logs, including rejected attempts across resumes.",
            "quality": "Baseline JSON counts use L1/L4 model responses. Direct JSON counts use one response per trial. Rankings filter repeated and out-of-range indices without padding.",
        },
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=HERE / "manifest.json")
    parser.add_argument("--forward", type=Path, default=HERE / "traces.jsonl")
    parser.add_argument("--reverse", type=Path, default=HERE / "reverse20_traces.jsonl")
    parser.add_argument("--pilot", type=Path, default=PILOT)
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--seen", type=Path, default=SEEN_RANKINGS)
    parser.add_argument("--source", type=Path, default=DEFAULT_EEDI_SOURCE)
    parser.add_argument("--checkpoint-dir", type=Path, default=HERE / "checkpoints")
    parser.add_argument("--out", type=Path, default=HERE / "summary.json")
    args = parser.parse_args()
    summary = build_summary(
        json.loads(args.manifest.read_text(encoding="utf-8")),
        read_jsonl(args.forward), read_jsonl(args.reverse), read_jsonl(args.pilot),
        args.baseline, args.seen, args.source, args.checkpoint_dir,
    )
    write_json(args.out, summary)
    print(f"Wrote {args.out} with {summary['coverage']['cases']} forward and {summary['coverage']['reverse']} reverse cases")


if __name__ == "__main__":
    main()
