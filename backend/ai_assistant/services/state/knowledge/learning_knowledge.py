"""Owned, versioned knowledge paths and auditable BEP observations."""
import hashlib
import json
from datetime import datetime
from uuid import uuid4

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from ai_assistant.models import (AIChatMessage, Conversation, LearningKnowledgeMap, LearningKnowledgeVersion,
    LearningResourceVersion, ProjectLearningEvent)
from ai_assistant.services.learning_library import _state
from ai_assistant.services.runtime.learning_resources import store_resource
from ai_assistant.services.facts.learning_receipts import LearningConflict, unconfirmed_progress_ids
from ai_assistant.services.state.bep.bayesian_evidence import ALGORITHM_VERSION, belief
from knowledge_builder.scale import MAX_BLOCKS_HARD_CAP


MAX_MANUAL_KNOWLEDGE_NODES = 30


class CitationInput(serializers.Serializer):
    resource_id = serializers.IntegerField(min_value=1)
    revision = serializers.IntegerField(min_value=1)
    quote = serializers.CharField(min_length=8, max_length=500)


class NodeInput(serializers.Serializer):
    id = serializers.RegexField(r'^[a-zA-Z0-9_-]{1,60}$')
    title = serializers.CharField(max_length=150)
    outcome = serializers.CharField(max_length=500)
    prerequisites = serializers.ListField(child=serializers.CharField(max_length=60), max_length=15)
    citation = CitationInput()


class KnowledgeInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=['search', 'read', 'save', 'prepare', 'probe', 'builds', 'from_build'])
    build_id = serializers.UUIDField(required=False)
    block_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), min_length=1, max_length=MAX_BLOCKS_HARD_CAP, required=False,
    )
    query = serializers.CharField(max_length=200, required=False, allow_blank=True)
    map_id = serializers.IntegerField(min_value=1, required=False)
    revision = serializers.IntegerField(min_value=0, required=False)
    version_id = serializers.IntegerField(min_value=1, required=False)
    title = serializers.CharField(max_length=200, required=False)
    nodes = NodeInput(many=True, max_length=MAX_MANUAL_KNOWLEDGE_NODES, allow_empty=False, required=False)
    targets = serializers.ListField(
        child=serializers.CharField(max_length=60), min_length=1, max_length=MAX_BLOCKS_HARD_CAP, required=False,
    )
    depth = serializers.ChoiceField(choices=['apply', 'transfer'], required=False)
    node_id = serializers.CharField(max_length=60, required=False)
    mode = serializers.ChoiceField(choices=['apply', 'transfer'], required=False)
    question = serializers.CharField(min_length=8, max_length=2000, required=False)
    rubric = serializers.CharField(min_length=8, max_length=1500, required=False)


class PathInput(serializers.Serializer):
    version_id = serializers.IntegerField(min_value=1)
    targets = serializers.ListField(
        child=serializers.CharField(max_length=60), min_length=1, max_length=MAX_BLOCKS_HARD_CAP,
    )
    depth = serializers.ChoiceField(choices=['apply', 'transfer'])


class CheckInput(serializers.Serializer):
    probe_id = serializers.IntegerField(min_value=1)
    outcome = serializers.ChoiceField(choices=['success', 'failure', 'unclear'])
    quote = serializers.CharField(min_length=2, max_length=2000)
    reason = serializers.CharField(min_length=8, max_length=1500)


def owned_version(project, version_id):
    return get_object_or_404(LearningKnowledgeVersion.objects.select_related('knowledge_map'),
                            pk=version_id, knowledge_map__user=project.user)


def path_target_limit(version):
    return MAX_BLOCKS_HARD_CAP if version.snapshot.get('builder') else MAX_MANUAL_KNOWLEDGE_NODES


def _validated_path(project, data):
    serializer = PathInput(data=data)
    serializer.is_valid(raise_exception=True)
    path = serializer.validated_data
    version = owned_version(project, path['version_id'])
    limit = path_target_limit(version)
    if len(path['targets']) > limit:
        raise ValidationError({'targets': f'学习目标最多可选 {limit} 个。'})
    return path, version


def closure(snapshot, targets):
    nodes = {node['id']: node for node in snapshot['nodes']}
    selected = set()
    def visit(node_id):
        if node_id not in nodes:
            raise ValidationError('目标或前置节点不在这个知识版本中。')
        if node_id in selected:
            return
        selected.add(node_id)
        for parent in nodes[node_id]['prerequisites']:
            visit(parent)
    for node_id in targets:
        visit(node_id)
    return [node for node in snapshot['nodes'] if node['id'] in selected]


def validate_nodes(user, nodes):
    by_id = {node['id']: node for node in nodes}
    if len(by_id) != len(nodes):
        raise ValidationError('知识编号不能重复。')
    visiting, visited = set(), set()
    def visit(key):
        if key in visiting:
            raise ValidationError('前置关系存在环，请调整方向。')
        if key not in by_id:
            raise ValidationError('前置节点不存在。')
        if key in visited:
            return
        visiting.add(key)
        for parent in by_id[key]['prerequisites']:
            visit(parent)
        visiting.remove(key)
        visited.add(key)
    for node in nodes:
        visit(node['id'])
        citation = node['citation']
        source = get_object_or_404(LearningResourceVersion, resource__user=user,
            resource_id=citation['resource_id'], revision=citation['revision'], resource__is_archived=False)
        if citation['quote'] not in source.snapshot['excerpt']:
            raise ValidationError('知识引用必须是该资料版本实际读取片段中的原文。')
        citation.update(url=source.snapshot['url'], title=source.snapshot['title'], read_at=source.snapshot['read_at'])
        if source.snapshot.get('source_kind'):
            citation['source_kind'] = source.snapshot['source_kind']


def validate_path(project, state, plan):
    path = plan.get('knowledge_path')
    assigned = {key for stage in plan['stages'] for key in stage.get('knowledge_nodes', [])}
    if not path:
        if assigned:
            raise ValidationError('请先选择知识地图版本与目标。')
        return
    path, version = _validated_path(project, path)
    plan['knowledge_path'] = path
    nodes = closure(version.snapshot, path['targets'])
    if assigned != {node['id'] for node in nodes}:
        raise ValidationError('阶段需覆盖所选目标及其全部前置节点，且不能超出范围。')
    positions = {}
    for index, stage in enumerate(plan['stages']):
        for node_id in stage.get('knowledge_nodes', []):
            positions.setdefault(node_id, index)
    if any(positions[parent] > positions[node['id']] for node in nodes for parent in node['prerequisites']):
        raise ValidationError('前置知识应安排在相同或更早的学习阶段。')
    for stage in plan['stages']:
        for node in nodes:
            if node['id'] not in stage.get('knowledge_nodes', []):
                continue
            citation = node['citation']
            if not any(source['id'] in stage['sources'] and source.get('library_id') == citation['resource_id']
                       and source.get('library_revision') == citation['revision'] for source in state.resources):
                raise ValidationError('请先 prepare，将该知识版本的实际来源接入阶段引用。')


def version_data(version):
    return {'version_id': version.pk, 'map_id': version.knowledge_map_id, 'revision': version.revision,
            'title': version.snapshot['title'], 'nodes': version.snapshot['nodes'],
            'builder': version.snapshot.get('builder'), 'notice': version.snapshot.get('notice', ''),
            'relation_notice': version.snapshot.get('notice') or '前置关系为教学建议；原文引用支持知识内容，关系尚未独立验证。'}


def _fingerprint(text):
    return hashlib.sha256(''.join(text.split()).casefold().encode()).hexdigest()


def probe_question_in_reply(question, text):
    return ''.join(question.split()) in ''.join(text.split())


def presented(probe, answer):
    """Only a completed, matching assistant turn that actually contains this task."""
    replies = AIChatMessage.objects.filter(user=answer.user, bot=answer.bot, conversation_id=answer.conversation_id,
        role='assistant', timestamp__gt=probe.message.timestamp, timestamp__lt=answer.timestamp,
        metadata__learning_turn__message_id=probe.message_id, metadata__learning_turn__completed=True)
    if probe.content.get('reply_bound'):
        replies = replies.filter(metadata__ulr_probe__probe_id=probe.pk)
    for reply in replies:
        completed_at = reply.metadata.get('learning_turn', {}).get('completed_at')
        if (completed_at and datetime.fromisoformat(completed_at) < answer.timestamp
                and probe_question_in_reply(probe.content['question'], reply.content)):
            return True
    return False


def validate_check(project, state, message, raw, stage, assistance):
    serializer = CheckInput(data=raw)
    serializer.is_valid(raise_exception=True)
    check = serializer.validated_data
    path = state.plan.get('knowledge_path', {})
    probe = get_object_or_404(ProjectLearningEvent, pk=check['probe_id'], project=project, kind='probe', message__isnull=False)
    if (probe.message_id == message.pk or probe.created_at >= message.timestamp or
            probe.content['version_id'] != path.get('version_id') or
            probe.content['node_id'] not in stage.get('knowledge_nodes', []) or
            probe.message.conversation_id != message.conversation_id or not presented(probe, message)):
        raise ValidationError('检查须在本项目实际呈现任务后，由同一对话后续另一轮回答提供依据。')
    if check['quote'] not in message.content:
        raise ValidationError('表现摘录必须来自当前用户的真实回答。')
    # One answer/probe and exact repeated answers cannot inflate accumulated evidence.
    prior = ProjectLearningEvent.objects.filter(project=project, kind='progress', content__knowledge_check__isnull=False).exclude(
        pk__in=unconfirmed_progress_ids(project.user_id, project.pk))
    if prior.filter(content__knowledge_check__probe_id=probe.pk).exists() or prior.filter(message=message).exists():
        raise ValidationError('这个任务或这条回答已有检查记录，请安排新的独立任务。')
    answer_hash = _fingerprint(message.content)
    if prior.filter(content__knowledge_check__version_id=path['version_id'],
                    content__knowledge_check__node_id=probe.content['node_id'], content__knowledge_check__answer_hash=answer_hash).exists():
        raise ValidationError('重复的原回答不能作为新的独立证据。')
    return {**check, 'version_id': path['version_id'], 'node_id': probe.content['node_id'],
            'mode': probe.content['mode'], 'assistance': assistance, 'answer_hash': answer_hash,
            'algorithm': ALGORITHM_VERSION, 'question': probe.content['question'], 'rubric': probe.content['rubric']}


def verified_knowledge_events(project, version_id, *, cutoff=None):
    """Share the current provenance rules between the page and read-only evaluation."""
    checks = ProjectLearningEvent.objects.filter(project=project, kind='progress',
        content__knowledge_check__version_id=version_id)
    if cutoff:
        checks = checks.filter(created_at__lte=cutoff)
    checks = list(checks.select_related('message').order_by('created_at', 'pk'))
    foreign = set(Conversation.objects.filter(conversation_id__in=[
        event.message.conversation_id for event in checks if event.message_id
    ]).exclude(project=project, user_id=project.user_id).values_list('conversation_id', flat=True))
    probes_by_id = {probe.pk: probe for probe in ProjectLearningEvent.objects.filter(project=project, kind='probe',
        pk__in=[event.content['knowledge_check']['probe_id'] for event in checks], message__isnull=False).select_related('message')}
    unconfirmed = unconfirmed_progress_ids(project.user_id, project.pk)
    excluded_count, other_algorithm = 0, 0
    valid = []
    for event in checks:
        check = event.content['knowledge_check']
        if check.get('algorithm') != ALGORITHM_VERSION:
            other_algorithm += 1
            continue
        probe = probes_by_id.get(check['probe_id'])
        answer = event.message
        if (event.pk in unconfirmed or not answer or not probe or answer.conversation_id in foreign
                or not (probe.message.user_id == answer.user_id == project.user_id)
                or not (probe.message.role == answer.role == 'user')
                or probe.message.conversation_id != answer.conversation_id or probe.message.bot_id != answer.bot_id
                or not probe.created_at < answer.timestamp <= event.created_at
                or any(check.get(key) != probe.content.get(key) for key in ('version_id', 'node_id', 'mode'))
                or any(key in check and check[key] != probe.content.get(key) for key in ('question', 'rubric'))
                or ('answer_hash' in check and check['answer_hash'] != _fingerprint(answer.content))
                or not check.get('quote') or check['quote'] not in answer.content or not presented(probe, answer)):
            excluded_count += 1
            continue
        valid.append((event, probe))
    return {'events': valid, 'total': len(checks), 'excluded_provenance': excluded_count, 'other_algorithm': other_algorithm}


def _formal_evidence(project, version_id, diagnostic_excluded):
    from ai_assistant.services.facts.learning_task_evidence import formal_observations
    from django.conf import settings
    if getattr(settings, 'UNIMIND_SDTM_TASK_MEMORY_MODE', 'off') == 'active':
        from ai_assistant.services.state.knowledge.learning_continuity import formal_observations as continuous_observations
        formal, task_provenance, _ = continuous_observations(project, version_id)
    else:
        formal, task_provenance = formal_observations(project, version_id)
    from ai_assistant.services.facts import learning_diagnostics
    excluded = set()
    if learning_diagnostics.active():
        excluded = diagnostic_excluded
        if excluded is None:
            excluded = learning_diagnostics.excluded_tasks(learning_diagnostics.read_sources(
                project, {task for row in formal for task in learning_diagnostics.observation_tasks(row)}))
    return formal, task_provenance, learning_diagnostics.eligible_observations(formal, excluded)


def observation_block(row, blocks):
    block = row.get('builder_block_id') or row.get('review_block_id')
    if block is None and len(blocks) == 1:
        return blocks[0]
    return block if block in blocks else None


def knowledge_state(project, state, *, compact=False, current_message=None, estimates=None, diagnostic_excluded=None,
                    include_observations=False):
    path = state.plan.get('knowledge_path')
    if not path:
        empty = {'algorithm': ALGORITHM_VERSION, 'path': None, 'nodes': [], 'recommendations': [], 'probes': []}
        if include_observations:
            _, provenance, eligible = _formal_evidence(project, None, diagnostic_excluded)
            empty['block_tasks'] = provenance['block_tasks']
            empty['observations'] = {}
            for row in eligible:
                empty['observations'].setdefault((row['node_id'], row['mode']), []).append(row)
        return empty
    version = owned_version(project, path['version_id'])
    nodes = closure(version.snapshot, path['targets'])
    observations = {}
    evidence = []
    verified = verified_knowledge_events(project, version.pk)
    for event, probe in verified['events']:
        check = event.content['knowledge_check']
        observed = {**check, 'at': event.created_at.isoformat()}
        # Bind a check to its original block even if the conversation later moves.
        activity = probe.message.metadata.get('learning_activity') or {}
        reply_activity = event.message.metadata.get('learning_activity') or {}
        observed['review_block_id'] = activity.get('block_id') or reply_activity.get('block_id')
        observations.setdefault((check['node_id'], check['mode']), []).append(observed)
        evidence.append({'event_id': event.pk, 'message_id': event.message_id, 'source': event.message.content[:2000], 'conversation_id': str(event.message.conversation_id),
            'at': event.created_at.isoformat(), **check})
    formal, task_provenance, eligible = _formal_evidence(project, version.pk, diagnostic_excluded)
    for row in eligible:
        observations.setdefault((row['node_id'], row['mode']), []).append(row)
    evidence.extend(formal)
    evidence.sort(key=lambda row: (row['at'], row['event_id']))
    for rows in observations.values():
        rows.sort(key=lambda row: row['at'])
    now = timezone.now()
    def estimate(node_id, mode):
        current = estimates.get(f'{node_id}:{mode}') if estimates is not None else None
        return current if current is not None else belief(observations.get((node_id, mode), []), now)

    states = [{**node, 'beliefs': {mode: estimate(node['id'], mode) for mode in ('apply', 'transfer')}} for node in nodes]
    by_id = {node['id']: node for node in states}
    # Conservative routing heuristic, not a mastery gate or a calibrated probability threshold.
    def status(rows, supported):
        if supported:
            return 'supported'
        if not rows:
            return 'unassessed'
        return 'review' if rows[-1]['outcome'] == 'failure' else 'recheck'

    def block_status(rows):
        supported = (len(rows) >= 2 and all(row['outcome'] == 'success' and row['assistance'] == 'independent'
                                             for row in rows[-2:])
                     and (now - datetime.fromisoformat(rows[-1]['at'])).total_seconds() <= 30 * 86400)
        return status(rows, supported)

    for node in states:
        rows = observations.get((node['id'], 'apply'), [])
        blocks = node.get('builder_block_ids', [])
        if version.snapshot.get('builder') and len(blocks) > 1:
            # Unscoped observations describe the node but cannot certify each of its members.
            by_block = {block: [] for block in blocks}
            for row in rows:
                block = observation_block(row, blocks)
                if block is not None:
                    by_block[block].append(row)
            members = {block: block_status(items) for block, items in by_block.items()}
            node['block_status'] = members
            node['learning_status'] = status(rows, all(value == 'supported' for value in members.values()))
        elif version.snapshot.get('builder'):
            node['learning_status'] = block_status([row for row in rows if observation_block(row, blocks) is not None])
        else:
            estimate = node['beliefs']['apply']
            node['learning_status'] = status(rows, estimate['independent_count'] >= 2 and estimate['interval'][0] >= .5)
    recommendations = []
    for node in states:
        blockers = [parent for parent in node['prerequisites'] if by_id[parent]['learning_status'] != 'supported']
        if blockers:
            continue
        mode = 'transfer' if path['depth'] == 'transfer' and node['learning_status'] == 'supported' else 'apply'
        if version.snapshot.get('builder') and node['learning_status'] == 'supported' and mode == 'apply':
            continue
        estimate = node['beliefs'][mode]
        coverage = sum(node['id'] in {item['id'] for item in closure(version.snapshot, [target])} for target in path['targets']) / len(path['targets'])
        gap = 1 - estimate['mean']
        score = estimate['information_gain'] * (1 + coverage) * (1 + gap)
        reason = ('先回看原作答中的缺口，再用更小的任务检查' if node['learning_status'] == 'review' else
                  '换一道任务检查能否独立完成' if node['learning_status'] == 'recheck' else
                  '先了解常规应用表现' if mode == 'apply' else '已有常规独立证据，换情境检查候选迁移')
        recommendations.append({'node_id': node['id'], 'title': node['title'], 'mode': mode, 'score': round(score, 6),
            'information_gain': estimate['information_gain'], 'target_coverage': round(coverage, 3), 'gap': round(gap, 3),
            'reason': reason +
                      ('；证据较早，安排重新检查' if estimate['stale_days'] and estimate['stale_days'] > 30 else '')})
    recommendations.sort(key=lambda row: (-row['score'], row['node_id']))
    used = {row['probe_id'] for row in evidence if 'probe_id' in row}
    pending = ProjectLearningEvent.objects.filter(project=project, kind='probe', message__isnull=False,
        content__version_id=version.pk).exclude(pk__in=used).select_related('message').order_by('-id')
    if current_message:
        pending = pending.filter(message__user_id=current_message.user_id, message__bot_id=current_message.bot_id,
                                 message__conversation_id=current_message.conversation_id)
    probes = []
    for event in pending[:3]:
        probe = {'id': event.pk, **{key: value for key, value in event.content.items() if key != 'rubric'}}
        if current_message and presented(event, current_message):
            probe['rubric'] = event.content['rubric']
        probes.append(probe)
    result = {'algorithm': ALGORITHM_VERSION, 'version_id': version.pk, 'map_id': version.knowledge_map_id,
              'revision': version.revision, 'title': version.snapshot['title'], 'path': path, 'nodes': states,
              'builder': version.snapshot.get('builder'),
              'recommendations': recommendations[:3], 'probes': probes,
              'excluded_evidence_count': verified['excluded_provenance'] + task_provenance['excluded_provenance'],
              'repeated_question_count': task_provenance['repeated_questions'],
              'notice': '固定参数下的条件表现估计，尚未校准；标准答案比对、模型标准评价与对话判断分别保留。知识归属、帮助声明和迁移任务尚未独立验证，不代表真实掌握概率。'}
    if compact:
        result['nodes'] = [{'id': node['id'], 'title': node['title'], 'beliefs': node['beliefs'], 'learning_status': node['learning_status']} for node in states]
    else:
        result['evidence'] = evidence[-20:][::-1]
    if include_observations:
        result['observations'] = observations
        result['block_tasks'] = task_provenance['block_tasks']
    return result


@transaction.atomic
def knowledge_operation(project, arguments, *, message=None, prepare_change=False, project_ticket=None):
    serializer = KnowledgeInput(data=arguments)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    action = data['action']
    if action == 'builds':
        from ai_assistant.services.state.knowledge.knowledge_build_path import available_builds
        return {'builds': [{'id': str(build.pk), 'subject': build.subject,
            'blocks': [{'id': block.pk, 'title': block.short_title} for block in build.blocks.all()],
            'href': f'/xiaoyu/knowledge-builder/{build.pk}?project={project.pk}'}
            for build in available_builds(project.user)[:20]],
            'create_href': f'/xiaoyu/knowledge-builder?project={project.pk}&create=1'}
    if action == 'search':
        rows = LearningKnowledgeMap.objects.filter(user=project.user, title__icontains=data.get('query', '')).order_by('-pk')[:20]
        return {'maps': [{'id': row.pk, 'title': row.title, 'revision': row.revision,
                         'versions': list(row.versions.order_by('-revision').values('id', 'revision', 'created_at')[:10])} for row in rows]}
    if action == 'read':
        return version_data(owned_version(project, data.get('version_id')))
    state = _state(project, message)
    if action == 'from_build':
        from ai_assistant.services.state.knowledge.knowledge_build_path import prepare_build
        return prepare_build(project, data, state, message=message, prepare_change=prepare_change, project_ticket=project_ticket)
    if action == 'save':
        if not data.get('title') or not data.get('nodes'):
            raise ValidationError('请提供知识地图名称和带来源的知识单元。')
        validate_nodes(project.user, data['nodes'])
        if data.get('map_id'):
            row = get_object_or_404(LearningKnowledgeMap.objects.select_for_update(), user=project.user, pk=data['map_id'])
            if data.get('revision') != row.revision:
                raise LearningConflict('知识地图已更新，请读取最新版本。')
            snapshot = {'title': data['title'], 'nodes': data['nodes']}
            previous = row.versions.get(revision=row.revision)
            if previous.snapshot == snapshot:
                return version_data(previous)
            row.title, row.revision = data['title'], row.revision + 1
            row.save(update_fields=['title', 'revision'])
        else:
            # Retried same-turn saves return the existing immutable version.
            snapshot = {'title': data['title'], 'nodes': data['nodes']}
            key = hashlib.sha256(json.dumps([message.pk if message else None, project.pk, snapshot], sort_keys=True).encode()).hexdigest()
            old = ProjectLearningEvent.objects.filter(request_key=key).first()
            if old:
                return version_data(owned_version(project, old.content['version_id']))
            row = LearningKnowledgeMap.objects.create(user=project.user, title=data['title'])
        version = LearningKnowledgeVersion.objects.create(knowledge_map=row, revision=row.revision, snapshot=snapshot)
        ProjectLearningEvent.objects.create(project=project, message=message, kind='knowledge',
            content={'version_id': version.pk}, request_key=key if not data.get('map_id') else None)
        return version_data(version)
    if action == 'prepare':
        path, version = _validated_path(project, data)
        nodes = closure(version.snapshot, path['targets'])
        sources = {}
        for node in nodes:
            citation = node['citation']
            key = f"{citation['resource_id']}:{citation['revision']}"
            if key not in sources:
                original = get_object_or_404(LearningResourceVersion, resource__user=project.user,
                    resource_id=citation['resource_id'], revision=citation['revision'], resource__is_archived=False)
                snapshot = original.snapshot
                source = {k: snapshot[k] for k in ('url', 'title', 'excerpt', 'read_at', 'domain', 'topic', 'level', 'edition')}
                source.update({key: snapshot[key] for key in ('source_kind', 'content_version', 'references', 'not_web_read') if key in snapshot})
                source.update(id=uuid4().hex, library_id=citation['resource_id'], library_revision=citation['revision'], pinned=True)
                sources[key] = store_resource(project, source)['resource']['id']
        state.refresh_from_db(fields=['resources'])
        if not set(sources.values()).issubset({source['id'] for source in state.resources}):
            raise ValidationError('项目来源空间不足，请缩小本次知识范围后重试。')
        return {'knowledge_path': path, 'nodes': nodes, 'sources': sources,
                'notice': '来源已接入，目标尚未改变；请在阶段计划中覆盖这些节点及来源，已有范围调整须用户确认。'}
    if action == 'probe':
        path = state.plan.get('knowledge_path', {})
        if not message or state.status != 'active' or data.get('node_id') not in {node['id'] for node in closure(owned_version(project, path.get('version_id')).snapshot, path.get('targets', []))}:
            raise ValidationError('检查须在正在学习的已选知识范围内登记。')
        if not data.get('mode') or not data.get('question') or not data.get('rubric'):
            raise ValidationError('请先登记任务、常规或候选迁移类型与具体判断标准。')
        content = {key: data[key] for key in ('node_id', 'mode', 'question', 'rubric')}
        content.update(version_id=path['version_id'], question_hash=_fingerprint(data['question']))
        ticket = {'revision': state.revision, 'version_id': path['version_id']}
        if project_ticket is not None and ticket != project_ticket:
            raise LearningConflict('检查题的学习安排已变化，请重新出题。')
        old = ProjectLearningEvent.objects.filter(project=project, kind='probe', content__version_id=path['version_id'],
            content__node_id=data['node_id'], content__question_hash=content['question_hash']).first()
        if old and old.message_id != message.pk:
            raise ValidationError('这道任务已登记过，请换一个实际任务，避免同题反复累计。')
        if old and (prepare_change or project_ticket is not None) and any(old.content.get(key) != value for key, value in content.items()):
            raise LearningConflict('原检查题的内容或标准已变化，请换一道题。')
        if prepare_change:
            return {'phase': 'prepared', 'question': content['question'], '_ulr_project_ticket': ticket,
                    'notice': '请原样向用户呈现 question，运行时随答复保存。判断标准留待后续作答后使用。'}
        if old:
            if project_ticket is not None and not old.content.get('reply_bound'):
                old.content['reply_bound'] = True
                old.save(update_fields=['content'])
            return {'probe_id': old.pk, **old.content}
        if project_ticket is not None:
            content['reply_bound'] = True
        event = ProjectLearningEvent.objects.create(project=project, message=message, kind='probe', content=content)
        return {'probe_id': event.pk, **content, 'notice': '必须在本轮回复中原样呈现 question，成功回复后等待下一轮真实作答。'}
    raise ValidationError('不支持的知识操作。')
