"""Score the persisted Eedi scale trials and their paired four-stage baseline."""
import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
from math import fsum
from pathlib import Path
from random import Random

ROOT = Path(__file__).resolve().parent
BASELINE = ROOT.parent / "misconception-v2" / "results" / "traces.jsonl"
DIAGNOSTIC_CHECKPOINT = ROOT / "checkpoints" / "initial-smoke.traces.jsonl"
SCALES = (20, 50, 100, 300, 600)
BINS = ("front", "middle", "back")
STAGES = ("l1", "l2", "l3", "l4")
TRUNCATED = {"length", "max_tokens", "max_output_tokens"}
BOOTSTRAP_SEED = 20261202
BOOTSTRAP_DRAWS = 5000
TOKENS = ("prompt_tokens", "reasoning_tokens", "completion_tokens",
          "cached_prompt_tokens", "uncached_prompt_tokens", "total_tokens")


def read_jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def rate(count, denominator):
    return {"count": count, "denominator": denominator,
            "rate": count / denominator if denominator else None}


def average(values):
    observed = [value for value in values if value is not None]
    return {"mean": fsum(observed) / len(observed) if observed else None,
            "total": sum(observed) if observed else None,
            "observed": len(observed), "denominator": len(values)}


def rr(rank):
    return 1 / rank if rank is not None and rank <= 25 else 0.0


def rank(gold, ranked_ids):
    return ranked_ids.index(gold) + 1 if gold in ranked_ids else None


def same_question_pairs(rows):
    questions = defaultdict(list)
    for row in rows:
        questions[str(row["question_id"])].append(row)
    return [
        (left, right)
        for group in questions.values()
        for left, right in combinations(group, 2)
        if str(left["gold_id"]) != str(right["gold_id"])
    ]


def scores(rows):
    pairs = same_question_pairs(rows)
    return {
        **{
            f"recall_at_{cutoff}": rate(
                sum(row["rank"] is not None and row["rank"] <= cutoff for row in rows), len(rows)
            )
            for cutoff in (1, 5, 25)
        },
        "map_at_25": average([rr(row["rank"]) for row in rows])["mean"],
        "different_gold_pairs": {
            "same_top1": rate(
                sum(left["top1"] is not None and left["top1"] == right["top1"] for left, right in pairs),
                len(pairs),
            ),
            "both_correct_at_1": rate(
                sum(left["rank"] == right["rank"] == 1 for left, right in pairs), len(pairs)
            ),
        },
    }


def percentile(sorted_values, probability):
    position = (len(sorted_values) - 1) * probability
    lower = int(position)
    fraction = position - lower
    return sorted_values[lower] + fraction * (sorted_values[min(lower + 1, len(sorted_values) - 1)]
                                              - sorted_values[lower])


def question_bootstrap(pairs):
    groups = defaultdict(list)
    for row, old in pairs:
        groups[str(row["question_id"])].append((row, old))
    observations = [
        (len(group),
         sum(int(row["rank"] == 1) - int(old["rank"] == 1) for row, old in group),
         fsum(rr(row["rank"]) - rr(old["rank"]) for row, old in group))
        for _, group in sorted(groups.items())
    ]
    draws_r1, draws_map = [], []
    if observations:
        rng = Random(BOOTSTRAP_SEED)
        for _ in range(BOOTSTRAP_DRAWS):
            count, delta_r1, delta_map = zip(*rng.choices(observations, k=len(observations)))
            denominator = sum(count)
            draws_r1.append(sum(delta_r1) / denominator)
            draws_map.append(fsum(delta_map) / denominator)

    def interval(values):
        ordered = sorted(values)
        return [percentile(ordered, 0.025), percentile(ordered, 0.975)] if ordered else None

    return {
        "questions": len(groups), "resamples": len(draws_r1), "seed": BOOTSTRAP_SEED,
        "delta_recall_at_1_ci_95": interval(draws_r1),
        "delta_map_at_25_ci_95": interval(draws_map),
    }


def paired_comparison(rows, baseline, *, bootstrap=False):
    pairs = [(row, baseline[row["case_key"]]) for row in rows]
    return {
        "cases": len(pairs),
        "direct_only_at_1": sum(row["rank"] == 1 and old["rank"] != 1 for row, old in pairs),
        "baseline_only_at_1": sum(row["rank"] != 1 and old["rank"] == 1 for row, old in pairs),
        "both_at_1": sum(row["rank"] == old["rank"] == 1 for row, old in pairs),
        "neither_at_1": sum(row["rank"] != 1 and old["rank"] != 1 for row, old in pairs),
        **{
            f"delta_recall_at_{cutoff}": average([
                int(row["rank"] is not None and row["rank"] <= cutoff)
                - int(old["rank"] is not None and old["rank"] <= cutoff)
                for row, old in pairs
            ])["mean"]
            for cutoff in (1, 5, 25)
        },
        "delta_map_at_25": average([rr(row["rank"]) - rr(old["rank"]) for row, old in pairs])["mean"],
        **({"question_bootstrap": question_bootstrap(pairs)} if bootstrap else {}),
    }


def extract_tokens(usage):
    usage = usage or {}
    details = usage.get("completion_tokens_details") or {}
    prompt_details = usage.get("prompt_tokens_details") or {}
    fields = {
        "reasoning_tokens": details.get("reasoning_tokens", usage.get("reasoning_tokens")),
        "cached_prompt_tokens": usage.get("prompt_cache_hit_tokens", prompt_details.get("cached_tokens")),
        "uncached_prompt_tokens": usage.get("prompt_cache_miss_tokens"),
        **{field: usage.get(field) for field in ("prompt_tokens", "completion_tokens", "total_tokens")},
    }
    if fields["uncached_prompt_tokens"] is None:
        prompt, cached = fields["prompt_tokens"], fields["cached_prompt_tokens"]
        if type(prompt) is int and type(cached) is int:
            fields["uncached_prompt_tokens"] = prompt - cached
    return {field: value for field, value in fields.items() if type(value) is int and value >= 0}


def efficiency(rows):
    return {
        "seconds": average([row["seconds"] for row in rows]),
        "tokens": {field: average([row["tokens"].get(field) for row in rows]) for field in TOKENS},
    }


def baseline_rounds(trace, stage):
    yield trace[stage]
    rescue = trace.get("rescue")
    if rescue is not None and stage in rescue:
        yield rescue[stage]


def baseline_stage_data(trace, stage):
    rounds = list(baseline_rounds(trace, stage))
    tokens = Counter()
    for round_trace in rounds:
        for attempt in round_trace.get("attempts", [round_trace]):
            tokens.update(extract_tokens(attempt.get("usage")))
    return {"seconds": fsum(round_trace["seconds"] for round_trace in rounds), "tokens": dict(tokens)}


def baseline_response_stats(rows):
    raw_json = schema = truncated = outside = offending = 0
    response_count = 0
    for row in rows:
        trace = row["trace"]
        for stage in ("l1", "l4"):
            for round_trace in baseline_rounds(trace, stage):
                for attempt in round_trace["attempts"]:
                    if not isinstance(attempt.get("raw"), str):
                        continue
                    response_count += 1
                    truncated += attempt.get("finish_reason") in TRUNCATED
                    schema += attempt.get("parse_error") is None
                    try:
                        payload = json.loads(attempt["raw"])
                    except json.JSONDecodeError:
                        continue
                    raw_json += 1
                    if stage != "l4" or not isinstance(payload, dict):
                        continue
                    indices = payload.get("ranked_indices")
                    if not isinstance(indices, list):
                        continue
                    invalid = sum(
                        type(index) is int and not 1 <= index <= len(round_trace["candidate_ids"])
                        for index in indices
                    )
                    outside += invalid
                    offending += invalid > 0
    return {
        "json_valid": rate(raw_json, response_count),
        "schema_valid": rate(schema, response_count),
        "returns_truncated": truncated,
        "out_of_range_indices": outside,
        "responses_with_out_of_range_indices": offending,
        "catalog_match_true": rate(sum(row["catalog_match"] is True for row in rows), len(rows)),
    }


def baseline_rows(source, cases):
    rows = {}
    for trace in read_jsonl(source):
        key = trace["key"]
        if key not in cases:
            continue
        if key in rows:
            raise ValueError(f"Baseline contains duplicate case {key}")
        case = cases[key]
        gold = str(case["gold_id"])
        if gold != str(trace["gold_id"]) or str(case["question_id"]) != str(trace["question_id"]):
            raise ValueError(f"Baseline gold or question differs for {key}")
        original_input = trace["input"]
        fields = {"subject": "subject", "construct": "construct", "question": "question",
                  "options": "options", "correct": "correct_answer", "wrong": "student_answer"}
        if any(case[field] != original_input[original] for field, original in fields.items()):
            raise ValueError(f"Baseline question and answers differ for {key}")
        result = trace["result"]
        ranked = [str(entry_id) for entry_id in result["ranked_ids"]]
        ranks = trace["gold_ranks"]
        if rank(gold, ranked) != ranks["l4"]:
            raise ValueError(f"Baseline persisted L4 rank disagrees with ranked IDs for {key}")
        rows[key] = {
            "case_key": key, "question_id": case["question_id"], "gold_id": gold,
            "rank": ranks["l4"], "top1": ranked[0] if ranked else None,
            "catalog_match": result["catalog_match"], "ranks": ranks,
            "trace": result["stage_traces"],
        }
    if rows.keys() != cases.keys():
        raise ValueError(f"Missing baseline cases: {list(cases.keys() - rows.keys())}")
    return rows


def baseline_summary(rows, strata, source):
    stages = {stage: [baseline_stage_data(row["trace"], stage) for row in rows] for stage in STAGES}
    totals = []
    for index in range(len(rows)):
        llm_tokens = Counter(stages["l1"][index]["tokens"])
        llm_tokens.update(stages["l4"][index]["tokens"])
        totals.append({
            "seconds": fsum(stages[stage][index]["seconds"] for stage in STAGES),
            "tokens": dict(llm_tokens),
        })
    return {
        "source": str(source), "catalog_size": 2587,
        "scores": scores(rows),
        "reliability": baseline_response_stats(rows),
        "efficiency": efficiency(totals),
        "efficiency_by_stage": {stage: efficiency(stage_rows) for stage, stage_rows in stages.items()},
        "strata": {
            label: {"cases": len(group), "case_keys": list(group), "scores": scores(list(group.values()))}
            for label, group in strata.items()
        },
    }


def verify_trial(trial, case, n, absent):
    label = (trial["case_key"], n, absent)
    if str(trial["question_id"]) != str(case["question_id"]) or str(trial["gold_id"]) != str(case["gold_id"]):
        raise ValueError(f"Trial gold or question differs for {label}")
    gold = str(case["gold_id"])
    # The absent trial removes the first entry and admits entry 51.
    expected_pool = {str(i) for i in case["base_pool"][int(absent):n + int(absent)]}
    candidates = trial["candidates"]
    ids = [str(candidate["id"]) for candidate in candidates]
    if len(ids) != n or set(ids) != expected_pool or [
        candidate["index"] for candidate in candidates
    ] != list(range(1, n + 1)):
        raise ValueError(f"Trial has an incorrect numbered candidate pool for {label}")
    gold_position = rank(gold, ids)
    if trial["gold_pos"] != gold_position or (gold_position is None) != absent:
        raise ValueError(f"Trial gold position disagrees with the candidate list for {label}")
    gold_bin = None
    if gold_position is not None:
        gold_bin = BINS[sum(3 * gold_position > factor * n for factor in (1, 2))]
    if trial["gold_bin"] != gold_bin:
        raise ValueError(f"Trial gold bin is invalid for {label}")
    ranked = [str(entry_id) for entry_id in trial["ranked_ids"]]
    if len(ranked) > 25 or len(set(ranked)) != len(ranked) or not set(ranked) <= expected_pool:
        raise ValueError(f"Invalid filtered ranking for {label}")
    return {
        **trial, "rank": rank(gold, ranked), "top1": ranked[0] if ranked else None,
        "tokens": extract_tokens(trial["usage"]),
    }


def direct_response_stats(rows):
    counts = len(rows)
    return {
        "json_valid": rate(sum(row["json_valid"] is True for row in rows), counts),
        "schema_valid": rate(sum(row["schema_valid"] is True for row in rows), counts),
        "catalog_match_true": rate(sum(row["catalog_match"] is True for row in rows), counts),
        "catalog_match_false": rate(sum(row["catalog_match"] is False for row in rows), counts),
        "catalog_match_missing": sum(type(row["catalog_match"]) is not bool for row in rows),
        "returns_truncated": sum(
            row["truncated"] is True or row["finish_reason"] in TRUNCATED for row in rows
        ),
        "out_of_range_indices": sum(row["out_of_range_count"] for row in rows),
        "responses_with_out_of_range_indices": sum(row["out_of_range_count"] > 0 for row in rows),
        "duplicate_indices": sum(row["duplicate_count"] for row in rows),
        "filtered_ranked_ids": average([len(row["ranked_ids"]) for row in rows]),
        "statuses": dict(Counter(row["status"] for row in rows)),
    }


def absent_summary(rows, present):
    false_acceptances = [
        {
            "case_key": row["case_key"], "question_id": row["question_id"],
            "gold_id": row["gold_id"], "top1_id": row["top1"],
            "confidence": row["confidence"],
            "reason_for_top1": (row["response"] or {}).get("reason_for_top1"),
            "present_catalog_match": present.get(row["case_key"], {}).get("catalog_match"),
        }
        for row in rows if row["catalog_match"] is True
    ]
    confidence = Counter(row["confidence"] for row in false_acceptances)
    return {
        "cases": len(rows),
        "correct_rejection": rate(sum(row["catalog_match"] is False for row in rows), len(rows)),
        "false_acceptance": rate(len(false_acceptances), len(rows)),
        "false_acceptance_confidence": {
            **{level: confidence[level] for level in ("high", "medium", "low")},
            "missing_or_invalid": sum(count for level, count in confidence.items()
                                      if level not in ("high", "medium", "low")),
        },
        "false_acceptances": false_acceptances,
        "present_same_cases_catalog_match_true": rate(
            sum(present[row["case_key"]]["catalog_match"] is True for row in rows if row["case_key"] in present),
            sum(row["case_key"] in present for row in rows),
        ),
        "reliability": direct_response_stats(rows),
        "efficiency": efficiency(rows),
    }


def diagnostic_summary(path, cases):
    expected = {(key, n, False) for key in list(cases)[:3] for n in SCALES}
    retries = 0
    trials = {}
    for event in read_jsonl(path):
        if event["event"] == "rate_limited":
            retries += 1
        if event["event"] != "result":
            continue
        trial = event["trace"]
        key = trial["case_key"]
        identity = (key, trial["N"], trial["absent_gold"])
        if identity in trials or identity not in expected:
            raise ValueError(f"Unexpected or duplicate diagnostic trial {identity}")
        trials[identity] = verify_trial(trial, cases[key], identity[1], identity[2])
    rows = list(trials.values())
    by_n = {}
    for n in SCALES:
        subset = [row for row in rows if row["N"] == n]
        by_n[str(n)] = {
            "reliability": direct_response_stats(subset),
            "efficiency": efficiency(subset),
        }
    created = [
        (row["raw_response"] or {}).get("created") for row in rows
        if type((row["raw_response"] or {}).get("created")) is int
    ]
    return {
        "source": str(path),
        "expected_trials": len(expected),
        "recorded_trials": len(rows),
        "rate_limited_attempts": retries,
        "provider_created_range_unix": [min(created), max(created)] if created else None,
        "reliability": direct_response_stats(rows),
        "efficiency": efficiency(rows),
        "scale": by_n,
        "failed_trials": [
            {
                "case_key": row["case_key"], "N": row["N"], "errors": row["errors"],
                "finish_reason": row["finish_reason"],
                "requested_max_tokens": row["request_options"]["max_tokens"],
                "tokens": row["tokens"],
            }
            for row in rows if row["errors"]
        ],
    }


def build_summary(manifest, traces, baseline_path, allow_partial, diagnostic_path=None):
    cases = {case["case_key"]: case for case in manifest["cases"]}
    if len(cases) != 50 or len(manifest["cases"]) != 50 or len(manifest["catalog"]) != 2587:
        raise ValueError("Expected 50 distinct Eedi cases and 2,587 official catalog entries")
    absent_keys = list(cases)[:15]
    expected = {(key, n, False) for key in cases for n in SCALES}
    expected.update((key, 50, True) for key in absent_keys)
    baseline = baseline_rows(baseline_path, cases)
    strata = {
        "l4_at_1": {key: row for key, row in baseline.items() if row["rank"] == 1},
        "l3_top15_l4_not_at_1": {key: row for key, row in baseline.items()
                                if row["ranks"]["l3"] is not None and row["ranks"]["l3"] <= 15
                                and row["rank"] != 1},
        "l2_missed_top64": {key: row for key, row in baseline.items() if row["ranks"]["l2"] is None},
        "l4_rank_2_to_5": {key: row for key, row in baseline.items()
                           if row["rank"] is not None and 2 <= row["rank"] <= 5},
    }
    observed = set()
    present = {n: {} for n in SCALES}
    absent = {}
    for trial in traces:
        key, n, removed = trial["case_key"], trial["N"], trial["absent_gold"]
        identity = (key, n, removed)
        if identity in observed or identity not in expected:
            raise ValueError(f"Unexpected or duplicate trial {identity}")
        observed.add(identity)
        row = verify_trial(trial, cases[key], n, removed)
        (absent if removed else present[n])[key] = row
    if not allow_partial and observed != expected:
        raise ValueError(f"Expected {len(expected)} trial records, got {len(observed)}")
    scale = {}
    position = {}
    previous_n = None
    for n, cases_at_n in present.items():
        rows = list(cases_at_n.values())
        scale[str(n)] = {
            "cases": len(rows),
            "scores": scores(rows),
            "reliability": direct_response_stats(rows),
            "efficiency": efficiency(rows),
            "baseline_paired": paired_comparison(rows, baseline, bootstrap=True),
            "baseline_strata": {
                label: paired_comparison([row for row in rows if row["case_key"] in group], baseline)
                for label, group in strata.items()
            },
        }
        if previous_n is not None:
            previous = present[previous_n]
            aligned = [row for row in rows if row["case_key"] in previous]
            scale[str(n)]["vs_previous_n"] = {
                "previous_n": previous_n, **paired_comparison(aligned, previous, bootstrap=True)
            }
        previous_n = n
        position[str(n)] = {}
        for bucket in BINS:
            subset = [row for row in rows if row["gold_bin"] == bucket]
            position[str(n)][bucket] = {
                "cases": len(subset),
                "recall_at_1": rate(sum(row["rank"] == 1 for row in subset), len(subset)),
                "map_at_25": average([rr(row["rank"]) for row in subset])["mean"],
            }
    return {
        "coverage": {
            "cases": len(cases),
            "questions": len({str(row["question_id"]) for row in cases.values()}),
            "same_question_different_gold_pairs": len(same_question_pairs(list(cases.values()))),
            "case_keys": list(cases),
            "expected_trials": len(expected),
            "recorded_trials": len(observed),
            "all_trials_recorded": observed == expected,
            "missing_trials": [list(item) for item in sorted(expected - observed)],
        },
        "candidate_construction": manifest["metadata"],
        "baseline": baseline_summary(list(baseline.values()), strata, baseline_path),
        "scale": scale,
        "lost_in_middle": position,
        "absent_gold": absent_summary(list(absent.values()), present[50]),
        **({"diagnostic_smoke": diagnostic_summary(diagnostic_path, cases)} if diagnostic_path else {}),
        "methodology": {
            "scores": "Single gold per option. MAP@25 is the mean of reciprocal rank within 25. "
                      "Ranking uses the returned, filtered list regardless of catalog_match. "
                      "An empty list scores zero. Baseline uses its final L4 ranking.",
            "pairs": "All unordered same-question option pairs with different gold IDs. "
                     "Empty top-1 values do not count as same_top1.",
            "strata": "L2 and L3 use first-pass ranks. L4 uses the final rank after any rescue. "
                      "Strata can overlap.",
            "position": "Bins use the one-based shuffled position with boundaries floor(N/3) and "
                        "floor(2N/3), separately for each N. Cell counts are provided for exploratory "
                        "interpretation.",
            "paired_intervals": "Paired percentile 95% intervals resample whole question groups with "
                                "replacement. Each replicate averages all selected options, preserving "
                                "the grouping of wrong options from the same question.",
            "json_denominator": "Direct rates use recorded trials. Baseline JSON and schema rates use "
                                "recorded L1/L4 response attempts, including rescue L4. "
                                "Baseline catalog-match rate uses final case outputs.",
            "timing": "Direct times use recorded trial wall time. Baseline times sum recorded first-pass "
                      "and rescue stage wall times, including delays captured by those stages.",
            "tokens": "Direct and baseline totals use provider-reported chat usage only. Baseline "
                      "embedding and reranking usage are reported separately under efficiency_by_stage. "
                      "Reasoning tokens are included in completion tokens. Missing usage remains null.",
            "absent_gold": "Correct rejection is explicit catalog_match=false after removing the official "
                           "gold ID. Any plausible alternate candidate requires manual review.",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifest.json")
    parser.add_argument("--traces", type=Path, default=ROOT / "results" / "traces.jsonl")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "summary.json")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--diagnostic-checkpoint", type=Path,
                        default=DIAGNOSTIC_CHECKPOINT if DIAGNOSTIC_CHECKPOINT.is_file() else None)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    summary = build_summary(
        manifest, read_jsonl(args.traces), args.baseline, args.allow_partial, args.diagnostic_checkpoint,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.out.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.out)
    print(f"Wrote {args.out} from {summary['coverage']['recorded_trials']} trial records")


if __name__ == "__main__":
    main()
