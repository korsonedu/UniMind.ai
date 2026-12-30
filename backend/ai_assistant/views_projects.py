from uuid import uuid4

from django.db import transaction
from django.db.models import Count, Exists, OuterRef
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers, viewsets
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from users.views import IsMember
from .models import AIChatMessage, Bot, Conversation, ConversationProject, LearningKnowledgeVersion, ProjectLearning, ProjectSection
from .serializers import ConversationSerializer
from .services.runtime.chat_request import (
    BlockActivityInput, learning_activity_metadata, project_ready_blocks, save_new_conversation_project,
)
from .services.state.project_state import add_project_context


class ProjectSectionSerializer(serializers.ModelSerializer):
    user = serializers.HiddenField(default=serializers.CurrentUserDefault())

    class Meta:
        model = ProjectSection
        fields = ('id', 'user', 'name')


class ProjectSectionViewSet(viewsets.ModelViewSet):
    serializer_class = ProjectSectionSerializer
    permission_classes = [IsMember]

    def get_queryset(self):
        return ProjectSection.objects.filter(user=self.request.user)


class ProjectSerializer(serializers.ModelSerializer):
    section_id = serializers.PrimaryKeyRelatedField(
        source='section', queryset=ProjectSection.objects.none(), allow_null=True, required=False,
    )
    learning_summary = serializers.SerializerMethodField()
    source_count = serializers.SerializerMethodField()
    has_knowledge_graph = serializers.BooleanField(read_only=True, default=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['section_id'].queryset = ProjectSection.objects.filter(user=self.context['request'].user)

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save(update_fields=validated_data.keys())
        return instance

    def get_learning_summary(self, project):
        from .models import ProjectLearning
        try:
            state = project.learning
        except ProjectLearning.DoesNotExist:
            return None
        return {'status': state.status, 'next_action': state.next_action,
                'conversation_id': str(state.last_conversation.conversation_id) if state.last_conversation else None}

    def get_source_count(self, project):
        if hasattr(project, 'source_count'):
            return project.source_count
        return project.workbench_sources.count()

    class Meta:
        model = ConversationProject
        fields = ('id', 'name', 'section_id', 'instructions', 'is_archived', 'created_at', 'learning_summary', 'source_count', 'has_knowledge_graph')
        read_only_fields = ('id', 'created_at')


class ProjectCreateSerializer(ProjectSerializer):
    planning_enabled = serializers.BooleanField(write_only=True, default=False)
    conversation_id = serializers.UUIDField(write_only=True, required=False)

    class Meta(ProjectSerializer.Meta):
        fields = (*ProjectSerializer.Meta.fields, 'planning_enabled', 'conversation_id')

    @transaction.atomic
    def create(self, validated_data):
        from .models import ProjectLearning
        enabled = validated_data.pop('planning_enabled')
        conversation_id = validated_data.pop('conversation_id', None)
        project = super().create(validated_data)
        if conversation_id:
            conversation = get_object_or_404(Conversation.objects.select_for_update(), user=project.user,
                conversation_id=conversation_id, project__isnull=True, bot__is_xiaoyu=True)
            change = ConversationUpdateSerializer(conversation, data={'project_id': project.pk},
                                                  partial=True, context=self.context)
            change.is_valid(raise_exception=True)
            change.save()
        if enabled:
            ProjectLearning.objects.create(project=project, planning_enabled=True)
        return project


def _projects_for_user(user):
    from knowledge_builder.models import KnowledgeTreeBuild

    graphs = KnowledgeTreeBuild.objects.filter(
        project_id=OuterRef('pk'), created_by=user,
        status__in=(KnowledgeTreeBuild.Status.STREAMING, KnowledgeTreeBuild.Status.COMPLETED),
    )
    return ConversationProject.objects.filter(user=user).select_related('learning__last_conversation').annotate(
        source_count=Count('workbench_sources'), has_knowledge_graph=Exists(graphs),
    )


class ProjectListCreateView(generics.ListCreateAPIView):
    serializer_class = ProjectCreateSerializer
    permission_classes = [IsMember]

    def get_queryset(self):
        return _projects_for_user(self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class ProjectDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ProjectSerializer
    permission_classes = [IsMember]

    def get_queryset(self):
        return _projects_for_user(self.request.user)

    def perform_destroy(self, instance):
        from .services.dsh_runtime import quota_write_lock
        with quota_write_lock():
            super().perform_destroy(instance)


class ReadingPositionSerializer(serializers.Serializer):
    message = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    offset = serializers.FloatField(min_value=0, max_value=1)


class ConversationUpdateSerializer(serializers.ModelSerializer):
    reading_position = ReadingPositionSerializer(required=False, write_only=True)
    title = serializers.CharField(max_length=120, required=False)
    project_id = serializers.PrimaryKeyRelatedField(source='project', queryset=ConversationProject.objects.none(), allow_null=True, required=False)

    class Meta:
        model = Conversation
        fields = ('conversation_id', 'title', 'is_pinned', 'is_archived', 'project_id', 'subject', 'reading_position')
        read_only_fields = ('conversation_id',)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['project_id'].queryset = ConversationProject.objects.filter(user=self.context['request'].user)

    def update(self, instance, validated_data):
        if position := validated_data.get('reading_position'):
            from django.utils import timezone
            if not 0 <= position['offset'] <= 1 or not AIChatMessage.objects.filter(
                    pk=position['message'], conversation_id=instance.conversation_id,
                    user=instance.user, bot=instance.bot).exists():
                raise ValidationError('阅读位置不属于这段对话。')
            position['at'] = timezone.now().isoformat()
            if len(validated_data) == 1:
                instance.reading_position = position
                instance.save(update_fields=['reading_position'])
                return instance
        project = validated_data.get('project', instance.project)
        if project != instance.project:
            validated_data['subject'] = ''
        elif validated_data.get('subject') and not project:
            raise ValidationError('请先选择所属项目。')
        if 'title' in validated_data:
            from .models import PendingConversationTitle
            instance.previous_titles = instance.titles_before(validated_data['title'])
            instance.auto_title = False
            PendingConversationTitle.objects.filter(conversation=instance).delete()
        return super().update(instance, validated_data)

    def validate_project_id(self, project):
        if (project.pk if project else None) != self.instance.project_id:
            if self.instance.knowledge_block_id or AIChatMessage.objects.filter(
                    conversation_id=self.instance.conversation_id, metadata__has_key='ulp').exists():
                raise ValidationError('知识块对话属于原项目。')
        return project


class ConversationDetailView(generics.UpdateAPIView):
    serializer_class = ConversationUpdateSerializer
    permission_classes = [IsMember]
    http_method_names = ['patch', 'options']

    @transaction.atomic
    def patch(self, request, *args, **kwargs):
        return super().patch(request, *args, **kwargs)

    def get_object(self):
        conversation_id = self.kwargs['conversation_id']
        conversation = Conversation.objects.select_for_update().filter(user=self.request.user, conversation_id=conversation_id).first()
        if conversation:
            return conversation
        message = AIChatMessage.objects.filter(user=self.request.user, conversation_id=conversation_id, bot__isnull=False).first()
        if not message or Conversation.objects.filter(conversation_id=conversation_id).exists():
            raise NotFound()
        conversation, _ = Conversation.objects.get_or_create(
            user=self.request.user, conversation_id=conversation_id, defaults={'bot_id': message.bot_id},
        )
        return conversation


class BlockConversationInput(serializers.Serializer):
    bot_id = serializers.IntegerField(min_value=1)
    conversation_id = serializers.UUIDField(required=False)
    learning_activity = BlockActivityInput()


def project_block_reference(project, block_id):
    from knowledge_builder.models import KnowledgeTreeBuild
    from .services.state.project_state import unconfirmed_pending_plan, unconfirmed_plan_ids

    ready = project_ready_blocks(project)
    build_ids = ready.filter(pk=block_id).values('build_id')
    get_object_or_404(KnowledgeTreeBuild.objects.select_for_update(no_key=True).only('pk'), pk__in=build_ids)
    block = get_object_or_404(ready, pk=block_id)
    state = ProjectLearning.objects.filter(project=project).first()
    plans = [state.plan] if state else []
    if state and (pending := state.pending_plan).get('plan') and not unconfirmed_pending_plan(project, pending, unconfirmed_plan_ids(project)):
        plans.append(pending['plan'])
    for plan in plans:
        path = plan.get('knowledge_path') or {}
        version = LearningKnowledgeVersion.objects.filter(pk=path.get('version_id'),
            knowledge_map__user=project.user, snapshot__builder__build_id=str(block.build_id)).first()
        if version:
            nodes = {node['id'] for node in version.snapshot['nodes'] if block_id in node.get('builder_block_ids', [])}
            stage_id = next((stage['id'] for stage in plan['stages'] if nodes.intersection(stage.get('knowledge_nodes', []))), '')
            return block, stage_id, version.pk
    if block.build.project_id == project.pk:
        return block, '', None
    raise NotFound()


class ProjectBlockConversationView(APIView):
    permission_classes = [IsMember]

    @transaction.atomic
    def post(self, request, pk):
        data = BlockConversationInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        project = get_object_or_404(ConversationProject.objects.select_for_update(no_key=True), pk=pk, user=request.user)
        bot = get_object_or_404(Bot, pk=values['bot_id'], is_xiaoyu=True, is_active=True)
        block, stage_id, version_id = project_block_reference(project, values['learning_activity']['block_id'])
        conversations = Conversation.objects.filter(project=project, user=request.user)
        conversation = conversations.filter(knowledge_block_id=block.pk).first()
        if conversation and conversation.bot_id != bot.pk:
            raise ValidationError('此知识块对话使用的是旧版小宇，暂时无法继续。')
        if conversation is None:
            title = f'{block.code} · {block.short_title}'[:120]
            conversation = conversations.select_for_update().filter(bot=bot, conversation_id=values.get('conversation_id'), knowledge_block_id__isnull=True).first()
            if conversation is None:
                conversation = Conversation.objects.create(user=request.user, bot=bot, project=project,
                    conversation_id=uuid4(), title=title, knowledge_block_id=block.pk,
                    block_stage_id=stage_id, block_version_id=version_id)
            else:
                conversation.knowledge_block_id = block.pk
                conversation.block_stage_id = stage_id
                conversation.block_version_id = version_id
                conversation.save(update_fields=['knowledge_block_id', 'block_stage_id', 'block_version_id'])
        elif (conversation.block_stage_id, conversation.block_version_id) != (stage_id, version_id):
            conversation.block_stage_id = stage_id
            conversation.block_version_id = version_id
            conversation.save(update_fields=['block_stage_id', 'block_version_id'])
        conversation.message_count = AIChatMessage.objects.filter(user=request.user, conversation_id=conversation.conversation_id).count()
        return Response(ConversationSerializer(conversation).data)
