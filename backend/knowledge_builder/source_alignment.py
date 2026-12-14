"""Tree-to-Tree semantic alignment engine (PageIndex-inspired)."""
import logging
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from django.db import transaction
from django.db.models import Case, F, Max, Q, When
from rest_framework.exceptions import ValidationError

from ai_assistant.models import LearningKnowledgeVersion, ProjectLearning, ProjectSource
from ai_assistant.services.facts.workbench_ingest import backfill_source_toc
from ai_assistant.services.facts.workbench_parsers import clean_resource_excerpt, flatten_toc_nodes
from ai_engine import config
from users.workspaces.identity import learner_identity
from . import prompts, source_corpus
from .models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild, LearningBlock, SourceAlignment

logger = logging.getLogger(__name__)

ALIGN_BATCH_SIZE = 28
DEFAULT_CONFIDENCE_THRESHOLD = 0.55
MAX_ALIGNMENTS_PER_ATOM = 2
MOTHER_TREE_EVIDENCE_REASON = '知识母树引用'


def mark_lessons_for_new_evidence(build: KnowledgeTreeBuild, atom_ids: set[int]) -> None:
    if atom_ids:
        AtomMicroLesson.objects.filter(build=build, atom_id__in=atom_ids).update(
            needs_refresh=True, stale_reason='new_source_aligned',
        )


def api_source_kind(source: ProjectSource) -> str:
    if source.source_type == ProjectSource.Type.TEXT and source.metadata.get('source_kind') == 'markdown':
        return 'markdown'
    return source.source_type


def accessible_sources(build: KnowledgeTreeBuild):
    public = Q(owner_scope=ProjectSource.OwnerScope.PLATFORM_CORPUS, project__isnull=True)
    if build.created_by_id is None:
        return ProjectSource.objects.filter(public)
    owned_projects = Q(owner_scope=ProjectSource.OwnerScope.PROJECT, project__user_id=build.created_by_id)
    if build.project_id is not None:
        owned_projects &= Q(project_id=build.project_id) | Q(pk__in=build.sources.values('pk'))
    standalone = Q(owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD, project__isnull=True)
    return ProjectSource.objects.filter(public | (Q(user_id=build.created_by_id) & (standalone | owned_projects)))


def linked_sources(build: KnowledgeTreeBuild):
    return accessible_sources(build).filter(knowledge_tree_builds=build)


def _writable_builds(project):
    status = KnowledgeTreeBuild.Status
    return KnowledgeTreeBuild.objects.filter(created_by_id=project.user_id).filter(
        Q(status=status.COMPLETED) & (Q(project__isnull=True) | Q(project__user_id=project.user_id))
        | Q(status=status.STREAMING, project_id=project.pk)
    )


def project_source_builds(project):
    """Return writable builds attached to the project or one of its visible plans."""
    from ai_assistant.services.state.project_state import unconfirmed_pending_plan, unconfirmed_plan_ids

    candidates = Q(project_id=project.pk)
    plans = ProjectLearning.objects.filter(project=project).values_list('plan', 'pending_plan').first()
    if plans:
        active, pending = plans
        visible_plans = [active]
        if pending.get('plan') and not unconfirmed_pending_plan(project, pending, unconfirmed_plan_ids(project)):
            visible_plans.append(pending['plan'])
        version_ids = [plan['knowledge_path']['version_id'] for plan in visible_plans if plan.get('knowledge_path')]
        build_ids = LearningKnowledgeVersion.objects.filter(
            pk__in=version_ids, knowledge_map__user_id=project.user_id, snapshot__builder__build_id__isnull=False,
        ).values_list('snapshot__builder__build_id', flat=True)
        candidates |= Q(pk__in=list(build_ids))
    return _writable_builds(project).filter(candidates)


def sync_project_sources_to_build(project, build=None, *, block_id=None):
    """Link ready project sources and align any that lack current citations."""
    if not project.user.is_active or learner_identity(project.user) is not None:
        return
    builds = project_source_builds(project) if build is None else _writable_builds(project).filter(pk=build.pk)
    ready_sources = ProjectSource.objects.filter(
        project=project, user_id=project.user_id, owner_scope=ProjectSource.OwnerScope.PROJECT,
        status=ProjectSource.Status.READY,
    ).order_by('created_at', 'pk')
    for build_id in builds.values_list('pk', flat=True):
        with transaction.atomic():
            target = builds.select_for_update(of=('self',)).defer('checkpoint').filter(pk=build_id).first()
            if target is None:
                continue
            streaming = (target.status == KnowledgeTreeBuild.Status.STREAMING
                         or target.requirements.get('streaming_cold_start') is True)
            candidates = ready_sources
            if streaming:
                selected = Q(is_selected=True)
                if target.parent_build_id and target.requirements.get('graph_revision'):
                    selected &= Q(created_at__gt=target.created_at)
                candidates = candidates.filter(selected | Q(pk__in=target.sources.values('pk')))
            sources = list(candidates.select_for_update())
            if not sources:
                continue
            target.sources.add(*sources)
            if target.primary_source_id is None:
                target.primary_source = sources[0]
                target.save(update_fields=('primary_source', 'updated_at'))

        block_ids = None
        if block_id is not None or streaming:
            blocks = target.blocks.filter(materialization_status=LearningBlock.MaterializationStatus.READY)
            if block_id is not None:
                blocks = blocks.filter(pk=block_id)
            block_ids = set(blocks.values_list('pk', flat=True))
            if not block_ids:
                continue
        aligned = build_alignments(target).filter(project_source_id__in=[source.pk for source in sources]).order_by()
        fields = ['project_source_id'] if block_ids is None else ['project_source_id', 'block_id']
        aligned_at = {tuple(row[:-1]): row[-1] for row in aligned.values(*fields).annotate(latest=Max('updated_at'))
                      .values_list(*fields, 'latest')}
        for source in sources:
            scope = None
            if block_ids is None:
                last_alignment = aligned_at.get((source.pk,))
                if last_alignment is not None and last_alignment >= source.updated_at:
                    continue
            else:
                scope = {pk for pk in block_ids if (source.pk, pk) not in aligned_at
                         or aligned_at[(source.pk, pk)] < source.updated_at}
                if not scope:
                    continue
            try:
                align_project_source(target, source, skip_if_current=True, block_ids=scope)
            except Exception:
                logger.exception('Could not align project source %s with knowledge build %s', source.pk, target.pk)


def build_alignments(build: KnowledgeTreeBuild):
    return (
        SourceAlignment.objects.filter(
            build=build, block__build=build,
            project_source__in=linked_sources(build).filter(status=ProjectSource.Status.READY),
        )
        .exclude(project_source__owner_scope=ProjectSource.OwnerScope.PROJECT, source_chunk__isnull=True)
        .exclude(source_chunk__content__regex=f'^{source_corpus.VISUAL_PLACEHOLDER}$')
        .filter(Q(atom__isnull=True) | Q(atom__build=build))
        .select_related('project_source', 'source_chunk', 'block', 'atom')
        .order_by(
            '-is_verified', Case(When(project_source_id=build.primary_source_id, then=0), default=1),
            '-confidence', 'id',
        )
    )


def with_project_source_anchors(project, knowledge):
    """Add live workbench anchors to the project-facing knowledge response."""
    build_id = (knowledge.get('builder') or {}).get('build_id')
    if not build_id:
        return knowledge
    nodes = knowledge['nodes']
    node_ids_by_block = {block_id: node['id'] for node in nodes for block_id in node.get('builder_block_ids', [])}
    if not node_ids_by_block:
        return knowledge
    build = _writable_builds(project).only('id', 'project_id', 'created_by_id', 'primary_source_id').filter(pk=build_id).first()
    if build is None:
        return knowledge
    atom_ids_by_node = {node['id']: {atom['id'] for atom in node.get('builder_atoms', [])} for node in nodes}
    rows = build_alignments(build).filter(
        block_id__in=node_ids_by_block,
        project_source__project=project, project_source__user_id=project.user_id,
        project_source__owner_scope=ProjectSource.OwnerScope.PROJECT,
        source_chunk__source_id=F('project_source_id'),
    ).values_list(
        'block_id', 'atom_id', 'project_source_id', 'project_source__title', 'source_chunk_id', 'source_chunk__locator_label', 'locator',
    )
    anchors = defaultdict(dict)
    for block_id, atom_id, source_id, title, chunk_id, chunk_locator, locator in rows:
        node_id = node_ids_by_block[block_id]
        if atom_id is not None and atom_id not in atom_ids_by_node[node_id]:
            continue
        anchors[node_id].setdefault(source_id, {
            'source_id': str(source_id), 'source_title': title, 'chunk_id': chunk_id, 'locator': chunk_locator or locator,
        })
    if not anchors:
        return knowledge
    return {**knowledge, 'nodes': [
        {**node, 'project_source_anchors': list(anchors[node['id']].values())} if node['id'] in anchors else node
        for node in nodes
    ]}


def alignment_chunk(alignment: SourceAlignment):
    chunk = alignment.source_chunk
    if chunk is not None and chunk.source_id == alignment.project_source_id:
        return chunk
    return None


def _default_role_for_source(source_type: str) -> str:
    if source_type in (
        ProjectSource.Type.BILIBILI_SERIES, ProjectSource.Type.COURSE_ALBUM, ProjectSource.Type.COURSE,
        ProjectSource.Type.EXTERNAL_VIDEO, ProjectSource.Type.UPLOADED_MEDIA,
    ):
        return SourceAlignment.AlignmentRole.VIDEO_LECTURE
    return SourceAlignment.AlignmentRole.PRIMARY_TEXTBOOK


def _tokenize(text: str) -> set[str]:
    low = (text or '').casefold()
    tokens = set(re.findall(r'[a-z0-9_]{2,}', low))
    for seg in re.findall(r'[\u4e00-\u9fff]{2,}', low):
        tokens.add(seg)
        for i in range(len(seg) - 1):
            tokens.add(seg[i:i + 2])
    return tokens


def _heuristic_align_batch(
    atoms_payload: list[dict],
    source_nodes: list[dict],
    raw_sections: dict[str, str],
    default_role: str,
) -> list[dict]:
    """Deterministic lexical fallback when DeepSeek key is absent or a batch call fails."""
    node_tokens = {}
    for node in source_nodes:
        nid = node['node_id']
        haystack = f"{node.get('title', '')} {node.get('locator', '')} {node.get('summary', '')} {raw_sections.get(nid, '')[:400]}"
        node_tokens[nid] = (_tokenize(haystack), haystack.casefold())

    results = []
    for atom in atoms_payload:
        name = (atom['name'] or '').strip()
        name_low = name.casefold()
        query_text = f"{name} {' '.join(atom.get('key_elements') or [])} {atom.get('goal_statement', '')}"
        q_tokens = _tokenize(query_text)
        if not q_tokens:
            continue
        scored = []
        for node in source_nodes:
            nid = node['node_id']
            ntok, hay_low = node_tokens[nid]
            overlap = len(q_tokens & ntok)
            if not overlap:
                continue
            ratio = overlap / max(min(len(q_tokens), 8), 2)
            exact_bonus = 0.35 if (len(name_low) >= 2 and name_low in hay_low) else 0.0
            conf = round(min(0.95, 0.35 + ratio * 0.55 + exact_bonus), 2)
            if conf >= DEFAULT_CONFIDENCE_THRESHOLD:
                scored.append((conf, node))
        scored.sort(key=lambda pair: (-pair[0], pair[1]['node_id']))
        for conf, node in scored[:MAX_ALIGNMENTS_PER_ATOM]:
            reason = f"对应章节《{node['title'][:18]}》覆盖该知识点核心内容"[:30]
            results.append({
                'atom_code': atom['code'],
                'source_node_id': node['node_id'],
                'alignment_role': default_role,
                'match_reason': reason,
                'confidence': conf,
            })
    return results


def _align_batch_via_llm(build: KnowledgeTreeBuild, source: ProjectSource, source_nodes: list[dict], batch: list[dict]) -> list[dict]:
    context = {
        'subject': build.subject,
        'source_title': source.title,
        'source_kind': api_source_kind(source),
        'source_nodes': [
            {
                'node_id': n['node_id'],
                'title': n['title'],
                'locator': n['locator'],
                'summary': n['summary'][:120],
            }
            for n in source_nodes[:120]
        ],
        'atoms': batch,
    }
    response = prompts.ask('source_tree_align', context, operation='knowledge_builder_source_align')
    return response.get('alignments') or []


def build_source_coverage_summary(build: KnowledgeTreeBuild, source: ProjectSource | None = None) -> dict:
    """Compute block and atom coverage statistics for a build or a specific source document."""
    total_blocks = build.blocks.count()
    total_atoms = build.atoms.count()
    qs = build_alignments(build).order_by()
    if source is not None:
        qs = qs.filter(project_source=source)
    aligned_block_ids = set(qs.values_list('block_id', flat=True))
    aligned_atom_ids = set(qs.exclude(atom_id__isnull=True).values_list('atom_id', flat=True))
    return {
        'total_block_count': total_blocks,
        'aligned_block_count': len(aligned_block_ids),
        'total_atom_count': total_atoms,
        'aligned_atom_count': len(aligned_atom_ids),
        'alignment_count': qs.count(),
    }


def align_project_source(
    build: KnowledgeTreeBuild,
    source: ProjectSource,
    *,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    skip_if_current: bool = False,
    block_ids: set[int] | None = None,
) -> dict:
    """Align this build's atoms with the linked source's TOC and chunks."""
    if source.status != ProjectSource.Status.READY or not linked_sources(build).filter(pk=source.pk).exists():
        raise ValidationError('只可对齐当前构建中已解析就绪的主线资料。')
    if source.owner_scope == ProjectSource.OwnerScope.PROJECT:
        source = backfill_source_toc(source)
    source_nodes = flatten_toc_nodes(source.toc_tree)
    chunks_by_node = defaultdict(list)
    for chunk in source.chunks.exclude(section_node_id=''):
        if source_corpus.has_readable_text(chunk):
            chunks_by_node[chunk.section_node_id].append(chunk)
    node_by_id = {n['node_id']: n for n in source_nodes}
    descendant_chunks = defaultdict(list)
    for node in reversed(source_nodes):
        node_id = node['node_id']
        if node['parent_id'] is not None:
            descendant_chunks[node['parent_id']].extend(chunks_by_node[node_id] + descendant_chunks[node_id])
    raw_sections = {node_id: chunks[0].content for node_id, chunks in chunks_by_node.items() if chunks}
    default_role = _default_role_for_source(source.source_type)

    assignments = BlockStepAtom.objects.filter(step__block__build=build, atom__build=build,
        step__block__materialization_status=LearningBlock.MaterializationStatus.READY)
    if block_ids is not None:
        assignments = assignments.filter(step__block_id__in=block_ids)
    assignments = assignments.select_related('atom', 'step__block').order_by(
        'step__block__order', 'step__step_index', 'position', 'pk',
    )
    atom_meta_by_code = {}
    atom_payloads = []
    for row in assignments:
        atom = row.atom
        if atom.code in atom_meta_by_code:
            continue
        atom_meta_by_code[atom.code] = (row.step.block, atom)
        atom_payloads.append({
            'code': atom.code,
            'block_title': row.step.block.short_title,
            'name': atom.name,
            'goal_statement': atom.goal_statement[:180],
            'key_elements': list(atom.key_elements or [])[:6],
        })

    if not source_nodes or not atom_payloads:
        return {
            'source_id': str(source.pk),
            'used_ai': False,
            'created_count': 0,
            'coverage': build_source_coverage_summary(build, source),
            'alignments': [],
        }

    batches = [atom_payloads[i:i + ALIGN_BATCH_SIZE] for i in range(0, len(atom_payloads), ALIGN_BATCH_SIZE)]
    used_ai = config.model_provider_configured('knowledge_builder_source_align')
    raw_items: list[dict] = []

    if used_ai:
        def _run_batch(batch):
            try:
                return _align_batch_via_llm(build, source, source_nodes, batch)
            except Exception as exc:
                logger.warning('Tree-to-Tree LLM align batch failed, using lexical fallback: %s', exc)
                return _heuristic_align_batch(batch, source_nodes, raw_sections, default_role)

        if len(batches) == 1:
            raw_items.extend(_run_batch(batches[0]))
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
                for batch_result in pool.map(_run_batch, batches):
                    raw_items.extend(batch_result)
    else:
        for batch in batches:
            raw_items.extend(_heuristic_align_batch(batch, source_nodes, raw_sections, default_role))

    # Validate node_ids against real source nodes, enforce per-atom cap and confidence threshold.
    per_atom_best: dict[str, list[dict]] = {}
    for item in raw_items:
        code = str(item.get('atom_code') or '').strip()
        nid = str(item.get('source_node_id') or '').strip()
        if code not in atom_meta_by_code or nid not in node_by_id:
            continue
        try:
            conf = float(item.get('confidence', 0.0))
        except (TypeError, ValueError):
            continue
        if not confidence_threshold <= conf <= 1.0:
            continue
        role = str(item.get('alignment_role') or default_role).strip()
        if role not in SourceAlignment.AlignmentRole.values:
            role = default_role
        reason = clean_resource_excerpt(str(item.get('match_reason') or ''), max_len=60)[:30]
        per_atom_best.setdefault(code, []).append({
            'source_node_id': nid,
            'alignment_role': role,
            'match_reason': reason,
            'confidence': round(conf, 3),
        })

    created_count = 0
    with transaction.atomic():
        build = KnowledgeTreeBuild.objects.select_for_update().defer('checkpoint').get(pk=build.pk)
        current_source = linked_sources(build).select_for_update(of=('self',)).filter(pk=source.pk).first()
        if current_source is None:
            raise ValidationError('该资料已从当前构建移除。')
        if current_source.status != ProjectSource.Status.READY or current_source.updated_at != source.updated_at:
            raise ValidationError('该资料在对齐期间已更新，请重新对齐。')
        source_rows = SourceAlignment.objects.filter(build=build, project_source=source)
        current = build_alignments(build).filter(project_source=source)
        scoped_blocks = block_ids
        if scoped_blocks is not None:
            if skip_if_current:
                scoped_blocks = scoped_blocks.difference(current.filter(updated_at__gte=source.updated_at)
                    .values_list('block_id', flat=True))
            assignments = assignments.filter(step__block_id__in=scoped_blocks)
            source_rows = source_rows.filter(block_id__in=scoped_blocks)
        elif skip_if_current and current.filter(updated_at__gte=source.updated_at).exists():
            return {
                'source_id': str(source.pk), 'used_ai': used_ai, 'created_count': 0,
                'coverage': build_source_coverage_summary(build, source), 'alignments': list(current),
            }
        # An adjustment may have removed atom assignments during the source request.
        valid_assignments = set(assignments.values_list('step__block_id', 'atom_id'))
        # Re-alignment replaces its own suggestions and preserves the tree's original citations.
        suggestions = source_rows.filter(is_verified=False).exclude(match_reason=MOTHER_TREE_EVIDENCE_REASON)
        preserved_keys = set(
            source_rows.exclude(pk__in=suggestions.values('pk')).values_list('block_id', 'atom_id', 'source_node_id')
        )
        prior_suggestions = {(row.block_id, row.atom_id, row.source_node_id): row for row in suggestions}
        prior_chunks = set(source_rows.values_list('atom_id', 'source_chunk_id'))
        affected_atoms = set()

        for code, candidates in per_atom_best.items():
            block, atom = atom_meta_by_code[code]
            if (block.pk, atom.pk) not in valid_assignments:
                continue
            atom_tokens = _tokenize(f"{atom.name} {atom.goal_statement} {' '.join(atom.key_elements or [])}")
            dedup = {}
            for cand in sorted(candidates, key=lambda c: -c['confidence']):
                dedup.setdefault(cand['source_node_id'], cand)
            for cand in list(dedup.values())[:MAX_ALIGNMENTS_PER_ATOM]:
                nid = cand['source_node_id']
                key = (block.pk, atom.pk, nid)
                if key in preserved_keys:
                    continue
                node = node_by_id[nid]
                chunk = max(
                    chunks_by_node[nid] or descendant_chunks[nid],
                    key=lambda entry: len(atom_tokens & _tokenize(entry.content)),
                    default=None,
                )
                if chunk is None and source.owner_scope == ProjectSource.OwnerScope.PROJECT:
                    continue
                section_text = chunk.content if chunk else node.get('summary') or node['title']
                excerpt = clean_resource_excerpt(section_text, max_len=300)
                cited_node = node_by_id[chunk.section_node_id] if chunk else node
                source_url = cited_node.get('url') or source.source_url
                fields = dict(
                    source_chunk=chunk,
                    section_title=node['title'][:240],
                    locator=((chunk.locator_label if chunk else '') or node.get('locator') or node['title'])[:160],
                    source_url=source_url[:1000],
                    excerpt_quote=excerpt,
                    alignment_role=cand['alignment_role'],
                    match_reason=cand['match_reason'],
                    confidence=cand['confidence'],
                )
                if previous := prior_suggestions.pop(key, None):
                    for field, value in fields.items():
                        setattr(previous, field, value)
                    previous.save(update_fields=(*fields, 'updated_at'))
                else:
                    SourceAlignment.objects.create(
                        build=build, project_source=source, block=block, atom=atom, source_node_id=nid, **fields,
                    )
                    created_count += 1
                if chunk is not None and (atom.pk, chunk.pk) not in prior_chunks:
                    affected_atoms.add(atom.pk)

        suggestions.filter(pk__in=[row.pk for row in prior_suggestions.values()]).delete()
        mark_lessons_for_new_evidence(build, affected_atoms)

    all_rows = list(build_alignments(build).filter(project_source=source))
    return {
        'source_id': str(source.pk),
        'used_ai': used_ai,
        'created_count': created_count,
        'coverage': build_source_coverage_summary(build, source),
        'alignments': all_rows,
    }
