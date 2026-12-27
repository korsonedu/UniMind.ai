"""Resolve owned paths, verify prerequisite coverage and bind their pinned sources."""
from uuid import uuid4

from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from ai_assistant.models import LearningKnowledgeVersion, LearningResourceVersion
from ai_assistant.services.runtime.learning_resources import store_resource
from knowledge_builder.scale import MAX_BLOCKS_HARD_CAP


MAX_MANUAL_KNOWLEDGE_NODES = 30


class PathInput(serializers.Serializer):
    version_id = serializers.IntegerField(min_value=1)
    targets = serializers.ListField(
        child=serializers.CharField(max_length=60), min_length=1, max_length=MAX_BLOCKS_HARD_CAP,
    )
    depth = serializers.ChoiceField(choices=['apply', 'transfer'])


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


def prepare_path(project, data, state):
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
