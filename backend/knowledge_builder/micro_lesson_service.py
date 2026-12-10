"""Source-Grounded native multimodal AtomMicroLesson lazy generation & caching."""
import logging
import re

from django.db import transaction

from ai_assistant.services.facts.workbench_parsers import clean_resource_excerpt
from ai_engine import config
from ai_engine.service import AICallError
from . import prompts
from .exceptions import AIResponseError
from .models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild, SourceAlignment, TreeAtomPoint
from .public_asset_service import compute_atom_difficulty
from .source_alignment import alignment_chunk, api_source_kind, build_alignments

logger = logging.getLogger(__name__)

VALID_STYLES = ('balanced', 'intuition', 'exam', 'visual')
_DANGEROUS_HTML_RE = re.compile(r'</?[A-Za-z][^>]*>|<![^>]*>|\\(?:href|url|html\w*)\b|(?:javascript|data):', re.I)


def _safe_str(value, max_len: int = 400) -> str:
    text = str(value or '').strip()
    text = _DANGEROUS_HTML_RE.sub('', text)
    if len(text) > max_len:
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


def _sanitize_visual(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    vtype = str(raw.get('type') or '').strip()
    payload = raw.get('payload')
    if not isinstance(payload, dict):
        return None

    if vtype == 'concept_diagram':
        raw_nodes = payload.get('nodes') or []
        if not isinstance(raw_nodes, list) or len(raw_nodes) < 2:
            return None
        nodes = []
        valid_ids = set()
        for idx, node in enumerate(raw_nodes[:8], 1):
            if not isinstance(node, dict):
                continue
            nid = _safe_str(node.get('id') or f'n{idx}', 40)
            label = _safe_str(node.get('label'), 80)
            if not label:
                continue
            valid_ids.add(nid)
            nodes.append({
                'id': nid,
                'label': label,
                'detail': _safe_str(node.get('detail'), 220),
                'badge': _safe_str(node.get('badge'), 36),
                'highlight': bool(node.get('highlight', False)),
            })
        if len(nodes) < 2:
            return None
        edges = []
        for edge in (payload.get('edges') or [])[:10]:
            if not isinstance(edge, dict):
                continue
            src = _safe_str(edge.get('from'), 40)
            dst = _safe_str(edge.get('to'), 40)
            if src in valid_ids and dst in valid_ids and src != dst:
                edges.append({'from': src, 'to': dst, 'label': _safe_str(edge.get('label'), 60)})
        layout = payload.get('layout') if payload.get('layout') in ('flow', 'hierarchy', 'cycle', 'compare') else 'flow'
        return {
            'type': 'concept_diagram',
            'payload': {
                'title': _safe_str(payload.get('title') or '核心概念结构图', 120),
                'subtitle': _safe_str(payload.get('subtitle'), 200),
                'layout': layout,
                'nodes': nodes,
                'edges': edges,
            },
        }

    if vtype == 'comparison_table':
        raw_cols = payload.get('columns') or []
        raw_rows = payload.get('rows') or []
        if not isinstance(raw_cols, list) or len(raw_cols) < 2 or not isinstance(raw_rows, list) or not raw_rows:
            return None
        columns = [_safe_str(c, 60) for c in raw_cols[:5] if _safe_str(c, 60)]
        if len(columns) < 2:
            return None
        rows = []
        for row in raw_rows[:8]:
            if not isinstance(row, dict):
                continue
            dim = _safe_str(row.get('dimension'), 80)
            cells = [_safe_str(c, 220) for c in (row.get('cells') or [])[: len(columns)]]
            while len(cells) < len(columns):
                cells.append('—')
            if dim:
                rows.append({
                    'dimension': dim,
                    'cells': cells,
                    'pitfall': _safe_str(row.get('pitfall'), 180),
                })
        if not rows:
            return None
        return {
            'type': 'comparison_table',
            'payload': {
                'title': _safe_str(payload.get('title') or '易混机制对比矩阵', 120),
                'subtitle': _safe_str(payload.get('subtitle'), 200),
                'columns': columns,
                'rows': rows,
            },
        }

    if vtype == 'storyboard':
        raw_frames = payload.get('frames') or []
        if not isinstance(raw_frames, list) or len(raw_frames) < 2:
            return None
        frames = []
        for idx, frame in enumerate(raw_frames[:6], 1):
            if not isinstance(frame, dict):
                continue
            heading = _safe_str(frame.get('heading'), 100)
            board = _safe_str(frame.get('board'), 480)
            if not heading or not board:
                continue
            frames.append({
                'step': idx,
                'heading': heading,
                'board': board,
                'formula': _safe_str(frame.get('formula'), 500),
                'takeaway': _safe_str(frame.get('takeaway'), 220),
                'pitfall': _safe_str(frame.get('pitfall'), 220),
            })
        if len(frames) < 2:
            return None
        return {
            'type': 'storyboard',
            'payload': {
                'title': _safe_str(payload.get('title') or '分步板书推演', 120),
                'subtitle': _safe_str(payload.get('subtitle'), 200),
                'frames': frames,
            },
        }

    if vtype == 'latex_derivation':
        raw_steps = payload.get('steps') or []
        steps = [
            {'latex': _safe_str(s.get('latex'), 1200), 'note': _safe_str(s.get('note'), 300)}
            for s in raw_steps[:8]
            if isinstance(s, dict) and _safe_str(s.get('latex'), 1200)
        ]
        if not steps:
            return None
        return {'type': 'latex_derivation', 'payload': {'title': _safe_str(payload.get('title') or '公式推导', 120), 'steps': steps}}

    if vtype == 'step_solution':
        raw_steps = payload.get('steps') or []
        steps = [
            {'text': _safe_str(s.get('text'), 600), 'latex': _safe_str(s.get('latex'), 1000)}
            for s in raw_steps[:8]
            if isinstance(s, dict) and _safe_str(s.get('text'), 600)
        ]
        if not steps:
            return None
        return {'type': 'step_solution', 'payload': {'title': _safe_str(payload.get('title') or '分步解题', 120), 'steps': steps}}

    return None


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


def _has_legacy_placeholder_check(quick_check: dict) -> bool:
    """Recognize the old generated placeholder, even if the atom title was since edited."""
    options = quick_check.get('options') if isinstance(quick_check, dict) else None
    if not isinstance(options, list) or len(options) != 2 or not all(isinstance(option, dict) for option in options):
        return False
    first, second = (_safe_str(option.get('label')) for option in options)
    return (
        first.startswith('核心在于把握：')
        and second.startswith('可以直接按“')
        and second.endswith('”处理，无需区分边界')
    )


def _has_usable_cached_content(lesson: AtomMicroLesson) -> bool:
    return bool(lesson.hook_summary.strip() or lesson.narration_script.strip() or lesson.visuals) and (
        not _has_legacy_placeholder_check(lesson.quick_check)
    )


def _cached_sources_visible(lesson: AtomMicroLesson, current_evidence: set[tuple]) -> bool:
    return all(
        (citation.get('alignment_id'), str(citation.get('source_id')), citation.get('source_chunk_id')) in current_evidence
        for citation in lesson.citations
    )


def collect_atom_alignments(build: KnowledgeTreeBuild, atom: TreeAtomPoint) -> list[SourceAlignment]:
    """Return atom-level alignments first, falling back to block-level alignments if none exist."""
    rows = build_alignments(build)
    atom_rows = list(rows.filter(atom=atom))
    if atom_rows:
        return atom_rows
    assignment = BlockStepAtom.objects.filter(atom=atom, step__block__build=build).select_related('step__block').first()
    if not assignment:
        return []
    return list(rows.filter(block=assignment.step.block, atom__isnull=True)[:3])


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


def get_or_generate_micro_lesson(
    build: KnowledgeTreeBuild,
    atom: TreeAtomPoint,
    *,
    generate: bool = False,
    regenerate: bool = False,
    style: str = 'balanced',
) -> tuple[AtomMicroLesson | None, list[dict]]:
    """Read cached AtomMicroLesson or lazily generate a source-grounded multimodal micro-lesson."""
    style = style if style in VALID_STYLES else 'balanced'
    tier, tier_label = compute_atom_difficulty(atom)
    alignments = collect_atom_alignments(build, atom)
    citations, excerpts = _citations_and_excerpts(alignments)
    existing = AtomMicroLesson.objects.filter(build=build, atom=atom).first()
    current_evidence = {(row.pk, str(row.project_source_id), row.source_chunk_id) for row in alignments}
    visible_cache = existing is not None and _cached_sources_visible(existing, current_evidence)
    usable_cache = visible_cache and existing.status == AtomMicroLesson.Status.READY and _has_usable_cached_content(existing)
    if not generate:
        if visible_cache and (existing.status != AtomMicroLesson.Status.READY or usable_cache):
            return existing, citations
        return None, citations

    if usable_cache and not regenerate and existing.style == style:
        # Refresh citations if new source alignments were added since generation without regenerating LLM text unless requested.
        if not existing.citations and citations:
            existing.citations = citations
            existing.grounded_source_ids = [c['alignment_id'] for c in citations]
            existing.is_source_grounded = True
            existing.save(update_fields=('citations', 'grounded_source_ids', 'is_source_grounded', 'updated_at'))
        return existing, citations

    target_modality = {'L1': 'concept_diagram', 'L2': 'comparison_table', 'L3': 'storyboard'}.get(tier, 'concept_diagram')
    if style == 'exam':
        target_modality = 'comparison_table'
    elif style == 'visual':
        target_modality = 'storyboard' if tier == 'L3' else 'concept_diagram'

    generated = {}
    error_message = ''
    if not config.model_provider_configured('knowledge_builder_micro_lesson'):
        logger.warning('Atom micro-lesson provider is unavailable for atom %s', atom.pk)
        error_message = '本幕微课生成失败，请重试。'
    else:
        context = {
            'subject': build.subject,
            'atom': {
                'code': atom.code,
                'name': atom.name,
                'goal_statement': atom.goal_statement,
                'goal_type': atom.goal_type,
                'cognitive_level': atom.cognitive_level,
                'difficulty_tier': tier,
                'difficulty_label': tier_label,
                'key_elements': list(atom.key_elements or []),
                'common_misconceptions': list(atom.common_misconceptions or []),
            },
            'preferred_visual_type': target_modality,
            'style': style,
            'source_excerpts': excerpts[:3],
        }
        try:
            raw = prompts.ask('atom_micro_lesson', context, operation='knowledge_builder_micro_lesson')
            if not isinstance(raw, dict) or not all(isinstance(raw.get(field), list) for field in ('visuals', 'pitfalls')):
                raise AIResponseError('微课内容格式无效。')
            hook_summary = _safe_str(raw.get('hook_summary'), 260)
            narration_script = _safe_str(raw.get('narration_script'), 800)
            visuals = [visual for item in raw['visuals'] if (visual := _sanitize_visual(item))]
            pitfalls = [pitfall for p in raw['pitfalls'] if (pitfall := _safe_str(p, 140))]
            quick_check = sanitize_micro_lesson_quick_check(raw.get('quick_check'))
            if not all((hook_summary, narration_script, visuals, pitfalls)) or _has_legacy_placeholder_check(quick_check):
                raise AIResponseError('微课内容不完整。')
            generated = {
                'hook_summary': hook_summary,
                'pitfalls': pitfalls[:4],
                'narration_script': narration_script,
                'visuals': visuals[:2],
                'quick_check': quick_check,
                'key_terms': sanitize_micro_lesson_key_terms(raw.get('key_terms')),
            }
        except (AIResponseError, AICallError, TypeError, ValueError) as exc:
            logger.warning('Atom micro-lesson generation failed for atom %s (%s)', atom.pk, type(exc).__name__)
            error_message = '本幕微课生成失败，请重试。'

    with transaction.atomic():
        # Serialize the final write per atom without holding a database lock during the model request.
        TreeAtomPoint.objects.select_for_update().get(pk=atom.pk)
        current = AtomMicroLesson.objects.filter(atom=atom).first()
        if (
            not generated and current and (not existing or current.version != existing.version)
            and current.status == AtomMicroLesson.Status.READY and _has_usable_cached_content(current)
            and _cached_sources_visible(current, current_evidence)
        ):
            # A concurrent generation committed a usable lesson while this request failed.
            return current, citations
        lesson, _ = AtomMicroLesson.objects.update_or_create(
            atom=atom,
            defaults={
                'build': build,
                'version': current.version + 1 if current else 1,
                'difficulty_tier': tier,
                'style': style,
                'is_source_grounded': bool(citations),
                'grounded_source_ids': [c['alignment_id'] for c in citations],
                'citations': citations,
                'status': AtomMicroLesson.Status.READY if generated else AtomMicroLesson.Status.FAILED,
                'error_message': error_message,
                'hook_summary': '',
                'pitfalls': [],
                'narration_script': '',
                'visuals': [],
                'quick_check': {},
                'key_terms': [],
                **generated,
            },
        )
    return lesson, citations
