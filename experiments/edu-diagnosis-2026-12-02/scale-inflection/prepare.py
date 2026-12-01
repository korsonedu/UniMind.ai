"""Prepare the fixed Eedi scale-curve cases from existing benchmark assets."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from itertools import combinations
import json
from pathlib import Path
import sys

import numpy as np


HERE = Path(__file__).resolve().parent
BASELINE = HERE.parent / "misconception-v2"
sys.dont_write_bytecode = True
sys.path.insert(0, str(BASELINE))

from datasets import CHOICES, DEFAULT_EEDI_SOURCE, _read_tables, _sort_key, load_eedi
from provider import Provider
from retrieval import EMBEDDING_MODEL, _BATCH_SIZE, _digest, _normalized, _write_batch

DEFAULT_ENV = HERE.parents[2] / "UniMind.ai" / "backend" / ".env"
POOL_SIZE = 600
SAMPLE_SIZE = 50


def select_cases(holdout):
    groups = defaultdict(list)
    for case in holdout:
        groups[int(case.question_id)].append(case)
    selected = []
    for question_id in sorted(groups, key=_sort_key):
        group = groups[question_id]
        if len({case.gold_id for case in group}) >= 2:
            selected.extend(group)
        if len(selected) >= SAMPLE_SIZE:
            return selected[:SAMPLE_SIZE]
    raise ValueError("Fixed holdout does not contain 50 eligible distractors")


def training_topics(source, holdout, catalog_ids):
    tables = _read_tables(source)
    held_out = {int(case.question_id) for case in holdout}
    train = [row for row in tables["train.csv"] if int(row["QuestionId"]) not in held_out]
    if len(train) != 1496:
        raise ValueError(f"Expected 1,496 non-holdout questions, found {len(train)}")
    subjects = defaultdict(set)
    constructs = defaultdict(set)
    for row in train:
        subject = row["SubjectName"]
        construct = row["ConstructName"]
        for choice in CHOICES:
            gold = row[f"Misconception{choice}Id"].strip()
            if gold:
                misconception_id = int(gold.removesuffix(".0"))
                if misconception_id not in catalog_ids:
                    raise ValueError(f"Training misconception is outside the catalog: {gold}")
                subjects[subject].add(misconception_id)
                constructs[subject, construct].add(misconception_id)
    return subjects, constructs


def catalog_vectors(catalog):
    entries = [(entry.id, entry.text) for entry in catalog]
    catalog_hash = _digest(entries)
    cache_key = _digest([1, EMBEDDING_MODEL, _BATCH_SIZE, catalog_hash])
    cache = BASELINE / "results" / "cache" / f"catalog-{cache_key}"
    matrices = []
    for start in range(0, len(entries), _BATCH_SIZE):
        block = entries[start:start + _BATCH_SIZE]
        path = cache / f"{start:05d}.npz"
        with np.load(path, allow_pickle=False) as cached:
            metadata = json.loads(cached["metadata"].item())
            if metadata["content_sha256"] != _digest(block):
                raise ValueError(f"Catalog cache content SHA-256 mismatch at {path}")
            matrices.append(_normalized(cached["vectors"], len(block)))
    return np.concatenate(matrices, axis=0), {"cache_key": cache_key, "catalog_sha256": catalog_hash}


def query_text(item):
    return "\n".join([
        f"Subject: {item.subject}",
        f"Construct: {item.construct}",
        f"Question: {item.question}",
        *(f"{choice}. {item.options[choice]}" for choice in CHOICES),
    ])


def query_vectors(cases, env, dimensions):
    questions = {case.question_id: query_text(case.item) for case in cases}
    ids = list(questions)
    inputs = list(questions.values())
    content_hash = _digest([EMBEDDING_MODEL, list(questions.items())])
    checkpoint_dir = HERE / "checkpoints"
    checkpoint_dir.mkdir(exist_ok=True)
    checkpoint = checkpoint_dir / f"query-embeddings-{content_hash}.npz"
    if checkpoint.is_file():
        with np.load(checkpoint, allow_pickle=False) as cached:
            metadata = json.loads(cached["metadata"].item())
            if metadata["content_sha256"] != content_hash:
                raise ValueError(f"Query cache content SHA-256 mismatch at {checkpoint}")
            vectors = _normalized(cached["vectors"], len(inputs))
    else:
        encoded, provider_meta = Provider(env).embed(inputs)
        vectors = _normalized(encoded, len(inputs))
        metadata = {"content_sha256": content_hash, **provider_meta}
        if vectors.shape[1] != dimensions:
            raise ValueError("Query and catalog embeddings have different dimensions")
        _write_batch(checkpoint, np.asarray(encoded, dtype=np.float32), metadata)
    if vectors.shape[1] != dimensions:
        raise ValueError("Query and catalog embeddings have different dimensions")
    return dict(zip(ids, vectors)), metadata


def baseline_coverage(cases, holdout):
    traces_path = BASELINE / "results" / "traces.jsonl"
    holdout_ids = {case.key: case.gold_id for case in holdout}
    gold_ranks = {}
    with traces_path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row["key"]
            if key not in holdout_ids:
                continue
            if key in gold_ranks or holdout_ids[key] != row["gold_id"]:
                raise ValueError(f"Fixed baseline does not match the holdout at {key}")
            gold_ranks[key] = row["gold_ranks"]
    if gold_ranks.keys() != holdout_ids.keys():
        raise ValueError(f"Only {len(gold_ranks)} holdout cases in four-layer traces")
    selected = {case.key: gold_ranks[case.key] for case in cases}
    counts = {
        "l4_r1": sum(rank["l4"] == 1 for rank in selected.values()),
        "l3_top15_l4_not_r1": sum(
            rank["l3"] is not None and rank["l3"] <= 15 and rank["l4"] != 1
            for rank in selected.values()
        ),
        "l2_outside_top64": sum(rank["l2"] is None or rank["l2"] > 64 for rank in selected.values()),
        "l4_rank_2_5": sum(rank["l4"] is not None and 2 <= rank["l4"] <= 5 for rank in selected.values()),
    }
    return selected, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_EEDI_SOURCE)
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV)
    args = parser.parse_args()
    catalog, holdout, dev = load_eedi(args.source)
    cases = select_cases(holdout)
    if [case.key for case in cases] != [case.key for case in dev[:SAMPLE_SIZE]]:
        raise ValueError("Sample order differs from the fixed Eedi question hash order")
    ids = [int(entry.id) for entry in catalog]
    subjects, constructs = training_topics(args.source, holdout, set(ids))
    ranks, counts = baseline_coverage(cases, holdout)
    matrices, catalog_meta = catalog_vectors(catalog)
    vectors, query_meta = query_vectors(cases, args.env, matrices.shape[1])
    ranked_ids = {
        question_id: [ids[index] for index in np.argsort(-(matrices @ vector), kind="stable")]
        for question_id, vector in vectors.items()
    }
    prepared_cases = []
    pool_sources = Counter()
    for case in cases:
        item = case.item
        gold_id = int(case.gold_id)
        near_ids = ranked_ids[case.question_id]
        same_subject = subjects[item.subject]
        same_construct = constructs[item.subject, item.construct]
        other_constructs = same_subject - same_construct
        construct_ids = [mid for mid in near_ids if mid != gold_id and mid in same_construct]
        subject_ids = [mid for mid in near_ids if mid != gold_id and mid in other_constructs]
        semantic_ids = [mid for mid in near_ids if mid != gold_id and mid not in same_subject]
        base_pool = ([gold_id] + construct_ids + subject_ids + semantic_ids)[:POOL_SIZE]
        if len(base_pool) != POOL_SIZE or len(set(base_pool)) != POOL_SIZE:
            raise ValueError(f"Bad candidate pool for {case.key}")
        pool_sources.update({
            "gold": 1,
            "same_construct": sum(mid in same_construct for mid in base_pool[1:]),
            "same_subject_other_construct": sum(mid in other_constructs for mid in base_pool[1:]),
            "semantic_fill": sum(mid not in same_subject for mid in base_pool[1:]),
        })
        prepared_cases.append({
            "case_key": case.key,
            "question_id": case.question_id,
            "subject": item.subject,
            "construct": item.construct,
            "question": item.question,
            "options": item.options,
            "correct": item.correct_answer,
            "wrong": item.student_answer,
            "gold_id": gold_id,
            "base_pool": base_pool,
            "baseline_gold_ranks": ranks[case.key],
        })
    groups = defaultdict(list)
    for case in cases:
        groups[case.question_id].append(case.gold_id)
    metadata = {
        "holdout_cases": len(holdout),
        "non_holdout_questions": 1496,
        "sample_cases": len(cases),
        "sample_questions": len(groups),
        "different_gold_pairs": sum(a != b for group in groups.values() for a, b in combinations(group, 2)),
        "baseline_coverage": counts,
        "pool_source_counts": dict(pool_sources),
        "catalog_embeddings": {"model": EMBEDDING_MODEL, "cached_entries": len(ids), **catalog_meta},
        "query_embeddings": {"unique_questions": len(vectors), **query_meta},
    }
    manifest = {
        "cases": prepared_cases,
        "catalog": {entry.id: entry.text for entry in catalog},
        "metadata": metadata,
    }
    destination = HERE / "manifest.json"
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    temporary.replace(destination)
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
