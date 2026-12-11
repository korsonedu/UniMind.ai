"""Run frozen micro-lesson cases through the live generator without a business DB."""
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
from pathlib import Path
from statistics import mean
from time import monotonic
from types import SimpleNamespace
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.test.utils import override_settings

from ai_engine import config
from knowledge_builder.micro_lesson_service import (
    VALID_STYLES,
    _LOCK_TIMEOUT,
    _OPERATION,
    _generate_v2_lesson,
)
from knowledge_builder.stage_registry import MAX_STAGES, STAGE_REGISTRY

CASES_PATH = Path(__file__).resolve().parents[2] / 'evals' / 'micro_lesson_golden_cases.json'
REPORT_DIR = Path(__file__).resolve().parents[4] / 'tmp' / 'eval_reports'
MIN_SUCCESS_RATE = 0.95

# Each entry gives the report key, table label, unit and preferred direction.
METRICS = (
    ('stage_count_match_rate', '幕数符合率', '%', 1),
    ('primitive_hit_rate', '原语命中率', '%', 1),
    ('final_success_rate', '最终成功率', '%', 1),
    ('truncation_count', '截断次数', '次', -1),
    ('empty_shell_count', '空壳次数', '次', -1),
    ('first_pass_rate', '单幕首轮原样通过率', '%', 1),
    ('silent_repair_rate', '层 1 静默修复触发率', '%', -1),
    ('stage_retry_rate', '单幕局部重试率', '%', -1),
    ('mean_first_stage_ms', '平均首幕完成耗时', 'ms', -1),
    ('mean_ttft_ms', '平均首幕 TTFT', 'ms', -1),
    ('mean_stage_input_tokens', '平均单幕输入 Token 数', 'tokens', -1),
    ('mean_stage_tokens', '平均单幕输出 Token 数', 'tokens', -1),
    ('prefix_cache_hit_rate', 'DeepSeek Prefix Cache 命中率', '%', 1),
)

_CONTEXT_FIELDS = {
    'subject', 'archetype', 'atom', 'learner_level', 'difficulty_tier', 'difficulty_label',
    'style', 'block_title', 'prerequisite_atoms', 'stage_plan', 'grounding_mode', 'source_excerpts',
}
_ATOM_FIELDS = {'code', 'name', 'goal_statement', 'goal_type', 'key_elements', 'common_misconceptions'}
_EXCERPT_FIELDS = {'source_title', 'locator', 'section_title', 'excerpt'}


def _read_json(path):
    try:
        content = path.read_bytes()
        return json.loads(content), sha256(content).hexdigest()
    except (OSError, ValueError) as exc:
        raise CommandError(f'无法读取 JSON 文件 {path}。{exc}') from exc


def _load_cases(path, tier):
    data, digest = _read_json(path)
    if not isinstance(data, dict) or not isinstance(cases := data.get('cases'), list) or not cases:
        raise CommandError('固定样例应包含非空 cases 数组。')

    seen = set()
    selected = []
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case_id := case.get('id'), str) or not case_id.strip():
            raise CommandError('固定样例缺少有效的 id。')
        if case_id in seen:
            raise CommandError(f'固定样例 id 重复。{case_id}')
        seen.add(case_id)
        if case.get('tier') not in ('smoke', 'full') or type(case.get('atom_id')) is not int or case['atom_id'] < 1:
            raise CommandError(f'样例 {case_id} 的 tier 或 atom_id 无效。')
        _validate_context(case_id, case.get('context'))
        if tier == 'full' or case['tier'] == 'smoke':
            selected.append(case)
    if not selected:
        raise CommandError(f'{tier} 档没有固定样例。')
    return selected, digest


def _validate_context(case_id, context):
    if not isinstance(context, dict) or not _CONTEXT_FIELDS <= context.keys():
        raise CommandError(f'样例 {case_id} 的生成上下文字段不完整。')
    atom = context['atom']
    if not isinstance(atom, dict) or not _ATOM_FIELDS <= atom.keys():
        raise CommandError(f'样例 {case_id} 的 atom 字段不完整。')
    if (
        context['learner_level'] not in ('novice', 'review')
        or context['difficulty_tier'] not in ('L1', 'L2', 'L3')
        or context['style'] not in VALID_STYLES
    ):
        raise CommandError(f'样例 {case_id} 的学习阶段、难度或风格无效。')

    plan = context['stage_plan']
    if (
        not isinstance(plan, list) or not 1 <= len(plan) <= MAX_STAGES
        or any(
            not isinstance(stage, dict)
            or not isinstance(stage.get('kind'), str)
            or stage['kind'] not in STAGE_REGISTRY
            or stage['kind'] == 'custom_sandbox'
            or not isinstance(stage.get('goal'), str)
            or not stage['goal'].strip()
            for stage in plan
        )
    ):
        raise CommandError(f'样例 {case_id} 的 stage_plan 无效。')

    excerpts = context['source_excerpts']
    if (
        not isinstance(excerpts, list) or len(excerpts) > 3
        or any(
            not isinstance(row, dict) or not _EXCERPT_FIELDS <= row.keys()
            or not isinstance(row['excerpt'], str) or not row['excerpt'].strip()
            for row in excerpts
        )
        or context['grounding_mode'] != ('source_excerpts' if excerpts else 'canonical_curriculum')
    ):
        raise CommandError(f'样例 {case_id} 的资料摘录与 grounding_mode 不一致。')


def evaluate_case(case):
    context = case['context']
    atom = SimpleNamespace(pk=case['atom_id'])
    started = monotonic()
    attempts = []
    first_stage_elapsed_ms = None

    def observe(event):
        nonlocal first_stage_elapsed_ms
        attempts.append(event)
        if event['stage_index'] == 0 and event['success']:
            first_stage_elapsed_ms = (monotonic() - started) * 1000

    lesson, failure_reason = _generate_v2_lesson(context, atom, started + _LOCK_TIMEOUT - 5, telemetry=observe)
    stages = lesson.get('stages', []) if isinstance(lesson, dict) else []
    kinds = [stage.get('kind') if isinstance(stage, dict) else None for stage in stages]
    return {
        'id': case['id'],
        'atom_id': atom.pk,
        'atom_code': context['atom']['code'],
        **{key: case[key] for key in ('track', 'regression') if key in case},
        'subject': context['subject'],
        'learner_level': context['learner_level'],
        'difficulty_tier': context['difficulty_tier'],
        'grounding_mode': context['grounding_mode'],
        'expected_stage_kinds': [stage['kind'] for stage in context['stage_plan']],
        'returned_stage_kinds': kinds,
        'failure_reason': failure_reason,
        'empty_shell': lesson is not None and (not kinds or any(kind in (None, 'custom_sandbox') for kind in kinds)),
        'attempts': attempts,
        'first_stage_elapsed_ms': first_stage_elapsed_ms,
        'elapsed_ms': (monotonic() - started) * 1000,
    }


def summarize(results):
    """Measure positional render hits and count stability events once per attempted stage."""
    counts = Counter()
    repair_reason_counts = Counter()
    first_stage_times = []
    ttft_times = []
    stage_input_tokens = []
    stage_output_tokens = []
    for result in results:
        expected, returned = result['expected_stage_kinds'], result['returned_stage_kinds']
        counts['cases'] += 1
        counts['planned_stages'] += len(expected)
        counts['returned_stages'] += len(returned)
        counts['stage_count_matches'] += len(expected) == len(returned)
        counts['primitive_hits'] += sum(left == right for left, right in zip(expected, returned))
        counts['successes'] += expected == returned and not result['failure_reason'] and not result['empty_shell']
        if (elapsed := result['first_stage_elapsed_ms']) is not None:
            first_stage_times.append(elapsed)

        by_stage = defaultdict(list)
        counts['empty_shells'] += max(
            int(result['empty_shell']), sum(bool(event.get('empty')) for event in result['attempts']),
        )
        for event in result['attempts']:
            by_stage[event['stage_index']].append(event)
            counts['stage_attempts'] += 1
            repair_reason_counts.update(set(event.get('repair_reasons', ())))
            counts['truncations'] += bool(event.get('truncated')) or event.get('error_code') == 'truncated_length'
            if event['stage_index'] == 0 and event['attempt'] == 1 and event.get('ttft_ms') is not None:
                ttft_times.append(event['ttft_ms'])
            prompt, hit = event.get('prompt_tokens'), event.get('cache_hit_tokens')
            if type(prompt) is int and type(hit) is int and 0 <= hit <= prompt and prompt > 0:
                counts['prefix_cache_observations'] += 1
                counts['prefix_cache_input_tokens'] += prompt
                counts['prefix_cache_hit_tokens'] += hit

        for attempts in by_stage.values():
            counts['attempted_stages'] += 1
            counts['accepted_stages'] += any(event['success'] for event in attempts)
            counts['stages_first_pass'] += any(
                event['attempt'] == 1 and event['success'] and not event.get('repair_triggered')
                for event in attempts
            )
            counts['stages_silently_repaired'] += any(event.get('repair_triggered') for event in attempts)
            counts['stages_retried'] += any(event['attempt'] > 1 for event in attempts)
            for field, samples in (('prompt_tokens', stage_input_tokens), ('completion_tokens', stage_output_tokens)):
                if all(event.get(field) is not None for event in attempts):
                    samples.append(sum(event[field] for event in attempts))

    def ratio(numerator, denominator):
        return counts[numerator] / counts[denominator] if counts[denominator] else None

    metrics = {
        'stage_count_match_rate': ratio('stage_count_matches', 'cases'),
        'primitive_hit_rate': ratio('primitive_hits', 'planned_stages'),
        'final_success_rate': ratio('successes', 'cases'),
        'truncation_count': counts['truncations'],
        'empty_shell_count': counts['empty_shells'],
        'first_pass_rate': ratio('stages_first_pass', 'attempted_stages'),
        'silent_repair_rate': ratio('stages_silently_repaired', 'attempted_stages'),
        'stage_retry_rate': ratio('stages_retried', 'attempted_stages'),
        'mean_first_stage_ms': mean(first_stage_times) if first_stage_times else None,
        'mean_ttft_ms': mean(ttft_times) if ttft_times else None,
        'mean_stage_input_tokens': mean(stage_input_tokens) if stage_input_tokens else None,
        'mean_stage_tokens': mean(stage_output_tokens) if stage_output_tokens else None,
        'prefix_cache_hit_rate': ratio('prefix_cache_hit_tokens', 'prefix_cache_input_tokens'),
    }
    samples = dict.fromkeys((key for key, *_ in METRICS), counts['attempted_stages'])
    samples.update(
        stage_count_match_rate=counts['cases'],
        primitive_hit_rate=counts['planned_stages'],
        final_success_rate=counts['cases'],
        truncation_count=counts['stage_attempts'],
        empty_shell_count=counts['stage_attempts'],
        mean_first_stage_ms=len(first_stage_times),
        mean_ttft_ms=len(ttft_times),
        mean_stage_input_tokens=len(stage_input_tokens),
        mean_stage_tokens=len(stage_output_tokens),
        prefix_cache_hit_rate=counts['prefix_cache_observations'],
    )
    return metrics, samples, counts, dict(sorted(repair_reason_counts.items()))


def _load_baseline(path, tier):
    data, _ = _read_json(path)
    metrics = data.get('metrics') if isinstance(data, dict) else None
    if not isinstance(metrics, dict) or not any(key in metrics for key, *_ in METRICS):
        raise CommandError('基线 JSON 缺少体检指标。')
    if data.get('tier', tier) != tier:
        raise CommandError('请使用与本次运行同档的基线报告。')
    for key, *_ in METRICS:
        value = metrics.get(key)
        if value is not None and (type(value) not in (int, float) or not isfinite(value)):
            raise CommandError(f'基线指标 {key} 必须为有限数值或 null。')
    return metrics


def compare_baseline(metrics, baseline):
    return [
        {'metric': key, 'baseline': baseline[key], 'current': metrics[key], 'delta': metrics[key] - baseline[key]}
        for key, _, _, direction in METRICS
        if metrics[key] is not None and baseline.get(key) is not None
        and (metrics[key] - baseline[key]) * direction < 0
    ]


def _gate_failures(metrics):
    failures = []
    if metrics['final_success_rate'] < MIN_SUCCESS_RATE:
        failures.append('final_success_rate')
    if metrics['truncation_count']:
        failures.append('truncation_count')
    return failures


def _display(value, unit):
    if value is None:
        return '无采样'
    if unit == '%':
        return f'{value:.1%}'
    if unit == '次':
        return str(value)
    return f'{value:.1f} {unit}'


class Command(BaseCommand):
    help = '使用当前配置的真实模型运行微课件 v2 固定样例并保存体检 JSON。'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--tier', choices=('smoke', 'full'), default='smoke')
        parser.add_argument('--concurrency', type=int, default=4)
        parser.add_argument('--baseline', type=Path)
        parser.add_argument('--dry-run', action='store_true', help='验证并列出固定样例，无需调用模型。')

    def handle(self, *args, tier, concurrency, baseline, dry_run, **options):
        if concurrency < 1:
            raise CommandError('--concurrency 必须大于 0。')
        cases, digest = _load_cases(CASES_PATH, tier)
        baseline_metrics = _load_baseline(Path(baseline), tier) if baseline else {}
        self.stdout.write(f'微课件 v2 体检 {tier} · {len(cases)} 题 · 并发 {concurrency}')
        if dry_run:
            for case in cases:
                kinds = ', '.join(stage['kind'] for stage in case['context']['stage_plan'])
                self.stdout.write(f"{case['id']} | {kinds}")
            return

        route = config.get_model_for_task(_OPERATION)
        provider_host = urlsplit(route['base_url']).hostname
        self.stdout.write(f"模型 {route['model']} · {provider_host}")
        started = datetime.now(timezone.utc)
        timer = monotonic()
        with override_settings(CACHES={'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'micro-lesson-golden-eval',
        }}):
            with ThreadPoolExecutor(max_workers=concurrency) as workers:
                results = list(workers.map(evaluate_case, cases))

        metrics, samples, counts, repair_reason_counts = summarize(results)
        regressions = compare_baseline(metrics, baseline_metrics)
        failures = _gate_failures(metrics)
        report = {
            'schema_version': 1,
            'tier': tier,
            'concurrency': concurrency,
            'started_at': started.isoformat(),
            'elapsed_ms': (monotonic() - timer) * 1000,
            'fixture': {'path': str(CASES_PATH), 'sha256': digest},
            'model': route['model'],
            'provider_host': provider_host,
            'observed_models': sorted({
                event['model'] for case in results for event in case['attempts'] if event.get('model')
            }),
            'metrics': metrics,
            'metric_samples': samples,
            'counts': counts,
            'summary': {'repair_reason_counts': repair_reason_counts},
            'baseline_path': str(baseline) if baseline else None,
            'baseline_regressions': regressions,
            'thresholds': {'min_final_success_rate': MIN_SUCCESS_RATE, 'max_truncation_count': 0},
            'gate_failures': failures,
            'cases': results,
        }
        output_path = REPORT_DIR / f"micro_lesson_golden_{tier}_{started.strftime('%Y%m%dT%H%M%S.%fZ')}.json"
        try:
            REPORT_DIR.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        except OSError as exc:
            raise CommandError(f'无法保存体检报告 {output_path}。{exc}') from exc
        self._write_metrics(metrics, samples, baseline_metrics, regressions)
        self.stdout.write(f'报告已保存 {output_path}')
        if failures:
            labels = '、'.join(label for key, label, _, _ in METRICS if key in failures)
            raise CommandError(f'体检阈值未达到。{labels}')

    def _write_metrics(self, metrics, samples, baseline, regressions):
        red = {row['metric'] for row in regressions}
        heading = '指标 | 本次 | 样本'
        if baseline:
            heading += ' | 基线 | 变化'
        self.stdout.write(heading)
        for key, label, unit, _ in METRICS:
            row = f'{label} | {_display(metrics[key], unit)} | {samples[key]}'
            if baseline:
                previous = baseline.get(key)
                row += f' | {_display(previous, unit)}'
                comparison = '无采样'
                if previous is not None and metrics[key] is not None:
                    delta = metrics[key] - previous
                    comparison = '退化' if key in red else '改善' if delta else '持平'
                row += f' | {comparison}'
            self.stdout.write(self.style.ERROR(row) if key in red else row)
