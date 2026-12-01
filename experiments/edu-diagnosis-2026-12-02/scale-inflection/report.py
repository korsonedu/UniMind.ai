"""Render the verified experiment tables from analyze.py's summary and raw traces."""

from datetime import datetime, timedelta, timezone
from itertools import combinations
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
SIZES = (20, 50, 100, 300, 600)
BJ = timezone(timedelta(hours=8))
PRICE_URL = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"


def pct(value):
    return f"{value:.2%}"


def fraction(value):
    return f"{value['count']}/{value['denominator']}"


def table(columns, rows):
    lines = [columns, ["---"] * len(columns), *rows]
    return "\n".join("| " + " | ".join(map(str, row)) + " |" for row in lines)


def score_table(summary):
    rows = []
    for label, result in [("四层全库 2,587", summary["baseline"]), *[
        (f"直出 {n}", summary["scale"][str(n)]) for n in SIZES
    ]]:
        s = result["scores"]
        r = result["reliability"]
        pairs = s["different_gold_pairs"]
        rows.append([label, *(pct(s[f"recall_at_{k}"]["rate"]) for k in (1, 5, 25)),
                     pct(s["map_at_25"]), fraction(pairs["same_top1"]),
                     fraction(pairs["both_correct_at_1"]), fraction(r["catalog_match_true"])])
    return table(["方法与目录规模", "R@1", "R@5", "R@25", "MAP@25", "同题同首选 ↓",
                  "同题双首中 ↑", "判断有匹配"], rows)


def strata_table(summary):
    rows = []
    for key, label in [("l2_missed_top64", "首轮 L2 漏出前 64"),
                       ("l4_rank_2_to_5", "终排第 2–5"),
                       ("l3_top15_l4_not_at_1", "首轮 L3 前 15、终排未首中"),
                       ("l4_at_1", "终排首中")]:
        rows_by_n = [summary["scale"][str(n)]["baseline_strata"][key] for n in SIZES]
        base = summary["baseline"]["strata"][key]
        rows.append([label, fraction(base["scores"]["recall_at_1"]), *[
            f"{s['direct_only_at_1'] + s['both_at_1']}/{s['cases']}" for s in rows_by_n]])
    return table(["原四层结果", "四层首中", *[f"直出 {n} 首中" for n in SIZES]], rows)


def positions_table(summary):
    rows = []
    for n in (100, 300, 600):
        stats = summary["lost_in_middle"][str(n)]
        row = [n]
        for bucket in ("front", "middle", "back"):
            cell = stats[bucket]
            r = cell["recall_at_1"]
            row.append(f"{fraction(r)} · {r['rate']:.1%} / {cell['map_at_25']:.1%}")
        rows.append(row)
    return table(["N", "前 1/3", "中 1/3", "后 1/3"], rows)


def chat_cost(usage):
    # The measured run took place during the off-peak window. The API's timestamps
    # are checked before this rate is used for the report.
    return (usage["prompt_cache_hit_tokens"] * 0.02 +
            usage["prompt_cache_miss_tokens"] + usage["completion_tokens"] * 4) / 1_000_000


def time_window(traces):
    times = [datetime.fromtimestamp(r["raw_response"]["created"], BJ) for r in traces]
    # All dates of this experiment are outside the peak hours, irrespective of holidays.
    if any(t.weekday() < 5 and (9 <= t.hour < 12 or 14 <= t.hour < 18) for t in times):
        raise ValueError("Observed peak and off-peak pricing windows need separate calculation")
    return min(times), max(times)


def efficiency_table(summary, traces):
    rows = []
    time_window(traces)
    for label, group, source in [("四层全库 2,587", summary["baseline"], None), *[
        (f"直出 {n}", summary["scale"][str(n)], [
            row for row in traces if not row["absent_gold"] and row["N"] == n
        ]) for n in SIZES
    ]]:
        eff = group["efficiency"]
        mean = {field: stats["mean"] for field, stats in eff["tokens"].items()}
        estimated = (mean["cached_prompt_tokens"] * 0.02 + mean["uncached_prompt_tokens"]
                     + mean["completion_tokens"] * 4) / 1_000_000
        if source:
            measured = sum(chat_cost(row["usage"]) for row in source) / len(source)
            if abs(measured - estimated) > 1e-9:
                raise ValueError("Summary and individual trace cost estimates differ")
        rows.append([label, f"{eff['seconds']['mean']:.1f}", *[
            f"{mean[k]:,.0f}" for k in ("prompt_tokens", "cached_prompt_tokens",
                                       "reasoning_tokens", "completion_tokens")], f"{estimated:.5f}"])
    return table(["方法与目录规模", "平均秒/错项", "输入 token", "其中缓存命中",
                  "思考 token", "输出 token（含思考）", "LLM 估算元/错项"], rows)


def mutual_visibility(cases):
    pairs = [(l, r) for l, r in combinations(cases, 2)
             if l["question_id"] == r["question_id"] and l["gold_id"] != r["gold_id"]]
    return {n: sum(l["gold_id"] in r["base_pool"][:n] and
                   r["gold_id"] in l["base_pool"][:n] for l, r in pairs) for n in SIZES}


def delta_cell(group, metric):
    value = 100 * group[metric]
    low, high = group["question_bootstrap"][metric + "_ci_95"]
    return f"{value:+.1f} [{100*low:+.1f}, {100*high:+.1f}]"


def change_table(summary):
    pairs = []
    for n in SIZES:
        group = summary["scale"][str(n)]
        previous = group.get("vs_previous_n")
        pairs.append([n, delta_cell(group["baseline_paired"], "delta_map_at_25"),
                      delta_cell(previous, "delta_map_at_25") if previous else "—",
                      delta_cell(previous, "delta_recall_at_1") if previous else "—"])
    return table(["N", "MAP 相对四层", "MAP 相对上一档", "R@1 相对上一档"], pairs)


def full_catalog_section(extension, earlier_cost):
    rows = []
    for label, result in [("四层全库", extension["baseline"]),
                          ("600 条直出", extension["scale"]["600"]),
                          ("2,587 条直出", extension["scale"]["2587"])]:
        score = result["scores"]
        rows.append([label, pct(score["recall_at_1"]["rate"]), pct(score["recall_at_5"]["rate"]),
                     pct(score["map_at_25"]), fraction(score["different_gold_pairs"]["both_correct_at_1"]),
                     f"{result['efficiency']['seconds']['mean']:.1f}",
                     f"{result['chat_list_price_cny']['mean']:.5f}"])
    measurements = extension["full_catalog"]
    paid = measurements["chat_list_price_cny"]["total"]
    cache = measurements["cache"]
    return [
        "## 2,587 条固定前缀的全库直出",
        "补充档取前 20 个错项，来自 8 道题，含 12 对同题异错。下表三行使用完全相同的错项。",
        table(["方法", "R@1", "R@5", "MAP@25", "双首中", "平均秒/错项", "LLM 元/错项"], rows),
        f"首条正式请求同时预热缓存，随后以 3 并发处理余下 19 条。20 条共命中 "
        f"{cache['cache_hit_tokens']:,}/{cache['prompt_tokens']:,} 个输入 token（{pct(cache['weighted_hit_rate'])}）。"
        f"后 19 条的加权命中率为 {pct(measurements['warm']['cache']['weighted_hit_rate'])}。"
        f"最大单次输入为 {measurements['prompt_tokens_max']:,} token。20 条新增 LLM 估算费用为 ¥{paid:.3f}，"
        f"与主实验和首次诊断合计 300 次、¥{earlier_cost + paid:.3f}。",
        "全库直出与四层各首中 10/20，其中 8 个错项两者都对，各有 2 个只被其中一种方法选对。"
        "全库直出把前五命中从 12/20 提到 15/20，MAP 高 4.37 个百分点。按 8 道题整题重采样，"
        "MAP 差的 95% 区间为 −17.64 至 +24.68 个百分点。固定全库若能持续命中缓存，"
        "可以单独试用直出。保留四层作为默认全库路径，待更大样本确认首中表现。",
        "金标在前、中、后段时，首中分别为 8/13、1/4、1/3，MAP@25 分别为 67.39%、39.58%、50.00%。"
        "固定 ID 顺序使位置与错因本身绑定，中、后段一共只有 7 个错项。全库 20 次均返回合法 JSON，"
        "其中 1 次含 2 个重复编号，按规则去重计分。没有越界或截断。",
        "全库档同时改变目录规模、排列方式和提示词前缀，另以 3 并发运行。"
        "[全库逐档对照、位置分组及冷热缓存](full_catalog_report.md) · "
        "[全库指标](full_catalog_summary.json) · [20 条全库轨迹](full_catalog_traces.jsonl)",
    ]


def render(findings):
    summary = json.loads((RESULTS / "summary.json").read_text())
    manifest = json.loads((ROOT / "manifest.json").read_text())
    traces = [json.loads(line) for line in (RESULTS / "traces.jsonl").read_text().splitlines()]
    if len(traces) != 265 or not summary["coverage"]["all_trials_recorded"]:
        raise ValueError("The complete 265-trial experiment is required")
    reference = [json.loads(line) for line in
                 (ROOT / "checkpoints" / "initial-smoke.traces.jsonl").read_text().splitlines()]
    pilot = [event["trace"] for event in reference if event["event"] == "result"]
    time_window(traces + pilot)
    price = sum(chat_cost(row["usage"]) for row in traces)
    first_price = sum(chat_cost(row["usage"]) for row in pilot)
    absent = summary["absent_gold"]
    refused = absent["correct_rejection"]
    accepted = absent["false_acceptance"]
    confidence = absent["false_acceptance_confidence"]
    vis = mutual_visibility(manifest["cases"])
    true_pos = absent["present_same_cases_catalog_match_true"]
    formal_status = {
        "parse": sum(t["json_valid"] for t in traces),
        "schema": sum(t["schema_valid"] for t in traces),
        "truncations": sum(t["truncated"] for t in traces),
        "range": sum(t["out_of_range_count"] for t in traces),
        "duplicates": sum(t["duplicate_count"] for t in traces),
        "retries": sum(len(t["rate_limits"]) for t in traces),
    }
    baseline = summary["baseline"]
    llm_costs = [r["usage"] for r in traces]
    official_total = sum(u["total_tokens"] for u in llm_costs)
    baseline_valid = baseline["reliability"]["json_valid"]
    lengths = [sum(len(t["ranked_ids"]) for t in traces if not t["absent_gold"] and t["N"] == n) / 50
               for n in SIZES]
    data = [
        "# Eedi 实测：错因目录多大时适合直接交给大模型？",
        "2026 年 12 月 2 日 · 50 个错项 · 19 道题 · 38 对同题异错 · 265 次正式调用",
        findings["opening"],
        "## 五档精度与同题异错",
        score_table(summary),
        "R@k 衡量金标进入前 k 位的比例。每个错项只有一个金标，MAP@25 为 50 个倒数排名的均值，"
        "金标未进前 25 记 0。无论模型是否拒答，均按它实际输出的排名计分。五档平均各返回 "
        + "、".join(f"{v:.1f}" for v in lengths) + " 个候选。",
        f"同题同首选指两个不同金标的错项得到同一首选。双首中指两个首选都对，分母均为 38 对。候选池按错项构造。"
        f"N=20 时只有 {vis[20]}/38 对在双方目录中同时包含两个金标，N=600 时为 {vis[600]}/38 对。"
        "短表的双首中率因此也受到候选范围的帮助。",
        "## 首中收益来自哪些题",
        strata_table(summary),
        findings["gains"],
        "同一个错项可属于多个分组。L2、L3 使用首轮排名，L4 使用含救援轮的终态排名。"
        "四层在原 887 个错项上的 MAP@25 为 53.17%，本报告的增益均使用同 50 个错项的配对基线。",
        "## 相邻规模与金标位置",
        change_table(summary),
        "差值单位为百分点，方括号为按 19 道题整题重采样 5,000 次的配对 95% 区间。每一次重采样都保留同题的不同错项。",
        positions_table(summary),
        "位置表各格依次给出首中数/错项数、R@1 与 MAP@25。每个错项在每档只打乱一次，因此同一档的三个位置组包含不同错项。",
        findings["position"],
        "## 延迟和费用",
        efficiency_table(summary, traces),
        f"直出耗时按开始处理该错项到收到回复计算，含客户端节流等待。历史四层按 L1–L4 实际阶段时长相加，含救援轮。"
        f"表中人民币列按同一空闲时段的 Flash 单价折算 LLM 费用。四层每个错项另用 "
        f"{baseline['efficiency_by_stage']['l2']['tokens']['prompt_tokens']['mean']:,.0f} 个向量查询输入 token 和 "
        f"{baseline['efficiency_by_stage']['l3']['tokens']['prompt_tokens']['mean']:,.0f} 个重排输入 token，"
        "这两项使用不同服务，单列用量。",
        f"正式 265 次合计 {official_total:,} 个 token，估算 ¥{price:.3f}。首轮诊断 15 次另计 ¥{first_price:.3f}，"
        f"两批 280 次 LLM 合计 ¥{price+first_price:.3f}。估算按每百万 token 缓存命中输入 ¥0.02、"
        f"未命中输入 ¥1、输出 ¥4 计算，思考计入输出。另为 19 道题执行一批向量查询，共 2,024 个输入 token。"
        f"[DeepSeek 官方分时价]({PRICE_URL})",
        findings["cost"],
        "## 缺标时，模型会触发全库检索吗？",
        f"同样的 15 个错项，有金标时 {fraction(true_pos)} 判断目录有匹配。删除金标、补入基础池第 51 条后，"
        f"{fraction(refused)} 正确拒答（{pct(refused['rate'])}），{fraction(accepted)} 仍接受。"
        f"误接受中，高、中、低置信度各有 {confidence['high']}、{confidence['medium']}、{confidence['low']} 条。",
        findings["absent"],
        "另用相同训练集和向量顺序取消金标前置，五档自然覆盖分别为 31/50、38/50、43/50、46/50、48/50。"
        "例如 N=20 时，强制收录测的是从 20 个候选中能否选对，自然目录还会有 19 个错项连金标都没有。"
        "15 个删标对照中有 14 个原本能自然进入 N=50。本次未对自然目录另发付费调用。",
        "## 数据与运行核验",
        "用原实验 QuestionId 的 SHA-256 顺序，依次选择至少含两个不同金标的题，再按选项顺序取到 50 个错项。"
        "这 19 道题也在旧实验的 40 题开发检查集中。目录池优先放入金标，再从 1,496 道非留出题取得同考点、"
        "同专题错因，组内按题干与四个选项的语义相似度排序，最后用全库近义条目补至 600。"
        "五档截取同一池的不同前缀，分别按指定种子打乱。模型只看题目、选项、正误选项及编号后的候选文本。",
        f"修订版 15/15 冒烟通过并计入正式结果。265 次中 JSON 解析成功 {formal_status['parse']} 次，"
        f"字段与排名全部合法 {formal_status['schema']} 次，截断 {formal_status['truncations']} 次，"
        f"越界编号 {formal_status['range']} 个，重复编号 {formal_status['duplicates']} 个，记录到 "
        f"{formal_status['retries']} 次 HTTP 429。历史四层的 JSON 按 L1/L4 实际响应统计，合法 {fraction(baseline_valid)}。",
        "首次冒烟的 15 次里有 4 次公式转义导致 JSON 无效，另 1 次在 8,192 token 截断。经批准额外调用 15 次后，"
        "统一要求以纯文本书写公式，并将输出上限提高到 65,536。正式请求均使用 deepseek-v4-flash、"
        "thinking=enabled、reasoning_effort=medium 和 JSON 对象模式。服务端返回 deepseek-flash。"
        "历史四层读取原轨迹，全库目录向量直接读取原缓存。",
        "复现时使用已保存的 [候选池与样本](../manifest.json)。原环境为系统 Python 3.9、NumPy 1.26.4、OpenBLAS。"
        "用 NumPy 2.4.5 和 Apple Accelerate 重新计算时，两对余弦相差约 0.00000006 的候选变成同分，"
        "影响 5 个错项的池内次序。五档候选集合均完全一致，已保存的实际输入和计分结果可直接核对。",
        "[完整指标](summary.json) · [10 个逐题案例](case_walkthroughs.md) · [265 条正式轨迹](traces.jsonl)"
        " · [首轮诊断原始记录](../checkpoints/initial-smoke.traces.jsonl)",
    ]
    if "full_catalog_20" in summary:
        data[1] += " · 另加 20 次全库直出"
        insertion = data.index("## 缺标时，模型会触发全库检索吗？")
        data[insertion:insertion] = full_catalog_section(summary["full_catalog_20"], price + first_price)
    (RESULTS / "report.md").write_text("\n\n".join(data) + "\n", encoding="utf-8")


if __name__ == "__main__":
    render({
        "opening": "**建议把 N*=600 作为按题变化的目录从直出切回四层漏斗的工程初值。** "
                   "章节目录覆盖可靠且不超过 600 条时直出，更大的动态目录或章节归属存疑时先走四层。"
                   "601–2,586 条之间尚无实测交叉点。可反复使用同一前缀的 2,587 条全库单独评估。"
                   "在 50 个错项上，20 条目录直出首中 38 个，四层全库首中 19 个。"
                   "最明显的首轮下滑出现在 20→50，首中率下降 12 个百分点。"
                   "到 600 条，直出的 MAP@25 仍比四层高 14.90 个百分点，平均快 30.6 秒。"
                   "实际路由还要看覆盖率，缺标实验中 15 次仅触发 1 次拒答。",
        "gains": "20 条目录找回了首次 L2 漏捞中的 7/10，并将四层终排第 2–5 的 11/14 提到首位。"
                 "逐项配对看，21 个错项仅直出首中，2 个仅四层首中，净增 19 个。"
                 "扩到 600 条后，这两组的直出首中分别剩 2/10 和 4/14。"
                 "一道具体例子是 519_D，金标从 20、50 条时的第 1，降到 100 条时的第 2、300 条时的第 25，"
                 "到 600 条时已跌出模型返回的列表。",
        "position": "中间位置差距在 N=300 最明显。中段首中 6/15，前段 9/15，后段 11/20。"
                    "扩大到 600 条，中段与前段同为 50%，且中段 MAP 略高于两端。"
                    "这组样本支持目录变长后总体排名下降，只在部分规模看到了中段劣势。"
                    "N=300 与 600 的首中率都为 52%，有 4 个错项转为首中，另有 4 个掉出第 1。",
        "cost": "N=600 的平均输入是 N=20 的 11.7 倍，单条 LLM 估算费从 ¥0.01315 升至 ¥0.02896。"
                "N=50 虽然读入更短，实际思考多于 N=100，因此每条耗时和费用都略高。"
                "300 与 600 两档准确率接近，600 档的平均输入、费用和耗时均更高。",
        "absent": "在这 15 对对照中，有金标和无金标各只拒答 1 次，而且拒答的是不同错项。"
                  "469_C 删标后正确拒答。519_D 有金标时拒答，删掉金标后反而以中等置信度接受。"
                  "缺失的是官方标注的精确 ID，表内仍可能有近义解释。产品若要找回精确 ID，"
                  "应根据题目的章节归属和目录的实际覆盖决定是否走全库，把模型拒答作为额外触发条件。",
    })
