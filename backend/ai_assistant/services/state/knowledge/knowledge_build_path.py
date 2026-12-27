"""Turn a completed or growing knowledge graph into a project learning path."""
import hashlib
import json
import math
from collections import defaultdict
from uuid import uuid4

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ai_assistant.models import (
    LearningKnowledgeMap, LearningKnowledgeVersion, LearningResource, LearningResourceVersion,
    ProjectLearning, ProjectLearningEvent,
)
from knowledge_builder.exceptions import InvariantViolationError
from knowledge_builder.models import KnowledgeTreeBuild, LearningBlock
from knowledge_builder.public_asset_service import compute_atom_difficulty
from knowledge_builder.scale import MAX_BLOCKS_HARD_CAP
from knowledge_builder.build_state import visible_builds

NOTICE = 'AI 生成的知识结构快照，尚未逐项核验教材依据；前置关系为教学建议。'


def available_builds(user):
    return visible_builds(user).filter(status='COMPLETED').prefetch_related('blocks').order_by('-completed_at')


def _fit_stage_descriptions(plan):
    from ai_assistant.services.project_learning import PlanSerializer

    if PlanSerializer.encoded_size(plan) <= PlanSerializer.MAX_BYTES:
        return
    # The original descriptions remain in the knowledge version. Stages carry an overview.
    descriptions = [(stage, field, stage[field].strip()) for stage in plan['stages']
                    for field in ('title', 'outcome', 'task')]
    low, high = 1, max(len(text) for _, _, text in descriptions)
    while low < high:
        limit = (low + high + 1) // 2
        for stage, field, text in descriptions:
            stage[field] = text[:limit]
        if PlanSerializer.encoded_size(plan) <= PlanSerializer.MAX_BYTES:
            low = limit
        else:
            high = limit - 1
    for stage, field, text in descriptions:
        stage[field] = text[:low]


def _graph_node(pk, blocks, parents):
    title = ' / '.join(block.short_title for block in blocks)[:150]
    outcome = '\n'.join(block.narrative_summary or block.short_title for block in blocks)[:500]
    atoms = []
    for block in blocks:
        for step in block.steps.all():
            for item in step.step_atoms.all():
                atom = item.atom
                atoms.append({
                    'id': atom.pk, 'code': atom.code, 'title': atom.name, 'outcome': atom.goal_statement,
                    'membership': item.membership_type, 'step': step.step_title,
                    'block_id': block.pk, 'block_code': block.code,
                    'step_id': step.pk, 'step_index': step.step_index,
                    'step_title': step.step_title, 'step_role': step.step_role,
                    'goal_type': atom.goal_type, 'cognitive_level': atom.cognitive_level,
                    'granularity_minutes': atom.granularity_minutes,
                    'difficulty_tier': compute_atom_difficulty(atom)[0],
                    'key_elements': atom.key_elements, 'common_misconceptions': atom.common_misconceptions,
                })
    text = f'{title}\n{outcome}' + ''.join(f"\n{atom['step']} · {atom['title']}：{atom['outcome']}" for atom in atoms)
    return ({'id': f'kb_{pk}', 'title': title, 'outcome': outcome,
             'prerequisites': [f'kb_{parent}' for parent in sorted(parents)],
             'builder_block_ids': [block.pk for block in blocks], 'builder_atoms': atoms,
             'core_question': '\n'.join(block.core_question for block in blocks if block.core_question),
             'layer': min(block.layer for block in blocks), 'quote': text[:500]}, text)


def _ready_streaming_nodes(build):
    ready = list(build.blocks.filter(materialization_status=LearningBlock.MaterializationStatus.READY)
                 .prefetch_related('steps__step_atoms__atom').order_by('layer', 'order', 'pk'))
    by_id = {block.pk: block for block in ready}
    parents = {pk: set() for pk in by_id}
    edges = build.block_edges.filter(is_retained=True, edge_kind='unidirectional',
                                    from_block_id__in=by_id, to_block_id__in=by_id)
    for source, target in edges.values_list('from_block_id', 'to_block_id'):
        parents[target].add(source)

    ordered = []
    completed = set()
    while len(ordered) < len(by_id):
        available = [pk for pk in by_id if pk not in completed and parents[pk].issubset(completed)]
        if not available:
            raise InvariantViolationError('streaming project graph contains a directed cycle')
        ordered.extend(available)
        completed.update(available)
    return [_graph_node(pk, [by_id[pk]], parents[pk])[0] for pk in ordered]


def _streaming_resource(project, build, nodes):
    from ai_assistant.services.runtime.learning_resources import store_resource

    url = f'/xiaoyu/knowledge-builder/{build.pk}?cold_start=1&project={project.pk}'
    title = build.subject[:200]
    excerpt = NOTICE + '\n\n' + '\n\n'.join(node['quote'] for node in nodes)
    resource, _ = LearningResource.objects.get_or_create(user=project.user,
        url_hash=hashlib.sha256(url.encode()).hexdigest(), defaults={
            'url': url, 'title': title, 'excerpt': excerpt, 'read_at': timezone.now(),
        })
    if resource.excerpt != excerpt:
        resource.excerpt = excerpt
        resource.save(update_fields=['excerpt'])
    snapshot = {key: getattr(resource, key) for key in ('url', 'title', 'excerpt', 'domain', 'topic', 'level', 'edition')}
    snapshot.update(read_at=resource.read_at.isoformat(), source_kind='generated_graph',
                    content_version=f'live:{build.pk}', references=[], not_web_read=True)
    LearningResourceVersion.objects.update_or_create(resource=resource, revision=1, defaults={'snapshot': snapshot})
    for node in nodes:
        node['citation'] = {'resource_id': resource.pk, 'revision': 1, 'quote': node.pop('quote'),
                            'url': url, 'title': title, 'read_at': snapshot['read_at'], 'source_kind': 'generated_graph'}
    return store_resource(project, {**snapshot, 'id': uuid4().hex, 'library_id': resource.pk,
                                    'library_revision': 1, 'pinned': True})['resource']['id']


@transaction.atomic
def sync_streaming_project_path(build, *, activate=False):
    """Grow the active project's live path without changing task, probe or stage identities."""
    if build.project_id is None:
        return
    from ai_assistant.services.project_learning import PlanSerializer
    from ai_assistant.services.state.knowledge.learning_knowledge import validate_path

    project = build.project
    if project.user_id != build.created_by_id:
        raise InvariantViolationError('streaming project must belong to the build owner')
    state, _ = ProjectLearning.objects.get_or_create(project=project)
    state = ProjectLearning.objects.select_for_update().get(pk=state.pk)
    previous_plan = state.plan
    active_path = previous_plan.get('knowledge_path') or {}
    live_versions = LearningKnowledgeVersion.objects.filter(knowledge_map__user_id=project.user_id,
        snapshot__builder__build_id=str(build.pk), snapshot__builder__streaming_project_id=project.pk)
    version = live_versions.first()
    adopting = version is None or active_path.get('version_id') != version.pk
    if version and adopting and not activate:
        # The user selected a different plan while this graph kept building.
        return
    if version is None and previous_plan and not activate:
        active = LearningKnowledgeVersion.objects.filter(pk=active_path.get('version_id')).first()
        previous = active.snapshot.get('builder') if active else None
        if previous and previous.get('streaming_project_id') == project.pk and KnowledgeTreeBuild.objects.filter(
                pk=previous['build_id'], created_at__gte=build.created_at).exists():
            return

    nodes = _ready_streaming_nodes(build)
    if not nodes:
        raise InvariantViolationError('streaming project path has no ready entry block')
    if adopting and (previous_plan or state.pending_plan):
        # Replacing a plan releases its pinned resource slots in this transaction.
        state.plan = state.pending_plan = {}
        state.save(update_fields=['plan', 'pending_plan'])
    source_id = _streaming_resource(project, build, nodes)
    origin = {'build_id': str(build.pk), 'streaming_project_id': project.pk,
              'completed_at': build.completed_at.isoformat() if build.completed_at else None,
              'block_ids': sorted(node['builder_block_ids'][0] for node in nodes)}
    snapshot = {'title': build.subject[:200], 'nodes': nodes, 'builder': origin, 'notice': NOTICE}
    if version is None:
        mapping = LearningKnowledgeMap.objects.create(user=project.user, title=build.subject[:200])
        version = LearningKnowledgeVersion.objects.create(knowledge_map=mapping, revision=1, snapshot=snapshot)
    elif version.snapshot != snapshot:
        version.snapshot = snapshot
        version.save(update_fields=['snapshot'])

    stage_ids = {node['id']: f"kb_stage_{node['builder_block_ids'][0]}" for node in nodes}
    stages = []
    for node in nodes:
        focus = next((atom['title'] for atom in node['builder_atoms'] if atom['membership'] == 'core'), node['title'])
        stages.append({'id': stage_ids[node['id']], 'title': node['title'], 'outcome': node['outcome'],
                       'task': f'围绕「{focus}」做一次小练习。', 'knowledge_nodes': [node['id']],
                       'prerequisites': [stage_ids[parent] for parent in node['prerequisites']], 'sources': [source_id]})
    plan = {'goal': previous_plan.get('goal') or project.instructions[:2000] or f'学习{build.subject}',
            'deadline': previous_plan.get('deadline'), 'weekly_minutes': previous_plan.get('weekly_minutes', 0),
            'stages': stages, 'knowledge_path': {'version_id': version.pk, 'targets': list(stage_ids),
                                                'depth': active_path.get('depth', 'apply')}}
    _fit_stage_descriptions(plan)
    serializer = PlanSerializer(data=plan)
    serializer.is_valid(raise_exception=True)
    state.refresh_from_db(fields=['resources'])
    validate_path(project, state, plan)
    if adopting:
        ProjectLearningEvent.objects.create(project=project, kind='plan', content={
            'reason': '根据已就绪的知识块开始学习路径。', 'previous_plan': previous_plan,
            'streaming_build_id': str(build.pk),
        })
        state.revision += 1
        state.current_stage = stages[0]['id']
        state.next_action = stages[0]['task']
        state.feedback = ''
        state.status = 'active'
        state.planning_enabled = True
        state.pending_plan = {}
        state.followup_at = state.resume_at = None
        state.followup_text = ''
    state.plan = plan
    fields = ['plan', 'updated_at']
    if adopting:
        fields.extend(['revision', 'current_stage', 'next_action', 'feedback', 'status', 'planning_enabled',
                       'pending_plan', 'followup_at', 'resume_at', 'followup_text'])
    state.save(update_fields=fields)


def prepare_build(project, data, state, *, message=None, prepare_change=False, project_ticket=None):
    from ai_assistant.services.state.knowledge.learning_knowledge import closure, knowledge_operation
    from ai_assistant.services.project_learning import change_learning, LearningConflict

    if not state.planning_enabled:
        raise ValidationError('当前为自由对话，请在新建项目时选择规划模式后采用学习路径。')
    if data.get('revision') != state.revision:
        raise LearningConflict()
    build = get_object_or_404(available_builds(project.user), pk=data.get('build_id'))
    blocks = {block.pk: block for block in build.blocks.prefetch_related('steps__step_atoms__atom')}
    selected = set(data.get('block_ids', []))
    if not selected or not selected.issubset(blocks):
        raise ValidationError('请选择该图谱中的目标学习块。')
    edges = list(build.block_edges.filter(is_retained=True))
    # Mutually dependent blocks form one learning unit, keeping the project path acyclic.
    groups = {pk: pk for pk in blocks}
    def root(pk):
        while groups[pk] != pk:
            pk = groups[pk]
        return pk
    for edge in edges:
        if edge.edge_kind == 'bidirectional':
            left, right = root(edge.from_block_id), root(edge.to_block_id)
            groups[max(left, right)] = min(left, right)
    members = defaultdict(list)
    for pk, block in blocks.items():
        members[root(pk)].append(block)
    parents = defaultdict(set)
    for edge in edges:
        left, right = root(edge.from_block_id), root(edge.to_block_id)
        if left != right and edge.edge_kind == 'unidirectional':
            parents[right].add(left)
    included = {root(pk) for pk in selected}
    pending = list(included)
    while pending:
        for parent in parents[pending.pop()] - included:
            included.add(parent)
            pending.append(parent)
    if len(included) > MAX_BLOCKS_HARD_CAP:
        raise ValidationError(f'本次范围包含超过 {MAX_BLOCKS_HARD_CAP} 个学习单元，请缩小目标范围，分段开始。')
    ordered = []
    while len(ordered) < len(included):
        ready = sorted(pk for pk in included - set(ordered) if parents[pk].issubset(ordered))
        if not ready:
            raise ValidationError('图谱前置关系存在环，请修订结构后再采用。')
        ordered.extend(ready)
    nodes, texts = [], []
    for pk in ordered:
        node, text = _graph_node(pk, members[pk], parents[pk])
        nodes.append(node)
        texts.append(text)
    origin = {'build_id': str(build.pk), 'completed_at': build.completed_at.isoformat() if build.completed_at else None,
              'block_ids': sorted(block.pk for group in included for block in members[group])}
    digest = hashlib.sha256(json.dumps([origin, nodes], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    targets = sorted({f'kb_{root(pk)}' for pk in selected})
    depth = data.get('depth', 'apply')
    goal = state.plan.get('goal') or project.instructions[:2000] or f'学习{build.subject}'
    ticket = {'revision': state.revision, 'fingerprint': digest, 'subject': build.subject,
              'goal': goal, 'targets': targets, 'depth': depth}
    if project_ticket is not None and project_ticket != ticket:
        raise LearningConflict('图谱内容或学习目标已变化，请重新准备学习路径。')
    if prepare_change:
        return {'phase': 'prepared', 'title': build.subject,
                'targets': [node['title'] for node in nodes if node['id'] in targets], '_ulr_project_ticket': ticket,
                'notice': '路径通过准备校验，将随本轮完整答复保存。请引导用户在学习路径中确认。'}
    old = LearningKnowledgeVersion.objects.filter(knowledge_map__user=project.user, snapshot__builder__fingerprint=digest).first()
    if old:
        version = old
    else:
        url = f'/xiaoyu/knowledge-builder/{build.pk}?snapshot={digest}'
        excerpt = NOTICE + '\n\n' + '\n\n'.join(texts)
        resource, _ = LearningResource.objects.get_or_create(user=project.user, url_hash=hashlib.sha256(url.encode()).hexdigest(),
            defaults={'url': url, 'title': build.subject[:200], 'excerpt': excerpt, 'read_at': timezone.now()})
        snapshot = {key: getattr(resource, key) for key in ('url', 'title', 'excerpt', 'domain', 'topic', 'level', 'edition')}
        snapshot.update(read_at=resource.read_at.isoformat(), source_kind='generated_graph', content_version=digest,
                        references=[], not_web_read=True)
        LearningResourceVersion.objects.get_or_create(resource=resource, revision=1, defaults={'snapshot': snapshot})
        for node in nodes:
            node['citation'] = {'resource_id': resource.pk, 'revision': 1, 'quote': node.pop('quote'),
                                'url': url, 'title': resource.title, 'read_at': snapshot['read_at'], 'source_kind': 'generated_graph'}
        mapping = LearningKnowledgeMap.objects.create(user=project.user, title=build.subject[:200])
        version = LearningKnowledgeVersion.objects.create(knowledge_map=mapping, revision=1,
            snapshot={'title': mapping.title, 'nodes': nodes, 'builder': {**origin, 'fingerprint': digest}, 'notice': NOTICE})
    prepared = knowledge_operation(project, {'action': 'prepare', 'version_id': version.pk,
                                            'targets': targets, 'depth': depth})
    nodes = closure(version.snapshot, targets)
    # Keep the existing bounded stage interface; adjacent units can share one stage.
    chunk = math.ceil(len(nodes) / 20)
    stages = []
    stage_by_node = {}
    for offset in range(0, len(nodes), chunk):
        units = nodes[offset:offset + chunk]
        stage_id = f'kb_stage_{offset}'
        prerequisites = dict.fromkeys(stage_by_node[parent] for node in units for parent in node['prerequisites']
                                      if parent in stage_by_node)
        focus = [next((atom['title'] for atom in node['builder_atoms'] if atom['membership'] == 'core'), node['title'])
                 for node in units]
        stages.append({'id': stage_id, 'title': ' / '.join(node['title'] for node in units)[:200],
            'outcome': '\n'.join(node['outcome'] for node in units),
            'task': f"围绕「{'、'.join(dict.fromkeys(focus))}」做一次小练习。",
            'knowledge_nodes': [node['id'] for node in units],
            'prerequisites': list(prerequisites), 'sources': list(prepared['sources'].values())})
        stage_by_node.update((node['id'], stage_id) for node in units)
    plan = {'goal': goal,
            'deadline': state.plan.get('deadline'), 'weekly_minutes': state.plan.get('weekly_minutes', 0),
            'stages': stages, 'knowledge_path': prepared['knowledge_path']}
    _fit_stage_descriptions(plan)
    source = message if project_ticket is not None else None
    result = change_learning(project, {'action': 'plan', 'revision': state.revision, 'plan': plan,
        'require_confirmation': True, 'reason': '根据所选图谱目标与前置关系准备学习路径，确认后开始。'},
        message=source, model=source is not None)
    from knowledge_builder.tasks import dispatch_project_source_alignment
    dispatch_project_source_alignment(project.pk, build_id=str(build.pk), using=project._state.db)
    result['href'] = f'/xiaoyu?project={project.pk}&learning_view=proposal'
    return result
