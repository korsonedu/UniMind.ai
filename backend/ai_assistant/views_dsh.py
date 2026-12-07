"""Opt-in DSH callbacks and site entry; reuse the existing AI call ledger."""
import hashlib
import json
from urllib.parse import urlsplit
from django.conf import settings
from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from ai_engine.config import effective_llm_config, get_model_for_task
from users.permissions import IsMember
from .dsh_authentication import DshTaskAuthentication
from .models import AIChatMessage
from .services.dsh_service import build_context, execute_tool
from .services.dsh_runtime import DshUnavailable, run_site_action, quota_write_lock, site_request_lock
from .services.ulr_config import ulr_enabled
from users.learning import reserve_ai_call, confirm_ai_call, release_ai_call
from users.models import AIUsageReservation


class RouteMessage(serializers.Serializer):
    role = serializers.ChoiceField(choices=('user', 'assistant'))
    content = serializers.CharField(max_length=1000, allow_blank=True)


class ContextInput(serializers.Serializer):
    message = serializers.CharField(max_length=4000, required=False, allow_blank=True, default='')
    recent_messages = RouteMessage(many=True, required=False, default=list, max_length=6)


class ToolInput(serializers.Serializer):
    arguments = serializers.DictField(default=dict)
    memory_version = serializers.CharField(min_length=64, max_length=64)
    tool_revision = serializers.IntegerField(min_value=1, required=False)


class DshContextView(APIView):
    authentication_classes = [DshTaskAuthentication, *api_settings.DEFAULT_AUTHENTICATION_CLASSES]
    permission_classes = [IsMember]

    def post(self, request):
        if not getattr(settings, 'UNIMIND_DSH_ENABLED', False):
            raise NotFound()
        data = ContextInput(data=request.data)
        data.is_valid(raise_exception=True)
        claims = request.auth if isinstance(request.auth, dict) else {}
        context = build_context(request.user, **data.validated_data, chat_context=claims.get('chat_context'))
        if isinstance(request.auth, dict) and request.auth.get('chat_context'):
            from .services.dsh_xiaoyu import task_context, task_course_visual
            chat_context = request.auth['chat_context']
            context['system_prompt'] += task_context(request.user, chat_context, data.validated_data['message'])
            from .services.decision.teaching_reply import teaching_turn_instructions
            context['system_prompt'] += teaching_turn_instructions(data.validated_data['message'])
            if chat_context.get('history_digest'):
                context['reauthorize_history'] = True
            visual = task_course_visual(request.user, chat_context, data.validated_data['message'])
            if visual:
                context['course_visual_content'] = visual
                context['course_visual_message'] = data.validated_data['message']
        return Response(context)


class DshToolView(APIView):
    authentication_classes = [DshTaskAuthentication, *api_settings.DEFAULT_AUTHENTICATION_CLASSES]
    permission_classes = [IsMember]

    def post(self, request, name):
        if not getattr(settings, 'UNIMIND_DSH_ENABLED', False):
            raise NotFound()
        data = ToolInput(data=request.data)
        data.is_valid(raise_exception=True)
        source = request.auth.get('reservation') if isinstance(request.auth, dict) else None
        claims = request.auth if isinstance(request.auth, dict) else None
        return Response(execute_tool(request.user, name, **data.validated_data, source=source,
                                     chat_context=claims.get('chat_context') if claims else None))


class SiteChatInput(serializers.Serializer):
    message = serializers.CharField(max_length=4000)
    request_id = serializers.UUIDField()
    session_id = serializers.RegexField(r'^[0-9a-f]{32}$', required=False, allow_null=True, default=None)


class SessionInput(serializers.Serializer):
    session_id = serializers.RegexField(r'^[0-9a-f]{32}$', required=False, allow_null=True, default=None)


class DshSiteView(APIView):
    permission_classes = [IsMember]

    def enabled(self):
        return settings.UNIMIND_DSH_ENABLED and settings.UNIMIND_DSH_SITE_ENABLED

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not self.enabled():
            raise NotFound()


class DshStatusView(DshSiteView):
    def get(self, request):
        fixture = getattr(settings, 'UNIMIND_DSH_FIXTURE_URL', '')
        if fixture:
            configured = (settings.DEBUG and urlsplit(fixture).scheme == 'http'
                          and urlsplit(fixture).hostname in ('127.0.0.1', 'localhost', '::1'))
            mode = 'local-protocol-smoke' if configured else 'unavailable'
        else:
            config = get_model_for_task('assistant.chat.planner')
            configured = urlsplit(config['base_url']).hostname == 'api.deepseek.com' and bool(config['api_key'])
            mode = 'deepseek-official' if configured else 'unavailable'
        return Response({'student': {'id': request.user.pk, 'name': request.user.nickname or request.user.username},
                         'mode': mode, 'model_configured': configured})


def deleted_session_records(user):
    return AIUsageReservation.objects.filter(user=user, response__engine='dsh', response__deleted=True)


def complete_chat(user, body, on_event=None):
    with site_request_lock(user):
        if session_id := body['session_id']:
            if deleted_session_records(user).filter(response__session_id=session_id).exists():
                raise NotFound()
            from .services.dsh_xiaoyu import DSH_HANDOFF_ENGINES
            history = AIChatMessage.objects.filter(user=user, role='assistant')
            linked = history.filter(Q(metadata__dsh_session_id=session_id) |
                                    Q(metadata__dsh_imported_session_id=session_id)).values('conversation_id')
            if history.filter(conversation_id__in=linked, metadata__engine__in=DSH_HANDOFF_ENGINES).exists():
                raise NotFound()
        fingerprint = hashlib.sha256(json.dumps({'engine': 'dsh', 'message': body['message'],
                                                 'session_id': body['session_id']}, sort_keys=True).encode()).hexdigest()
        with quota_write_lock():
            reservation = reserve_ai_call(user, body['request_id'], fingerprint=fingerprint)
        if not reservation.acquired:
            if reservation.status == 'pending':
                error = DshUnavailable({'error': '这条提问仍在处理中。'})
                error.status_code = 409
                raise error
            if reservation.response.get('deleted'):
                error = DshUnavailable({'error': '该会话已删除。'})
                error.status_code = 410
                raise error
            return reservation.response
        try:
            result = run_site_action(user, 'chat', message=body['message'],
                                     session_id=body['session_id'], reservation=reservation,
                                     **({'on_event': on_event} if on_event else {}))
            if result.get('finish_reason') != 'completed' or not result.get('content', '').strip():
                raise DshUnavailable('本轮回答未完整完成，未扣除问答额度。')
            result.update(request_id=str(reservation.request_id), engine='dsh')
            with quota_write_lock():
                confirmed = confirm_ai_call(reservation, response=result)
            if confirmed.status != 'succeeded' or confirmed.attempt_id != reservation.attempt_id:
                raise DshUnavailable()
            return result
        finally:
            with quota_write_lock():
                release_ai_call(reservation)


class DshChatView(DshSiteView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if effective_llm_config():
            raise ValidationError('此聊天入口仅支持平台算力。请在小宇聊天中使用自定义算力。')

    def post(self, request):
        data = SiteChatInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(complete_chat(request.user, data.validated_data))


class DshChatStreamView(DshChatView):
    def post(self, request):
        from django.http import StreamingHttpResponse
        from .services.dsh_stream import stream_events
        data = SiteChatInput(data=request.data)
        data.is_valid(raise_exception=True)
        response = StreamingHttpResponse(stream_events(lambda emit: complete_chat(request.user, data.validated_data, emit)),
                                         content_type='text/event-stream')
        response['Cache-Control'] = 'no-store'
        response['X-Accel-Buffering'] = 'no'
        return response


class DshSessionListView(DshSiteView):
    def get(self, request):
        with site_request_lock(request.user):
            result = run_site_action(request.user, 'list')
            sessions = result['sessions']
            deleted = set(deleted_session_records(request.user).filter(
                response__session_id__in=[session['id'] for session in sessions]).values_list('response__session_id', flat=True))
            return Response({**result, 'sessions': [session for session in sessions if session['id'] not in deleted],
                             'student_id': request.user.pk})


class DshSessionView(DshSiteView):
    def post(self, request, action):
        data = SessionInput(data=request.data)
        data.is_valid(raise_exception=True)
        session_id = data.validated_data['session_id']
        if action not in ('new', 'read', 'delete'):
            raise NotFound()
        if action != 'new' and not session_id:
            raise ValidationError({'session_id': '需要会话标识。'})
        with site_request_lock(request.user):
            if action == 'read' and deleted_session_records(request.user).filter(response__session_id=session_id).exists():
                raise NotFound()
            deleted = 0
            if action == 'delete':
                with quota_write_lock():
                    deleted = AIUsageReservation.objects.filter(user=request.user, response__engine='dsh',
                        response__session_id=session_id).update(response={'engine': 'dsh', 'session_id': session_id, 'deleted': True})
            try:
                result = run_site_action(request.user, action, session_id=session_id)
            except DshUnavailable as exc:
                if action == 'delete' and deleted and exc.status_code == 404:
                    result = {'deleted': True}
                else:
                    raise
            return Response(result)


class StudentActionView(DshSiteView):
    def enabled(self):
        return ulr_enabled() or super().enabled()


class DshConfirmView(StudentActionView):
    def post(self, request):
        from .services.dsh_actions import confirm
        return Response(confirm(request.user, request.data))


class DshSubmissionView(StudentActionView):
    def get(self, request, request_id):
        from django.shortcuts import get_object_or_404
        from .models import DshSubmission
        from .services.dsh_actions import check_feature
        row = get_object_or_404(DshSubmission, user=request.user, request_id=request_id)
        check_feature(request.user, row.kind)
        return Response(row.response)
