"""Render the full-catalog go/no-go decision from verified measurements."""

import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PRICE_SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
SEGMENTS = {"front": "前段", "middle": "中段", "back": "后段"}
POSITION_RANGES = {"front": "1–862", "middle": "863–1,724", "back": "1,725–2,587"}


def percent(value):
    return f"{value:.2%}" if value is not None else "—"


def points(value):
    return f"{100 * value:+.2f}"


def ratio(value):
    return f"{value['count']}/{value['denominator']}"


def rate_cell(value):
    return f"{ratio(value)}（{percent(value['rate'])}）"


def table(headings, rows):
    return "\n".join(
        "| " + " | ".join(map(str, row)) + " |"
        for row in (headings, ["---"] * len(headings), *rows)
    )


def score_row(label, scores):
    pairs = scores["different_gold_pairs"]
    return [
        label,
        *(rate_cell(scores[f"recall_at_{k}"]) for k in (1, 5, 25)),
        percent(scores["map_at_25"]),
        ratio(pairs["same_top1"]),
        ratio(pairs["both_correct_at_1"]),
    ]


def comparison(label, paired):
    result = [label]
    for field in ("delta_recall_at_1", "delta_map_at_25"):
        low, high = paired["question_bootstrap"][field + "_ci_95"]
        result.append(f"{points(paired[field])} [{points(low)}, {points(high)}]")
    return result


def section_scores(summary, old20):
    base = summary["baseline"]["scores"]
    direct = summary["forward"]["scores"]
    pair = summary["baseline_paired"]
    earlier = old20["scale"]["2587"]["baseline_paired"]
    fresh = summary["sensitivity"]["new_forward_only"]
    outside_dev = summary["sensitivity"]["outside_baseline_development"]
    earlier_map = earlier["question_bootstrap"]["delta_map_at_25_ci_95"]
    current_map = pair["question_bootstrap"]["delta_map_at_25_ci_95"]
    openings = table(
        ["同一批错项", "R@1", "R@5", "R@25", "MAP@25", "同题同首选", "同题双首中"],
        [score_row("历史四层漏斗", base), score_row("2,587 条正序直出", direct)],
    )
    intervals = table(
        ["直出减四层", "R@1 差值 [95% 区间]", "MAP@25 差值 [95% 区间]"],
        [
            comparison("此前 20 个错项", earlier),
            comparison(f"本轮全部 {summary['coverage']['cases']} 个错项", pair),
            comparison(f"仅本轮新跑的 {fresh['cases']} 个错项", fresh["paired"]),
            comparison(f"去掉历史四层开发检查题后的 {outside_dev['cases']} 个错项", outside_dev["paired"]),
        ],
    )
    return [
        "## 同题配对精度",
        openings,
        f"直出独中 {pair['direct_only_at_1']} 个，四层独中 {pair['baseline_only_at_1']} 个，"
        f"两边都首中 {pair['both_at_1']} 个。每个错项只有一个金标，MAP@25 为前 25 位内倒数排名的均值。"
        "同题同首选统计不同金标的两种错选得到相同首选的比例。双首中要求这两种错选各自的首选都正确。",
        intervals,
        f"差值单位为百分点，使用 5,000 次整题配对重采样。MAP@25 差值区间宽度从先导试验的 "
        f"{100 * (earlier_map[1] - earlier_map[0]):.2f} 个百分点变为 "
        f"{100 * (current_map[1] - current_map[0]):.2f} 个百分点。主样本纳入了先导的 20 条，"
        "第三行单列新增样本，第四行检验排除历史四层开发检查题后是否仍有同方向结果。",
        "样本按 887 条留出集既有 QuestionId 哈希顺序取整题，在累计首次达到 200 条时停下。"
        "其中含历史四层开发检查使用的 40 道题、106 个错项。",
    ]


def group_table(groups, labels):
    rows = []
    for key, label in labels.items():
        group = groups[key]
        rows.append([
            label,
            group["cases"],
            rate_cell(group["baseline"]["recall_at_1"]),
            rate_cell(group["forward"]["recall_at_1"]),
            percent(group["baseline"]["map_at_25"]),
            percent(group["forward"]["map_at_25"]),
            points(group["paired"]["delta_map_at_25"]),
        ])
    return table(
        ["分组", "错项数", "四层 R@1", "直出 R@1", "四层 MAP@25", "直出 MAP@25", "MAP 差（百分点）"], rows,
    )


def rank_format(rank):
    return str(rank) if rank is not None else "未进前 25"


def reversal_direction(changes):
    wins = sum(row["rank_gain"] > 0 for row in changes)
    losses = sum(row["rank_gain"] < 0 for row in changes)
    return f"{wins} 改善 / {losses} 下降 / {len(changes) - wins - losses} 持平"


def reverse_table(reverse):
    rows = []
    for label, group in (("固定正序", reverse["forward"]), ("固定倒序", reverse["reverse"])):
        scores = group["scores"]
        rows.append([
            label,
            rate_cell(scores["recall_at_1"]),
            rate_cell(scores["recall_at_5"]),
            percent(scores["map_at_25"]),
        ])
    return table(["同一批 20 个错项", "R@1", "R@5", "MAP@25"], rows)


def reverse_group_table(reverse):
    groups = reverse["by_transition"]
    all_changes = reverse["rank_changes"]
    rows = []
    transitions = {(r["forward_bin"], r["reverse_bin"]) for r in all_changes}
    for origin, target in sorted(transitions, key=lambda pair: tuple(list(SEGMENTS).index(x) for x in pair)):
        group = groups[f"{origin}_to_{target}"]
        changes = [
            row for row in all_changes if (row["forward_bin"], row["reverse_bin"]) == (origin, target)
        ]
        rows.append([
            f"{SEGMENTS[origin]}→{SEGMENTS[target]}",
            group["cases"],
            ratio(group["forward"]["recall_at_1"]),
            ratio(group["reverse"]["recall_at_1"]),
            f"{group['paired']['direct_only_at_1']} / {group['paired']['baseline_only_at_1']}",
            f"{percent(group['forward']['map_at_25'])} → {percent(group['reverse']['map_at_25'])}",
            points(group["paired"]["delta_map_at_25"]),
            reversal_direction(changes),
        ])
    return table(["位置变化", "错项数", "正序首中", "倒序首中", "错→对 / 对→错",
                  "MAP@25 正→倒", "MAP 差（百分点）", "金标排名变化"], rows)


def reverse_case_table(changes):
    return table(
        ["错项", "官方错因 ID", "金标位置（正→倒）", "正序排名", "倒序排名"],
        [
            [
                row["case_key"],
                row["gold_id"],
                f"{row['forward_position']}→{row['reverse_position']}",
                rank_format(row["forward_rank"]),
                rank_format(row["reverse_rank"]),
            ]
            for row in changes
        ],
    )


def reversal_interpretation(reverse):
    """Report the controlled contrast that actually moves labels into the front third."""
    group = reverse["by_transition"].get("back_to_front")
    if not group or not group["cases"]:
        return "倒序样本里没有原后段移入前段的错项，本次仅能看同一错项对目录顺序的敏感性。"
    n = group["cases"]
    paired = group["paired"]
    delta = paired["delta_map_at_25"]
    ci = paired["question_bootstrap"]["delta_map_at_25_ci_95"]
    if ci[0] > 0:
        verdict = "这组错项的 MAP@25 在移入前段后提高，支持这些错项存在目录位置或顺序效应。"
    elif ci[1] < 0:
        verdict = "这一组移入前段后的 MAP@25 反而下降。"
    else:
        verdict = "这组差值的区间横跨 0，现有数据无法确认后段错因移入前段会稳定改善。"
    return (
        f"原后段有 {n} 个错项实际移入前段，MAP@25 变化 {points(delta)} 个百分点，"
        f"95% 区间 [{points(ci[0])}, {points(ci[1])}]。{verdict}"
        "要直接估计中段效应，需要让同一错因在中段和两端分别出现。"
    )


def section_positions(summary):
    reverse = summary["reverse20"]
    changes = reverse["rank_changes"]
    selected_hit = sum(row["forward_rank"] == 1 for row in changes)
    result = reverse["paired"]
    return [
        "## 已见错因、长尾与目录位置",
        group_table(summary["strata"], {
            "seen": "开发集已见错因（Seen）",
            "unseen": "开发集未见错因（Unseen）",
        }),
        "Seen/Unseen 沿用官方评测记录的 `label_seen_in_development` 字段，表示金标在 1,496 道非留出题中"
        "是否至少出现一次。两类错因都在本次直出的候选表内。",
        group_table(summary["lost_in_middle"], {
            key: f"{SEGMENTS[key]} {bounds}" for key, bounds in POSITION_RANGES.items()
        }),
        "正序按官方 ID 排列，表中位置是从 1 起算的显示编号。三段各自包含不同错因。"
        "历史四层没有按这套官方 ID 顺序把全库放进提示词，"
        "按相同错项分组时也出现了前段表现较高的现象。"
        "比较错因不变时目录顺序带来的变化，需要看倒序对照。",
        "## 目录倒序对照",
        f"从原中后段按固定顺序选出 {len(changes)} 个错项，正序已首中 {selected_hit} 个，"
        f"未首中 {len(changes) - selected_hit} 个。对照同时反转各干扰项的顺序。原中段在倒序时主要仍位于中段，"
        "原后段大多移到前段，统计以实际位置为准。",
        reverse_table(reverse),
        table(["比较", "R@1 差值 [95% 区间]", "MAP@25 差值 [95% 区间]"], [comparison("倒序减正序", result)]),
        f"按错项看，金标名次 {reversal_direction(changes)}。"
        f"首中状态由错转对 {result['direct_only_at_1']} 个，由对转错 {result['baseline_only_at_1']} 个。"
        "抽样按正序是否首中配额，正序 R@1 由配额决定。"
        "正序首中的错项没有继续提高名次的空间，正序未首中的错项无法再失去首中。差值应结合两类转变解读。"
        "同一错项的两次测量各只有一次独立生成。名次变化统计把未进前 25 记为第 26。",
        reverse_group_table(reverse),
        reversal_interpretation(reverse),
        "<details>\n<summary>查看 20 个错项的实际位置和金标排名</summary>\n\n"
        + reverse_case_table(changes) + "\n\n</details>",
    ]


def cost_row(label, group):
    e = group["efficiency"]
    tokens = e["tokens"]
    price = group["chat_list_price_cny"]
    return [
        label,
        f"{e['seconds']['mean']:.1f}",
        f"{tokens['prompt_tokens']['mean']:,.0f}",
        percent(group["cache"]["weighted_hit_rate"]),
        f"{tokens['reasoning_tokens']['mean']:,.0f}",
        f"{tokens['completion_tokens']['mean']:,.0f}",
        f"¥{price['mean']:.5f}",
        f"¥{price['total']:.4f}",
    ]


def cache_row(label, group):
    c = group["cache"]
    e = group["efficiency"]
    q = group["latency_percentiles_seconds"]
    return [
        label, group["cases"], f"{c['cache_hit_tokens']:,}/{c['prompt_tokens']:,}",
        percent(c["weighted_hit_rate"]), f"{e['seconds']['mean']:.1f}", f"{q['p95']:.1f}",
        group["rate_limits"]["attempts"], f"¥{group['chat_list_price_cny']['mean']:.5f}",
    ]


def quality_row(label, group):
    r = group["reliability"]
    return [
        label, ratio(r["json_valid"]), ratio(r["schema_valid"]),
        r["returns_truncated"], r["duplicate_indices"], r["out_of_range_indices"],
    ]


def section_engineering(summary):
    engine = summary["engineering"]
    base = summary["baseline"]
    full = summary["forward"]
    reverse = summary["reverse20"]["reverse"]
    fresh = engine["new_forward"]
    warm = engine["new_forward_followups"]
    first = engine["new_forward_first"]
    titles = [
        ("先导 20 条全库正序", engine["reused_forward"]),
        ("本轮正序首条（单发）", first),
        ("本轮正序后续（5 并发）", warm),
        ("倒序首条（单发）", engine["reverse_first"]),
        ("倒序后续（3 并发）", engine["reverse_followups"]),
    ]
    batches = engine["forward_followup_batches"]
    warm_range = [group["cache"]["weighted_hit_rate"] for group in batches]
    p95s = [group["latency_percentiles_seconds"]["p95"] for group in batches]
    latency = warm["latency_percentiles_seconds"]
    savings = fresh["cache"]["cache_hit_tokens"] * 0.98 / 1_000_000
    return [
        "## 缓存、延迟与费用",
        table(
            ["方法", "平均秒/错项", "平均输入 token", "输入缓存命中率", "平均思考 token",
             "平均输出 token", "估算 LLM 元/错项", "估算 LLM 总费用"],
            [cost_row(label, group) for label, group in [
                ("历史四层（同样本）", base),
                ("正序全部（含复用）", full),
                ("本轮新增正序", fresh),
                ("本轮倒序对照", reverse),
            ]],
        ),
        f"本轮新增正序 {fresh['cases']} 条、倒序 {reverse['cases']} 条，估算新增 LLM 费用共 "
        f"**¥{engine['new_paid_total_cny']:.4f}**。先导 20 条按同一费率估算为 "
        f"¥{engine['reused_forward']['chat_list_price_cny']['total']:.4f}，只计入全样本口径。"
        "四层对照取历史成功轨迹，耗时为包含救援的各阶段时长之和。"
        "表中费用仅计 DeepSeek，向量召回和重排费用另计。"
        "同样本另有 23 条历史失败尝试，它们的成本与耗时未进入主表。",
        table(
            ["请求", "次数", "命中/输入 token", "加权命中率", "平均秒", "P95 秒", "HTTP 429 次数", "估算 LLM 元/错项"],
            [cache_row(label, group) for label, group in titles],
        ),
        f"按提交顺序将正序的后续 {warm['cases']} 条每 30 条分一批，"
        f"各批前缀命中率为 {percent(min(warm_range))}–{percent(max(warm_range))}，"
        f"P95 单条耗时为 {min(p95s):.1f}–{max(p95s):.1f} 秒。"
        f"后续正序整体的中位耗时为 {latency['p50']:.1f} 秒，最长 {latency['max']:.1f} 秒。"
        f"正序新增 HTTP 429 共 {fresh['rate_limits']['attempts']} 次，"
        f"涉及 {fresh['rate_limits']['affected_cases']} 个错项。"
        "输入缓存率等于 API 返回的 `prompt_cache_hit_tokens` 合计除以输入 token 合计。",
        "<details>\n<summary>查看 5 并发按批表现</summary>\n\n"
        + table(
            ["请求批次（首末错项）", "次数", "命中/输入 token", "缓存命中率", "平均秒", "P95 秒",
             "HTTP 429 次数", "估算 LLM 元/错项"],
            [cache_row(f"{b['batch']}（{b['first_case']}–{b['last_case']}）", b) for b in batches],
        ) + "\n\n</details>",
        "费用统一用官方空闲价估算。每百万 token 缓存命中输入 ¥0.02，缓存未命中输入 ¥1，输出 ¥4。"
        "思考 token 已计入输出，单条耗时含客户端等待。"
        f"按本轮新增正序的实测命中量，输入缓存折减了约 ¥{savings:.4f}。"
        f"[DeepSeek 官方模型和价格]({PRICE_SOURCE})",
        f"正序实际单条输入 {full['prompt_tokens_min']:,}–{full['prompt_tokens_max']:,} 个 token。"
        f"正序和倒序的静态前缀 SHA-256 分别为 `{full['prefix_sha256']}` 和 "
        f"`{summary['reverse20']['prefix_sha256']}`。"
        "两组都用 deepseek-v4-flash，开启思考并设置 medium 强度，输出上限为 65,536 token，"
        "响应格式为 JSON 对象。",
        "## 返回格式",
        table(
            ["调用", "JSON 合法", "字段和排名合法", "截断次数", "重复编号数", "越界编号数"],
            [quality_row(label, group) for label, group in [
                ("历史四层 L1/L4 响应", base), ("正序全库直出", full), ("倒序全库直出", reverse),
            ]],
        ),
        f"正序有 {full['reliability']['cases_with_duplicate_indices']} 个错项出现重复编号。"
        "计分取实际返回的有效编号，去重后按原顺序换算成官方错因 ID。"
        "四层 JSON 的分母是历史 L1/L4 响应数，全库直出的分母是错项数。",
    ]


def decision(summary):
    pair = summary["baseline_paired"]
    evidence = []
    both_bounds = []
    for label, metric in (("R@1", "delta_recall_at_1"), ("MAP@25", "delta_map_at_25")):
        low, high = pair["question_bootstrap"][metric + "_ci_95"]
        both_bounds.append((low, high))
        if low > 0:
            evidence.append(f"{label} 支持直出领先")
        elif high < 0:
            evidence.append(f"{label} 支持四层领先")
        else:
            evidence.append(f"{label} 的区间包含 0，差异仍不确定")
    evidence_text = (
        "两项差值的 95% 区间都在 0 以上。"
        if all(low > 0 for low, _ in both_bounds)
        else "。".join(evidence) + "。"
    )

    baseline = summary["baseline"]
    direct = summary["forward"]
    fast = summary["engineering"]["new_forward_followups"]
    tail = summary["lost_in_middle"]["back"]
    speed = fast["efficiency"]["seconds"]["mean"] / baseline["efficiency"]["seconds"]["mean"]
    cost = fast["chat_list_price_cny"]["mean"] / baseline["chat_list_price_cny"]["mean"]
    if all(low >= 0 for low, _ in both_bounds) and speed < 1 and cost < 1:
        outcome = "Go。建议以全库直出替代四层作为当前目录的默认诊断路径。"
    else:
        outcome = "No-Go。保留四层作为默认诊断路径，全库直出可继续做并行验证。"
    return (
        f"**{outcome}** 正序直出的 R@1 为 {percent(direct['scores']['recall_at_1']['rate'])}，"
        f"MAP@25 为 {percent(direct['scores']['map_at_25'])}，对应同批四层 "
        f"{percent(baseline['scores']['recall_at_1']['rate'])} 和 {percent(baseline['scores']['map_at_25'])}。"
        f"{evidence_text}"
        f"新增正序预热后的平均单条耗时与估算费用，分别是四层的 {speed:.0%} 和 {cost:.0%}。"
        f"原后段的首中为直出 {ratio(tail['forward']['recall_at_1'])}、四层 "
        f"{ratio(tail['baseline']['recall_at_1'])}，MAP@25 分别为 "
        f"{percent(tail['forward']['map_at_25'])} 和 {percent(tail['baseline']['map_at_25'])}，"
        f"点估计差 {points(tail['paired']['delta_map_at_25'])} 个百分点。"
        "\n\n本报告对正式全面替代采用保守的工程判断。要求两项差值的 95% 区间下界达到 0，"
        "同时平均耗时和 LLM 费用下降。上线后可用新增有标注错项单独复核后段表现。"
    )


def make_report(summary, old20):
    cover = summary["coverage"]
    if cover["cases"] < 200 or cover["reverse"] != 20 or cover["reused_forward"] != 20:
        raise ValueError("The completed paired forward and reverse experiment is required")
    return "\n\n".join([
        "# Eedi 2,587 条全库直出扩样终审",
        f"{cover['cases']} 个错项 · {cover['questions']} 道完整题 · "
        f"{cover['same_question_different_gold_pairs']} 对同题异错 · 新增 {cover['paid_new']} 次调用",
        decision(summary),
        *section_scores(summary, old20),
        *section_positions(summary),
        *section_engineering(summary),
        "[完整指标与逐项区间](summary.json) · [10 个分歧案例](bad_cases.md) · "
        "[正序原始轨迹](traces.jsonl) · [倒序原始轨迹](reverse20_traces.jsonl) · "
        "[样本清单](manifest.json) · [倒序样本清单](reverse20_manifest.json)",
    ]) + "\n"


def main():
    summary = json.loads((HERE / "summary.json").read_text(encoding="utf-8"))
    old20 = json.loads((HERE.parent / "full_catalog_summary.json").read_text(encoding="utf-8"))
    report = make_report(summary, old20)
    output = HERE / "report.md"
    temporary = output.with_suffix(".tmp")
    temporary.write_text(report, encoding="utf-8")
    temporary.replace(output)
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
