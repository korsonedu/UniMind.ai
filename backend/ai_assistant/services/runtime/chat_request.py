"""Bind chat requests to their owner, project, learning activity and usage receipt."""
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from ai_assistant.models import (
    AIChatMessage, Conversation, ConversationProject, ProjectLearning, ProjectLearningEvent, chat_receipt_deleted,
)
from ai_assistant.serializers import chat_interaction
from .workbench_grounding import WorkbenchGrounding, active_sources, is_personal_space, parse_source_ids


class ProjectAssignmentSerializer(serializers.Serializer):
    project_id = serializers.PrimaryKeyRelatedField(queryset=ConversationProject.objects.none(), allow_null=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['project_id'].queryset = ConversationProject.objects.filter(user=self.context['request'].user)


class BlockActivityInput(serializers.Serializer):
    block_id = serializers.IntegerField(min_value=1)
    stage_id = serializers.CharField(max_length=60, required=False)
    version_id = serializers.IntegerField(min_value=1, required=False)
    atom_id = serializers.IntegerField(min_value=1, required=False)


def project_ready_blocks(project):
    from knowledge_builder.models import KnowledgeTreeBuild, LearningBlock
    from knowledge_builder.build_state import visible_builds

    visible = visible_builds(project.user).filter(
        Q(status=KnowledgeTreeBuild.Status.COMPLETED)
        | Q(status=KnowledgeTreeBuild.Status.STREAMING, project=project, created_by=project.user),
    )
    return LearningBlock.objects.select_related('build').filter(
        build__in=visible, materialization_status=LearningBlock.MaterializationStatus.READY,
    )


def _workbench_user(user, bot):
    return bot.bot_type == 'planner' and is_personal_space(user)


def _workbench_source_ids(request, bot):
    if 'workbench_source_ids' in request.data and _workbench_user(request.user, bot):
        return parse_source_ids(request.data['workbench_source_ids'])
    return None


def _chat_workbench_grounding(conversation, source_ids):
    project = conversation.project
    if project is not None and project.user_id == conversation.user_id:
        return WorkbenchGrounding(project, active_sources(project, source_ids), precise=True)
    if source_ids:
        raise serializers.ValidationError({'workbench_source_ids': '请在当前资料所属的项目会话中选择资料。'})
    return None


def _chat_request_fingerprint(user, data, bot):
    import hashlib
    import json
    request_content = {
        'message': data.get('message', '').strip(), 'bot_id': bot.pk,
        'conversation_id': str(data.get('conversation_id') or ''),
        'note_ids': data.get('note_ids'), 'note_selection': data.get('note_selection', ''),
    }
    for key in ('chat_materials', 'images'):
        if data.get(key):
            request_content[key] = data[key]
    request_content.update(chat_interaction(data))
    if 'ulp' in data:
        request_content.update(ulp=data['ulp'], ulp_intent=data.get('ulp_intent', 'reply'))
    if 'course_context' in data:
        request_content['course_context'] = data['course_context']
    if external_context := data.get('external_video_context'):
        # Keep the images distinguishable without serializing their base64 into the fingerprint JSON.
        external_context = dict(external_context)
        if visual := external_context.get('visual'):
            external_context['visual'] = {
                name: {**frame, 'image': hashlib.sha256(frame['image'].encode()).hexdigest()}
                if name in ('current', 'previous') and isinstance(frame, dict)
                and isinstance(frame.get('image'), str) else frame
                for name, frame in visual.items()
            }
        request_content['external_video_context'] = external_context
    if 'learning_activity' in data:
        request_content['learning_activity'] = data['learning_activity']
    if 'workbench_source_ids' in data and _workbench_user(user, bot):
        request_content['workbench_source_ids'] = data['workbench_source_ids']
    return hashlib.sha256(json.dumps(request_content, sort_keys=True).encode()).hexdigest()


def _reserve_chat_request(user, data, bot, *, conversation_id=None):
    from users.learning import reserve_ai_call
    reservation = reserve_ai_call(user, data.get('request_id'), fingerprint=_chat_request_fingerprint(user, data, bot),
                                  conversation_id=conversation_id)
    if not reservation.acquired:
        if chat_receipt_deleted(reservation):
            reservation.response = {'deleted': True}
        elif reservation.status == 'succeeded':
            from .ulr_history import require_receipt_sources
            require_receipt_sources(user, reservation.response)
    return reservation


def save_new_conversation_project(request, bot, conversation_id):
    serializer = ProjectAssignmentSerializer(data={'project_id': request.data.get('project_id')}, context={'request': request})
    serializer.is_valid(raise_exception=True)
    if (Conversation.objects.filter(conversation_id=conversation_id).exclude(user=request.user).exists()
            or AIChatMessage.objects.filter(conversation_id=conversation_id).exclude(user=request.user).exists()):
        raise PermissionDenied('无权修改此对话')
    # 历史会话未生成元数据时仍属于未分类，归属只在首次创建时确定。
    project = None if AIChatMessage.objects.filter(user=request.user, conversation_id=conversation_id).exists() else serializer.validated_data['project_id']
    conversation, _ = Conversation.objects.get_or_create(
        conversation_id=conversation_id, user=request.user,
        defaults={'bot': bot, 'project': project},
    )
    if conversation.project_id:
        with transaction.atomic():
            state, _ = ProjectLearning.objects.get_or_create(project=conversation.project)
            state = ProjectLearning.objects.select_for_update().get(pk=state.pk)
            state.last_conversation = conversation
            if state.status == 'active':
                state.followup_at = None
            state.save(update_fields=['last_conversation', 'followup_at', 'updated_at'])
            ProjectLearningEvent.objects.create(project=conversation.project, kind='turn', content={})
    return conversation


def learning_activity_metadata(request, conversation_id):
    """Resolve a viewed object through its owned project before adding model context."""
    raw = request.data.get('learning_activity')
    from ai_assistant.services.state.project_state import activity_snapshot

    conversations = Conversation.objects.filter(user=request.user, conversation_id=conversation_id,
        project__user=request.user).select_related('project', 'bot')
    bound = conversations.filter(knowledge_block_id__isnull=False).first()
    if bound:
        from knowledge_builder.block_study import block_activity_content

        if raw is not None and not isinstance(raw, dict):
            raise ValidationError('学习内容引用格式无效。')
        raw = {'block_id': bound.knowledge_block_id, **(raw or {})}
        activity = BlockActivityInput(data=raw)
        activity.is_valid(raise_exception=True)
        block_id = activity.validated_data['block_id']
        if block_id != bound.knowledge_block_id:
            raise ValidationError('请从知识图谱打开对应知识块的对话。')
        block = get_object_or_404(project_ready_blocks(bound.project), pk=block_id)
        content = block_activity_content(block, bound.project, atom_id=activity.validated_data.get('atom_id'),
            source_ids=_workbench_source_ids(request, bound.bot))
        if any(raw.get(key) for key in ('task_id', 'resource_id', 'node_id', 'targets')) or (
                raw.get('stage_id') and raw['stage_id'] != bound.block_stage_id):
            return {'learning_activity': {**activity_snapshot(bound.project, raw), 'block_id': block_id, 'block': content}}
        return {'learning_activity': {'kind': 'block', **bound.learning_activity, 'content': content, 'mainline': False}}
    if not raw:
        return {}
    if isinstance(raw, dict) and 'block_id' in raw:
        raise ValidationError('请从知识图谱打开对应知识块的对话。')
    conversation = get_object_or_404(conversations)
    return {'learning_activity': activity_snapshot(conversation.project, raw)}
