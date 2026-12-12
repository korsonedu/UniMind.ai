"""Source-Grounded native multimodal AtomMicroLesson lazy generation & caching."""
import json
import logging
import re
from contextlib import nullcontext
from dataclasses import dataclass, field
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Literal, NamedTuple
from uuid import uuid4

from django.core.cache import cache, caches
from django.core.cache.backends.redis import RedisCache
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from jsonschema import Draft202012Validator

from ai_assistant.services.facts.workbench_parsers import clean_resource_excerpt
from ai_engine import config
from ai_engine.observability import collect_provider_attempts, observe_runtime, resolve_trace_id
from ai_engine.service import AICallError
from core.redis import get_redis_connection
from . import prompts
from .exceptions import AIResponseError
from .models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild, SourceAlignment, TreeAtomEdge, TreeAtomPoint
from .public_asset_service import compute_atom_difficulty
from .schemas import SCHEMAS, schema_for
from .source_alignment import alignment_chunk, api_source_kind, build_alignments
from .stage_dto_adapter import adapt_stage_dto
from .stage_progress import has_started_atom
from .stage_registry import (
    CURRENT_STAGE_PROTOCOL,
    PLANNING_VERSION,
    auto_normalize_stage,
    has_teaching_stage,
    migrate_stage_script,
    normalize_cached_stages,
    parse_stage_protocol,
    validate_generated_copy,
    validate_generated_stage,
)

logger = logging.getLogger(__name__)

VALID_STYLES = ('balanced', 'intuition', 'exam', 'visual')
LearnerLevel = Literal['novice', 'review']
_OPERATION = 'knowledge_builder_micro_lesson'
_STAGE_MAX_TOKENS = 2048
_RETRYABLE_OUTPUT_ERRORS = frozenset({'incomplete', 'invalid_json', 'truncated_length'})
_LOCK_TIMEOUT = 60
_DRAFT_TTL = 30 * 60
_LOCAL_GENERATION_LOCK = Lock()
_RELEASE_REDIS_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""
_DANGEROUS_HTML_RE = re.compile(r'</?[A-Za-z][^>]*>|<![^>]*>|\\(?:href|url|html\w*)\b|(?:javascript|data):', re.I)
_LEGACY_LESSON_FIELDS = frozenset({
    'schema_version', 'narration_script', 'key_terms', 'assessment_terms',
    'comparison_table', 'scenario_decision', 'quick_check', 'visuals',
})
_PLACEHOLDER_CELL_RE = re.compile(r'^[-—–_./\\…\s]+$')
_COMPARISON_DIMENSION_HEADERS = {
    '对比维度', '比较维度', '维度', '对比项目', '比较项目', 'dimension', 'comparison dimension',
}


def _safe_str(value, max_len: int | None = 400) -> str:
    text = str(value or '').strip()
    text = _DANGEROUS_HTML_RE.sub('', text).strip()
    if max_len is not None and len(text) > max_len:
        text = text[: max_len - 1].rstrip() + '…'
    return text


def sanitize_micro_lesson_key_terms(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    terms = []
    for item in raw[:3]:
        if not isinstance(item, dict):
            continue
        term = _safe_str(item.get('term'), 40)
        explanation = _safe_str(item.get('explanation'), 180)
        if term and explanation:
            terms.append({'term': term, 'explanation': explanation})
    return terms


def _comparison_row(row, columns):
    if isinstance(row, list) and len(row) == len(columns) + 1:
        return row[0], row[1:], ''
    if isinstance(row, dict):
        dimension = row.get('dimension') or row.get('label') or next(
            (value for key, value in row.items() if key.strip().lower() in _COMPARISON_DIMENSION_HEADERS), '',
        )
        cells = row.get('cells') or row.get('values') or [row.get(column) for column in columns]
        return dimension, cells, row.get('pitfall')
    return '', [], ''


def _is_placeholder_cell(text: str) -> bool:
    return not text or bool(_PLACEHOLDER_CELL_RE.match(text)) or text.lower() == 'n/a'


def sanitize_micro_lesson_comparison(payload) -> dict | None:
    if not isinstance(payload, dict):
        return None
    raw_cols = payload.get('columns') or payload.get('headers')
    raw_rows = payload.get('rows')
    if not isinstance(raw_cols, list) or not isinstance(raw_rows, list) or not raw_rows:
        return None
    if not all(isinstance(column, str) for column in raw_cols):
        return None
    columns = [_safe_str(column, 60) for column in raw_cols]
    dimension_header = bool(columns and columns[0].lower() in _COMPARISON_DIMENSION_HEADERS)
    value_columns = raw_cols[1:] if dimension_header else raw_cols
    if not 2 <= len(value_columns) <= 5 or not all(columns):
        return None
    rows = []
    for row in raw_rows[:8]:
        dimension, raw_cells, pitfall = _comparison_row(row, value_columns)
        dimension = _safe_str(dimension, 80)
        if not dimension or not isinstance(raw_cells, list) or len(raw_cells) != len(value_columns):
            return None
        if not all(isinstance(cell, str) for cell in raw_cells):
            return None
        cells = [_safe_str(cell, None) for cell in raw_cells]
        if any(_is_placeholder_cell(cell) or len(cell) > 24 for cell in cells):
            return None
        pitfall = _safe_str(pitfall, 24)
        if _is_placeholder_cell(pitfall):
            pitfall = ''
        rows.append({'dimension': dimension, 'cells': cells, 'pitfall': pitfall})
    return {
        'type': 'comparison_table',
        'payload': {
            'title': _safe_str(payload.get('title') or '易混机制对比矩阵', 120),
            'subtitle': _safe_str(payload.get('subtitle'), 200),
            'columns': columns,
            'rows': rows,
        },
    }


def sanitize_micro_lesson_decision(raw) -> dict:
    raw_options = raw.get('options') if isinstance(raw, dict) else None
    if not isinstance(raw_options, list) or not 2 <= len(raw_options) <= 3:
        raise AIResponseError('微课情景推演缺少选项。')
    prompt = _safe_str(raw.get('prompt'), None)
    if not 1 <= len(prompt) <= 60:
        raise AIResponseError('微课情景推演题干须为 1–60 字。')
    options = []
    for option in raw_options:
        if not isinstance(option, dict):
            raise AIResponseError('微课情景推演选项格式无效。')
        label = _safe_str(option.get('label'), None)
        feedback = _safe_str(option.get('feedback'), None)
        is_optimal = option.get('is_optimal')
        if not 1 <= len(label) <= 30 or not 1 <= len(feedback) <= 90 or not isinstance(is_optimal, bool):
            raise AIResponseError('微课情景推演选项或反馈不完整。')
        options.append({'label': label, 'feedback': feedback, 'is_optimal': is_optimal})
    if len({option['label'] for option in options}) != len(options) or sum(option['is_optimal'] for option in options) != 1:
        raise AIResponseError('微课情景推演必须有不同的选项和唯一最佳选项。')
    return {'prompt': prompt, 'options': options}


def sanitize_micro_lesson_quick_check(raw) -> dict:
    raw_options = raw.get('options') if isinstance(raw, dict) else None
    if not isinstance(raw_options, list) or not 2 <= len(raw_options) <= 4:
        raise AIResponseError('微课快检题不完整。')
    question = _safe_str(raw.get('question'), 320)
    answer = _safe_str(raw.get('answer'), 4).upper()
    explanation = _safe_str(raw.get('explanation'), 320)
    options = []
    option_feedback = {}
    for option in raw_options:
        if not isinstance(option, dict):
            raise AIResponseError('微课快检选项格式无效。')
        key = _safe_str(option.get('key'), 4).upper()
        label = _safe_str(option.get('label'), 200)
        feedback = _safe_str(option.get('feedback'), 320)
        if key not in ('A', 'B', 'C', 'D') or key in option_feedback or not label or not feedback:
            raise AIResponseError('微课快检选项或选项解析不完整。')
        options.append({'key': key, 'label': label})
        option_feedback[key] = feedback
    if not question or answer not in option_feedback or not explanation:
        raise AIResponseError('微课快检题不完整。')
    return {
        'question': question,
        'options': options,
        'answer': answer,
        'explanation': explanation,
        'option_feedback': option_feedback,
    }


class CacheDecision(NamedTuple):
    is_usable: bool
    miss_reason: str = ''


def _has_usable_cached_content(
    lesson: AtomMicroLesson | None, *, learner_level: LearnerLevel, style: str,
    alignments: list[SourceAlignment], persist_migration: bool = True,
) -> CacheDecision:
    if lesson is None:
        return CacheDecision(False, 'cache_missing')
    if lesson.status != AtomMicroLesson.Status.READY:
        return CacheDecision(False, 'status_not_ready')
    if (lesson.learner_level, lesson.style) != (learner_level, style):
        return CacheDecision(False, 'slot_mismatch')

    original = lesson.stage_script
    version = original.get('protocol_version') if isinstance(original, dict) else None
    previous = parse_stage_protocol(version)
    current = parse_stage_protocol(CURRENT_STAGE_PROTOCOL)
    stale_protocol = previous is None or previous[0] != current[0]
    migrated = None
    if not stale_protocol and previous[1] != current[1]:
        migrated = migrate_stage_script(original, version, CURRENT_STAGE_PROTOCOL)
        stale_protocol = migrated is None

    if not cached_citations_visible(lesson.citations, alignments):
        return CacheDecision(False, 'evidence_invalidated')
    if not has_teaching_stage(migrated or normalize_cached_stages(original)):
        return CacheDecision(False, 'empty_or_sandbox_shell')
    if stale_protocol:
        return CacheDecision(False, 'stale_protocol')
    if migrated is not None and persist_migration:
        # A concurrent regeneration owns the new row contents.
        updated_at = timezone.now()
        if AtomMicroLesson.objects.filter(pk=lesson.pk, version=lesson.version, stage_script=original).update(
            stage_script=migrated, updated_at=updated_at,
        ):
            lesson.updated_at = updated_at
        lesson.stage_script = migrated
    return CacheDecision(True)


def cached_citations_visible(citations: list[dict], alignments: list[SourceAlignment]) -> bool:
    current_evidence = {
        (row.pk, str(row.project_source_id), row.source_chunk_id) for row in alignments
        if row.source_chunk_id is None or alignment_chunk(row) is not None
    }
    return isinstance(citations, list) and all(
        isinstance(citation, dict)
        and (citation.get('alignment_id'), str(citation.get('source_id')), citation.get('source_chunk_id')) in current_evidence
        for citation in citations
    )


def collect_atom_alignments(build: KnowledgeTreeBuild, atom: TreeAtomPoint) -> list[SourceAlignment]:
    """Include still-visible block citations even when direct atom alignments exist."""
    assigned_block = BlockStepAtom.objects.filter(atom=atom, step__block__build=build).values('step__block_id')
    return list(build_alignments(build).filter(
        Q(atom=atom) | Q(atom__isnull=True, block_id__in=assigned_block),
        Q(source_chunk__isnull=True) | Q(source_chunk__source_id=F('project_source_id')),
    ))


def _preferred_alignments(alignments: list[SourceAlignment]) -> list[SourceAlignment]:
    return [row for row in alignments if row.atom_id is not None] or alignments[:3]


def _evidence_versions(alignments):
    return [
        (row.pk, str(row.project_source_id), row.source_chunk_id,
         row.updated_at.isoformat(), row.project_source.updated_at.isoformat())
        for row in alignments
    ]


def _citations_and_excerpts(alignments: list[SourceAlignment]) -> tuple[list[dict], list[dict]]:
    citations = []
    excerpts = []
    for row in alignments[:4]:
        source = row.project_source
        chunk = alignment_chunk(row)
        full_excerpt = clean_resource_excerpt(chunk.content if chunk is not None else row.excerpt_quote, max_len=1200)
        quote = clean_resource_excerpt(row.excerpt_quote or full_excerpt, max_len=300)
        citations.append({
            'alignment_id': row.pk,
            'source_id': str(source.pk),
            'project_source_id': str(source.pk),
            'source_chunk_id': chunk.pk if chunk is not None else None,
            'heading_path': chunk.heading_path if chunk is not None else '',
            'title': source.title,
            'source_kind': api_source_kind(source),
            'section_title': row.section_title,
            'locator': row.locator,
            'quote': quote,
            'full_excerpt': full_excerpt,
            'url': row.source_url or source.source_url,
            'alignment_role': row.alignment_role,
            'match_reason': row.match_reason,
            'is_verified': row.is_verified,
        })
        if full_excerpt:
            excerpts.append({
                'source_title': source.title,
                'locator': row.locator,
                'section_title': row.section_title,
                'excerpt': full_excerpt,
            })
    return citations, excerpts


def _generation_excerpt_group(alignments):
    citations, excerpts = _citations_and_excerpts(alignments)
    citations = [citation for citation in citations if citation['full_excerpt']][:3]
    ordered = sorted(
        zip(citations, excerpts[:3], strict=True),
        key=lambda pair: (pair[0]['source_chunk_id'] is None, pair[0]['source_chunk_id'], pair[0]['alignment_id']),
    )
    return citations, [excerpt for _, excerpt in ordered]


def _generation_evidence(alignments):
    """Choose shared and specific evidence independently, then serialize each in ID order."""
    atom_rows = [row for row in alignments if row.atom_id is not None]
    block_rows = [row for row in alignments if row.atom_id is None]
    atom_citations, atom_excerpts = _generation_excerpt_group(atom_rows)
    block_citations, block_excerpts = _generation_excerpt_group(block_rows[:3])
    return atom_citations + block_citations, block_excerpts, atom_excerpts


def resolve_learner_level(build: KnowledgeTreeBuild, requested: LearnerLevel | None = None) -> LearnerLevel:
    if requested is not None:
        return requested
    configured = build.requirements.get('learner_level') if isinstance(build.requirements, dict) else None
    return 'review' if configured == 'review' else 'novice'


class MicroLessonValidationError(AIResponseError):
    def __init__(self, error_code: str, instruction: str, *, field='$', rule='type'):
        super().__init__(instruction)
        self.error_code = error_code
        self.field = field
        self.rule = rule


def _strip_legacy_lesson_fields(raw, repair_reasons):
    dto = {key: value for key, value in raw.items() if key not in _LEGACY_LESSON_FIELDS}
    if repair_reasons is not None:
        repair_reasons.extend(f'{key}:legacy_field_removed' for key in raw.keys() - dto.keys())
    return dto


def auto_normalize_lesson(raw, *, repair_reasons: list[str] | None = None) -> dict:
    if not isinstance(raw, dict):
        raise MicroLessonValidationError('invalid_lesson_shape', '请提交包含 stage 的对象。')
    payload = auto_normalize_stage(
        _strip_legacy_lesson_fields(raw, repair_reasons),
        repair_reasons=repair_reasons,
    )
    if isinstance(pitfalls := payload.get('pitfalls'), list) and len(pitfalls) > 4:
        payload['pitfalls'] = pitfalls[:4]
        if repair_reasons is not None:
            repair_reasons.append('pitfalls:array_truncated')
    return payload


def _validate_stage_dto(payload, validator):
    if (issue := next(validator.iter_errors(payload), None)) is not None:
        field = issue.json_path
        if issue.validator == 'required':
            # jsonschema points at the parent. Get the missing name from the trusted schema.
            field += '.' + next(key for key in issue.validator_value if key not in issue.instance)
        rule = issue.validator
        if type(issue.validator_value) is int:
            rule += f'({issue.validator_value})'
        raise MicroLessonValidationError(
            'invalid_stage_structure', f'请修正 {field}，{issue.message[:240]}。', field=field, rule=rule,
        )


def _stage_attempt_observation(provider_attempts, *, result, error_code, empty, repair_reasons, started_at, **stage):
    provider = provider_attempts[-1] if provider_attempts else {}
    deltas = [
        provider[phase] for phase in ('first_tool_delta_ms', 'first_content_ms', 'first_reasoning_ms')
        if phase in provider
    ]
    ttft_ms = min(deltas) if provider.get('progress_observable') and deltas else None
    return {
        **stage,
        'success': result is not None,
        'error_code': error_code,
        'repair_triggered': bool(repair_reasons),
        'repair_reasons': sorted(set(repair_reasons)),
        'elapsed_ms': round((monotonic() - started_at) * 1000),
        'ttft_ms': ttft_ms,
        'completion_tokens': provider.get('completion_tokens'),
        'prompt_tokens': provider.get('prompt_tokens'),
        'cache_hit_tokens': provider.get('cached_tokens'),
        'cache_miss_tokens': provider.get('cache_miss_tokens'),
        'truncated': error_code == 'truncated_length' or any(
            event.get('truncated') for event in provider_attempts
        ),
        'empty': empty or any(event.get('empty') for event in provider_attempts),
        'model': provider.get('reported_model') or provider.get('model'),
    }


def _apply_refresh_policy(lesson, decision, user, build, atom, *, persist_stale=True) -> CacheDecision:
    if not decision.is_usable and decision.miss_reason != 'stale_protocol':
        return decision

    reason = decision.miss_reason
    if reason == 'stale_protocol' and not lesson.needs_refresh and persist_stale:
        AtomMicroLesson.objects.filter(pk=lesson.pk, version=lesson.version, needs_refresh=False).update(
            needs_refresh=True, stale_reason=reason,
        )
        lesson.needs_refresh = True
        lesson.stale_reason = reason
    if not lesson.needs_refresh and reason != 'stale_protocol':
        return decision

    reason = reason or lesson.stale_reason or 'needs_refresh'
    if user is not None and has_started_atom(user, build, atom):
        lesson.upgrade_reason = reason
        return CacheDecision(True)
    return CacheDecision(False, reason)


def _generation_context(build, atom, *, learner_level, style, alignments):
    citations, block_excerpts, excerpts = _generation_evidence(alignments)
    tier, tier_label = compute_atom_difficulty(atom)
    assignment = BlockStepAtom.objects.filter(
        atom=atom, step__block__build=build,
    ).select_related('step__block').first()
    block = assignment.step.block if assignment else None
    prerequisite_names = TreeAtomEdge.objects.filter(
        build=build, to_atom=atom, from_atom__build=build, edge_strength='strong',
    ).order_by('-confidence', 'from_atom__order', 'from_atom_id').values_list('from_atom__name', flat=True)
    return {
        'subject': build.subject,
        'archetype': build.archetype,
        'atom': {
            'code': atom.code,
            'name': atom.name,
            'goal_statement': atom.goal_statement,
            'goal_type': atom.goal_type,
            'cognitive_level': atom.cognitive_level,
            'overview_role': atom.overview_role,
            'step_role': assignment.step.step_role if assignment else '',
            'branch_condition': atom.branch_condition or (assignment.step.branch_condition if assignment else ''),
            'key_elements': atom.key_elements,
            'common_misconceptions': atom.common_misconceptions,
        },
        'learner_level': learner_level,
        'difficulty_tier': tier,
        'difficulty_label': tier_label,
        'style': style,
        'block_title': block.short_title if block else '',
        'block_topic': (block.core_question or block.narrative_summary) if block else '',
        'block_outline': list(block.steps.order_by('step_index', 'pk').values_list('step_title', flat=True)) if block else [],
        'block_source_excerpts': block_excerpts,
        'prerequisite_atoms': list(dict.fromkeys(prerequisite_names))[:3],
        'intent_mode': build.requirements.get('intent_mode'),
        'grounding_mode': 'source_excerpts' if block_excerpts or excerpts else 'canonical_curriculum',
        'source_excerpts': excerpts,
    }, citations


def _previous_stage_summary(stage):
    """Carry the actual case and concepts forward without resending options or scoring data."""
    parts = [stage.get(key) for key in ('title', 'prompt', 'lead', 'subtitle')]
    if stage['kind'] == 'diagram_anatomy':
        parts.extend(part['label'] for part in stage['parts'])
    elif stage['kind'] == 'balance_sim':
        for preset in stage['presets']:
            readings = (f"{item['label']}={item['value']}" for item in preset['params']['metrics'])
            parts.append(f"{preset['label']}（{'，'.join(readings)}）")
    elif stage['kind'] == 'decision_probe':
        parts.extend(clue['body'] for clue in stage['clues'])
    elif stage['kind'] == 'spot_the_trap':
        parts.append(stage['transfer_check']['prompt'])
    elif stage['kind'] == 'step_trace':
        parts.append(stage['frames'][-1]['caption'])
    return ' · '.join(part for part in parts if part)[:400]


@dataclass
class _LessonDraft:
    """Only validated, consecutive stages. Never serialize a draft as a playable lesson."""

    plan: dict | None = None
    plan_trace_id: str = ''
    stages: list[dict] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


def _draft_fingerprint(context, alignments, plan):
    """Hash only the model route and generation inputs, never the API credentials."""
    model = config.get_model_for_task(_OPERATION)
    inputs = (
        CURRENT_STAGE_PROTOCOL, PLANNING_VERSION, _STAGE_MAX_TOKENS,
        model['model'], model.get('thinking'), model.get('credential_source', 'platform'), model['base_url'],
        _evidence_versions(alignments), prompts.render_messages('atom_micro_lesson_plan', context),
        prompts.micro_lesson_prompt_prefix(context), schema_for('atom_micro_lesson_plan', {}),
        [schema_for('atom_micro_lesson', {'stage_index': i, 'stage_kind': step['kind']})
         for i, step in enumerate(plan['stage_plan'])],
    )
    return sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _load_draft(key, version, context, alignments):
    saved = cache.get(key)
    if saved is None or saved['version'] != version:
        return _LessonDraft()
    draft = saved['draft']
    try:
        prompts.validate_micro_lesson_plan(draft.plan)
        if saved['fingerprint'] != _draft_fingerprint(context, alignments, draft.plan):
            return _LessonDraft()
        steps = draft.plan['stage_plan']
        if len(draft.stages) >= len(steps):
            return _LessonDraft()
        if draft.stages:
            _validate_stage_dto(draft.metadata, Draft202012Validator(SCHEMAS['atom_micro_lesson']))
            validate_generated_copy(draft.metadata)
            for index, stage in enumerate(draft.stages):
                validate_generated_stage(stage, steps[index]['kind'])
    except (AIResponseError, ValueError):
        return _LessonDraft()
    return draft


def _generate_v2_lesson(context, atom, deadline, *, telemetry=None, draft=None):
    """Plan a new lesson once. The frozen stage evaluator supplies its own prescribed plan."""
    if not config.model_provider_configured(_OPERATION):
        logger.warning('Atom micro-lesson generation failed: atom=%s error_code=provider_unavailable', atom.pk)
        return None, 'provider_unavailable'
    if draft is None:
        draft = _LessonDraft()
    if 'stage_plan' in context:
        return _generate_stages(context, atom, deadline, telemetry=telemetry, draft=draft)
    if monotonic() >= deadline:
        return None, 'generation_timeout'

    trace_id = resolve_trace_id()
    with observe_runtime('micro_lesson', str(uuid4()), trace_id=trace_id, policy=PLANNING_VERSION):
        if draft.plan is None:
            started_at = monotonic()
            try:
                draft.plan = prompts.plan_micro_lesson(context, operation=_OPERATION, deadline=deadline)
            except (AIResponseError, AICallError, ValueError) as exc:
                reason = getattr(exc, 'error_category', 'invalid_teaching_plan')
                logger.warning('Micro-lesson planning failed: trace_id=%s atom=%s error_code=%s', trace_id, atom.pk, reason)
                return None, reason
            draft.plan_trace_id = trace_id
            logger.info(
                'Micro-lesson plan: trace_id=%s policy=%s atom=%s tier=%s level=%s logic=%s kinds=%s elapsed_ms=%d',
                trace_id, PLANNING_VERSION, atom.pk, context['difficulty_tier'], context['learner_level'],
                draft.plan['knowledge_logic']['type'], [item['kind'] for item in draft.plan['stage_plan']],
                round((monotonic() - started_at) * 1000),
            )
        else:
            logger.info('Micro-lesson resumed: trace_id=%s plan_trace_id=%s atom=%s reused_stages=%d next_stage=%d',
                        trace_id, draft.plan_trace_id, atom.pk, len(draft.stages), len(draft.stages) + 1)
        plan = draft.plan
        lesson, reason = _generate_stages({**context, **plan}, atom, deadline, telemetry=telemetry, draft=draft)
        if lesson is not None:
            lesson['teaching_plan'] = plan
        return lesson, reason


def _generate_stages(context, atom, deadline, *, telemetry, draft):
    prompt_prefix = prompts.micro_lesson_prompt_prefix(context)
    stages = draft.stages
    for index in range(len(stages), len(context['stage_plan'])):
        item = context['stage_plan'][index]
        kind = item['kind']
        stage_context = {
            **context, 'stage_index': index, 'stage_kind': kind, 'stage_goal': item['goal'],
        }
        if index:
            stage_context.update(lesson_hook=draft.metadata['hook_summary'],
                                 previous_stage_summary=_previous_stage_summary(stages[-1]))
        validator = Draft202012Validator(schema_for('atom_micro_lesson', stage_context))

        for attempt in range(2):
            if monotonic() >= deadline:
                return None, 'generation_timeout'
            normalized_dto = rendered = result = None
            empty = False
            repair_reasons = [] if telemetry is not None else None
            error_code = ''
            error_detail = ''
            field = rule = '-'

            def normalize(raw):
                nonlocal normalized_dto, rendered, empty
                if telemetry is not None:
                    raw_stage = raw.get('stage') if isinstance(raw, dict) else raw
                    empty = not raw_stage or (
                        isinstance(raw_stage, dict) and not (raw_stage.keys() - {'kind'})
                    )
                if not isinstance(raw, dict):
                    raise MicroLessonValidationError('invalid_lesson_shape', '请提交包含 stage 的对象。')
                dto = _strip_legacy_lesson_fields(raw, repair_reasons)
                _validate_stage_dto(dto, validator)
                try:
                    adapted = adapt_stage_dto(dto['stage'], atom_id=atom.pk, knowledge_logic=context.get('knowledge_logic'))
                    render_input = {**dto, 'stage': adapted}
                    payload = auto_normalize_lesson(render_input, repair_reasons=repair_reasons)
                    stage = payload.pop('stage')
                    render_stage = validate_generated_stage(stage, kind, repair_reasons=repair_reasons)
                    validate_generated_copy(payload)
                except ValueError as exc:
                    raise MicroLessonValidationError(
                        'invalid_stage_content', str(exc),
                        field=getattr(exc, 'field', '$.stage'), rule=getattr(exc, 'rule', 'content'),
                    ) from exc
                normalized_dto = dto
                rendered = {**payload, 'stage': render_stage}
                # The provider and prompts both validate the result against the LLM DTO schema.
                return dto

            started_at = monotonic()
            capture = collect_provider_attempts(_OPERATION) if telemetry is not None else nullcontext(())
            with capture as provider_attempts:
                try:
                    raw = prompts.ask(
                        'atom_micro_lesson', stage_context, operation=_OPERATION,
                        max_attempts=1, max_tokens=_STAGE_MAX_TOKENS, normalize_result=normalize, deadline=deadline,
                        prompt_prefix=prompt_prefix,
                    )
                    if normalized_dto is None or raw is not normalized_dto:
                        normalize(raw)
                    result = rendered
                except AIResponseError as exc:
                    error_code = getattr(exc, 'error_code', getattr(exc, 'error_category', 'invalid_structured_response'))
                    if isinstance(exc, MicroLessonValidationError):
                        field, rule = exc.field, exc.rule
                    instruction = str(exc)
                    error_detail = instruction[:500]
                    if error_code in _RETRYABLE_OUTPUT_ERRORS:
                        instruction += ' 请缩短当前幕文案，保留全部必填字段。'
                except (AICallError, ValueError) as exc:
                    error_code = getattr(exc, 'error_category', None) or 'provider_error'
                    instruction = '当前幕的 JSON 未完整返回。请缩短文案，重新提交完整结构。'
                    if error_code not in _RETRYABLE_OUTPUT_ERRORS:
                        logger.warning(
                            'Atom micro-lesson generation failed: atom=%s stage=%d kind=%s attempt=%d '
                            'error_code=%s trace_id=%s',
                            atom.pk, index + 1, kind, attempt + 1, error_code, resolve_trace_id(),
                        )
                        return None, error_code
                finally:
                    if telemetry is not None:
                        telemetry(_stage_attempt_observation(
                            provider_attempts, result=result, error_code=error_code, empty=empty,
                            repair_reasons=repair_reasons, started_at=started_at,
                            stage_index=index, kind=kind, attempt=attempt + 1, error_detail=error_detail,
                        ))

            if result is not None:
                stages.append(result['stage'])
                if index == 0:
                    draft.metadata = {key: result[key] for key in ('hook_summary', 'pitfalls')}
                break

            logger.warning(
                'Atom micro-lesson validation failed: atom=%s stage=%d kind=%s attempt=%d error_code=%s '
                'field=%s rule=%s trace_id=%s',
                atom.pk, index + 1, kind, attempt + 1, error_code, field, rule, resolve_trace_id(),
            )
            if attempt == 1 or monotonic() >= deadline:
                return None, error_code
            stage_context = {
                **stage_context, 'repair_feedback': {'error_code': error_code, 'instruction': instruction[:500]},
            }
    return {**draft.metadata, 'stages': stages}, ''


def _claim_generation_lock(lock_key, owner_token):
    if isinstance(caches['default'], RedisCache):
        return cache.add(lock_key, owner_token, timeout=_LOCK_TIMEOUT)
    with _LOCAL_GENERATION_LOCK:
        return cache.add(lock_key, owner_token, timeout=_LOCK_TIMEOUT)


def _release_generation_lock(lock_key, owner_token):
    if isinstance(caches['default'], RedisCache):
        get_redis_connection().eval(_RELEASE_REDIS_LOCK, 1, cache.make_key(lock_key), owner_token)
        return
    with _LOCAL_GENERATION_LOCK:
        if cache.get(lock_key) == owner_token:
            cache.delete(lock_key)


def _temporary_lesson(build, atom, learner_level, style, tier, citations, status, failure_reason='', error_message=''):
    return AtomMicroLesson(
        build=build, atom=atom, learner_level=learner_level, style=style, difficulty_tier=tier,
        is_source_grounded=bool(citations), grounded_source_ids=[citation['alignment_id'] for citation in citations],
        citations=citations, status=status, failure_reason=failure_reason, error_message=error_message,
    )


def _failed_refresh_response(lesson, decision, reuse, failure_reason, error_message):
    if decision.is_usable or reuse.is_usable:
        lesson.failure_reason = failure_reason
        lesson.error_message = error_message
        return lesson
    return _temporary_lesson(
        lesson.build, lesson.atom, lesson.learner_level, lesson.style, lesson.difficulty_tier, [],
        AtomMicroLesson.Status.FAILED, failure_reason, error_message,
    )


def get_or_generate_micro_lesson(
    build: KnowledgeTreeBuild,
    atom: TreeAtomPoint,
    *,
    generate: bool = False,
    regenerate: bool = False,
    restart: bool = False,
    style: str = 'balanced',
    learner_level: LearnerLevel | None = None,
    user=None,
    poll_generation: bool = False,
) -> tuple[AtomMicroLesson | None, list[dict]]:
    """Read a cache slot or generate a validated lesson under a short cache lease."""
    style = style if style in VALID_STYLES else 'balanced'
    learner_level = resolve_learner_level(build, learner_level)
    tier, _ = compute_atom_difficulty(atom)
    alignments = collect_atom_alignments(build, atom)
    citations, _ = _citations_and_excerpts(_preferred_alignments(alignments))
    track = AtomMicroLesson.objects.filter(build=build, atom=atom, learner_level=learner_level, style=style)
    lock_key = f'micro_lesson:gen_lock:{atom.pk}:{learner_level}:{style}'
    failure_key = f'{lock_key}:refresh_failure'

    def generating():
        return _temporary_lesson(
            build, atom, learner_level, style, tier, citations, AtomMicroLesson.Status.GENERATING,
        ), citations

    if not generate and cache.get(lock_key) is not None:
        return generating()

    existing = track.first()
    persist_read_updates = not generate and not poll_generation
    decision = _has_usable_cached_content(
        existing, learner_level=learner_level, style=style, alignments=alignments,
        persist_migration=persist_read_updates,
    )
    reuse = _apply_refresh_policy(existing, decision, user, build, atom, persist_stale=persist_read_updates)
    if poll_generation and existing and existing.status == AtomMicroLesson.Status.READY:
        failure = cache.get(failure_key)
        if failure and failure['version'] == existing.version:
            lesson = _failed_refresh_response(existing, decision, reuse, failure['reason'], failure['message'])
            return lesson, citations
    if reuse.is_usable and not (regenerate or restart):
        if generate:
            # A plain POST cache hit keeps the same migration behavior as a GET.
            decision = _has_usable_cached_content(
                existing, learner_level=learner_level, style=style, alignments=alignments,
            )
            _apply_refresh_policy(existing, decision, user, build, atom)
        return existing, citations
    if reuse.miss_reason:
        logger.info(
            'Atom micro-lesson cache miss: build=%s atom=%s learner_level=%s style=%s miss_reason=%s',
            build.pk, atom.pk, learner_level, style, reuse.miss_reason,
        )
    if not generate:
        if reuse.miss_reason == 'status_not_ready' and cached_citations_visible(existing.citations, alignments):
            return existing, citations
        if poll_generation:
            return _temporary_lesson(
                build, atom, learner_level, style, tier, citations,
                AtomMicroLesson.Status.FAILED, 'generation_timeout', '本幕微课生成超时，请重试。',
            ), citations
        return None, citations

    owner_token = uuid4().int
    deadline = monotonic() + _LOCK_TIMEOUT - 5
    if not _claim_generation_lock(lock_key, owner_token):
        return generating()
    try:
        cache.delete(failure_key)
        # Recheck the slot after taking the lease in case another request finished since the first read.
        current = track.first()
        if current is not None and (existing is None or current.version != existing.version):
            decision = _has_usable_cached_content(
                current, learner_level=learner_level, style=style, alignments=alignments, persist_migration=False,
            )
            if _apply_refresh_policy(current, decision, user, build, atom, persist_stale=False).is_usable:
                return current, citations
        starting_version = current.version if current is not None else None
        context, generation_citations = _generation_context(
            build, atom, learner_level=learner_level, style=style, alignments=alignments,
        )
        draft_key = f'micro_lesson:draft:{build.pk}:{build.project_id}:{atom.pk}:{learner_level}:{style}:{user.pk if user else None}'
        if restart:
            cache.delete(draft_key)
            draft = _LessonDraft()
        else:
            draft = _load_draft(draft_key, starting_version, context, alignments)
        generated, failure_reason = _generate_v2_lesson(context, atom, deadline, draft=draft)
        error_message = '本幕微课生成失败，请重试。' if failure_reason else ''
        fingerprint = _draft_fingerprint(context, alignments, draft.plan) if not generated and draft.plan else None

        with transaction.atomic():
            # Keep source evidence stable while allocating a version and writing the slot.
            locked_build = KnowledgeTreeBuild.objects.select_for_update().defer('checkpoint').get(pk=build.pk)
            locked_atom = TreeAtomPoint.objects.select_for_update().get(pk=atom.pk, build=locked_build)
            live_alignments = collect_atom_alignments(locked_build, locked_atom)
            current = track.first()
            decision = _has_usable_cached_content(
                current, learner_level=learner_level, style=style, alignments=live_alignments, persist_migration=False,
            )
            reuse = _apply_refresh_policy(current, decision, user, locked_build, atom, persist_stale=False)
            if reuse.is_usable and current.version != starting_version:
                return current, citations
            has_previous_lesson = current is not None and current.status == AtomMicroLesson.Status.READY
            if (live_owner := cache.get(lock_key)) != owner_token:
                if live_owner is not None:
                    return generating()
                logger.warning('Atom micro-lesson generation failed: atom=%s error_code=generation_timeout', atom.pk)
                message = '本幕微课生成超时，请重试。'
                if has_previous_lesson:
                    return _failed_refresh_response(current, decision, reuse, 'generation_timeout', message), citations
                return _temporary_lesson(
                    build, atom, learner_level, style, tier, citations,
                    AtomMicroLesson.Status.FAILED, 'generation_timeout', message,
                ), citations

            live_context, _ = _generation_context(
                locked_build, locked_atom, learner_level=learner_level, style=style, alignments=live_alignments,
            )
            if (live_context != context or _evidence_versions(live_alignments) != _evidence_versions(alignments)
                    or locked_build.project_id != build.project_id or locked_build.created_by_id != build.created_by_id):
                citations, _ = _citations_and_excerpts(_preferred_alignments(live_alignments))
                generated = None
                failure_reason = 'source_changed'
                error_message = '生成期间教学内容或参考资料发生变化，请重试。'
                logger.warning('Atom micro-lesson generation failed: atom=%s error_code=%s', atom.pk, failure_reason)

            # A refresh failure leaves the last playable version unchanged. A first failure
            # gets its own non-playable row. Bind the draft to the version the retry will see.
            version = starting_version if not generated and has_previous_lesson else AtomMicroLesson.next_version(atom.pk)
            if fingerprint and failure_reason != 'source_changed':
                cache.set(draft_key, {
                    'version': version, 'draft': draft, 'fingerprint': fingerprint,
                }, timeout=_DRAFT_TTL)
            else:
                cache.delete(draft_key)

            if not generated and has_previous_lesson:
                error_message = '微课件刷新失败，已保留上一版。' if failure_reason != 'source_changed' else error_message
                cache.set(failure_key, {
                    'version': current.version, 'reason': failure_reason, 'message': error_message,
                }, timeout=_LOCK_TIMEOUT)
                return _failed_refresh_response(current, decision, reuse, failure_reason, error_message), citations

            if generated:
                # Only excerpts actually supplied to the model ground the new lesson.
                citations = generation_citations
            updates = {
                'version': version,
                'difficulty_tier': tier,
                'needs_refresh': False,
                'stale_reason': '',
                'failure_reason': failure_reason,
                'error_message': error_message,
                'is_source_grounded': bool(generated and citations),
                'grounded_source_ids': [citation['alignment_id'] for citation in citations] if generated else [],
                'citations': citations,
                'scenario_decision': None,
                'quick_check': None,
            }
            if generated:
                updates.update(
                    status=AtomMicroLesson.Status.READY,
                    hook_summary=generated['hook_summary'],
                    narration_script='',
                    pitfalls=generated['pitfalls'],
                    key_terms=[],
                    visuals=[],
                    stage_script={
                        'schema_version': 'v2', 'protocol_version': CURRENT_STAGE_PROTOCOL,
                        'stage_validation': 'local', 'stages': generated['stages'],
                        'planning_version': PLANNING_VERSION, 'teaching_plan': generated['teaching_plan'],
                    },
                )
                if decision.is_usable or decision.miss_reason == 'stale_protocol':
                    updates['previous_stage_script'] = current.stage_script
            else:
                updates.update(
                    status=AtomMicroLesson.Status.FAILED, hook_summary='', narration_script='',
                    pitfalls=[], key_terms=[], visuals=[], stage_script={},
                )
            lesson, _ = track.update_or_create(
                build=build, atom=atom, learner_level=learner_level, style=style, defaults=updates,
            )
        return lesson, citations
    finally:
        _release_generation_lock(lock_key, owner_token)
