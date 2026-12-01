"""Build the case review from the fixed Eedi baseline and observed scale traces."""

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
BASELINE = ROOT.parent / "misconception-v2" / "results" / "traces.jsonl"
SIZES = (20, 50, 100, 300, 600)
LABELS = (
    "L2 漏出 Top-64，短目录排名第 1",
    "L4 排名第 2–5，短目录升至第 1",
    "短目录排名第 1，长目录跌出第 1",
)
QUOTAS = (3, 3, 4)
POSITIONS = {"front": "前", "middle": "中", "back": "后"}


def index_jsonl(path, key, *, present_only=False):
    rows = {}
    with path.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            if present_only and row["absent_gold"]:
                continue
            row_key = key(row)
            if row_key in rows:
                raise ValueError(f"Duplicate row in {path}: {row_key}")
            rows[row_key] = row
    return rows


def observed_for_case(case, runs):
    ranks = {}
    for size, row in runs.items():
        ranked_ids = [str(entry) for entry in row["ranked_ids"]]
        gold_id = str(case["gold_id"])
        rank = ranked_ids.index(gold_id) + 1 if gold_id in ranked_ids else None
        # Exclude unusable or abstaining short runs from claims of a successful direct diagnosis.
        if row["json_valid"] and row["schema_valid"] and not row["truncated"]:
            ranks[size] = (rank, row["catalog_match"])
    return ranks


def select_cases(cases, traces, baseline):
    candidates = [[], [], []]
    other = []
    for case in cases:
        key = case["case_key"]
        ranks = observed_for_case(case, traces[key])
        if len(ranks) != len(SIZES):
            continue
        short_hits = sum(ranks[size] == (1, True) for size in (20, 50))
        long_rank_losses = [
            ranks[size][0] if ranks[size][0] is not None else 26
            for size in (300, 600)
            if ranks[size][0] != 1
        ]
        l2, l4 = (baseline[key]["gold_ranks"][stage] for stage in ("l2", "l4"))
        if short_hits and l2 is None:
            candidates[0].append((-short_hits, -(l4 or 26), key))
        if short_hits and l4 is not None and 2 <= l4 <= 5:
            candidates[1].append((-short_hits, -l4, key))
        if short_hits and long_rank_losses:
            candidates[2].append((-len(long_rank_losses), -short_hits, -max(long_rank_losses), key))
        other.append((-short_hits, -len(long_rank_losses), key))

    eligible = [[item[-1] for item in sorted(group)] for group in candidates]
    slots = [group for group, quota in enumerate(QUOTAS) for _ in range(quota)]
    case_slots = {}

    def fill(slot, seen):
        for key in eligible[slots[slot]]:
            if key in seen:
                continue
            seen.add(key)
            previous = case_slots.get(key)
            if previous is None or fill(previous, seen):
                case_slots[key] = slot
                return True
        return False

    for slot in range(len(slots)):
        fill(slot, set())
    groups = [
        [key for key in keys if key in case_slots and slots[case_slots[key]] == group]
        for group, keys in enumerate(eligible)
    ]
    selected = set(case_slots)
    supplement = [
        key
        for _, _, key in sorted(other)
        if key not in selected
    ][:sum(QUOTAS) - len(selected)]
    return groups, [len(keys) for keys in eligible], supplement


def cell(value):
    return str(value).replace("|", r"\|").replace("\r", "").replace("\n", "<br>")


def quote(value):
    return "\n".join(f"> {line}" if line else ">" for line in str(value).splitlines()) or "—"


def display_rank(gold, ranked_ids):
    ids = [str(entry) for entry in ranked_ids]
    return str(ids.index(gold) + 1) if gold in ids else f"未列入（返回 {len(ids)} 项）"


def case_section(case, runs, baseline, catalog):
    key = case["case_key"]
    gold = str(case["gold_id"])
    base_ranks = baseline["gold_ranks"]
    base_summary = "，".join(
        f"{stage.upper()} {base_ranks[stage] if base_ranks[stage] is not None else '未列入'}"
        for stage in ("l2", "l3", "l4")
    )
    base_top = baseline["result"]["top1_id"]
    base_nomination = f"`{base_top}` {catalog[str(base_top)]}" if base_top is not None else "—"
    options = [
        f"- **{choice}**　" + "\n  ".join(case["options"][choice].splitlines())
        for choice in "ABCD"
    ]
    lines = [
        f"### {key}",
        "",
        f"**学科 / 知识点**　{case['subject']} / {case['construct']}",
        "",
        quote(case["question"]),
        "",
        *options,
        "",
        f"**正确选项**　{case['correct']}　　**学生错选**　{case['wrong']}",
        "",
        f"**Eedi 金标**　`{gold}` {catalog[gold]}",
        "",
        f"**四层漏斗金标名次**　{base_summary}。**L4 首选**　{base_nomination}",
        "",
        "| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |",
        "| ---: | :--- | :--- | :--- | :--- |",
    ]
    for size in SIZES:
        row = runs[size]
        ids = row["ranked_ids"]
        nomination = f"`{ids[0]}` {catalog[str(ids[0])]}" if ids else "—"
        position = f"{row['gold_pos']}（{POSITIONS[row['gold_bin']]} 1/3）"
        match = row["catalog_match"]
        match_text = "是" if match is True else "否" if match is False else "—"
        lines.append(f"| {size} | {position} | {display_rank(gold, ids)} | {cell(nomination)} | {match_text} |")
    for size in SIZES:
        response = runs[size]["response"]
        lines.extend([
            "",
            f"#### N = {size}",
            "",
            "**逆向错误推演**",
            "",
            quote(response["error_derivation"]),
            "",
            "**首选理由**",
            "",
            quote(response["reason_for_top1"]),
        ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifest.json")
    parser.add_argument("--traces", type=Path, default=ROOT / "results" / "traces.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "case_walkthroughs.md")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    cases = {case["case_key"]: case for case in manifest["cases"]}
    rows = index_jsonl(args.traces, lambda row: (row["case_key"], row["N"]), present_only=True)
    all_expected = {(key, size) for key in cases for size in SIZES}
    if set(rows) - all_expected:
        raise ValueError("Scale traces contain unexpected present-gold evaluations")
    missing = len(all_expected - set(rows))
    if len(manifest["cases"]) != 50 or len(cases) != 50 or missing:
        raise ValueError(f"Expected five results per case and 50 cases, got {len(cases)} cases and {missing} missing present-gold traces")
    baseline = index_jsonl(BASELINE, lambda row: row["key"])
    traces = {key: {size: rows[key, size] for size in SIZES} for key in cases}
    for key, case in cases.items():
        if str(case["gold_id"]) != str(baseline[key]["gold_id"]):
            raise ValueError(f"Gold label differs from the baseline for {key}")
        if any(str(row["gold_id"]) != str(case["gold_id"]) for row in traces[key].values()):
            raise ValueError(f"Gold label differs from the scale traces for {key}")

    groups, totals, supplement = select_cases(cases.values(), traces, baseline)
    sections = [
        "# Eedi 目录规模实测案例",
        "",
        f"共核对 {len(rows)}/{len(all_expected)} 条含金标运行轨迹，覆盖 {len(cases)} 个错项。",
        "案例要求五档输出均通过结构核验，每个错项只展示一次。短目录命中要求金标排第 1 且模型确认匹配。",
        "四层漏斗采用首轮 L2 Top-64、首轮 L3 Top-15 和终态 L4 的排名。模型推演和理由保留原文。",
    ]
    for index, group in enumerate(groups):
        sections.extend([
            "",
            f"## {LABELS[index]}",
            "",
            f"满足条件的错项共 {totals[index]} 个。按 {QUOTAS[index]} 条配额选取 {len(group)} 条。",
        ])
        if len(group) < QUOTAS[index]:
            sections.append("该类在本次轨迹中的可选样本或可独立展示样本不足。")
        for key in group:
            sections.extend(["", case_section(cases[key], traces[key], baseline[key], manifest["catalog"])])
    if supplement:
        sections.extend(["", "## 补充案例", "", f"另外展示 {len(supplement)} 条五档输出齐全的同批样本，供对照审阅。"])
        for key in supplement:
            sections.extend(["", case_section(cases[key], traces[key], baseline[key], manifest["catalog"])])
    sections.append("")
    args.output.write_text("\n".join(sections), encoding="utf-8")
    print(f"Reviewed {len(rows)} present-gold traces, exported {[len(group) for group in groups]} + {len(supplement)} cases")


if __name__ == "__main__":
    main()
