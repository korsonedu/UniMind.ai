from uuid import uuid4

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers, viewsets
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from users.views import IsMember
from .models import AIChatMessage, Bot, Conversation, ConversationProject, LearningKnowledgeVersion, ProjectLearning, ProjectSection
from .serializers import ConversationSerializer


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
        fields = ('id', 'name', 'section_id', 'instructions', 'created_at', 'learning_summary', 'source_count', 'has_knowledge_graph')
        read_only_fields = ('id', 'created_at')


class ProjectCreateSerializer(ProjectSerializer):
    planning_enabled = serializers.BooleanField(write_only=True, default=False)

    class Meta(ProjectSerializer.Meta):
        fields = (*ProjectSerializer.Meta.fields, 'planning_enabled')

    @transaction.atomic
    def create(self, validated_data):
        from .models import ProjectLearning
        enabled = validated_data.pop('planning_enabled')
        project = super().create(validated_data)
        if enabled:
            ProjectLearning.objects.create(project=project, planning_enabled=True)
        return project


class ProjectAssignmentSerializer(serializers.Serializer):
    project_id = serializers.PrimaryKeyRelatedField(queryset=ConversationProject.objects.none(), allow_null=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['project_id'].queryset = ConversationProject.objects.filter(user=self.context['request'].user)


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


class ConversationUpdateSerializer(serializers.ModelSerializer):
    title = serializers.CharField(max_length=120, required=False)
    project_id = serializers.PrimaryKeyRelatedField(source='project', queryset=ConversationProject.objects.none(), allow_null=True, required=False)

    class Meta:
        model = Conversation
        fields = ('conversation_id', 'title', 'is_pinned', 'project_id')
        read_only_fields = ('conversation_id',)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['project_id'].queryset = ConversationProject.objects.filter(user=self.context['request'].user)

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


class BlockActivityInput(serializers.Serializer):
    block_id = serializers.IntegerField(min_value=1)
    stage_id = serializers.CharField(max_length=60, required=False)
    version_id = serializers.IntegerField(min_value=1, required=False)
    atom_id = serializers.IntegerField(min_value=1, required=False)


class BlockConversationInput(serializers.Serializer):
    bot_id = serializers.IntegerField(min_value=1)
    conversation_id = serializers.UUIDField(required=False)
    learning_activity = BlockActivityInput()


def _project_ready_blocks(project):
    from knowledge_builder.models import KnowledgeTreeBuild, LearningBlock
    from knowledge_builder.views import _visible_builds

    visible = _visible_builds(project.user).filter(
        Q(status=KnowledgeTreeBuild.Status.COMPLETED)
        | Q(status=KnowledgeTreeBuild.Status.STREAMING, project=project, created_by=project.user),
    )
    return LearningBlock.objects.select_related('build').filter(
        build__in=visible, materialization_status=LearningBlock.MaterializationStatus.READY,
    )


def project_block_reference(project, block_id):
    from knowledge_builder.models import KnowledgeTreeBuild
    from .services.state.project_state import unconfirmed_pending_plan, unconfirmed_plan_ids

    ready = _project_ready_blocks(project)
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
        from .models import ProjectLearning, ProjectLearningEvent
        with transaction.atomic():
            state, _ = ProjectLearning.objects.get_or_create(project=conversation.project)
            state = ProjectLearning.objects.select_for_update().get(pk=state.pk)
            state.last_conversation = conversation
            if state.status == 'active':
                state.followup_at = None
            state.save(update_fields=['last_conversation', 'followup_at', 'updated_at'])
            ProjectLearningEvent.objects.create(project=conversation.project, kind='turn', content={})
    return conversation


def add_project_context(user, conversation_id, history):
    conversation = Conversation.objects.filter(
        user=user, conversation_id=conversation_id, project__user=user,
    ).select_related('project').first()
    if not conversation:
        return history
    from .services.project_learning import project_context, model_project_context
    return [{'role': 'user', 'content': model_project_context(project_context(user, conversation_id))}] + history


def learning_activity_metadata(request, conversation_id):
    """Resolve a viewed object through its owned project before adding model context."""
    raw = request.data.get('learning_activity')
    from .services.project_learning import activity_snapshot

    conversations = Conversation.objects.filter(user=request.user, conversation_id=conversation_id,
        project__user=request.user).select_related('project', 'bot')
    bound = conversations.filter(knowledge_block_id__isnull=False).first()
    if bound:
        from knowledge_builder.block_study import block_activity_content
        from .views import _workbench_source_ids

        if raw is not None and not isinstance(raw, dict):
            raise ValidationError('学习内容引用格式无效。')
        raw = {'block_id': bound.knowledge_block_id, **(raw or {})}
        activity = BlockActivityInput(data=raw)
        activity.is_valid(raise_exception=True)
        block_id = activity.validated_data['block_id']
        if block_id != bound.knowledge_block_id:
            raise ValidationError('请从知识图谱打开对应知识块的对话。')
        block = get_object_or_404(_project_ready_blocks(bound.project), pk=block_id)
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
