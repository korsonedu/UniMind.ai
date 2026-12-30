from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from django.conf import settings
from django.shortcuts import get_object_or_404
from knowledge_builder.source_alignment import with_project_source_anchors
from users.permissions import IsMember
from .models import ConversationProject, Conversation
from .services.project_learning import change_learning, learning_data
from .services.language import request_language
from .services.facts.teaching_sidecar import PRESENTATION_SURFACES, record_exposure_presentation


class LearningExposurePresentSerializer(serializers.Serializer):
    message_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    surface = serializers.ChoiceField(choices=PRESENTATION_SURFACES, default='chat_card')
    card_type = serializers.CharField(max_length=64, allow_blank=True, trim_whitespace=False, default='')

    def validate_card_type(self, value):
        if not isinstance(self.initial_data.get('card_type', ''), str):
            raise serializers.ValidationError('卡片类型须为字符串。')
        return value


class LearningExposurePresentView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = LearningExposurePresentSerializer

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(record_exposure_presentation(request.user, **serializer.validated_data))


class ProjectLearningView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk):
        project = get_object_or_404(ConversationProject, pk=pk, user=request.user)
        if request.query_params.get('history') == 'plans':
            from .services.state.project_state import unconfirmed_plan_ids
            from users.feature_access import has_learning_feature
            can_review = has_learning_feature(request.user, 'quiz.exam')
            events = project.learning_events.filter(kind__in=['plan', 'accept', 'complete', 'reflection']).exclude(
                pk__in=unconfirmed_plan_ids(project))
            return Response([{'id': e.pk, 'created_at': e.created_at, 'plan': e.content.get('previous_plan'),
                              'reflection': e.content.get('reason') if e.kind == 'reflection' else None,
                              'goal': e.content.get('goal') or (e.content.get('summary') or {}).get('goal'),
                              'outcome': e.content.get('outcome'), 'summary': e.content.get('summary') if can_review else None,
                              'excluded': bool(e.content.get('exclude_from_recall'))}
                             for e in events if e.kind in ('complete', 'reflection') or e.content.get('previous_plan')])
        if request.query_params.get('conversation_id'):
            conversation_id = serializers.UUIDField().run_validation(request.query_params['conversation_id'])
            if Conversation.objects.filter(conversation_id=conversation_id).exclude(user=request.user, project=project).exists():
                from django.http import Http404
                raise Http404
        data = learning_data(project, language=request_language(request))
        if settings.UNIMIND_LEARNING_MEMORY_CONNECTORS:
            from .models import LearningKnowledgeVersion
            from .services.learning_recall import last_viewed_node
            version = LearningKnowledgeVersion.objects.filter(
                pk=(data['plan'].get('knowledge_path') or {}).get('version_id'), knowledge_map__user=request.user).first()
            data.update(memory_connectors=True, last_viewed_node=last_viewed_node(project, version))
        data['knowledge'] = with_project_source_anchors(project, data['knowledge'])
        return Response(data)

    def patch(self, request, pk):
        project = get_object_or_404(ConversationProject, pk=pk, user=request.user)
        if request.data.get('action') not in ('enable_planning', 'reflection', 'recall', 'pause', 'resume', 'complete', 'schedule', 'accept', 'reject', 'reminders', 'focus'):
            raise serializers.ValidationError('学习进展通过当前项目对话记录。')
        data = change_learning(project, request.data, language=request_language(request))
        data['knowledge'] = with_project_source_anchors(project, data['knowledge'])
        return Response(data)

class ProjectLearningKnowledgeView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk):
        from .services.learning_knowledge import knowledge_operation
        project = get_object_or_404(ConversationProject, pk=pk, user=request.user)
        if request.query_params.get('version_id'):
            data = knowledge_operation(project, {'action': 'read', 'version_id': request.query_params['version_id']})
            return Response(with_project_source_anchors(project, data))
        return Response(knowledge_operation(project, {'action': 'search', 'query': request.query_params.get('query', '')}))

    def post(self, request, pk):
        from .services.learning_knowledge import knowledge_operation
        project = get_object_or_404(ConversationProject, pk=pk, user=request.user)
        if request.data.get('action') == 'remember_view' and settings.UNIMIND_LEARNING_MEMORY_CONNECTORS:
            from .services.learning_recall import remember_view
            version_id = serializers.IntegerField(min_value=1).run_validation(request.data.get('version_id'))
            node_id = serializers.CharField(max_length=60).run_validation(request.data.get('node_id'))
            remember_view(project, version_id, node_id)
            return Response(status=204)
        if request.data.get('action') not in ('save', 'prepare', 'from_build'):
            raise serializers.ValidationError('实际检查请在学习对话中完成。')
        data = knowledge_operation(project, request.data)
        if request.data.get('action') == 'from_build':
            data['knowledge'] = with_project_source_anchors(project, data['knowledge'])
        return Response(data)
