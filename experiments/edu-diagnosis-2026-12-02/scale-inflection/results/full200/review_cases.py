"""Build the paired case review from published forward traces and the frozen four-layer baseline."""

import argparse
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
SCALE_ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCALE_ROOT))

from walkthrough import BASELINE, cell, quote


LIMIT = 5
POSITIONS = {"front": "前 1/3", "middle": "中 1/3", "back": "后 1/3"}
DIRECT = "全库直出"
FUNNEL = "四层漏斗"


def read_forward(path):
    rows = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row["case_key"]
            if key in rows or row["N"] != 2587 or row["absent_gold"]:
                raise ValueError(f"Duplicate or unexpected forward trace: {key}")
            rows[key] = {field: row[field] for field in (
                "case", "gold_id", "gold_pos", "gold_bin", "ranked_ids", "response",
                "catalog_match", "errors",
            )}
    return rows


def read_baseline(path, keys):
    result = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row["key"]
            if key in keys:
                if key in result:
                    raise ValueError(f"Duplicate baseline trace: {key}")
                result[key] = row
    if result.keys() != keys:
        raise ValueError(f"Missing baseline traces: {sorted(keys - result.keys())}")
    return result


def rank(gold, identifiers):
    identifiers = [str(value) for value in identifiers]
    return identifiers.index(gold) + 1 if gold in identifiers else None


def matched_cases(forward, baseline):
    cases = []
    for key, row in forward.items():
        paired = baseline[key]
        case = row["case"]
        gold = str(row["gold_id"])
        if not gold == str(case["gold_id"]) == str(paired["gold_id"]):
            raise ValueError(f"Gold ID differs across traces: {key}")
        if not key == case["case_key"] == f"{paired['question_id']}_{paired['option']}":
            raise ValueError(f"Question identifiers differ across traces: {key}")
        baseline_fields = {
            "question": "question", "options": "options", "correct": "correct_answer",
            "wrong": "student_answer", "subject": "subject", "construct": "construct",
        }
        if any(case[field] != paired["input"][original] for field, original in baseline_fields.items()):
            raise ValueError(f"Question content differs across traces: {key}")
        direct_ids = row["ranked_ids"]
        reference_ids = paired["result"]["ranked_ids"]
        reference_rank = rank(gold, reference_ids)
        if reference_rank != paired["gold_ranks"]["l4"]:
            raise ValueError(f"Stored L4 rank differs from its rankings: {key}")
        cases.append({
            "key": key,
            "gold": gold,
            "case": case,
            "direct": row,
            "baseline": paired,
            "direct_rank": rank(gold, direct_ids),
            "baseline_rank": reference_rank,
        })
    return cases


def select_examples(cases, winner, used_questions):
    winner_field, loser_field = (
        ("direct_rank", "baseline_rank") if winner == DIRECT
        else ("baseline_rank", "direct_rank")
    )
    eligible = [case for case in cases if case[winner_field] == 1 and case[loser_field] != 1]
    ordered = sorted(eligible, key=lambda case: -(case[loser_field] or 26))
    selected = []
    for case in ordered:
        question = case["case"]["question_id"]
        if question not in used_questions:
            selected.append(case)
            used_questions.add(question)
            if len(selected) == LIMIT:
                break
    if len(selected) < LIMIT:
        used_cases = {case["key"] for case in selected}
        selected.extend([case for case in ordered if case["key"] not in used_cases][:LIMIT - len(selected)])
        used_questions.update(case["case"]["question_id"] for case in selected)
    return sorted(selected, key=ordered.index), len(eligible)


def nomination(identifiers, catalog):
    if not identifiers:
        return "无首选"
    first = str(identifiers[0])
    return f"`{first}` {catalog[first]}"


def displayed_rank(value, candidates):
    return str(value) if value is not None else f"未列入（返回 {len(candidates)} 项）"


def evidence(text):
    text = text.strip()
    if len(text) > 750:
        text = text[:750].rstrip() + "…（摘录）"
    return quote(text)


def visible_source(text):
    return re.sub(r"!\[([^\]]*)\]\(\)", r"【图示描述 \1】", text)


def render_case(item, catalog):
    key, gold = item["key"], item["gold"]
    question = item["case"]
    direct = item["direct"]
    historical = item["baseline"]
    base_result = historical["result"]
    direct_ids, base_ids = direct["ranked_ids"], base_result["ranked_ids"]
    l2, l3 = (historical["gold_ranks"][stage] for stage in ("l2", "l3"))
    l4_candidates = base_result["stage_traces"]["l4"]["candidate_ids"]
    l4_eligible = "是" if gold in map(str, l4_candidates) else "否"
    rescue = base_result["stage_traces"].get("rescue")
    rescue_status = ""
    if rescue is not None:
        rescue_status = "。救援轮" + ("进入终态排序" if rescue["adopted"] else "保留首轮排序")
    direct_answer = direct["response"] or {}
    lines = [
        f"### {key}",
        "",
        f"**考点** {question['construct']}",
        "",
        quote(visible_source(question["question"])),
        "",
        *(f"- **{choice}**　" + "\n  ".join(visible_source(question["options"][choice]).splitlines())
          for choice in "ABCD"),
        "",
        f"**正确选项** {question['correct']} · **学生错选** {question['wrong']}",
        "",
        f"**Eedi 金标** `{gold}` {catalog[gold]}。正序目录位置 {direct['gold_pos']:,}（{POSITIONS[direct['gold_bin']]}）。",
        "",
        "| 方法 | 输出首选 | 金标终态名次 |",
        "| --- | --- | ---: |",
        f"| {DIRECT} | {cell(nomination(direct_ids, catalog))} | {displayed_rank(item['direct_rank'], direct_ids)} |",
        f"| {FUNNEL} | {cell(nomination(base_ids, catalog))} | {displayed_rank(item['baseline_rank'], base_ids)} |",
        "",
        f"**四层路径**　首轮 L2 {'第 ' + str(l2) if l2 else '前 64 未召回'}，"
        f"首轮 L3 {'第 ' + str(l3) if l3 else '未列入重排名单'}，金标进入首轮 L4 重审名单（{l4_eligible}）"
        f"{rescue_status}。",
    ]
    if direct["catalog_match"] is False:
        lines.extend(["", "**直出匹配标志**　模型返回 `catalog_match=false`。"])
    if direct["errors"]:
        lines.extend(["", "**直出校验记录**　" + "、".join(f"`{error}`" for error in direct["errors"]) + "。"])
    for label, text in (
        ("全库逆向推演", direct_answer.get("error_derivation")),
        ("全库首选理由", direct_answer.get("reason_for_top1")),
        ("四层 L1 逆向推演", base_result["error_derivation"]),
    ):
        if text:
            lines.extend(["", f"**{label}**", "", evidence(text)])
    return "\n".join(lines)


def build_report(forward, baseline, catalog):
    cases = matched_cases(forward, baseline)
    used_questions = set()
    groups = [
        (winner, loser, *select_examples(cases, winner, used_questions))
        for winner, loser in ((DIRECT, FUNNEL), (FUNNEL, DIRECT))
    ]
    sections = [
        "# Eedi 全库直出与四层漏斗分歧案例",
        "",
        f"从同批 {len(cases)} 个错项中分别展示两种方法各自首中的分歧案例，每组最多 5 例。",
        "优先展示另一方未列入金标的案例，其余按另一方金标名次数字从大到小选取。"
        "同名次沿用实验取样顺序，优先选不同题。名次基于清洗后的实际排序，和主实验的计分规则一致。",
        "",
        "四层 L2、L3 为首轮排名，表格所列四层名次为终态排名。模型输出摘录保留原文。",
        "",
        "| 错项 | Eedi 金标 | 全库直出名次 | 四层终态名次 | 四层首轮 L2 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for _, _, examples, _ in groups:
        for item in examples:
            gold = item["gold"]
            l2 = item["baseline"]["gold_ranks"]["l2"] or "未召回"
            sections.append(
                f"| [{item['key']}](#{item['key'].lower()}) | {cell(catalog[gold])} | "
                f"{item['direct_rank'] or '未列入'} | {item['baseline_rank'] or '未列入'} | {l2} |"
            )
    for winner, loser, examples, eligible in groups:
        sections.extend([
            "",
            f"## {winner}首中、{loser}未首中",
            "",
            f"同批共有 {eligible} 个错项满足条件，以下展示 {len(examples)} 个。",
        ])
        if winner == DIRECT and examples:
            l2_misses = sum(item["baseline"]["gold_ranks"]["l2"] is None for item in examples)
            l4_misses = sum(item["baseline_rank"] is None for item in examples)
            sections.append(
                f"这些案例中，四层首轮 L2 漏召回 {l2_misses} 个金标，终态共有 {l4_misses} 个金标未列入。"
            )
        if winner == FUNNEL and examples:
            direct_misses = sum(item["direct_rank"] is None for item in examples)
            sections.append(
                f"这些案例的金标都在全库输入中，直出返回的列表漏掉其中 {direct_misses} 个。"
            )
        for item in examples:
            sections.extend(["", render_case(item, catalog)])
    sections.extend(["", "[正序原始轨迹](traces.jsonl) · [主报告](report.md)", ""])
    return "\n".join(sections), [len(examples) for _, _, examples, _ in groups]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, default=HERE / "traces.jsonl")
    parser.add_argument("--manifest", type=Path, default=HERE / "manifest.json")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--output", type=Path, default=HERE / "bad_cases.md")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    keys = [case["case_key"] for case in manifest["cases"]]
    if len(keys) < 200 or len(set(keys)) != len(keys):
        raise ValueError("Expected a complete unique forward sample")
    forward = read_forward(args.traces)
    if forward.keys() != set(keys):
        raise ValueError(f"Forward traces do not match the sampling manifest: got {len(forward)}, expected {len(keys)}")
    forward = {key: forward[key] for key in keys}
    baseline = read_baseline(args.baseline, set(forward))
    catalog = json.loads((SCALE_ROOT / "manifest.json").read_text(encoding="utf-8"))["catalog"]
    report, counts = build_report(forward, baseline, catalog)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text(report, encoding="utf-8")
    temporary.replace(args.output)
    print(f"Reviewed {len(forward)} paired cases, exported {counts[0]} + {counts[1]} examples")


if __name__ == "__main__":
    main()
