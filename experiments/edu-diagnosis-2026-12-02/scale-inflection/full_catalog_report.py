"""Render the paired full-catalog experiment from its measured artifacts."""

from datetime import datetime
import json
from pathlib import Path

from report import PRICE_URL, chat_cost, delta_cell, fraction, pct, table


RESULTS = Path(__file__).resolve().parent / "results"
SIZES = (20, 50, 100, 300, 600, 2587)
FULL_SIZE = "2587"


def score_lines(summary):
    rows = [("四层全库 2,587", summary["baseline"])]
    rows.extend((f"直出 {n:,}", summary["scale"][str(n)]) for n in SIZES)
    data = []
    for method, group in rows:
        scores = group["scores"]
        pairs = scores["different_gold_pairs"]
        data.append([
            method,
            *(pct(scores[f"recall_at_{k}"]["rate"]) for k in (1, 5, 25)),
            pct(scores["map_at_25"]),
            fraction(pairs["same_top1"]),
            fraction(pairs["both_correct_at_1"]),
        ])
    return table(["方法", "R@1", "R@5", "R@25", "MAP@25", "同题同首选 ↓", "同题双首中 ↑"], data)


def cost_lines(summary):
    rows = [("四层全库 2,587", summary["baseline"])]
    rows.extend((f"直出 {n:,}", summary["scale"][str(n)]) for n in SIZES)
    data = []
    for method, group in rows:
        efficiency = group["efficiency"]
        mean = {key: value["mean"] for key, value in efficiency["tokens"].items()}
        data.append([
            method,
            f"{efficiency['seconds']['mean']:.1f}",
            f"{mean['prompt_tokens']:,.0f}",
            f"{mean['cached_prompt_tokens']:,.0f}",
            f"{mean['reasoning_tokens']:,.0f}",
            f"{mean['completion_tokens']:,.0f}",
            f"{group['chat_list_price_cny']['mean']:.5f}",
        ])
    return table([
        "方法", "平均秒/错项", "输入 token", "缓存命中 token", "思考 token", "输出 token（含思考）", "LLM 估算元/错项",
    ], data)


def position_lines(summary):
    data = []
    names = {"front": "前 1/3", "middle": "中 1/3", "back": "后 1/3"}
    for bucket, label in names.items():
        group = summary["lost_in_middle"][FULL_SIZE][bucket]
        recall = group["recall_at_1"]
        data.append([label, group["cases"], fraction(recall), pct(recall["rate"]), pct(group["map_at_25"])])
    return table(["金标所在位置", "错项数", "首中数/错项数", "R@1", "MAP@25"], data)


def cache_lines(full):
    rows = []
    for label, group in [("首条", full["first"]), ("后续 19 条", full["warm"]), ("全部 20 条", full)]:
        cache = group["cache"]
        efficiency = group["efficiency"]
        rows.append([
            label, group["cases"], f"{cache['prompt_tokens']:,}", f"{cache['cache_hit_tokens']:,}",
            f"{efficiency['tokens']['uncached_prompt_tokens']['total']:,}",
            f"{cache['mean_cache_hit_tokens']:,.0f}", pct(cache["weighted_hit_rate"]),
            f"{efficiency['seconds']['mean']:.1f}", f"{group['chat_list_price_cny']['total']:.5f}",
        ])
    return table([
        "请求", "次数", "输入 token 合计", "缓存命中合计", "缓存未命中合计", "平均命中 token", "加权命中率", "平均秒", "LLM 费用合计（元）",
    ], rows)


def difference_text(diff, target):
    if diff > 0:
        return f"比{target}高 {100 * diff:.1f} 个百分点"
    if diff < 0:
        return f"比{target}低 {-100 * diff:.1f} 个百分点"
    return f"与{target}持平"


def trial_lines(traces):
    rows = []
    for trace in traces:
        usage = trace["usage"]
        gold = trace["gold_id"]
        ranking = trace["ranked_ids"]
        gold_rank = ranking.index(gold) + 1 if gold in ranking else "—"
        rows.append([
            trace["case_key"], trace["gold_pos"], gold_rank, f"{trace['seconds']:.1f}",
            f"{usage['prompt_tokens']:,}", f"{usage['prompt_cache_hit_tokens']:,}",
            f"{chat_cost(usage):.5f}",
        ])
    return table(["错项", "金标位置", "金标排名", "耗时（秒）", "输入 token", "缓存命中 token", "LLM 估算费用（元）"], rows)


def make_report(summary, traces):
    if len(traces) != 20 or len({row["case_key"] for row in traces}) != 20:
        raise ValueError("Expected exactly 20 distinct full-catalog results")
    first = [row for row in traces if row["warmup_request"]]
    later = [row for row in traces if not row["warmup_request"]]
    prefix_hashes = {row["prefix_sha256"] for row in traces}
    full = summary["full_catalog"]
    if len(first) != 1 or len(later) != 19 or prefix_hashes != {full["prefix_sha256"]}:
        raise ValueError("Expected one warmup request and one common prefix")
    first_price = full["first"]["chat_list_price_cny"]["total"]
    warm_price = full["warm"]["chat_list_price_cny"]["mean"]
    timestamps = full["chat_list_price_cny"]
    start = datetime.fromisoformat(timestamps["first_api_timestamp"])
    end = datetime.fromisoformat(timestamps["last_api_timestamp"])
    method = summary["scale"][FULL_SIZE]
    baseline = summary["baseline"]
    previous = summary["scale"]["600"]
    against_base = method["baseline_paired"]
    against_previous = method["vs_previous_n"]
    score = method["scores"]
    reliability = method["reliability"]
    warm_hit = [r["usage"]["prompt_cache_hit_tokens"] for r in later]
    prompt_max = full["prompt_tokens_max"]
    coverage = summary["coverage"]
    price = full["chat_list_price_cny"]
    rates = price["cny_per_million_tokens"]
    cache_savings = full["cache"]["cache_hit_tokens"] * (
        rates["uncached_prompt_tokens"] - rates["cached_prompt_tokens"]
    ) / 1_000_000
    baseline_share_of_time = method["efficiency"]["seconds"]["mean"] / baseline["efficiency"]["seconds"]["mean"]
    previous_share_of_price = price["mean"] / previous["chat_list_price_cny"]["mean"]
    intervals = [
        comparison["question_bootstrap"][field]
        for comparison in (against_base, against_previous)
        for field in ("delta_recall_at_1_ci_95", "delta_map_at_25_ci_95")
    ]
    intervals_crossing_zero = sum(low <= 0 <= high for low, high in intervals)
    duplicate_cases = [trace["case_key"] for trace in traces if trace["duplicate_count"]]
    duplicate_display = f"（{', '.join(duplicate_cases)}）" if duplicate_cases else ""
    return "\n\n".join([
        "# Eedi 全库直出补充实测",
        f"{start.year} 年 {start.month} 月 {start.day} 日 · 前 20 个错项 · {coverage['questions']} 道题"
        f" · {coverage['same_question_different_gold_pairs']} 对同题异错",
        f"全库直出 R@1 为 **{pct(score['recall_at_1']['rate'])}**，MAP@25 为 **{pct(score['map_at_25'])}**。"
        f"MAP@25 {difference_text(against_base['delta_map_at_25'], '同批错项的四层漏斗')}，"
        f"{difference_text(against_previous['delta_map_at_25'], '同批错项的 N=600 直出')}。"
        f"后续 19 条请求的输入 token 加权缓存命中率为 **{pct(full['warm']['cache']['weighted_hit_rate'])}**。",
        "## 同一批错项的精度",
        score_lines(summary),
        "同题同首选衡量两个不同金标的错项是否得到同一个首选。双首中要求两个错项都把各自的金标排在第一，分母为 12 对。",
        "差值单位为百分点，方括号为以 8 道题为单位做配对重采样得到的 95% 区间。"
        + "\n\n" + table(
            ["全库直出与对照", "R@1 差值", "MAP@25 差值"],
            [
                ["相对同样本四层漏斗", delta_cell(against_base, "delta_recall_at_1"),
                 delta_cell(against_base, "delta_map_at_25")],
                ["相对同样本 N=600", delta_cell(against_previous, "delta_recall_at_1"),
                 delta_cell(against_previous, "delta_map_at_25")],
            ],
        ),
        "## 金标位置",
        position_lines(summary),
        "全库目录按官方错因 ID 升序编号。前、中、后三组分别对应位置 1–862、863–1,724、1,725–2,587。"
        "同一错因在每道题中的位置固定，各组也包含不同的错因和题目。位置表记录这批错项的表现，位置效应需要在同题上交换目录顺序再验证。",
        "## 前缀缓存、延迟和费用",
        cache_lines(full),
        f"目录开头到诊断指令组成同一条静态 system 消息，UTF-8 共 {full['prefix_bytes']:,} 字节，"
        "题目和选项随后放在 user 消息。首条收到响应后开始后续请求，后续使用 3 并发。"
        f"命中数直接取 API 的 `prompt_cache_hit_tokens`，加权命中率为命中 token 合计除以输入 token 合计。"
        f"后续单条命中 token 为 {min(warm_hit):,}–{max(warm_hit):,}。"
        f"首条费用为 ¥{first_price:.5f}，后续平均为 ¥{warm_price:.5f}/错项。"
        f"在实际输入和输出用量下，整批缓存命中节省约 **¥{cache_savings:.5f}**，"
        f"折合每个错项 ¥{cache_savings / len(traces):.5f}。",
        f"API 记录实际每条输入 **{full['prompt_tokens_min']:,}–{prompt_max:,} tokens**，最高输入约占标称的"
        f"百万 token 上下文的 {prompt_max / 1_000_000:.1%}。"
        "这次实测覆盖的是 2,587 条 Eedi 目录和题目组成的输入长度。"
        f"[DeepSeek 模型规格与计费]({PRICE_URL})",
        cost_lines(summary),
        "四层耗时含向量召回和重排，用量表的价格仅计 DeepSeek。",
        f"正式调用记录的北京时间为 {start:%H:%M:%S} 至 {end:%H:%M:%S}，按空闲时段挂牌价估算。"
        "每百万 token 的缓存命中输入 ¥0.02、未命中输入 ¥1、输出 ¥4，思考 token 已计入输出。"
        "延迟含客户端节流等待。四层延迟按历史 L1–L4 的阶段耗时求和，包含救援轮。",
        "## 对目录规模阈值的影响",
        f"在同样的 20 个错项上，全库直出的平均耗时相当于四层全库的 {baseline_share_of_time:.0%}，"
        f"单条 LLM 费用相当于 N=600 的 {previous_share_of_price:.0%}。"
        f"全库的 R@1 {difference_text(against_previous['delta_recall_at_1'], '同批错项的 N=600 直出')}。"
        f"全库与两组对照在 R@1 和 MAP@25 的四个差值区间中，有 {intervals_crossing_zero} 个包含 0。"
        "全库直出覆盖所有官方错因，可以作为需走全库时的独立方案做进一步验证。"
        "短目录仍采用主实验给出的 N≤600 条件式上限，要求目录能可靠覆盖当前章节。"
        "全库档同时改变候选组成、顺序、输入布局和缓存策略，600 至 2,587 之间也没有采样，"
        "切换阈值需要用同构造方式和更大样本继续验证。",
        "## 核验记录",
        f"全库运行共 {len(traces)} 次。JSON 解析合法 {fraction(reliability['json_valid'])}，"
        f"字段与排名合法 {fraction(reliability['schema_valid'])}，截断 {reliability['returns_truncated']} 次，"
        f"越界编号 {reliability['out_of_range_indices']} 个，重复编号 {reliability['duplicate_indices']} 个{duplicate_display}。"
        "计分时保留有效编号并按首次出现去重，使用实际返回的列表。记录到 HTTP 429 "
        f"{sum(len(r['rate_limits']) for r in traces)} 次。固定前缀 SHA-256 为 `{full['prefix_sha256']}`。",
        "## 逐条耗时与费用",
        trial_lines(traces),
        "[结构化指标](full_catalog_summary.json) · [20 条全库原始轨迹](full_catalog_traces.jsonl) · [主实验报告](report.md)",
    ]) + "\n"


def main():
    summary = json.loads((RESULTS / "full_catalog_summary.json").read_text(encoding="utf-8"))
    with (RESULTS / "full_catalog_traces.jsonl").open(encoding="utf-8") as path:
        traces = [json.loads(line) for line in path]
    report = make_report(summary, traces)
    path = RESULTS / "full_catalog_report.md"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(report, encoding="utf-8")
    temporary.replace(path)
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
