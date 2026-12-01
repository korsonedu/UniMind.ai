"""Read-only audit for the prepared Eedi scale curve and recorded responses.

Use the original /usr/bin/python3 (3.9.6, NumPy 1.26.4/OpenBLAS) for exact
float32 catalog ordering. NumPy 2.4.5 with Accelerate ties two near-equal
cosine pairs, changing ten internal positions in five pools. The five tested
prefix candidate sets agree across both runtimes. Use the saved manifest for
the experiment's original order.
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import combinations
import json
import math
from pathlib import Path
import random
import sys

import numpy as np


HERE = Path(__file__).resolve().parent
BASELINE = HERE.parent / "misconception-v2"
RESULTS = HERE / "results"
CHECKPOINTS = HERE / "checkpoints"
SIZES = (20, 50, 100, 300, 600)
BASELINE_TREE_SHA256 = "adb47c5b3f5508cb8285c26ef95c1dc2b97d6d1cc1c00ff95b919924fad32389"

sys.dont_write_bytecode = True
sys.path.insert(0, str(BASELINE))
from datasets import DEFAULT_EEDI_SOURCE, SEED, _read_tables, load_eedi


def require(condition, description):
    if not condition:
        raise ValueError(description)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def json_rows(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def digest(value):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(data).hexdigest()


def close(observed, expected):
    return math.isclose(observed, expected, rel_tol=1e-12, abs_tol=1e-12)


def baseline_files():
    root = BASELINE / "results"
    lines = []
    for path in (entry for entry in root.rglob("*") if entry.is_file()):
        relative = path.relative_to(HERE.parent)
        lines.append(f"{sha256(path.read_bytes()).hexdigest()}  {relative}\n")
    tree = sha256("".join(sorted(lines)).encode("utf-8")).hexdigest()
    require(tree == BASELINE_TREE_SHA256, f"Baseline result files changed (tree SHA-256 {tree})")


def training_membership(source):
    questions = _read_tables(source)["train.csv"]
    ordered = sorted(
        questions, key=lambda row: sha256(f"{SEED}:{int(row['QuestionId'])}".encode()).digest()
    )
    training = ordered[len(questions) // 5:]
    require(len(training) == 1496, "Unexpected non-holdout count")
    subjects = defaultdict(set)
    constructs = defaultdict(set)
    for row in training:
        labels = {
            int(raw.removesuffix(".0")) for letter in "ABCD"
            if (raw := row[f"Misconception{letter}Id"].strip())
        }
        subject = row["SubjectName"]
        subjects[subject].update(labels)
        constructs[subject, row["ConstructName"]].update(labels)
    return subjects, constructs


def vector_matrix(catalog):
    entries = [(str(candidate_id), description) for candidate_id, description in catalog.items()]
    model = "Qwen/Qwen3-Embedding-8B"
    cache_key = digest([1, model, 32, digest(entries)])
    cached = BASELINE / "results" / "cache" / f"catalog-{cache_key}"
    blocks = []
    for start in range(0, len(entries), 32):
        with np.load(cached / f"{start:05d}.npz", allow_pickle=False) as batch:
            expected_hash = digest(entries[start:start + 32])
            require(json.loads(batch["metadata"].item())["content_sha256"] == expected_hash,
                    f"Catalog batch {start} differs from the official descriptions")
            blocks.append(batch["vectors"])
    return np.concatenate(blocks)


def verify_manifest(source):
    manifest = read_json(HERE / "manifest.json")
    cases = manifest["cases"]
    metadata = manifest["metadata"]
    entries, holdout, dev = load_eedi(source)
    require(len(holdout) == 887, "Expected 887 official holdout cases")
    require(len(cases) == 50, "Expected 50 experimental cases")
    require([case["case_key"] for case in cases] == [case.key for case in dev[:50]],
            "Cases differ from the first 50 eligible options in seeded question order")
    require(manifest["catalog"] == {entry.id: entry.text for entry in entries}, "Catalog differs")
    catalog = {int(entry.id): entry.text for entry in entries}
    baseline = {row["key"]: row for row in json_rows(BASELINE / "results" / "traces.jsonl")}
    require(set(baseline) == {case.key for case in holdout}, "Baseline and holdout keys differ")
    subjects, constructs = training_membership(source)

    vectors = vector_matrix(catalog)
    questions = {}
    for original in dev[:50]:
        item = original.item
        questions[original.question_id] = "\n".join([
            f"Subject: {item.subject}", f"Construct: {item.construct}", f"Question: {item.question}",
            *(f"{choice}. {item.options[choice]}" for choice in "ABCD"),
        ])
    query_hash = digest(["Qwen/Qwen3-Embedding-8B", list(questions.items())])
    require(metadata["query_embeddings"]["content_sha256"] == query_hash, "Query hash differs")
    with np.load(CHECKPOINTS / f"query-embeddings-{query_hash}.npz", allow_pickle=False) as cached:
        query_metadata = json.loads(cached["metadata"].item())
        query_vectors = cached["vectors"]
    require(query_metadata["model"] == "Qwen/Qwen3-Embedding-8B", "Unexpected query model")
    require(vectors.shape[0] == 2587 and query_vectors.shape == (19, vectors.shape[1]),
            "Expected cached vectors for 2,587 descriptions and 19 unique question queries")
    vectors = vectors / np.linalg.norm(vectors, axis=1)[:, None]
    queries = query_vectors / np.linalg.norm(query_vectors, axis=1)[:, None]
    cosine = {qid: vectors @ vector for qid, vector in zip(questions, queries)}

    counts = Counter()
    natural_ranks = []
    for sample, original in zip(cases, dev[:50]):
        label = sample["case_key"]
        gold = int(original.gold_id)
        item = original.item
        expected_fields = {
            "question_id": original.question_id, "subject": item.subject, "construct": item.construct,
            "question": item.question, "options": item.options, "correct": item.correct_answer,
            "wrong": item.student_answer, "gold_id": gold,
        }
        require(all(sample[key] == value for key, value in expected_fields.items()),
                f"Manifest fields differ from official data for {label}")
        baseline_row = baseline[label]
        require(int(baseline_row["gold_id"]) == gold and
                sample["baseline_gold_ranks"] == baseline_row["gold_ranks"],
                f"Historical gold or ranks differ for {label}")
        subject_ids = subjects[item.subject]
        construct_ids = constructs[item.subject, item.construct]
        scores = dict(zip(catalog, cosine[original.question_id]))

        def difficulty(mid):
            topic_tier = 0 if mid in construct_ids else 1 if mid in subject_ids else 2
            return (topic_tier, -scores[mid], mid)

        natural_pool = sorted(catalog, key=difficulty)
        natural_ranks.append(natural_pool.index(gold) + 1)
        expected_pool = [gold] + [mid for mid in natural_pool if mid != gold][:599]
        require(sample["base_pool"] == expected_pool,
                f"Candidate pool ordering or membership differs for {label} "
                f"under {sys.executable} with NumPy {np.__version__}. "
                "Use the original /usr/bin/python3 with NumPy 1.26.4/OpenBLAS to reproduce float32 ties.")
        counts.update(
            "same_construct" if mid in construct_ids else
            "same_subject_other_construct" if mid in subject_ids else "semantic_fill"
            for mid in expected_pool[1:]
        )
        counts["gold"] += 1
    require(dict(counts) == metadata["pool_source_counts"], "Pool source counts differ")
    pairs = [
        (left["case_key"], right["case_key"])
        for left, right in combinations(cases, 2)
        if left["question_id"] == right["question_id"] and left["gold_id"] != right["gold_id"]
    ]
    require(len(pairs) == metadata["different_gold_pairs"] == 38, "Unexpected pair count")
    require(len(questions) == metadata["sample_questions"] == 19, "Unexpected sample question count")
    natural_hits = [sum(rank <= size for rank in natural_ranks) for size in SIZES]
    absent_subset_hits = sum(rank <= 50 for rank in natural_ranks[:15])
    require(natural_hits == [31, 38, 43, 46, 48] and absent_subset_hits == 14,
            f"Natural label coverage changed: {dict(zip(SIZES, natural_hits))}; N=50 subset {absent_subset_hits}/15")
    print(f"Natural label coverage/50: {dict(zip(SIZES, natural_hits))}; N=50 subset {absent_subset_hits}/15.")
    return cases, catalog, baseline, pairs


def score(rankings, gold, pairs):
    counts = {}
    ranks = {
        key: ids.index(gold[key]) + 1 if gold[key] in ids else None
        for key, ids in rankings.items()
    }
    for cutoff in (1, 5, 25):
        counts[f"recall_at_{cutoff}"] = sum(
            rank is not None and rank <= cutoff for rank in ranks.values()
        )
    reciprocal_sum = math.fsum(
        1 / rank for rank in ranks.values() if rank is not None and rank <= 25
    )
    top = {key: ids[0] if ids else None for key, ids in rankings.items()}
    counts["same_top1"] = sum(top[a] is not None and top[a] == top[b] for a, b in pairs)
    counts["both_correct_at_1"] = sum(ranks[a] == ranks[b] == 1 for a, b in pairs)
    return len(ranks), counts, reciprocal_sum / len(ranks) if ranks else None


def verify_rate(metric, count, denominator, label):
    require(metric["count"] == count and metric["denominator"] == denominator,
            f"{label} counts differ")
    if denominator:
        require(close(metric["rate"], count / denominator), f"{label} rate differs")
    else:
        require(metric["rate"] is None, f"{label} should be missing when denominator is zero")


def verify_scores(observed, rankings, gold, pairs, label):
    denominator, counts, map25 = score(rankings, gold, pairs)
    for key in ("recall_at_1", "recall_at_5", "recall_at_25"):
        if key in observed:
            verify_rate(observed[key], counts[key], denominator, f"{label} {key}")
    if denominator:
        require(close(observed["map_at_25"], map25), f"{label} MAP@25 differs")
    else:
        require(observed["map_at_25"] is None, f"{label} empty MAP@25 should be missing")
    if pairs:
        for key in ("same_top1", "both_correct_at_1"):
            verify_rate(observed["different_gold_pairs"][key], counts[key], len(pairs), f"{label} {key}")


def verify_direct_statistics(observed, rows, label):
    reliability = observed["reliability"]
    for field in ("json_valid", "schema_valid"):
        verify_rate(reliability[field], sum(row[field] is True for row in rows), len(rows),
                    f"{label} {field}")
    for value in (True, False):
        field = f"catalog_match_{str(value).lower()}"
        verify_rate(reliability[field], sum(row["catalog_match"] is value for row in rows),
                    len(rows), f"{label} {field}")
    counts = {
        "returns_truncated": sum(row["truncated"] for row in rows),
        "out_of_range_indices": sum(row["out_of_range_count"] for row in rows),
        "responses_with_out_of_range_indices": sum(row["out_of_range_count"] > 0 for row in rows),
        "duplicate_indices": sum(row["duplicate_count"] for row in rows),
    }
    require(all(reliability[field] == count for field, count in counts.items()),
            f"{label} reliability counts differ")

    def verify_average(metric, numbers, name):
        present = [number for number in numbers if number is not None]
        require(metric["observed"] == len(present) and metric["denominator"] == len(numbers),
                f"{label} {name} sample count differs")
        if present:
            require(close(metric["mean"], math.fsum(present) / len(present)) and
                    close(metric["total"], math.fsum(present)), f"{label} {name} mean or total differs")
        else:
            require(metric["mean"] is None and metric["total"] is None,
                    f"{label} {name} should be unavailable")

    fields = {
        "prompt_tokens": ("prompt_tokens",),
        "reasoning_tokens": ("completion_tokens_details", "reasoning_tokens"),
        "completion_tokens": ("completion_tokens",),
        "cached_prompt_tokens": ("prompt_cache_hit_tokens",),
        "uncached_prompt_tokens": ("prompt_cache_miss_tokens",),
        "total_tokens": ("total_tokens",),
    }
    efficiency = observed["efficiency"]
    verify_average(efficiency["seconds"], [row["seconds"] for row in rows], "seconds")
    for field, raw_path in fields.items():
        numbers = []
        for row in rows:
            leaf = row["usage"]
            for key in raw_path:
                leaf = leaf.get(key, {} if key != raw_path[-1] else None)
            numbers.append(leaf)
        verify_average(efficiency["tokens"][field], numbers, field)


def request_plan(cases):
    present = [(case, size, False) for case in cases for size in SIZES]
    absent = [(case, 50, True) for case in cases[:15]]
    return {
        f"{case['case_key']}:{size}:{'absent' if missing else 'present'}": (case, size, missing)
        for case, size, missing in present + absent
    }


def question_text(case):
    return "\n".join([
        f"Subject: {case['subject']}", f"Construct: {case['construct']}",
        f"Question: {case['question']}",
        *(f"{letter}. {case['options'][letter]}" for letter in "ABCD"),
        f"Correct option: {case['correct']}", f"Student's selected wrong option: {case['wrong']}",
    ])


def verify_generation_options(row):
    options = row["request_options"]
    require(row["requested_model"] == "deepseek-v4-flash" and
            options["thinking"] == {"type": "enabled"} and
            options["reasoning_effort"] == "medium" and
            options["response_format"] == {"type": "json_object"} and
            options["max_tokens"] >= 8192, f"Generation settings differ for {row['request_key']}")


def verify_request(row, spec, catalog):
    case, size, missing = spec
    label = row["request_key"]
    require(row["case_key"] == case["case_key"] and row["N"] == size and
            row["absent_gold"] is missing, f"Unexpected request identity {label}")
    require(row["gold_id"] == case["gold_id"] and
            row["question_id"] == case["question_id"], f"Audit fields differ for {label}")
    require(row["case"] == {key: value for key, value in case.items() if key != "base_pool"},
            f"Audit question differs for {label}")

    expected = case["base_pool"][:size + int(missing)]
    gold = case["gold_id"]
    if missing:
        expected.remove(gold)
    seed = f"scale-shuffle:{case['case_key']}:{size}"
    random.Random(int.from_bytes(sha256(seed.encode("utf-8")).digest(), "big")).shuffle(expected)
    require(len(expected) == len(set(expected)) == size, f"Bad candidate list for {label}")
    candidates = [
        {"id": candidate_id, "index": position, "text": catalog[candidate_id]}
        for position, candidate_id in enumerate(expected, 1)
    ]
    require(row["candidates"] == candidates and row["shuffle_seed_text"] == seed,
            f"Candidate prefix, absent replacement or shuffle differs for {label}")
    position = expected.index(gold) + 1 if gold in expected else None
    boundaries = (size // 3, (2 * size) // 3)
    gold_bin = None if position is None else (
        "front" if position <= boundaries[0] else "middle" if position <= boundaries[1] else "back"
    )
    require((row["gold_pos"], row["gold_bin"]) == (position, gold_bin),
            f"Gold position or bin differs for {label}")

    messages = row["messages"]
    require([message["role"] for message in messages] == ["system", "user"],
            f"Unexpected message roles for {label}")
    list_text = "\n".join(f"[{item['index']}] {item['text']}" for item in candidates)
    expected_input = question_text(case) + f"\n\nMisconception catalog, {size} entries:\n" + list_text
    require(messages[-1]["content"] == expected_input,
            f"Prompt differs from official inputs and shuffled indexed descriptions for {label}")
    verify_generation_options(row)


def verify_response(row, smoke):
    label = row["request_key"]
    require(row["seconds"] >= 0, f"Invalid response timing for {label}")
    if row["status"] == "ok":
        raw = row["raw_response"]
        choice = raw["choices"][0]
        raw_content = choice["message"].get("content") or ""
        require(row["raw_content"] == raw_content and
                row["finish_reason"] == choice["finish_reason"] and
                row["truncated"] is (choice["finish_reason"] == "length"),
                f"Response content or termination differs for {label}")
        usage = raw["usage"]
        prompt, completion = usage["prompt_tokens"], usage["completion_tokens"]
        reasoning = usage["completion_tokens_details"]["reasoning_tokens"]
        hit, miss = usage["prompt_cache_hit_tokens"], usage["prompt_cache_miss_tokens"]
        require(row["usage"] == usage and row["usage_valid"] and
                0 <= reasoning <= completion and miss + hit == prompt and
                prompt + completion == usage["total_tokens"],
                f"Unexpected usage or token accounting for {label}")
    if row["response"] is not None:
        require(row["response"] == json.loads(row["raw_content"]) and row["json_valid"],
                f"Parsed response differs for {label}")
    else:
        require(not row["json_valid"], f"Invalid JSON was marked valid for {label}")
    response = row["response"] or {}
    fields = {"ranked_indices", "catalog_match", "confidence", "error_derivation", "error_operation",
              "reason_for_top1"}
    ranks = response.get("ranked_indices")
    match = response.get("catalog_match")
    confidence = response.get("confidence")
    expected_match = match if type(match) is bool else None
    expected_confidence = confidence if confidence in ("high", "medium", "low") else None
    require(row["catalog_match"] is expected_match and row["confidence"] == expected_confidence,
            f"Match or confidence mapping differs for {label}")
    schema_ok = (
        response.keys() == fields and expected_match is not None and expected_confidence is not None
        and isinstance(ranks, list) and 5 <= len(ranks) <= min(25, row["N"])
        and all(isinstance(response[key], str) and response[key].strip()
                for key in ("error_derivation", "error_operation", "reason_for_top1"))
    )
    indices = ranks
    if not isinstance(indices, list):
        indices = []
    valid_indices = [index for index in indices if type(index) is int and 1 <= index <= row["N"]]
    unique_indices = list(dict.fromkeys(valid_indices))
    require(row["schema_valid"] is bool(schema_ok and len(unique_indices) == len(indices)),
            f"Schema validity disagrees with the six requested fields for {label}")
    require(row["duplicate_count"] == len(valid_indices) - len(unique_indices),
            f"Duplicate index count differs for {label}")
    require(row["out_of_range_count"] == sum(
        type(index) is int and not 1 <= index <= row["N"] for index in indices),
        f"Out-of-range index count differs for {label}")
    rankings = [row["candidates"][index - 1]["id"] for index in unique_indices[:25]]
    require(row["ranked_ids"] == rankings, f"Rank mapping differs for {label}")
    if smoke:
        require(row["schema_valid"] and row["finish_reason"] == "stop" and
                row["status"] == "ok" and not row["errors"],
                f"Smoke response failed the task gate for {label}")
    return rankings


def verify_journal(plan, smoke_only, checkpoint=CHECKPOINTS / "traces.jsonl", gate_count=15, limit=10):
    smoke_keys = set(list(plan)[:gate_count])
    keys, pending, settled = set(plan), set(), {}
    completed_smoke = set()
    rate_limits = Counter()
    with checkpoint.open(encoding="utf-8") as stream:
        header = json.loads(next(stream))
        require(header["event"] == "manifest", "Journal is missing manifest")
        for line in stream:
            event = json.loads(line)
            kind, key = event["event"], event["request_key"]
            require(key in keys, f"Journal contains unknown request {key}")
            if kind == "started":
                require(key not in pending and key not in settled, f"Request repeated for {key}")
                require(key in smoke_keys or completed_smoke == smoke_keys,
                        f"Full request {key} started before all clean smoke responses")
                pending.add(key)
                require(len(pending) <= limit, f"Journal exceeded the requested {limit} workers")
                continue
            require(key in pending, f"Journal has no corresponding start for {key}")
            pending.remove(key)
            if kind == "rate_limited":
                require(event["metadata"]["status_code"] == 429, f"Retry without a 429 for {key}")
                rate_limits[key] += 1
                continue
            require(kind == "result", f"Unknown journal event {kind}")
            trace = event["trace"]
            require(trace["request_key"] == key and len(trace["rate_limits"]) <= rate_limits[key],
                    f"Journal result or transport-retry count differs for {key}")
            settled[key] = trace
            if key in smoke_keys:
                verify_response(trace, smoke=(gate_count == 15))
                require(trace["status"] == "ok", "The first request must finish before concurrent requests")
                completed_smoke.add(key)
            if smoke_only and completed_smoke == smoke_keys:
                return {key: settled[key] for key in plan if key in smoke_keys}
    require(not pending and keys == set(settled),
            f"Journal incomplete ({len(settled)} settled, {len(pending)} pending)")
    return settled


def verify_traces(cases, catalog, baseline, pairs, smoke_only):
    plan = request_plan(cases)
    journal = verify_journal(plan, smoke_only)
    smoke_keys = set(list(plan)[:15])
    if smoke_only:
        traces = list(journal.values())
    else:
        traces = json_rows(RESULTS / "traces.jsonl")
        require(len(traces) == 265 and [row["request_key"] for row in traces] == list(plan),
                "Expected 265 unique final traces in task order")
        require(all(journal[row["request_key"]] == row for row in traces),
                "Final traces differ from checkpoint results")
    systems = set()
    present = defaultdict(dict)
    bins = defaultdict(lambda: defaultdict(dict))
    rejected, accepted, absent_rows = [], [], []
    by_size = defaultdict(list)
    for row in traces:
        key = row["request_key"]
        verify_request(row, plan[key], catalog)
        systems.add(row["messages"][0]["content"])
        rankings = verify_response(row, smoke=key in smoke_keys)
        if not row["absent_gold"]:
            sample, size = row["case_key"], row["N"]
            present[size][sample] = rankings
            bins[size][row["gold_bin"]][sample] = rankings
            by_size[size].append(row)
        else:
            absent_rows.append(row)
            if row["catalog_match"] is False:
                rejected.append(row)
            elif row["catalog_match"] is True:
                accepted.append(row)
    require(len(systems) == 1, "System prompt changed between calls or conditions")
    if smoke_only:
        return

    summary = read_json(RESULTS / "summary.json")
    gold = {sample["case_key"]: sample["gold_id"] for sample in cases}
    four_layers = {key: list(map(int, baseline[key]["result"]["ranked_ids"])) for key in gold}
    verify_scores(summary["baseline"]["scores"], four_layers, gold, pairs, "Four-layer baseline")
    for size in SIZES:
        observed_scale = summary["scale"][str(size)]
        verify_scores(observed_scale["scores"], present[size], gold, pairs, f"N={size}")
        verify_direct_statistics(observed_scale, by_size[size], f"N={size}")
        for position in ("front", "middle", "back"):
            observed = summary["lost_in_middle"][str(size)][position]
            rankings = bins[size][position]
            require(observed["cases"] == len(rankings), f"N={size}, {position}: bin count differs")
            verify_scores(observed, rankings, gold, (), f"N={size}, {position}")
    absent = summary["absent_gold"]
    verify_rate(absent["correct_rejection"], len(rejected), 15, "Absent-gold correct rejection")
    verify_rate(absent["false_acceptance"], len(accepted), 15, "Absent-gold acceptance")
    verify_direct_statistics(absent, absent_rows, "Absent-gold")
    require(
        {row["case_key"] for row in absent["false_acceptances"]}
        == {row["case_key"] for row in accepted},
        "Absent-gold mistakenly accepted cases differ",
    )
    confidence = Counter(row["confidence"] for row in accepted)
    for level in ("high", "medium", "low"):
        require(absent["false_acceptance_confidence"][level] == confidence[level],
                f"Absent-gold {level} confidence count differs")
    for deliverable in ("report.md", "case_walkthroughs.md"):
        require((RESULTS / deliverable).stat().st_size > 0, f"Missing experiment deliverable {deliverable}")


def verify_full_catalog(cases, catalog, baseline, pairs):
    cases = cases[:20]
    selected = {case["case_key"]: case for case in cases}
    gold = {key: case["gold_id"] for key, case in selected.items()}
    pairs = [(left, right) for left, right in pairs if left in selected and right in selected]
    legacy = json_rows(RESULTS / "traces.jsonl")
    traces = json_rows(RESULTS / "full_catalog_traces.jsonl")
    require([row["case_key"] for row in traces] == list(selected),
            "Expected one full-catalog request for each of the first 20 cases")
    n = len(catalog)
    plan = {f"{case_key}:{n}:present": case for case_key, case in selected.items()}
    require([row["request_key"] for row in traces] == list(plan), "Full-catalog request keys differ")
    journal = verify_journal(
        plan, False, checkpoint=CHECKPOINTS / "full_catalog.traces.jsonl", gate_count=1, limit=3,
    )
    require(all(journal[row["request_key"]] == row for row in traces),
            "Full-catalog result file differs from its checkpoint")

    candidate_ids = sorted(catalog)
    candidates = [
        {"id": candidate_id, "index": index, "text": catalog[candidate_id]}
        for index, candidate_id in enumerate(candidate_ids, 1)
    ]
    header = f"Misconception catalog, {n} entries:\n"
    catalog_text = header + "\n".join(
        f"[{item['index']}] {item['text']}" for item in candidates
    )
    static = catalog_text + "\n\n" + legacy[0]["messages"][0]["content"]
    metadata = {
        "prefix_sha256": sha256(static.encode("utf-8")).hexdigest(),
        "prefix_bytes": len(static.encode("utf-8")),
        "catalog_sha256": sha256(catalog_text.encode("utf-8")).hexdigest(),
        "catalog_bytes": len(catalog_text.encode("utf-8")),
    }
    rankings = {}
    bins = defaultdict(dict)
    for index, row in enumerate(traces):
        key = row["case_key"]
        case = selected[key]
        require(row["N"] == n and row["phase"] == "full_catalog" and row["absent_gold"] is False
                and row["warmup_request"] is (index == 0),
                f"Full-catalog request type differs for {key}")
        require(row["candidates"] == candidates and row["gold_id"] == gold[key],
                f"Official catalog or gold label differs for {key}")
        require(row["question_id"] == case["question_id"] and
                row["case"] == {name: value for name, value in case.items() if name != "base_pool"},
                f"Full-catalog case snapshot differs for {key}")
        position = candidate_ids.index(gold[key]) + 1
        gold_bin = ("front", "middle", "back")[(position * 3 > n) + (position * 3 > 2*n)]
        require(row["gold_pos"] == position and row["gold_bin"] == gold_bin,
                f"Full-catalog gold position differs for {key}")
        require(all(row[field] == value for field, value in metadata.items()),
                f"Full-catalog prefix fingerprint or byte count differs for {key}")
        require(row["messages"] == [{"role": "system", "content": static},
                                    {"role": "user", "content": question_text(case)}],
                f"Full-catalog prompt differs from the common prefix followed by the case for {key}")
        verify_generation_options(row)
        require(row["request_options"] == legacy[0]["request_options"] and
                row["raw_response"]["model"] == legacy[0]["raw_response"]["model"],
                f"Provider model or generation settings changed for {key}")
        rankings[key] = verify_response(row, smoke=False)
        bins[gold_bin][key] = rankings[key]

    summary = read_json(RESULTS / "full_catalog_summary.json")
    original = {key: [int(entry) for entry in baseline[key]["result"]["ranked_ids"]] for key in selected}
    verify_scores(summary["baseline"]["scores"], original, gold, pairs, "20-case four-layer baseline")
    for size in SIZES:
        short = {row["case_key"]: row["ranked_ids"] for row in legacy
                 if row["case_key"] in selected and row["N"] == size and row["absent_gold"] is False}
        require(short.keys() == selected.keys(), f"N={size} comparison uses different samples")
        verify_scores(summary["scale"][str(size)]["scores"], short, gold, pairs, f"20-case N={size}")
    verify_scores(summary["scale"][str(n)]["scores"], rankings, gold, pairs, "20-case full catalog")
    verify_direct_statistics(summary["scale"][str(n)], traces, "20-case full catalog")
    for gold_bin in ("front", "middle", "back"):
        observed = summary["lost_in_middle"][str(n)][gold_bin]
        require(observed["cases"] == len(bins[gold_bin]), f"Full-catalog {gold_bin} uses different samples")
        verify_scores(observed, bins[gold_bin], gold, (), f"Full-catalog {gold_bin}")

    observed = summary["full_catalog"]
    require(all(observed[field] == value for field, value in metadata.items()),
            "Summary prefix fingerprint or byte count differs")
    for group, rows in [(observed, traces), (observed["first"], traces[:1]),
                        (observed["warm"], traces[1:])]:
        verify_cache(group["cache"], rows)
        require(group["cases"] == len(rows) and
                close(group["efficiency"]["seconds"]["mean"],
                      math.fsum(row["seconds"] for row in rows) / len(rows)),
                "Full-catalog request-group latency or call count differs")
    main_summary = read_json(RESULTS / "summary.json")
    require(main_summary["full_catalog_20"] == summary, "Full-catalog annex in the main summary differs")
    warm_cache = [row["usage"]["prompt_cache_hit_tokens"] for row in traces[1:]]
    print(f"Full catalog prefix: {metadata['prefix_sha256']}. Responses 20. "
          f"Warm responses with cache hits: {sum(hit > 0 for hit in warm_cache)}/19.")


def verify_cache(observed, rows):
    hits = [row["usage"]["prompt_cache_hit_tokens"] for row in rows]
    totals = [row["usage"]["prompt_tokens"] for row in rows]
    require(close(observed["weighted_hit_rate"], sum(hits) / sum(totals)) and
            close(observed["mean_request_hit_rate"],
                  math.fsum(hit / total for hit, total in zip(hits, totals)) / len(rows)) and
            observed["cache_hit_tokens"] == sum(hits) and observed["prompt_tokens"] == sum(totals) and
            close(observed["mean_cache_hit_tokens"], sum(hits) / len(rows)),
            "Full-catalog cache hit rates differ from provider usage")


def billing_totals():
    china_time = timezone(timedelta(hours=8))
    billed_ids = set()
    journals = sorted(CHECKPOINTS.glob("*smoke*.jsonl"))
    active = CHECKPOINTS / "traces.jsonl"
    if active.is_file():
        journals.append(active)
    full_catalog = CHECKPOINTS / "full_catalog.traces.jsonl"
    if full_catalog.is_file():
        journals.append(full_catalog)
    all_usage = Counter()
    all_cost = Decimal(0)
    charges = {}
    for journal in journals:
        usage = Counter()
        times = []
        cost = Decimal(0)
        for event in json_rows(journal):
            if event["event"] != "result" or event["trace"]["status"] != "ok":
                continue
            row = event["trace"]
            verify_response(row, smoke=False)
            raw = row["raw_response"]
            require(raw["id"] not in billed_ids, f"DeepSeek response ID repeated in {journal.name}")
            billed_ids.add(raw["id"])
            time = datetime.fromtimestamp(raw["created"], tz=china_time)
            times.append(time)
            units = row["usage"]
            hit, miss, completion = (
                units[name] for name in ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens")
            )
            usage.update({"calls": 1, "cache_hit": hit, "cache_miss": miss, "completion": completion})
            usage["reasoning"] += units["completion_tokens_details"]["reasoning_tokens"]
            weekday_peak = time.weekday() < 5 and (9 <= time.hour < 12 or 14 <= time.hour < 18)
            cost += (Decimal("0.02") * hit + miss + 4 * completion) * (2 if weekday_peak else 1) / 1_000_000
        if times:
            charges[journal.name] = {
                **usage, "first_api_timestamp": min(times).isoformat(), "last_api_timestamp": max(times).isoformat(),
                "deepseek_list_price_cny": str(cost),
            }
            all_usage.update(usage)
            all_cost += cost
    print(json.dumps({
        "journals": charges,
        "observed_chat_totals": {**all_usage, "deepseek_list_price_cny": str(all_cost)},
        "pricing_assumption": "Weekday peak hours unless a public holiday.",
        "pricing_source": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("manifest", "smoke", "full", "full-catalog", "billing"))
    parser.add_argument("--source", type=Path, default=DEFAULT_EEDI_SOURCE)
    args = parser.parse_args()
    baseline_files()
    if args.stage == "billing":
        billing_totals()
        return
    cases, catalog, baseline, pairs = verify_manifest(args.source)
    if args.stage == "full-catalog":
        verify_full_catalog(cases, catalog, baseline, pairs)
    elif args.stage != "manifest":
        verify_traces(cases, catalog, baseline, pairs, args.stage == "smoke")
    print(f"Audit passed for {args.stage}.")


if __name__ == "__main__":
    main()
