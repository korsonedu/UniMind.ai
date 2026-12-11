"""Generate and publish one streaming block at a time."""

from collections import defaultdict
from functools import partial
from time import monotonic

from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone

from ai_assistant.models import ConversationProject
from .archetypes import get_profile
from .block_internals import _error_detail, generate_block_internals
from .canonical_ir import validate_checkpoint_block
from .exceptions import StaleBuildAttempt
from .models import (
    BlockStep,
    BlockStepAtom,
    CrossBlockInterface,
    KnowledgeTreeBuild,
    LearningBlock,
    TreeAtomEdge,
    TreeAtomPoint,
)

MATERIALIZATION = LearningBlock.MaterializationStatus
ACTIVE_TASKS = 'streaming_block_tasks'
INTERFACE_DRAFTS = 'streaming_interfaces'
ADAPTATION_INSTRUCTIONS = (
    '以 effective_depth 决定当前块所需的术语、抽象程度和前置解释。'
    '掌握、快进信号多时压缩熟悉内容，增加推导和边界案例。'
    'intuition_requests 较多时先讲具体例子与直觉，缩小推理步幅。'
    '涉及 misconception_tags 时明确区分易混概念，并用反例检查理解。'
    'intent_mode 决定侧重概念直觉、实际操作或系统复习。'
)


def _candidates(build, concurrency):
    active = build.blocks.filter(materialization_status=MATERIALIZATION.GENERATING).count()
    slots = concurrency - active
    if slots <= 0:
        return []
    order = ['-priority', 'layer', 'order', 'pk']
    if build.priority_block_codes:
        order.insert(0, Case(
            *(When(code=code, then=Value(index)) for index, code in enumerate(build.priority_block_codes)),
            default=Value(len(build.priority_block_codes)), output_field=IntegerField(),
        ))
    return list(build.blocks.filter(materialization_status=MATERIALIZATION.SKELETON)
                .order_by(*order).values_list('pk', flat=True)[:slots])


@transaction.atomic
def queued_block_ids(build_id, concurrency):
    build = KnowledgeTreeBuild.objects.select_for_update().filter(pk=build_id).first()
    if build is None or build.status != KnowledgeTreeBuild.Status.STREAMING:
        return []
    return _candidates(build, concurrency)


@transaction.atomic
def claim_block(build_id, block_id, owner, attempt, *, redelivered, concurrency):
    build = KnowledgeTreeBuild.objects.select_for_update().filter(
        pk=build_id, status=KnowledgeTreeBuild.Status.STREAMING,
    ).first()
    if build is None:
        return None
    block = build.blocks.filter(pk=block_id).first()
    if block is None:
        return None
    active = build.checkpoint.setdefault(ACTIVE_TASKS, {})
    if block.materialization_status == MATERIALIZATION.SKELETON:
        if attempt != 0 or block_id not in _candidates(build, concurrency):
            return None
    elif block.materialization_status == MATERIALIZATION.GENERATING:
        expected = active.get(block.code)
        if expected is None or expected['owner'] != owner:
            return None
        if redelivered and attempt <= expected['attempt']:
            attempt = expected['attempt'] + int(expected['started'])
        elif attempt != expected['attempt'] or expected['started']:
            return None
    else:
        return None
    block.materialization_status = MATERIALIZATION.GENERATING
    block.save(update_fields=['materialization_status'])
    active[block.code] = {'owner': owner, 'attempt': attempt, 'started': True}
    build.save(update_fields=['checkpoint', 'updated_at'])
    return build, block, attempt


def _owns_attempt(build, block_id, owner, attempt):
    if build is None or build.status != KnowledgeTreeBuild.Status.STREAMING:
        return None
    block = build.blocks.filter(pk=block_id, materialization_status=MATERIALIZATION.GENERATING).first()
    if block is None:
        return None
    state = build.checkpoint.get(ACTIVE_TASKS, {}).get(block.code)
    if state != {'owner': owner, 'attempt': attempt, 'started': True}:
        return None
    return block


def ensure_active(build_id, block_id, owner, attempt):
    build = KnowledgeTreeBuild.objects.only('status', 'checkpoint').filter(pk=build_id).first()
    if not _owns_attempt(build, block_id, owner, attempt):
        raise StaleBuildAttempt('streaming block attempt is no longer current')


@transaction.atomic
def prepare_block_retry(build_id, block_id, owner, attempt):
    build = KnowledgeTreeBuild.objects.select_for_update().filter(pk=build_id).first()
    block = _owns_attempt(build, block_id, owner, attempt)
    if block is None:
        return False
    build.checkpoint[ACTIVE_TASKS][block.code] = {'owner': owner, 'attempt': attempt + 1, 'started': False}
    build.save(update_fields=['checkpoint', 'updated_at'])
    return True


@transaction.atomic
def fail_block(build_id, block_id, owner, attempt, error):
    build = KnowledgeTreeBuild.objects.select_for_update().filter(
        pk=build_id, status=KnowledgeTreeBuild.Status.STREAMING,
    ).first()
    if build is None:
        return False
    block = build.blocks.filter(pk=block_id, materialization_status=MATERIALIZATION.GENERATING).first()
    if block is None:
        return False
    state = build.checkpoint.get(ACTIVE_TASKS, {}).get(block.code)
    if not state or state['owner'] != owner or state['attempt'] != attempt:
        return False
    del build.checkpoint[ACTIVE_TASKS][block.code]
    build.priority_block_codes = [code for code in build.priority_block_codes if code != block.code]
    build.last_progress_at = timezone.now()
    build.save(update_fields=['checkpoint', 'priority_block_codes', 'last_progress_at', 'updated_at'])
    block.materialization_status = MATERIALIZATION.FAILED
    block.materialization_error = error.replace('\0', '')[:1500]
    block.priority = 0
    block.save(update_fields=['materialization_status', 'materialization_error', 'priority'])
    return True


def generate_streaming_block(build, block):
    from ai_engine.config import get_model_for_task, knowledge_tree_fallback_model
    from ai_engine.observability import log_ai_operation
    from .mother_tree_engine import PROMPT_OPERATIONS, _call_with_transport_retry, _check_scope, _default_ask
    from .source_corpus import streaming_source_preview

    module = build.modules.get(code=block.code)
    profile = get_profile(build.archetype)
    predecessors = []
    pending_prerequisites = []
    incoming = build.block_edges.filter(to_block=block, is_retained=True).select_related(
        'from_block',
    ).prefetch_related('from_block__steps__step_atoms__atom').order_by(
        'from_block__layer', 'from_block__order', 'from_block_id',
    )
    for edge in incoming:
        predecessor = edge.from_block
        summary = {'code': predecessor.code, 'short_title': predecessor.short_title,
                   'core_question': predecessor.core_question}
        if predecessor.materialization_status != MATERIALIZATION.READY:
            pending_prerequisites.append(summary)
            continue
        summary['core_atoms'] = [{'code': member.atom.code, 'name': member.atom.name}
                                 for step in predecessor.steps.all() for member in step.step_atoms.all()
                                 if member.membership_type == 'core']
        predecessors.append(summary)

    block_data = {
        'code': block.code, 'short_title': block.short_title, 'core_question': block.core_question,
        'module_code': module.code, 'is_entry_block': block.is_entry_block, 'layer': block.layer,
    }
    preview = streaming_source_preview(build)
    build.refresh_from_db(fields=['learner_signal'])
    context = {
        'subject': build.subject, 'requirements': build.requirements, 'track': build.build_track,
        'source_preview': preview, 'learner_signal': build.learner_signal,
        'pending_prerequisites': pending_prerequisites,
        'learner_adaptation': ADAPTATION_INSTRUCTIONS,
    }
    validate = partial(
        validate_checkpoint_block, block=block_data,
        module={'code': module.code, 'path': module.path, 'title': module.title, 'depth': module.depth,
                'parent_code': '', 'order': module.order},
        predecessors=predecessors, chunks=(), profile=profile,
    )

    fallback_model = knowledge_tree_fallback_model()

    def call(name, payload):
        return _call_with_transport_retry(_default_ask, name, payload)

    def escalate(name, payload, error):
        operation = PROMPT_OPERATIONS[name]
        reason = _error_detail(error, 'error_category', 'validation_failed')
        started = monotonic()
        _check_scope()
        succeeded = False
        try:
            result = _default_ask(name, payload, operation, model_override=fallback_model)
            _check_scope()
            succeeded = True
            return result
        finally:
            log_ai_operation(
                'knowledge_tree.model_escalation', succeeded, (monotonic() - started) * 1000, reason,
                metadata={
                    'escalated': True, 'tool': name, 'block_code': block.code,
                    'from_model': get_model_for_task(operation)['model'], 'to_model': fallback_model,
                    'reason': reason, 'request_id': _error_detail(error, 'request_id'),
                },
            )

    generated = generate_block_internals(
        call, context, block_data, module.path, predecessors, (), profile,
        validate_checkpoint=validate, fallback_call=escalate if fallback_model else None,
    )
    return module, generated


def persist_streaming_block_content(build, block, module, generated):
    """Publish validated internals without changing the skeleton's identity."""
    from .pipeline import ATOM_EDGE_FIELDS, ATOM_FIELDS, STEP_FIELDS, _values

    atoms = TreeAtomPoint.objects.bulk_create([
        TreeAtomPoint(build=build, module=module, code=row['code'], **_values(row, ATOM_FIELDS))
        for row in generated['atoms']
    ])
    by_code = {atom.code: atom for atom in atoms}
    TreeAtomEdge.objects.bulk_create([
        TreeAtomEdge(build=build, from_atom=by_code[row['from_atom']], to_atom=by_code[row['to_atom']],
                     **_values(row, ATOM_EDGE_FIELDS))
        for row in generated['atom_edges']
    ])
    plans = generated['plan']['steps']
    steps = BlockStep.objects.bulk_create([
        BlockStep(block=block, step_index=plan['step_index'], **_values(plan, STEP_FIELDS)) for plan in plans
    ])
    BlockStepAtom.objects.bulk_create([
        BlockStepAtom(step=step, atom=by_code[code], membership_type=membership, position=position)
        for step, plan in zip(steps, plans, strict=True)
        for membership in ('core', 'extension')
        for position, code in enumerate(plan[f'{membership}_atoms'])
    ])
    block.narrative_summary = generated['plan']['narrative_summary']
    block.save(update_fields=['narrative_summary'])
    return by_code


def _lock_project_and_build(build_id):
    # Path mutations and adjustment take the project lock before the build lock.
    # A standalone graph can acquire its project while the first block is open.
    while True:
        with transaction.atomic():
            candidate = KnowledgeTreeBuild.objects.filter(pk=build_id).values('project_id').first()
            if candidate is None:
                return None
            project_id = candidate['project_id']
            if project_id is not None:
                ConversationProject.objects.select_for_update(no_key=True).filter(pk=project_id).first()
            build = KnowledgeTreeBuild.objects.select_for_update().filter(pk=build_id).first()
            if build is None or build.project_id == project_id:
                return build
            transaction.set_rollback(True)


def _publish_interfaces(build, edges):
    drafts = build.checkpoint.get(INTERFACE_DRAFTS, {})
    placements = {}
    core_by_block = defaultdict(list)
    for member in BlockStepAtom.objects.filter(step__block__build=build).select_related(
        'step__block', 'atom',
    ).order_by('step__step_index', 'position', 'pk'):
        placements[member.atom.code] = member
        if member.membership_type == 'core':
            core_by_block[member.step.block_id].append(member)

    existing = set(build.cross_block_interfaces.filter(block_edge__in=edges).values_list(
        'from_block_id', 'to_block_id',
    ))
    rows = []
    for edge in edges:
        pair = (edge.from_block_id, edge.to_block_id)
        if pair in existing:
            continue
        matching = [row for row in drafts.get(edge.to_block.code, ()) if row['from_block'] == edge.from_block.code]
        if matching:
            entries = [(placements[row['from_atom']], placements[row['to_atom']],
                        row['interface_role'], row['bridge_explanation']) for row in matching]
        else:
            # Priority can build the destination before its prerequisite is available for the model.
            source, target = core_by_block[edge.from_block_id][-1], core_by_block[edge.to_block_id][0]
            entries = [(source, target, 'prerequisite_handoff',
                        f'用「{source.atom.name}」作为前置知识，进入「{target.step.step_title}」。')]
        for source, target, role, explanation in entries:
            rows.append(CrossBlockInterface(
                build=build, block_edge=edge, from_block_id=edge.from_block_id, to_block_id=edge.to_block_id,
                from_atom_id=source.atom_id, to_atom_id=target.atom_id, target_step=target.step,
                target_step_index=target.step.step_index, interface_role=role, bridge_explanation=explanation,
            ))

    build.cross_block_interfaces.exclude(block_edge__in=edges).delete()
    CrossBlockInterface.objects.bulk_create(rows)


def _finalize_locked(build):
    if build is None or build.status != KnowledgeTreeBuild.Status.STREAMING:
        return False
    blocks = list(build.blocks.all())
    if not blocks or any(block.materialization_status != MATERIALIZATION.READY for block in blocks):
        return False
    edges = list(build.block_edges.filter(is_retained=True).select_related('from_block', 'to_block'))
    _publish_interfaces(build, edges)
    build.stats = {
        **build.stats,
        'atom_count': build.atoms.count(), 'atom_edge_count': build.atom_edges.count(),
        'block_count': len(blocks), 'module_count': build.modules.count(),
        'step_count': BlockStep.objects.filter(block__build=build).count(),
        'layer_count': max(block.layer for block in blocks),
        'interface_count': build.cross_block_interfaces.count(),
        'layers': {block.code: block.layer for block in blocks},
        'contraction_groups': {block.code: block.contraction_group for block in blocks},
        'node_shapes': {block.code: block.node_shape for block in blocks},
    }
    build.planned_blocks = build.completed_blocks = len(blocks)
    build.status = KnowledgeTreeBuild.Status.COMPLETED
    build.current_stage = 'completed'
    build.completed_at = build.last_progress_at = timezone.now()
    build.error_message = build.stop_reason = ''
    build.priority_block_codes = []
    build.checkpoint.pop(ACTIVE_TASKS, None)
    build.checkpoint.pop(INTERFACE_DRAFTS, None)
    build.save(update_fields=[
        'stats', 'planned_blocks', 'completed_blocks', 'status', 'current_stage', 'completed_at',
        'last_progress_at', 'error_message', 'stop_reason', 'priority_block_codes', 'checkpoint', 'updated_at',
    ])
    return True


def _sync_path(build):
    if build.project_id is not None:
        from ai_assistant.services.state.knowledge.knowledge_build_path import sync_streaming_project_path

        sync_streaming_project_path(build)


@transaction.atomic
def finalize_streaming_build(build_id):
    build = _lock_project_and_build(build_id)
    if _finalize_locked(build):
        _sync_path(build)
        return True
    return False


@transaction.atomic
def complete_block(build_id, block_id, owner, attempt, module, generated):
    build = _lock_project_and_build(build_id)
    block = _owns_attempt(build, block_id, owner, attempt)
    if block is None:
        return None
    persist_streaming_block_content(build, block, module, generated)
    block.materialization_status = MATERIALIZATION.READY
    block.materialization_error = ''
    block.priority = 0
    block.save(update_fields=['materialization_status', 'materialization_error', 'priority'])
    del build.checkpoint[ACTIVE_TASKS][block.code]
    build.checkpoint.setdefault(INTERFACE_DRAFTS, {})[block.code] = generated['interfaces']
    build.priority_block_codes = [code for code in build.priority_block_codes if code != block.code]
    build.completed_blocks += 1
    build.last_progress_at = timezone.now()
    if not _finalize_locked(build):
        build.save(update_fields=['completed_blocks', 'last_progress_at', 'priority_block_codes', 'checkpoint', 'updated_at'])
    _sync_path(build)
    return build
