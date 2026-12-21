"""Publish a small graph first, then publish its learnable entry block."""

import logging
from time import monotonic

from django.db import transaction
from django.utils import timezone

from ai_assistant.models import ConversationProject
from ai_engine.config import instance_codex_config, get_timeout_policy
from ai_engine.transport import provider_scope

from . import prompts
from .archetypes import get_profile
from .canonical_ir import validate_checkpoint_block
from .comparison_stage import comparison_anatomy_script
from .exceptions import AIResponseError, InvariantViolationError
from .graph_math import _block_neighbors, _cycle, _reachable_blocks, layers_for
from .llm_runtime import _call_with_transport_retry
from .micro_lesson_service import (
    resolve_learner_level,
    sanitize_micro_lesson_comparison,
    sanitize_micro_lesson_decision,
    sanitize_micro_lesson_key_terms,
    sanitize_micro_lesson_quick_check,
)
from .models import AtomMicroLesson, BlockEdge, KnowledgeTreeBuild, LearningBlock, TreeModule
from .public_asset_service import compute_atom_difficulty
from .source_corpus import streaming_source_preview


SEED_STAGE = 'streaming_seed'
ENTRY_STAGE = 'streaming_entry'
BLOCK_COUNTS = {
    'quick_concept': (5, 6),
    'hands_on': (6, 10),
    'deep_exam': (10, 16),
}
COLD_START_REQUEST_WINDOW_SECONDS = 15
MIN_REPAIR_WINDOW_SECONDS = 4.0

logger = logging.getLogger(__name__)


def _ask(name, context, *, deadline, checkpoint, max_tokens):
    def ask(tool, payload, operation):
        return prompts.ask(
            tool, payload, operation, max_attempts=1, max_tokens=max_tokens,
            temperature=0.2, deadline=deadline, check_active=checkpoint.check_owner,
        )

    with provider_scope(deadline=deadline, check_active=checkpoint.check_owner):
        return _call_with_transport_retry(ask, name, context)


def _graph_summary(reply):
    if not isinstance(reply, dict):
        return {}
    blocks = reply.get('blocks')
    edges = reply.get('edges')
    block_rows = blocks[:16] if isinstance(blocks, list) else []
    edge_rows = edges[:22] if isinstance(edges, list) else []
    return {
        'block_codes': [str(row.get('code'))[:16] for row in block_rows if isinstance(row, dict)],
        'edges': [(str(row.get('from_block'))[:16], str(row.get('to_block'))[:16])
                  for row in edge_rows if isinstance(row, dict)],
    }


def _request_with_repair(name, context, validate, *, deadline, checkpoint, max_tokens):
    for attempt in (1, 2):
        reply = None
        try:
            reply = _ask(name, context, deadline=deadline, checkpoint=checkpoint, max_tokens=max_tokens)
            return validate(reply)
        except (AIResponseError, InvariantViolationError) as error:
            previous = reply if reply is not None else getattr(error, 'parsed_payload', None)
            issues = getattr(error, 'issues', ()) or [{
                'path': '$', 'rule': getattr(error, 'error_category', 'invariant'), 'message': str(error),
            }]
            details = {
                'build_id': checkpoint.build.pk, 'stage': name, 'attempt': attempt, 'validation_errors': issues,
            }
            if name == SEED_STAGE:
                details.update(_graph_summary(previous))
            logger.warning('Streaming knowledge tree response rejected %s', details, extra=details)
            if attempt == 2 or deadline - monotonic() < MIN_REPAIR_WINDOW_SECONDS:
                raise
            context = {**context, 'validation_errors': issues}
            if previous is not None:
                context['previous_reply'] = previous


def _validate_entry(result, *, interest=False):
    if interest:
        return {key: value for key, value in result.items() if key != 'quick_check'}
    quick_check = result['quick_check']
    options = quick_check['options']
    keys = {option['key'] for option in options}
    labels = {option['label'].strip() for option in options}
    if len(keys) != len(options):
        raise InvariantViolationError('B01 快检题的选项编号不能重复')
    if len(labels) != len(options):
        raise InvariantViolationError('B01 快检题的选项文本不能重复')
    if (answer := quick_check['answer']) not in keys:
        raise InvariantViolationError(f'B01 快检题的答案 {answer!r} 必须在选项编号中')
    return result


def _normalize_and_validate_graph(result, block_count):
    blocks = result['blocks']
    min_blocks, max_blocks = block_count
    if not min_blocks <= len(blocks) <= max_blocks:
        raise InvariantViolationError(f'流式骨架有 {len(blocks)} 个学习块，要求 {min_blocks}–{max_blocks} 个')
    codes = [block['code'] for block in blocks]
    if codes != [f'B{index:02}' for index in range(1, len(blocks) + 1)]:
        raise InvariantViolationError(f'流式骨架必须从 B01 开始连续编号，实际编号为 {codes}')

    known_codes = set(codes)
    pairs = dict.fromkeys((edge['from_block'], edge['to_block']) for edge in result['edges'])
    unknown_edges = [(source, target) for source, target in pairs if {source, target} - known_codes]
    if unknown_edges:
        unknown_codes = sorted({code for edge in unknown_edges for code in edge} - known_codes)
        raise InvariantViolationError(f'骨架连线引用未知块 unknown_blocks={unknown_codes}，对应边={unknown_edges}')
    if self_loops := [source for source, target in pairs if source == target]:
        raise InvariantViolationError(f'骨架存在自环，自环节点={self_loops}')
    if entry_predecessors := [source for source, target in pairs if target == 'B01']:
        raise InvariantViolationError(f'B01 是唯一入口，不能有前置入边，前置块={entry_predecessors}')

    edges = [{'from_block': source, 'to_block': target} for source, target in pairs]
    directed_edges = [{**edge, 'edge_kind': 'unidirectional'} for edge in edges]
    selected = range(len(directed_edges))
    try:
        layers, _ = layers_for(codes, directed_edges, selected)
    except InvariantViolationError as error:
        cycle = _cycle(codes, directed_edges, selected)
        path = [edges[cycle[0]]['from_block'], *(edges[index]['to_block'] for index in cycle)]
        raise InvariantViolationError('骨架存在有向环，cycle_path=' + ' -> '.join(path)) from error

    reachable = _reachable_blocks(['B01'], _block_neighbors(directed_edges, selected))
    if unreachable := [code for code in codes if code not in reachable]:
        raise InvariantViolationError(f'骨架存在从 B01 不可达的块，unreachable_blocks={unreachable}')

    return {
        **result,
        'blocks': [
            {**block, 'layer': layers[block['code']], 'is_entry_block': block['code'] == 'B01'}
            for block in blocks
        ],
        'edges': edges,
    }


@transaction.atomic
def _persist_skeleton(checkpoint, result):
    build = checkpoint._locked_owner()
    blocks = LearningBlock.objects.bulk_create([
        LearningBlock(
            build=build, order=order, narrative_summary=row['core_question'],
            materialization_status=LearningBlock.MaterializationStatus.SKELETON, **row,
        )
        for order, row in enumerate(result['blocks'])
    ])
    TreeModule.objects.bulk_create([
        TreeModule(build=build, code=block.code, title=block.short_title,
                   path=block.short_title, depth=1, order=block.order)
        for block in blocks
    ])
    by_code = {block.code: block for block in blocks}
    BlockEdge.objects.bulk_create([
        BlockEdge(build=build, from_block=by_code[edge['from_block']], to_block=by_code[edge['to_block']],
                  edge_kind='unidirectional')
        for edge in result['edges']
    ])
    build.planned_blocks = len(blocks)
    build.last_progress_at = timezone.now()
    build.save(update_fields=['planned_blocks', 'last_progress_at', 'updated_at'])
    return by_code['B01']


def _entry_content(module, entry, result):
    steps = []
    atoms = []
    edges = []
    roles = ('核心直觉', '具体应用', '判断边界')
    for index, row in enumerate(result['steps'], 1):
        code = f'{entry.code}-A{index}'
        atoms.append({
            'code': code, 'module_code': module.code, 'name': row['atom_name'],
            'goal_statement': row['explanation'], 'parent_path': module.path,
            'goal_type': '概念辨析' if index == 1 else '机制分析',
            'granularity_minutes': 3, 'cognitive_level': '理解',
            'key_elements': row['key_elements'], 'order': index - 1,
            'kind': '概念', 'overview_role': 'intro' if index == 1 else 'concrete',
            'point_question': ((result.get('quick_check') or {}).get('question') or entry.core_question)
            if index == 1 else f"如何理解{row['atom_name']}？",
            'parent_question': entry.core_question,
        })
        steps.append({
            'step_index': index, 'step_title': row['step_title'], 'step_role': roles[index - 1],
            'core_atoms': [code], 'extension_atoms': [], 'intra_lines': [],
        })
        if index > 1:
            edges.append({
                'from_atom': atoms[index - 2]['code'], 'to_atom': code, 'edge_strength': 'strong',
                'relation_label': '学习顺序', 'rationale': row['step_title'],
            })
    return {
        'atoms': atoms, 'atom_edges': edges,
        'plan': {'steps': steps, 'narrative_summary': '\n'.join(
            f"{atom['name']} · {atom['goal_statement']}" for atom in atoms
        )},
        'interfaces': [],
    }


def _warm_entry_lesson(build, atom, result):
    comparison = sanitize_micro_lesson_comparison(result['comparison_table'])
    if comparison is None:
        raise AIResponseError('入口微课缺少有效的情景对比表。')
    hook = result['hook_summary'].strip()
    stage_script = comparison_anatomy_script(comparison['payload'], hook)
    if stage_script is None:
        raise AIResponseError('入口微课缺少有效的对比舞台。')
    tier, _ = compute_atom_difficulty(atom)
    nodes = [{'id': 'root', 'label': atom.name, 'highlight': True}]
    edges = []
    for index, element in enumerate(atom.key_elements, 1):
        node_id = f'element{index}'
        nodes.append({'id': node_id, 'label': element})
        edges.append({'from': 'root', 'to': node_id, 'label': '要点'})
    AtomMicroLesson.objects.create(
        build=build, atom=atom, difficulty_tier=tier,
        learner_level=resolve_learner_level(build), style='balanced',
        hook_summary=hook, narration_script=atom.goal_statement, stage_script=stage_script,
        scenario_decision=sanitize_micro_lesson_decision(result['scenario_decision']),
        quick_check=None if build.is_interest_learning else sanitize_micro_lesson_quick_check(result['quick_check']),
        key_terms=sanitize_micro_lesson_key_terms(result['key_terms']), visuals=[{
            'type': 'concept_diagram',
            'payload': {'title': atom.name, 'layout': 'hierarchy', 'nodes': nodes, 'edges': edges},
        }, comparison],
    )


@transaction.atomic
def _publish_entry(checkpoint, entry_id, result):
    from ai_assistant.services.state.knowledge.knowledge_build_path import sync_streaming_project_path

    from .streaming_queue import persist_streaming_block_content

    if checkpoint.build.project_id:
        ConversationProject.objects.select_for_update(no_key=True).filter(pk=checkpoint.build.project_id).first()
    build = checkpoint._locked_owner()
    entry = build.blocks.get(pk=entry_id, materialization_status=LearningBlock.MaterializationStatus.SKELETON)
    module = build.modules.get(code=entry.code)
    if build.archetype == 'auto':
        intent = build.requirements['intent_mode']
        build.archetype = 'taskflow_diagnostic_tree' if intent == 'hands_on' else 'institution_mechanism_theory'
    profile = get_profile(build.archetype)
    generated = _entry_content(module, entry, result)
    validate_checkpoint_block(
        generated, block={
            'code': entry.code, 'short_title': entry.short_title,
            'core_question': entry.core_question, 'module_code': module.code,
        }, module={'code': module.code, 'title': module.title, 'path': module.path},
        predecessors=(), chunks=(), profile=profile,
    )
    atoms = persist_streaming_block_content(build, entry, module, generated)
    if build.requirements.get('teaching_protocol') != 'ulp-v7':
        _warm_entry_lesson(build, atoms['B01-A1'], result)
    entry.materialization_status = LearningBlock.MaterializationStatus.READY
    entry.priority = 0
    entry.save(update_fields=['materialization_status', 'priority'])
    build.completed_blocks = 1
    build.current_stage = 'streaming_blocks'
    build.status = KnowledgeTreeBuild.Status.STREAMING
    build.dispatch_profile = profile.as_dict()
    build.build_track = (KnowledgeTreeBuild.BuildTrack.FAST if build.sources.exists()
                         else KnowledgeTreeBuild.BuildTrack.UNGROUNDED)
    build.run_id = None
    build.checkpoint = {}
    build.priority_block_codes = [code for code in build.priority_block_codes if code != entry.code]
    build.last_progress_at = timezone.now()
    build.save(update_fields=[
        'completed_blocks', 'current_stage', 'status', 'run_id', 'checkpoint', 'last_progress_at', 'updated_at',
        'archetype', 'dispatch_profile', 'build_track', 'priority_block_codes',
    ])
    if build.project_id:
        sync_streaming_project_path(build)
    return build


def run_streaming_seed(build, checkpoint, stage):
    window = COLD_START_REQUEST_WINDOW_SECONDS
    if instance_codex_config():
        window = get_timeout_policy('knowledge_tree_dispatch', structured=True).attempt_hard_timeout
    deadline = monotonic() + window
    if checkpoint.deadline is not None:
        deadline = min(deadline, checkpoint.deadline)
    entry = build.blocks.filter(is_entry_block=True).first()
    stage(SEED_STAGE if entry is None else ENTRY_STAGE)
    anchors = {key: build.requirements[key] for key in ('intent_mode', 'baseline_level', 'custom_note')
               if key in build.requirements}
    block_count = BLOCK_COUNTS[anchors['intent_mode']]
    revision_count = build.requirements.get('graph_revision_block_count')
    if build.parent_build_id and type(revision_count) is int and 1 <= revision_count <= 20:
        block_count = (revision_count, revision_count)
    requirements = {key: value for key, value in build.requirements.items()
                    if key not in anchors and key != 'streaming_cold_start'}
    context = {
        'subject': build.subject, **anchors, 'requirements': requirements,
        'source_preview': streaming_source_preview(build),
    }
    if entry is None:
        seed_context = {**context, 'block_count': list(block_count)}
        if build.parent_build_id and requirements.get('graph_revision'):
            previous = list(LearningBlock.objects.filter(
                build_id=build.parent_build_id, build__created_by_id=build.created_by_id,
                build__project_id=build.project_id,
            ).values('code', 'short_title', 'core_question')[:20])
            previous_codes = [block['code'] for block in previous]
            seed_context['previous_outline'] = previous
            seed_context['previous_edges'] = list(BlockEdge.objects.filter(
                build_id=build.parent_build_id, is_retained=True,
                from_block__code__in=previous_codes, to_block__code__in=previous_codes,
            ).values_list('from_block__code', 'to_block__code'))
        result = _request_with_repair(
            SEED_STAGE, seed_context,
            lambda reply: _normalize_and_validate_graph(reply, block_count),
            deadline=deadline, checkpoint=checkpoint,
            max_tokens=800 if block_count[1] <= 6 else 100 * block_count[1],
        )
        entry = _persist_skeleton(checkpoint, result)
        stage(ENTRY_STAGE)
    guided = requirements.get('teaching_protocol') == 'ulp-v7'
    result = _request_with_repair(ENTRY_STAGE, {
        **context, 'block': {'code': entry.code, 'short_title': entry.short_title, 'core_question': entry.core_question},
    }, lambda reply: reply if guided else _validate_entry(reply, interest=build.is_interest_learning),
        deadline=deadline, checkpoint=checkpoint, max_tokens=1500)
    checkpoint.check_window()
    return _publish_entry(checkpoint, entry.pk, result)
