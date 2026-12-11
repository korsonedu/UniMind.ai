"""Publish a small graph first, then publish its learnable entry block."""

from time import monotonic

from django.db import transaction
from django.utils import timezone

from ai_assistant.models import ConversationProject

from . import prompts
from .archetypes import get_profile
from .canonical_ir import validate_checkpoint_block
from .comparison_stage import comparison_anatomy_script
from .exceptions import AIResponseError, InvariantViolationError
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


def _ask(name, context, *, deadline, checkpoint, max_tokens):
    return prompts.ask(
        name, context, 'knowledge_tree_dispatch', max_attempts=1, max_tokens=max_tokens,
        temperature=0.2, deadline=deadline, check_active=checkpoint.check_owner,
    )


def _validate_graph(result, block_count):
    blocks = result['blocks']
    if not block_count[0] <= len(blocks) <= block_count[1]:
        raise InvariantViolationError('流式骨架的学习块数量超出当前目标范围')
    codes = [block['code'] for block in blocks]
    if codes != [f'B{index:02}' for index in range(1, len(blocks) + 1)]:
        raise InvariantViolationError('流式骨架必须从 B01 开始连续编号')
    if (not blocks[0]['is_entry_block'] or blocks[0]['layer'] != 1
            or any(block['is_entry_block'] or block['layer'] == 1 for block in blocks[1:])):
        raise InvariantViolationError('流式骨架只能有一个起点 B01')
    layers = {block['code']: block['layer'] for block in blocks}
    edges = {(edge['from_block'], edge['to_block']) for edge in result['edges']}
    if len(edges) != len(result['edges']) or any(
        source not in layers or target not in layers or layers[source] >= layers[target]
        for source, target in edges
    ):
        raise InvariantViolationError('骨架连线必须唯一，从已规划的低层块指向高层块')
    # Every non-entry block has a predecessor, and layers strictly decrease
    # backwards, so all branches lead back to the same entry block.
    if {target for _, target in edges} != set(codes[1:]):
        raise InvariantViolationError('骨架上的每条分支都必须从 B01 可达')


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
            'point_question': result['quick_check']['question'] if index == 1 else f"如何理解{row['atom_name']}？",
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
        quick_check=sanitize_micro_lesson_quick_check(result['quick_check']),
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
    deadline = monotonic() + COLD_START_REQUEST_WINDOW_SECONDS
    if checkpoint.deadline is not None:
        deadline = min(deadline, checkpoint.deadline)
    entry = build.blocks.filter(is_entry_block=True).first()
    stage(SEED_STAGE if entry is None else ENTRY_STAGE)
    anchors = {key: build.requirements[key] for key in ('intent_mode', 'baseline_level', 'custom_note')
               if key in build.requirements}
    block_count = BLOCK_COUNTS[anchors['intent_mode']]
    context = {'subject': build.subject, **anchors, 'source_preview': streaming_source_preview(build)}
    if entry is None:
        result = _ask(SEED_STAGE, {**context, 'block_count': list(block_count)},
                      deadline=deadline, checkpoint=checkpoint,
                      max_tokens=800 if block_count[1] <= 6 else 100 * block_count[1])
        _validate_graph(result, block_count)
        entry = _persist_skeleton(checkpoint, result)
        stage(ENTRY_STAGE)
    result = _ask(ENTRY_STAGE, {
        **context, 'block': {'code': entry.code, 'short_title': entry.short_title, 'core_question': entry.core_question},
    }, deadline=deadline, checkpoint=checkpoint, max_tokens=1500)
    quick_check = result['quick_check']
    options = {option['key'] for option in quick_check['options']}
    labels = {option['label'].strip() for option in quick_check['options']}
    if len(options) != len(quick_check['options']) or len(labels) != len(options) or quick_check['answer'] not in options:
        raise InvariantViolationError('B01 快检题必须有不同的选项和唯一正确答案')
    checkpoint.check_window()
    return _publish_entry(checkpoint, entry.pk, result)
