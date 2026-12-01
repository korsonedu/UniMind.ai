"""Publish an offline snapshot from the real Eedi checkpoint journals."""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from itertools import combinations
from math import fsum
from pathlib import Path


PROJECT = Path(__file__).resolve().parent


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def read_lines(path):
    with path.open('rb') as stream:
        return [json.loads(line) for line in stream if line.endswith(b'\n')]


def dump(value, *, indent=None):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent)


def matched_baselines(path, rows):
    recorded = {row['key']: row for row in read_lines(path)}
    groups = defaultdict(list)
    for row in rows:
        previous = recorded[row['key']]
        if (previous['qid'], previous['gold']) != (row['question_id'], row['gold_id']):
            raise ValueError(f"Baseline gold or question differs for {row['key']}")
        groups[row['question_id']].append(previous)
    pairs = [
        (left, right) for group in groups.values()
        for left, right in combinations(group, 2) if left['gold'] != right['gold']
    ]

    def fraction(count, denominator):
        return {'count': count, 'denominator': denominator, 'rate': count / denominator if denominator else None}

    metrics = {}
    for name in ('r6_bm25', 'rrf_union_top64'):
        ranks = []
        for row in rows:
            ranking = recorded[row['key']]['ranking'][name][:64]
            gold = row['gold_id']
            ranks.append(ranking.index(gold) + 1 if gold in ranking else None)
        both = same = 0
        for left, right in pairs:
            a, b = left['ranking'][name][0], right['ranking'][name][0]
            both += a == left['gold'] and b == right['gold']
            same += a == b
        metrics[name] = {
            'map_at_25': fsum(1 / rank for rank in ranks if rank and rank <= 25) / len(rows),
            **{f'recall_at_{k}': fraction(sum(r is not None and r <= k for r in ranks), len(rows)) for k in (1, 5, 25, 64)},
            'different_gold_pairs': {'both_correct_at_1': fraction(both, len(pairs)), 'same_top1': fraction(same, len(pairs))},
        }
    return {'source': str(path), 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'options': len(rows), 'different_gold_pairs': len(pairs), **metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=PROJECT)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--eedi-source', type=Path)
    args = parser.parse_args()
    project = args.project.resolve()
    output = args.output.resolve()
    sys.path.insert(0, str(project))
    from datasets import DATASET_SHA256, SEED, load_eedi
    from reporting import build_summary, write_bad_cases

    results = project / 'results'
    checkpoint = results / 'checkpoints' / 'eedi'
    traces_path = checkpoint / 'traces.jsonl'
    errors_path = checkpoint / 'errors.jsonl'
    dev_summary_path = results / 'dev' / 'summary.json'
    manifest = read_json(checkpoint / 'manifest.json')
    progress = read_json(results / 'progress.json')
    dev_summary = read_json(dev_summary_path)
    fingerprint = manifest['fingerprint']
    if progress['complete'] or not fingerprint == progress['fingerprint'] == dev_summary['fingerprint']:
        raise ValueError('Expected an incomplete Eedi checkpoint with a matching Dev summary')
    if not dev_summary['complete'] or not dev_summary['dev_gate']['passed']:
        raise ValueError('Expected a completed and passing Dev evaluation')

    catalog, full, dev = load_eedi(args.eedi_source)
    cases_by_key = {case.key: case for case in full}
    groups = defaultdict(list)
    for case in full:
        groups[case.question_id].append(case)
    expected_pairs = sum(left.gold_id != right.gold_id for group in groups.values() for left, right in combinations(group, 2))
    checkpoint_rows = read_lines(traces_path)
    rows_by_key = {row['key']: row for row in checkpoint_rows}
    if progress['expected'] != len(full) or not progress['completed'] == len(checkpoint_rows) == len(rows_by_key):
        raise ValueError('Checkpoint and recorded progress differ')
    for row in checkpoint_rows:
        case = cases_by_key[row['key']]
        if (row['gold_id'], row['option'], row['question_id']) != (case.gold_id, case.option, case.question_id):
            raise ValueError(f'Trace labels differ from fixed input for {case.key}')
    dev_keys = {case.key for case in dev}
    if not dev_keys <= rows_by_key.keys() or dev_summary['coverage']['scored_options'] != len(dev_keys):
        raise ValueError('The checkpoint does not contain the complete Dev subset')
    rows = [rows_by_key[case.key] for case in full if case.key in rows_by_key]
    errors = read_lines(errors_path)
    if any(row['key'] not in cases_by_key for row in errors):
        raise ValueError('A failure log row does not belong to the fixed Eedi holdout')
    providers = [row['error'].get('provider', {}) for row in errors]
    status_counts = Counter(str(provider['status_code']) for provider in providers if 'status_code' in provider)
    if not any(provider.get('status_code') == 402 and provider.get('error_code') == 'insufficient_balance_error' for provider in providers):
        raise ValueError('No provider record confirms the insufficient balance that stopped the run')

    summary = build_summary(
        rows, catalog, expected_rows=len(full), expected_pairs=expected_pairs,
        failed_stage_traces=[row['error'].get('stage_traces', {}) for row in errors],
    )
    coverage = summary['coverage']
    coverage.update(
        expected_questions=len(groups), unscored_options=len(full) - len(rows),
        dev_options_reused=len(dev_keys), scored_options_outside_dev=len(rows) - len(dev_keys),
    )
    error_keys = {row['key'] for row in errors}
    summary.update(
        phase='full_partial', complete=False, report_scope='completed_eedi_checkpoint_rows',
        fingerprint=fingerprint,
        reporting_code_sha256={name: hashlib.sha256((project / name).read_bytes()).hexdigest()
                               for name in ('reporting.py', 'report_partial.py')},
        source={'seed': SEED, 'dataset_sha256': DATASET_SHA256, 'results_root': str(results)},
        stop_reason={
            'provider': 'DeepSeek', 'status_code': 402, 'error_code': 'insufficient_balance_error',
            'description': 'DeepSeek 账户余额不足，评测停在已落盘的错项。',
        },
        comparison_scope='主漏斗与 matched_baselines 按同一批已完成错项计算。完整 887 项的历史基线另存于 baseline_2026_12_01_full_holdout。',
        matched_baselines=matched_baselines(project.parent / 'sota' / 'eedi-encoder' / 'rankings.jsonl', rows),
        reliability_on_scored_options=build_summary(
            rows, catalog, expected_rows=len(full), expected_pairs=expected_pairs,
        )['reliability'],
        initial_smoke_path_from_results_root='../smoke-initial/results/dev/summary.json',
        source_journals={
            'traces_path_from_results_root': traces_path.relative_to(results).as_posix(),
            'errors_path_from_results_root': errors_path.relative_to(results).as_posix(),
            'error_records': len(errors), 'terminal_http_status_counts': dict(sorted(status_counts.items())),
            'options_with_failed_attempts': len(error_keys),
            'options_scored_after_a_failed_attempt': len(error_keys.intersection(rows_by_key)),
        },
        dev={'summary_path_from_results_root': dev_summary_path.relative_to(results).as_posix(), 'summary': dev_summary},
        catalog_cache=read_json(checkpoint / 'catalog_cache.json'),
        chinese_check_path_from_results_root='chinese_check.json',
    )

    output.mkdir(parents=True, exist_ok=True)
    with (output / 'traces.jsonl').open('w', encoding='utf-8') as stream:
        for row in rows:
            stream.write(dump(row) + '\n')
    cases_path = output / 'bad_cases.md'
    write_bad_cases(cases_path, rows, catalog)
    title, report = cases_path.read_text(encoding='utf-8').split('\n\n', 1)
    note = (
        f"从当前已评分的 {len(rows)}/{len(full)} 个错项中抽取，涉及 {coverage['questions']}/{len(groups)} 道题。"
        "DeepSeek 余额不足，完整留出集评测暂停。\n\n"
    )
    cases_path.write_text(title + '\n\n' + note + report, encoding='utf-8')
    (output / 'summary.json').write_text(dump(summary, indent=2) + '\n', encoding='utf-8')
    print(dump({'output': str(output), 'coverage': coverage, 'errors': summary['source_journals']}))


if __name__ == '__main__':
    main()
