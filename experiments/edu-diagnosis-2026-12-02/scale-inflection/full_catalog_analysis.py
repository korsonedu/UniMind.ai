"""Score the 20-case full-catalog cache experiment alongside its matched controls."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from analyze import (
    BASELINE, BINS, ROOT, SCALES, average, baseline_rows, baseline_summary,
    direct_response_stats, efficiency, extract_tokens, paired_comparison, rank,
    rate, read_jsonl, rr, same_question_pairs, scores, verify_trial,
)
from report import PRICE_URL, time_window

RESULTS = ROOT / "results"
FULL_N = 2587
CASE_COUNT = 20
COMMON_FIELDS = ("prefix_sha256", "prefix_bytes", "catalog_sha256", "catalog_bytes")
PRICE_CNY_PER_MILLION = {
    "cached_prompt_tokens": 0.02,
    "uncached_prompt_tokens": 1,
    "completion_tokens": 4,
}


def full_rows(raw_rows, cases, catalog):
    if len(raw_rows) != len(cases):
        raise ValueError(f"Expected {len(cases)} full-catalog trials, got {len(raw_rows)}")
    ordered_keys = list(cases)
    first = raw_rows[0]
    candidate_ids = [str(candidate["id"]) for candidate in first["candidates"]]
    official_ids = set(catalog)
    if len(candidate_ids) != FULL_N or set(candidate_ids) != official_ids:
        raise ValueError("The static candidate set differs from the official catalog")
    for index, candidate in enumerate(first["candidates"], 1):
        if candidate["index"] != index or candidate["text"] != catalog[str(candidate["id"])]:
            raise ValueError(f"Invalid shared candidate at position {index}")
    static_message = first["messages"][0]
    prefix_bytes = static_message["content"].encode("utf-8")
    if static_message["role"] != "system" or len(prefix_bytes) != first["prefix_bytes"] or (
        sha256(prefix_bytes).hexdigest() != first["prefix_sha256"]
    ):
        raise ValueError("The recorded shared-prefix hash or length differs from its actual bytes")
    catalog_prefix = prefix_bytes[:first["catalog_bytes"]]
    if sha256(catalog_prefix).hexdigest() != first["catalog_sha256"]:
        raise ValueError("The recorded catalog hash differs from the prefix's catalog bytes")

    rows = {}
    for ordinal, (trial, key) in enumerate(zip(raw_rows, ordered_keys)):
        if trial["case_key"] != key or trial["warmup_request"] is not (ordinal == 0):
            raise ValueError(f"Unexpected full-catalog case or warm-up marker at position {ordinal + 1}")
        if trial["phase"] != "full_catalog" or trial["N"] != FULL_N or trial["absent_gold"]:
            raise ValueError(f"Incorrect full-catalog phase, size, or absence marker for {key}")
        if any(trial[field] != first[field] for field in COMMON_FIELDS) or (
            trial["messages"][0] != static_message or trial["candidates"] != first["candidates"]
        ):
            raise ValueError(f"Shared prefix or fixed candidate order changed for {key}")

        case = cases[key]
        gold = str(case["gold_id"])
        if str(trial["question_id"]) != str(case["question_id"]) or str(trial["gold_id"]) != gold:
            raise ValueError(f"Full-catalog question or gold differs for {key}")
        position = candidate_ids.index(gold) + 1
        bucket = BINS[sum(3 * position > factor * FULL_N for factor in (1, 2))]
        if trial["gold_pos"] != position or trial["gold_bin"] != bucket:
            raise ValueError(f"Full-catalog gold position differs for {key}")
        ranked = [str(entry_id) for entry_id in trial["ranked_ids"]]
        if len(ranked) > 25 or len(set(ranked)) != len(ranked) or not set(ranked) <= official_ids:
            raise ValueError(f"Invalid filtered full-catalog ranking for {key}")
        rows[key] = {
            **trial, "rank": rank(gold, ranked), "top1": ranked[0] if ranked else None,
            "tokens": extract_tokens(trial["usage"]),
        }
    return rows


def cache_statistics(rows):
    token_pairs = [
        (row["tokens"]["cached_prompt_tokens"], row["tokens"]["prompt_tokens"])
        for row in rows
    ]
    if not token_pairs or any(not 0 <= hit <= prompt or prompt == 0 for hit, prompt in token_pairs):
        raise ValueError("Empty or invalid prompt-cache token measurements")
    hits = sum(hit for hit, _ in token_pairs)
    prompt = sum(prompt for _, prompt in token_pairs)
    return {
        "weighted_hit_rate": hits / prompt,
        "mean_request_hit_rate": average([hit / total for hit, total in token_pairs])["mean"],
        "cache_hit_tokens": hits,
        "prompt_tokens": prompt,
        "mean_cache_hit_tokens": hits / len(token_pairs),
    }


def list_price(rows, *, use_api_timestamps):
    amounts = [
        sum(row["tokens"][token] * yuan_per_million
            for token, yuan_per_million in PRICE_CNY_PER_MILLION.items()) / 1_000_000
        for row in rows
    ]
    price = {
        **average(amounts),
        "cny_per_million_tokens": PRICE_CNY_PER_MILLION,
        "source": PRICE_URL,
    }
    if use_api_timestamps:
        start, end = time_window(rows)
        price["first_api_timestamp"] = start.isoformat()
        price["last_api_timestamp"] = end.isoformat()
    return price


def request_statistics(rows):
    prompt_tokens = [row["tokens"]["prompt_tokens"] for row in rows]
    return {
        "cases": len(rows),
        "efficiency": efficiency(rows),
        "provider_service_seconds": average([row["service_seconds"] for row in rows]),
        "prompt_tokens_min": min(prompt_tokens),
        "prompt_tokens_max": max(prompt_tokens),
        "cache": cache_statistics(rows),
        "chat_list_price_cny": list_price(rows, use_api_timestamps=True),
    }


def position_statistics(rows):
    result = {}
    for bucket in BINS:
        subset = [row for row in rows if row["gold_bin"] == bucket]
        result[bucket] = {
            "cases": len(subset),
            "recall_at_1": rate(sum(row["rank"] == 1 for row in subset), len(subset)),
            "map_at_25": average([rr(row["rank"]) for row in subset])["mean"],
        }
    return result


def build_summary(manifest, original_traces, raw_full_traces, baseline_path):
    cases = {case["case_key"]: case for case in manifest["cases"][:CASE_COUNT]}
    if len(cases) != CASE_COUNT:
        raise ValueError("The full-catalog experiment requires the first 20 unique manifest cases")
    catalog = manifest["catalog"]
    full_by_case = full_rows(raw_full_traces, cases, catalog)
    baseline = baseline_rows(baseline_path, cases)
    base_summary = baseline_summary(list(baseline.values()), {}, baseline_path)
    control_traces = {n: {} for n in SCALES}
    for trial in original_traces:
        key = trial["case_key"]
        if key in cases and not trial["absent_gold"]:
            n = trial["N"]
            if key in control_traces[n]:
                raise ValueError(f"Duplicate paired scale trace for {key} at N={n}")
            control_traces[n][key] = verify_trial(trial, cases[key], n, False)
    if any(trials.keys() != cases.keys() for trials in control_traces.values()):
        raise ValueError("Some of the 20 matched short-list control trials are missing")
    control_traces[FULL_N] = full_by_case
    scale, positions = {}, {}
    previous_n = None
    for n, by_case in control_traces.items():
        rows = list(by_case.values())
        group = {
            "cases": len(rows),
            "scores": scores(rows),
            "reliability": direct_response_stats(rows),
            "efficiency": efficiency(rows),
            "cache": cache_statistics(rows),
            "chat_list_price_cny": list_price(rows, use_api_timestamps=True),
            "baseline_paired": paired_comparison(rows, baseline, bootstrap=True),
        }
        if previous_n is not None:
            group["vs_previous_n"] = {
                "previous_n": previous_n,
                "same_prompt_layout": n != FULL_N,
                **paired_comparison(rows, control_traces[previous_n], bootstrap=True),
            }
        scale[str(n)] = group
        positions[str(n)] = position_statistics(rows)
        previous_n = n
    base_tokens = base_summary["efficiency"]["tokens"]
    base_summary["chat_list_price_cny"] = {
        **list_price([{"tokens": {key: base_tokens[key]["total"] for key in PRICE_CNY_PER_MILLION}}],
                     use_api_timestamps=False),
        "basis": "Chat usage valued at the common off-peak rate. Embedding and reranking excluded.",
    }
    base_summary["chat_list_price_cny"].update(
        mean=base_summary["chat_list_price_cny"]["total"] / len(baseline),
        observed=len(baseline), denominator=len(baseline),
    )

    full = list(full_by_case.values())
    return {
        "coverage": {
            "cases": len(cases),
            "questions": len({str(case["question_id"]) for case in cases.values()}),
            "same_question_different_gold_pairs": len(same_question_pairs(list(cases.values()))),
            "case_keys": list(cases),
            "matched_trials_per_condition": len(cases),
        },
        "baseline": base_summary,
        "scale": scale,
        "lost_in_middle": positions,
        "full_catalog": {
            **{field: full[0][field] for field in COMMON_FIELDS},
            **request_statistics(full),
            "first": {"case_key": full[0]["case_key"], **request_statistics(full[:1])},
            "warm": request_statistics(full[1:]),
        },
        "methodology": {
            "case_selection": "First 20 wrong options of the original deterministic sample.",
            "full_catalog_design": "An identical fixed-order, numbered 2,587-entry catalog appears in "
                                   "the same leading message of all 20 requests. The first request "
                                   "completed before the remaining 19 were launched.",
            "paired_delta": "All columns use the same 20 wrong options. N=600 versus N=2587 also changes "
                            "prompt layout, order, and pool construction. Its difference compares two "
                            "measured configurations.",
            "cache_rates": "Weighted hit fraction is sum(hit tokens) / sum(prompt tokens). "
                           "Mean request hit fraction gives each request equal weight. First and warm "
                           "describe the launch sequence, and hit counts are taken from API usage.",
            "price": "The CNY estimates use the observed non-peak window for direct trials and the same "
                     "reference rates for the four-layer chat usage. Reasoning is included in completion.",
            "context": "Measured prompt token minima and maxima describe the exercised context window.",
        },
    }


def write_json(path, data):
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifest.json")
    parser.add_argument("--traces", type=Path, default=RESULTS / "traces.jsonl")
    parser.add_argument("--full-traces", type=Path, default=RESULTS / "full_catalog_traces.jsonl")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--main-summary", type=Path, default=RESULTS / "summary.json")
    parser.add_argument("--out", type=Path, default=RESULTS / "full_catalog_summary.json")
    args = parser.parse_args()
    main_summary = json.loads(args.main_summary.read_text(encoding="utf-8"))
    if main_summary["coverage"]["recorded_trials"] != 265 or not main_summary["coverage"]["all_trials_recorded"]:
        raise ValueError("The main summary must cover the completed 265 original trials")
    summary = build_summary(
        json.loads(args.manifest.read_text(encoding="utf-8")),
        read_jsonl(args.traces), read_jsonl(args.full_traces), args.baseline,
    )
    main_summary["full_catalog_20"] = summary
    write_json(args.out, summary)
    write_json(args.main_summary, main_summary)
    print(f"Wrote {args.out} and extended {args.main_summary} with {summary['coverage']['cases']} matched cases")


if __name__ == "__main__":
    main()
