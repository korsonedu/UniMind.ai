"""Eedi funnel metrics and deterministic examples from persisted diagnosis traces."""
from collections import defaultdict
from itertools import combinations
from math import fsum
from pathlib import Path


_STAGES = ("l1", "l2", "l3", "l4")
_CUTOFFS = {"l2": (1, 25, 64), "l3": (1, 15, 25), "l4": (1, 5, 25)}
_BENCHMARK_OPTIONS = 887
_BENCHMARK_PAIRS = 569
_TRUNCATED_REASONS = {"length", "max_tokens", "max_output_tokens"}


def _rate(count, denominator):
    return {"count": count, "denominator": denominator, "rate": count / denominator if denominator else None}


def _pair_metrics(pairs, stage):
    def top1(row):
        result = row["result"]
        ids = result["ranked_ids"] if stage == "l4" else result["stage_traces"][stage]["ids"]
        return ids[0] if ids else None

    same_top1 = 0
    both_correct = 0
    for left, right in pairs:
        left_top1, right_top1 = top1(left), top1(right)
        same_top1 += left_top1 is not None and left_top1 == right_top1
        both_correct += left_top1 == left["gold_id"] and right_top1 == right["gold_id"]
    return {
        "same_top1": _rate(same_top1, len(pairs)),
        "both_correct_at_1": _rate(both_correct, len(pairs)),
    }


def _rank_metrics(rows, pairs, stage):
    ranks = [row["gold_ranks"][stage] for row in rows]
    hits = {k: sum(rank is not None and rank <= k for rank in ranks) for k in _CUTOFFS[stage]}
    return {
        **{f"recall_at_{k}": _rate(count, len(rows)) for k, count in hits.items()},
        "map_at_25": fsum(1 / rank for rank in ranks if rank is not None and rank <= 25) / len(rows) if rows else None,
        "different_gold_pairs": _pair_metrics(pairs, stage),
    }


def _baselines():
    def measured(map25, counts, different_top1, both_at_1):
        return {
            "map_at_25": map25,
            **{f"recall_at_{cutoff}": _rate(count, _BENCHMARK_OPTIONS) for cutoff, count in counts.items()},
            "different_gold_pairs": {
                "same_top1": _rate(_BENCHMARK_PAIRS - different_top1, _BENCHMARK_PAIRS),
                "both_correct_at_1": _rate(both_at_1, _BENCHMARK_PAIRS),
            },
        }

    return {
        "source": "2026-12-01-education-diagnosis/sota/eedi-encoder/summary.json",
        "holdout_questions": 373,
        "holdout_options": _BENCHMARK_OPTIONS,
        "r6_bm25": measured(0.13347031391977981, {1: 55, 5: 187, 25: 388, 64: 512}, 29, 1),
        "r6_bm25_minilm_rrf": measured(0.17383776719360733, {1: 73, 5: 243, 25: 470, 64: 582}, 78, 2),
    }


def _stage_rounds(trace, stage):
    if stage in trace:
        yield trace[stage]
    rescue = trace.get("rescue")
    if rescue and stage in rescue:
        yield rescue[stage]


def _attempts(round_trace):
    attempts = round_trace.get("attempts")
    return attempts if isinstance(attempts, list) else [round_trace]


def _stage_cost(traces, stage, *, scored_options=None):
    timings = []
    row_token_counts = defaultdict(list)
    calls = 0
    calls_with_usage = 0
    for trace in traces:
        elapsed = []
        row_tokens = defaultdict(int)
        for round_trace in _stage_rounds(trace, stage):
            attempts = _attempts(round_trace)
            round_seconds = round_trace.get("seconds")
            if round_seconds is not None:
                elapsed.append(round_seconds)
            else:
                elapsed.extend(attempt["seconds"] for attempt in attempts if attempt.get("seconds") is not None)
            for attempt in attempts:
                calls += 1
                usage = attempt.get("usage") or {}
                reported = {
                    field: usage[field]
                    for field in ("prompt_tokens", "completion_tokens", "total_tokens")
                    if isinstance(usage.get(field), (int, float))
                }
                details = usage.get("completion_tokens_details") or {}
                reasoning = details.get("reasoning_tokens", usage.get("reasoning_tokens"))
                if isinstance(reasoning, int):
                    reported["reasoning_tokens"] = reasoning
                calls_with_usage += bool(reported)
                for field, value in reported.items():
                    row_tokens[field] += value
        if elapsed:
            timings.append(fsum(elapsed))
        for field, value in row_tokens.items():
            row_token_counts[field].append(value)
    total_seconds = fsum(timings) if timings else None
    cost = {
        "total_recorded_seconds": total_seconds,
        "mean_seconds_per_option_attempt": total_seconds / len(timings) if timings else None,
        "option_attempts_with_timing": len(timings),
        "attempts_or_traced_rounds": calls,
        "attempts_or_traced_rounds_with_usage": calls_with_usage,
        "tokens": {
            field: {
                "total_reported": sum(values),
                "mean_per_option_attempt_with_usage": fsum(values) / len(values),
                "option_attempts_with_usage": len(values),
            }
            for field, values in row_token_counts.items()
        },
    }
    if scored_options is not None:
        cost["per_scored_option"] = {
            "denominator": scored_options,
            "mean_seconds": total_seconds / scored_options if timings and scored_options else None,
            "mean_tokens": {
                field: details["total_reported"] / scored_options if scored_options else None
                for field, details in cost["tokens"].items()
            },
            "provider_usage_reported": calls_with_usage > 0,
        }
    return cost


def _json_reliability(traces):
    by_stage = {}
    for stage in ("l1", "l4"):
        response_attempts = [
            attempt
            for trace in traces
            for round_trace in _stage_rounds(trace, stage)
            for attempt in _attempts(round_trace)
            if isinstance(attempt.get("raw"), str)
        ]
        all_attempts = len(response_attempts)
        parse_failures = sum(attempt["parse_error"] is not None for attempt in response_attempts)
        truncations = sum(attempt.get("finish_reason") in _TRUNCATED_REASONS for attempt in response_attempts)
        by_stage[stage] = {"responses": all_attempts, "parse_failures": parse_failures, "truncations": truncations}
    total_responses = sum(stage["responses"] for stage in by_stage.values())
    total_failures = sum(stage["parse_failures"] for stage in by_stage.values())
    return {
        "success": _rate(total_responses - total_failures, total_responses),
        "parse_failures": total_failures,
        "truncations": sum(stage["truncations"] for stage in by_stage.values()),
        "by_stage": by_stage,
    }


def _reliability(rows, traces, failed_traces):
    retried = [row for row in rows if row["result"]["l1_retried"]]
    rescued = [row for row in rows if row["result"]["rescue_triggered"]]
    failed_retries = [trace["l1"] for trace in failed_traces if trace.get("l1", {}).get("retried")]
    failed_rescues = [trace["rescue"] for trace in failed_traces if trace.get("rescue")]
    return {
        "json": _json_reliability(traces),
        "l1_retry": {
            "triggered": _rate(len(retried) + len(failed_retries), len(traces)),
            "reproduced_after_retry": _rate(
                sum(row["result"]["reproduces_wrong_answer"] for row in retried)
                + sum(bool(trace.get("retry_recovered")) for trace in failed_retries),
                len(retried) + len(failed_retries),
            ),
        },
        "l4_rescue": {
            "triggered": _rate(len(rescued) + len(failed_rescues), len(traces)),
            "catalog_match_after_rescue": _rate(
                sum(row["result"]["catalog_match"] for row in rescued)
                + sum(bool(trace.get("l4", {}).get("catalog_match")) for trace in failed_rescues),
                len(rescued) + len(failed_rescues),
            ),
            "gold_entered_final_top25_from_outside_initial_l3_top25": _rate(
                sum(row["gold_ranks"]["l3"] is None and row["gold_ranks"]["l4"] is not None for row in rescued),
                len(rescued),
            ),
            "gold_entered_final_top1_from_outside_initial_l4_candidates": _rate(
                sum(
                    (row["gold_ranks"]["l3"] is None or row["gold_ranks"]["l3"] > 15)
                    and row["gold_ranks"]["l4"] == 1
                    for row in rescued
                ),
                len(rescued),
            ),
        },
        "l3_fallback": {
            "initial": _rate(sum(bool(row["result"]["stage_traces"]["l3"]["fallback"]) for row in rows), len(rows)),
            "rescue": _rate(sum(bool(row["result"]["stage_traces"]["rescue"]["l3"]["fallback"]) for row in rescued), len(rescued)),
        },
    }


def build_summary(rows, catalog, *, expected_rows, expected_pairs, failed_stage_traces=()):
    """Compute first-pass L2/L3 and final L4 scores on the available completed rows."""
    if len({row["key"] for row in rows}) != len(rows):
        raise ValueError("Duplicate case keys in report input")
    groups = defaultdict(list)
    for row in rows:
        groups[row["question_id"]].append(row)
    pairs = [
        (left, right)
        for group in groups.values()
        for left, right in combinations(group, 2)
        if left["gold_id"] != right["gold_id"]
    ]
    completed_traces = [row["result"]["stage_traces"] for row in rows]
    failed_traces = list(failed_stage_traces)
    run_traces = [*completed_traces, *failed_traces]
    summary = {
        "coverage": {
            "scored_options": len(rows),
            "expected_options": expected_rows,
            "questions": len(groups),
            "same_question_different_gold_pairs": len(pairs),
            "expected_same_question_different_gold_pairs": expected_pairs,
            "catalog_size": len(catalog),
        },
        "funnel": {stage: _rank_metrics(rows, pairs, stage) for stage in _CUTOFFS},
        "reliability": _reliability(rows, run_traces, failed_traces),
        "per_stage_cost_basis": (
            "Stage totals include available records from all option attempts, including failed attempts, retries "
            "and rescue rounds. Each round uses its elapsed time when recorded and otherwise sums its attempt "
            "times. Per-scored-option averages divide those stage totals by the number of scored options. "
            "Token totals use provider-reported usage. Catalog embedding cost is recorded separately."
        ),
        "per_stage_cost": {stage: _stage_cost(run_traces, stage, scored_options=len(rows)) for stage in _STAGES},
        "failed_option_attempts": {
            "count": len(failed_traces),
            "json": _json_reliability(failed_traces),
            "l1_retries": sum(bool(trace.get("l1", {}).get("retried")) for trace in failed_traces),
            "l4_rescues": sum(bool(trace.get("rescue")) for trace in failed_traces),
            "per_stage_cost": {stage: _stage_cost(failed_traces, stage) for stage in _STAGES},
        },
        "baseline_2026_12_01_full_holdout": _baselines(),
    }
    return summary


def check_dev_gate(summary, *, reasoning_verified, rerank_verified):
    """Check completion, structured output and provider requirements before the full run."""
    coverage = summary["coverage"]
    json_stats = summary["reliability"]["json"]
    success_rate = json_stats["success"]["rate"]
    checks = {
        "all_options_scored": coverage["scored_options"] == coverage["expected_options"],
        "all_pairs_scored": coverage["same_question_different_gold_pairs"] == coverage["expected_same_question_different_gold_pairs"],
        "json_success_at_least_98_percent": success_rate is not None and success_rate >= 0.98,
        "zero_truncation": json_stats["truncations"] == 0,
        "deepseek_medium_reasoning_verified": bool(reasoning_verified),
        "siliconflow_rerank_verified": bool(rerank_verified),
    }
    return {"passed": all(checks.values()), "checks": checks}


def _failure_groups(rows):
    def gold_sent_to_l4(row):
        rank = row["gold_ranks"]["l3"]
        if rank is not None and rank <= 15:
            return True
        rescue = row["result"]["stage_traces"].get("rescue")
        return bool(rescue and row["gold_id"] in rescue["l3"]["ids"][:15])

    ordered = sorted(rows, key=lambda row: (row["gold_ranks"]["l4"] == 1, str(row["question_id"]), str(row["option"])))
    return (
        ("L2 检索遗漏金标", [row for row in ordered if row["gold_ranks"]["l2"] is None]),
        ("L3 重排后金标掉出前 15", [
            row for row in ordered
            if row["gold_ranks"]["l2"] is not None
            and (row["gold_ranks"]["l3"] is None or row["gold_ranks"]["l3"] > 15)
            and not row["result"]["stage_traces"]["l3"]["fallback"]
        ]),
        ("L4 审阅了金标但终排首位错误", [
            row for row in ordered if gold_sent_to_l4(row) and row["gold_ranks"]["l4"] != 1
        ]),
    )


def _case_lines(row, labels):
    item = row["input"]
    result = row["result"]
    ranks = row["gold_ranks"]
    gold_id = row["gold_id"]
    lines = [
        f"### {row['question_id']} · 错项 {row['option']}",
        "",
        item["question"],
        "",
    ]
    lines.extend(f"- **{option}**　{text}" for option, text in (item.get("options") or {}).items())
    lines.extend([
        f"- **正解**　{item['correct_answer']}",
        f"- **学生答案**　{item['student_answer']}",
        f"- **金标**　`{gold_id}`　{labels[gold_id]}",
        "- **金标排名**　" + " / ".join(
            f"{stage.upper()} {rank if rank is not None else '未入榜'}" for stage, rank in ranks.items()
        ),
        "",
        "**L1 错误推演**",
        "",
        result["error_derivation"],
        "",
        f"**L1 错误操作**　{result['error_operation']}",
        "",
        "**最终前 5 名**",
        "",
    ])
    lines.extend(f"{i}. `{mid}`　{labels[mid]}" for i, mid in enumerate(result["ranked_ids"][:5], 1))
    lines.append("")
    return lines


def write_bad_cases(path, rows, catalog):
    """Write up to five completed examples per stage, prioritizing distinct failure cases."""
    labels = {entry.id: entry.text for entry in catalog}
    lines = [
        "# 四层错因归因失败案例",
        "",
        "L2 和 L3 的表现按第一轮榜单判断，L4 按补捞后的最终榜单判断。每组选取最多 5 条，优先展示最终首位仍错的不同错项。",
        "",
    ]
    shown = set()
    for title, matches in _failure_groups(rows):
        examples = [row for row in matches if row["key"] not in shown][:5]
        lines.extend([f"## {title}", "", f"符合 {len(matches)} 条，展示 {len(examples)} 条。", ""])
        for row in examples:
            lines.extend(_case_lines(row, labels))
            shown.add(row["key"])
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
