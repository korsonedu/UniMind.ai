import asyncio
import os
import threading
import logging
import time
from contextlib import closing
from asgiref.sync import sync_to_async
from django.utils.decorators import method_decorator
from django.conf import settings
from django.db import close_old_connections
from rest_framework import generics, serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from ai_engine.config import active_user_llm_config, use_user_llm_config
from users import feature_access
from users.workspaces.identity import selected_institution
from .models import AIChatMessage, AgentMemory, Bot, Conversation, ProjectSource, mark_runtime_requests_deleted
from .services.external_audio_asr import ExternalAudioSnippetInput, transcribe_external_snippet
from .services.external_video_context import (
    external_video_context_text,
    external_video_visual_messages,
    prepare_external_video_context,
)
from .services.language import request_language
from .services.ulr_config import ulr_enabled
from .services.runtime.chat_request import (
    ProjectAssignmentSerializer, save_new_conversation_project, learning_activity_metadata,
    _chat_workbench_grounding, _reserve_chat_request, _workbench_source_ids, _workbench_user,
)
from .services.runtime.workbench_grounding import workbench_citation_metadata
from .services.runtime.ulr_history import chat_history
from .serializers import AIChatMessageSerializer, AgentMemorySerializer, BotSerializer, ConversationSerializer, chat_interaction
from .utils import get_student_academic_context
from notes.context import prepare_note_context, conversation_uses_notes
from notes.awareness import note_message_metadata
from .services.facts.asset_citations import legacy_asset_citations
from django.db import transaction
from users.views import IsMember
from core.analytics import record_event
from core.rate_limit import user_rate_limit

logger = logging.getLogger(__name__)

_AI_CHAT_SEMAPHORE = threading.Semaphore(
    int(os.getenv('AI_MAX_CONCURRENT_CHATS', '50'))
)


def _requires_workbench_runtime(request, bot, conversation_id, source_ids):
    if not _workbench_user(request.user, bot):
        return False
    if source_ids:
        return True
    conversation = Conversation.objects.filter(user=request.user, conversation_id=conversation_id).select_related(
        'project',
    ).first()
    if conversation:
        project = conversation.project
    else:
        if not request.data.get('project_id') or AIChatMessage.objects.filter(
            user=request.user, conversation_id=conversation_id,
        ).exists():
            return False
        assignment = ProjectAssignmentSerializer(data={'project_id': request.data['project_id']}, context={'request': request})
        assignment.is_valid(raise_exception=True)
        project = assignment.validated_data['project_id']
    return project is not None and project.user_id == request.user.pk and (
        source_ids is not None or project.workbench_sources.filter(
            user=request.user, is_selected=True, status=ProjectSource.Status.READY,
        ).exists()
    )


def _save_chat_project(request, bot, conversation_id, source_ids):
    if not _workbench_user(request.user, bot):
        save_new_conversation_project(request, bot, conversation_id)
        return None
    with transaction.atomic():
        conversation = save_new_conversation_project(request, bot, conversation_id)
        return _chat_workbench_grounding(conversation, source_ids)


def _duplicate_chat_response(reservation, *, stream=False):
    if reservation.response.get('deleted'):
        return Response({'error': '该会话已删除。'}, status=410)
    if reservation.status == 'pending':
        return Response({'error': '这条提问仍在处理中，请查看当前会话。',
                         'request_id': str(reservation.request_id)}, status=409)
    if stream:
        import json
        from django.http import StreamingHttpResponse
        events = ([reservation.response['user_message']] if reservation.response.get('user_message') else []) + [reservation.response]
        return StreamingHttpResponse([f"data: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events],
                                     content_type='text/event-stream')
    return Response({'status': 'completed', **reservation.response})


def _complete_ai_result(result, content, metadata=None):
    meaningful_card = bool(metadata and (metadata.get('visual') or metadata.get('generated_questions')))
    if not result or (not (content or '').strip() and not meaningful_card):
        return False
    if result.get('finish_reason') in ('length', 'content_filter', 'tool_limit', 'incomplete') or result.get('error'):
        return False
    choices = result.get('choices') or []
    if choices and choices[0].get('finish_reason') in ('length', 'content_filter'):
        return False
    return not any(text in (content or '') for text in ('AI 服务暂时不可用', 'AI 暂时无法响应', 'Agent 暂时无法响应', 'AI 助教暂时无法响应', 'LLM_API_KEY'))


def process_ai_chat(*args, reservation=None, user_llm_config=None, **kwargs):
    from users.learning import release_ai_call
    try:
        with use_user_llm_config(user_llm_config):
            return _process_ai_chat(*args, reservation=reservation, **kwargs)
    finally:
        if reservation:
            release_ai_call(reservation)


def _process_ai_chat(user, bot, user_message, pending_msg_id, conversation_id=None,
                    history_limit=10, current_user_message_id=None, reservation=None,
                    note_context='', note_sources=None, external_video_context=None, workbench_grounding=None):
    history_msgs = chat_history(
        user,
        bot,
        conversation_id,
        exclude_ids=(pending_msg_id, current_user_message_id),
        limit=history_limit,
    )

    project_history = history_msgs
    if note_context:
        project_history = project_history + [{'role': 'user', 'content': note_context}]

    # 获取学情与记忆上下文
    from ai_assistant.services.memory_service import build_memory_context
    student_context, memory_context, adaptive_directives = '', '', ''
    if feature_access.can_use_learning_context(user):
        student_context = get_student_academic_context(user)
        memory_context, adaptive_directives = build_memory_context(user, user_message, bot_type=bot.bot_type if bot else 'planner',
            chat_context={'conversation_id': str(conversation_id), 'message_id': current_user_message_id, 'bot_id': bot.pk if bot else None})

    from ai_assistant.services.chat_dispatch import dispatch_bot_chat

    tool_executor = None
    poll_variant_name = 'baseline'
    try:
        if external_video_context:
            # The polling chat builder consumes text. The prompt describes the captured frame times.
            project_history = project_history + [
                {'role': 'user', 'content': external_video_context_text(external_video_context)},
            ]
        with _AI_CHAT_SEMAPHORE:
            dispatch_result = dispatch_bot_chat(
                bot=bot,
                user=user,
                message=user_message,
                history=project_history,
                chat_context={'conversation_id': str(conversation_id), 'message_id': current_user_message_id, 'bot_id': bot.pk},
                institution=selected_institution(user),
                student_context=student_context,
                memory_context=memory_context,
                adaptive_directives=adaptive_directives,
                workbench_grounding=workbench_grounding,
            )
            res = dispatch_result['result']
            tool_executor = dispatch_result['tool_executor']
            poll_variant_name = dispatch_result.get('prompt_variant', 'baseline')

        pending_msg = AIChatMessage.objects.filter(id=pending_msg_id).first()

        if res and 'choices' in res:
            ai_content = res['choices'][0]['message']['content'] or ''
            finish_reason = res['choices'][0].get('finish_reason')

            # Format math
            ai_content = ai_content.replace('\\[', ' $$ ').replace('\\]', ' $$ ').replace('\\(', ' $ ').replace('\\)', ' $ ')

            if finish_reason == 'length':
                ai_content += "\n\n(已达到单次回复上限...)"

            if pending_msg:
                pending_msg.content = ai_content
                # 统一 metadata 构建
                msg_metadata = {'note_sources': note_sources} if note_sources else {}
                msg_metadata.update(workbench_citation_metadata(ai_content, tool_executor))
                if citations := legacy_asset_citations(ai_content, note_sources, note_context, tool_executor):
                    msg_metadata['asset_citations'] = citations
                if external_video_context:
                    msg_metadata['external_video_context'] = external_video_context
                if getattr(tool_executor, '_prism_clarification', False):
                    msg_metadata['prism_clarification'] = True
                if hasattr(tool_executor, '_last_generated') and tool_executor._last_generated:
                    msg_metadata['generated_questions'] = tool_executor._last_generated
                if hasattr(tool_executor, '_last_pipeline_task_id') and tool_executor._last_pipeline_task_id:
                    msg_metadata['pipeline_task_id'] = tool_executor._last_pipeline_task_id
                visuals = (
                    tool_executor.pop_pending_visuals()
                    if hasattr(tool_executor, 'pop_pending_visuals') else []
                )
                if visuals:
                    msg_metadata['visual'] = visuals[-1]
                    if len(visuals) > 1:
                        msg_metadata['all_visuals'] = visuals
                if _complete_ai_result(res, ai_content, msg_metadata):
                    from .services.project_learning import completed_learning_turn
                    msg_metadata['learning_turn'] = completed_learning_turn(current_user_message_id)
                if msg_metadata:
                    pending_msg.metadata = msg_metadata
                pending_msg.save()

            if reservation and _complete_ai_result(res, ai_content, pending_msg.metadata if pending_msg else None):
                from users.learning import confirm_ai_call
                confirm_ai_call(reservation, {'done': True, 'full_content': ai_content,
                                             'message_id': pending_msg_id, 'conversation_id': str(conversation_id),
                                             'metadata': pending_msg.metadata if pending_msg else {}})
            if pending_msg:
                from .services.memory_core import record_completed_reply
                from .services.prism_memory import safely
                safely(record_completed_reply, pending_msg)
        else:
            if pending_msg:
                pending_msg.metadata.pop("learning_turn", None)
                pending_msg.content = "Agent 暂时无法响应，请稍后再试。"
                pending_msg.save()

    except Exception as e:
        logger.exception("AI Chat Thread Error: %s", e)
        pending_msg = AIChatMessage.objects.filter(id=pending_msg_id).first()
        if pending_msg:
            pending_msg.metadata.pop("learning_turn", None)
            pending_msg.content = "抱歉，连接中断，请稍后再试。"
            pending_msg.save()
    finally:
        # 异步提取记忆（不阻塞响应）
        try:
            from ai_assistant.services.memory_service import (
                extract_memories_async,
                extract_memories_with_mem0,
            )
            full_history = history_msgs + [{'role': 'user', 'content': user_message}]
            if feature_access.can_use_learning_context(user) and not conversation_uses_notes(user, conversation_id):
                extract_memories_async(user, full_history, str(conversation_id),
                                       source_message_id=current_user_message_id, answer_message_id=pending_msg_id)
                extract_memories_with_mem0(user, full_history)
        except Exception:
            logger.warning("Memory extraction failed (polling)", exc_info=True)

        # MUTAR 轨迹记录（异步，不阻塞响应）
        try:
            from ai_assistant.services.trajectory_recorder import record_trajectory
            all_msgs = history_msgs + [
                {'role': 'user', 'content': user_message},
                {'role': 'assistant', 'content': ai_content if 'ai_content' in dir() else '', 'message_id': pending_msg_id},
            ]
            if not getattr(tool_executor, '_prism_clarification', False):
                record_trajectory(
                    user_id=user.id,
                    bot_id=bot.id if bot else 0,
                    conversation_id=str(conversation_id) if conversation_id else '',
                    messages=all_msgs,
                    tool_calls=getattr(tool_executor, 'tool_call_log', []),
                    tool_outputs=getattr(tool_executor, 'tool_output_log', []),
                    prompt_variant=poll_variant_name,
                )
        except Exception:
            logger.warning("Trajectory recording failed (polling)", exc_info=True)

        # 新会话首次对话时，异步生成标题
        if conversation_id and not getattr(tool_executor, '_prism_clarification', False):
            try:
                chat_count = AIChatMessage.objects.filter(
                    conversation_id=conversation_id, role='user'
                ).count()
                if chat_count <= 1:
                    from ai_assistant.tasks import generate_conversation_title
                    generate_conversation_title.delay(
                        str(conversation_id), user.id, bot.id if bot else 0
                    )
            except Exception:
                logger.debug("Title generation skipped", exc_info=True)

        close_old_connections()


class BotListView(generics.ListAPIView):
    serializer_class = BotSerializer
    permission_classes = [IsMember]
    queryset = Bot.objects.filter(is_xiaoyu=True, is_active=True)


class AIChatView(APIView):
    permission_classes = [IsMember]

    def post(self, request):
        import uuid as _uuid
        user_message = request.data.get('message')
        bot_id = request.data.get('bot_id')
        conversation_id = request.data.get('conversation_id')
        if not user_message:
            return Response({'error': 'Message is required'}, status=400)

        if conversation_id:
            try:
                conversation_id = _uuid.UUID(conversation_id)
            except (ValueError, AttributeError):
                conversation_id = _uuid.uuid4()
        else:
            conversation_id = _uuid.uuid4()

        bot = Bot.objects.filter(pk=bot_id, is_xiaoyu=True, is_active=True).first()
        if not bot:
            return Response({'error': 'Bot not found'}, status=404)
        interaction = chat_interaction(request.data)
        source_ids = _workbench_source_ids(request, bot)
        from .services.course_context import prepare_course_context
        from .services.dsh_xiaoyu import dsh_handoff_enabled, polling_response
        external_video_context = prepare_external_video_context(request, bot, conversation_id)
        ulr = ulr_enabled() or interaction.get('interaction_mode') == 'quick_qa' or bool(request.data.get('ulp') or request.data.get('chat_materials'))
        user_llm_config = active_user_llm_config()
        if ulr or (not user_llm_config and dsh_handoff_enabled(request.user, bot, conversation_id)
                   and not _requires_workbench_runtime(request, bot, conversation_id, source_ids)):
            message = user_message.strip()
            if not message:
                return Response({'error': 'Message is required'}, status=400)
            course_context = (prepare_course_context(request, bot, conversation_id)
                              if external_video_context is None else None)
            return polling_response(request, bot, conversation_id, message, course_context=course_context,
                                    external_video_context=external_video_context, ulr=ulr)
        reservation = _reserve_chat_request(
            request.user, request.data, bot, conversation_id=conversation_id if user_llm_config else None,
        )
        if not reservation.acquired:
            return _duplicate_chat_response(reservation)

        try:
            # 1. Save User Message
            workbench_grounding = _save_chat_project(request, bot, conversation_id, source_ids)
            note_context, note_sources = prepare_note_context(
                request.user, bot, conversation_id, user_message,
                request.data.get('note_ids'), request.data.get('note_selection', ''),
            )
            metadata = {
                **note_message_metadata(note_context, note_sources, request.data.get('note_selection', '')),
                **learning_activity_metadata(request, conversation_id),
                'ui_language': request_language(request),
            }
            if workbench_grounding and workbench_grounding.sources:
                metadata['workbench_attachments'] = workbench_grounding.message_attachments
            if external_video_context:
                metadata['external_video_context'] = external_video_context
            user_msg = AIChatMessage.objects.create(
                user=request.user, role='user', content=user_message,
                bot=bot, conversation_id=conversation_id,
                metadata=metadata,
            )
            record_event('ai_chat_start', user=request.user, properties={'bot_id': bot_id})

            # 2. Create Pending Assistant Message
            pending_msg = AIChatMessage.objects.create(user=request.user, role='assistant', content="[Thinking...]", bot=bot, conversation_id=conversation_id)

            # 3. Start Background Thread
            from ai_assistant.utils import _THREAD_POOL
            _THREAD_POOL.submit(
                process_ai_chat,
                request.user,
                bot,
                user_message,
                pending_msg.id,
                conversation_id=conversation_id,
                current_user_message_id=user_msg.id,
                reservation=reservation,
                note_context=note_context, note_sources=note_sources,
                external_video_context=external_video_context,
                workbench_grounding=workbench_grounding,
                user_llm_config=user_llm_config,
            )

        except BaseException:
            from users.learning import release_ai_call
            release_ai_call(reservation)
            raise

        return Response({'status': 'pending'})


class ExternalAudioSnippetView(APIView):
    permission_classes = [IsMember]
    parser_classes = [MultiPartParser]

    @method_decorator(user_rate_limit(key_prefix='ext_audio_asr', max_requests=30, window_seconds=3600))
    def post(self, request):
        data = ExternalAudioSnippetInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(transcribe_external_snippet(**data.validated_data))


class ConversationListView(generics.ListAPIView):
    """轻量会话列表，返回用户的对话元数据（含消息数），供侧栏展示。"""
    serializer_class = ConversationSerializer
    permission_classes = [IsMember]

    def get_queryset(self):
        from django.db.models import Count, Exists, OuterRef, Subquery
        bot_id = self.request.query_params.get('bot_id')
        external_video_key = self.request.query_params.get('external_video_key', '').strip()
        qs = Conversation.objects.filter(user=self.request.user).order_by('-updated_at')
        if bot_id:
            qs = qs.filter(bot_id=bot_id)
        if self.request.query_params.get('block_bound') == '1':
            qs = qs.filter(knowledge_block_id__isnull=False)
        if external_video_key:
            qs = qs.filter(Exists(AIChatMessage.objects.filter(
                user=self.request.user,
                conversation_id=OuterRef('conversation_id'),
                metadata__external_video_context__video_key=external_video_key,
            )))

        # 注解消息数：通过 conversation_id UUID 关联 AIChatMessage
        msg_count_subquery = AIChatMessage.objects.filter(
            conversation_id=OuterRef('conversation_id'),
        ).values('conversation_id').annotate(cnt=Count('id')).values('cnt')
        qs = qs.annotate(message_count=Subquery(msg_count_subquery))
        return qs


class AIChatListView(generics.ListAPIView):
    def list(self, request, *args, **kwargs):
        if request.query_params.get('summary') != '1':
            return super().list(request, *args, **kwargs)
        from django.db.models import Count, Max, Min, Q
        from django.db.models.functions import Substr
        messages = self.get_queryset().order_by().exclude(content='[Thinking...]')
        if term := request.query_params.get('search', '').strip():
            titled = Conversation.objects.filter(user=request.user).filter(
                Q(previous_titles__icontains=term) | Q(title__icontains=term) | Q(subject__icontains=term)).values('conversation_id')
            return Response(list(messages.filter(Q(content__icontains=term) | Q(metadata__topic_title__icontains=term) | Q(conversation_id__in=titled))
                                 .values_list('conversation_id', flat=True).distinct()))
        rows = list(messages.values('conversation_id').annotate(
            count=Count('pk'), first=Min('pk', filter=Q(role='user')), last=Max('timestamp'),
            teaching=Count('pk', filter=Q(role='assistant', metadata__has_key='ulp')),
        ).order_by('last', 'conversation_id'))
        previews = dict(messages.filter(pk__in=[row['first'] for row in rows if row['first']]).values_list(
            'pk', Substr('content', 1, 31)))
        details = {row.conversation_id: row for row in Conversation.objects.filter(
            user=request.user, conversation_id__in=[item['conversation_id'] for item in rows]
        ).select_related('project').only('conversation_id', 'title', 'project_id', 'is_pinned', 'is_archived',
                                         'subject', 'reading_position', 'project__is_archived')}
        summaries = []
        for row in rows:
            conversation = details.get(row['conversation_id'])
            summaries.append({
                'conversation_id': row['conversation_id'], 'role': 'user', 'timestamp': row['last'],
                'content': previews.get(row['first'], ''), 'message_count': row['count'],
                'has_teaching': bool(row['teaching']), 'conversation_title': conversation.title if conversation else '',
                'conversation_pinned': bool(conversation and conversation.is_pinned),
                'conversation_archived': bool(conversation and conversation.is_archived),
                'project_archived': bool(conversation and conversation.project_id and conversation.project.is_archived),
                'reading_position': conversation.reading_position if conversation and conversation.reading_position else None,
                'conversation_subject': conversation.subject if conversation else '',
                'conversation_project': conversation.project_id if conversation else None,
            })
        return Response(summaries)

    serializer_class = AIChatMessageSerializer
    permission_classes = [IsMember]
    def get_queryset(self):
        from django.db.models import Exists, OuterRef, Subquery

        bot_id = self.request.query_params.get('bot_id')
        conversation_id = self.request.query_params.get('conversation_id')
        qs = AIChatMessage.objects.filter(user=self.request.user).select_related('user', 'bot')
        if bot_id:
            qs = qs.filter(bot_id=bot_id)
        if conversation_id:
            qs = qs.filter(conversation_id=conversation_id)

        course_id = self.request.query_params.get('course_id')
        if course_id:
            from courses.access import visible_courses
            course_id = serializers.IntegerField(min_value=1).run_validation(course_id)
            if not visible_courses(self.request).filter(pk=course_id).exists():
                from rest_framework.exceptions import NotFound
                raise NotFound('课程不存在或不可访问。')
            qs = qs.filter(metadata__course_context__course_id=course_id)
            if not conversation_id:
                project_ids = Conversation.objects.filter(user=self.request.user, project__isnull=False).values('conversation_id')
                qs = qs.exclude(conversation_id__in=project_ids)
        elif not conversation_id:
            from django.db.models import Q
            project_ids = Conversation.objects.filter(user=self.request.user, project__isnull=False).values('conversation_id')
            qs = qs.filter(~Q(metadata__has_key='course_context') | Q(conversation_id__in=project_ids))

        if self.request.query_params.get('summary') == '1':
            return qs
        # 注解 conversation_title
        title_subquery = Conversation.objects.filter(
            user=self.request.user, conversation_id=OuterRef('conversation_id'),
        ).values('title')[:1]
        qs = qs.annotate(_conversation_title=Subquery(title_subquery))
        project_subquery = Conversation.objects.filter(user=self.request.user, conversation_id=OuterRef('conversation_id')).values('project_id')[:1]
        qs = qs.annotate(_conversation_project=Subquery(project_subquery),
                         _conversation_subject=Subquery(Conversation.objects.filter(user=self.request.user,
                             conversation_id=OuterRef('conversation_id')).values('subject')[:1]))
        pinned_subquery = Conversation.objects.filter(user=self.request.user, conversation_id=OuterRef('conversation_id')).values('is_pinned')[:1]
        archived = Conversation.objects.filter(user=self.request.user, conversation_id=OuterRef('conversation_id'), is_archived=True)
        qs = qs.annotate(_conversation_pinned=Subquery(pinned_subquery), _conversation_archived=Exists(archived))
        return qs


class AIChatMessageDeleteView(APIView):
    permission_classes = [IsMember]

    @transaction.atomic
    def patch(self, request, pk):
        from django.shortcuts import get_object_or_404
        row = get_object_or_404(AIChatMessage.objects.select_for_update(), user=request.user, pk=pk,
                                bot__is_xiaoyu=True, role__in=['user', 'assistant'])
        if request.data.get('revisited') is True:
            if row.role != 'assistant' or (row.metadata.get('ulp') or {}).get('module') != 'verify':
                raise serializers.ValidationError('请从独立验证中回看讲解。')
            patch = {'revisited': True}
        elif 'important' in request.data:
            patch = {'important': serializers.BooleanField().run_validation(request.data['important'])}
        else:
            field = serializers.ChoiceField(choices=['board_step', 'lesson_step']).run_validation(request.data.get('field'))
            if row.role != 'assistant':
                raise serializers.ValidationError('请在原讲解中选择步骤。')
            step = serializers.IntegerField(min_value=0, max_value=10000, allow_null=True)
            patch = {field: step.run_validation(request.data.get('step'))}
        row.metadata = {**row.metadata, **patch}
        row.save(update_fields=['metadata'])
        return Response(patch)

    def delete(self, request, pk):
        return self._delete(request, {pk})

    def post(self, request):
        ids = serializers.ListField(child=serializers.IntegerField(min_value=1), allow_empty=False)
        return self._delete(request, set(ids.run_validation(request.data.get('message_ids'))))

    def _delete(self, request, ids):
        from django.db.models import Q
        from django.http import Http404
        from users.models import AIUsageReservation
        from .services.dsh_runtime import quota_write_lock, site_request_lock

        messages = AIChatMessage.objects.filter(user=request.user, pk__in=ids, role__in=['user', 'assistant']).exclude(content='[Thinking...]')
        conversation_id = messages.values_list('conversation_id', flat=True).first()
        if not conversation_id:
            raise Http404
        with site_request_lock(request.user, conversation_id), quota_write_lock(), transaction.atomic():
            Conversation.objects.select_for_update().filter(user=request.user, conversation_id=conversation_id).exists()
            receipts = AIUsageReservation.objects.filter(user=request.user)
            if receipts.filter(conversation_id=conversation_id, status='pending').exists():
                return Response({'detail': '当前对话仍在生成，请稍后重试。'}, status=409)
            messages = messages.filter(conversation_id=conversation_id)
            if set(messages.select_for_update().values_list('pk', flat=True)) != ids:
                raise Http404
            # 仅失效本轮回执，避免重连时重新显示已删除的消息。
            receipts.filter(
                Q(conversation_id=conversation_id) | Q(conversation_id__isnull=True),
                Q(response__message_id__in=ids) | Q(response__user_message__message_id__in=ids)
                | Q(response__metadata__learning_turn__message_id__in=ids),
            ).update(response={'deleted': True})
            messages.delete()
            Conversation.objects.filter(user=request.user, conversation_id=conversation_id).update(previous_titles='')
        return Response(status=204)


class AIChatDeleteConversationView(APIView):
    """删除指定 conversation_id 的对话记录。"""
    permission_classes = [IsMember]

    def post(self, request):
        conversation_id = request.data.get('conversation_id')
        if not conversation_id:
            return Response({'error': 'conversation_id is required'}, status=400)
        qs = AIChatMessage.objects.filter(user=request.user, conversation_id=conversation_id)
        if (settings.UNIMIND_DSH_XIAOYU_ENABLED or ulr_enabled()
                or qs.filter(metadata__engine__in=('dsh', 'ulr', 'dsh_import')).exists()):
            from .services.dsh_xiaoyu import delete_state
            from .services.dsh_runtime import quota_write_lock, site_request_lock
            from .models import cancel_conversation_requests
            conversations = Conversation.objects.filter(user=request.user, conversation_id=conversation_id)
            with site_request_lock(request.user, conversation_id), quota_write_lock(), transaction.atomic():
                if not conversations.select_for_update().exists():
                    cancel_conversation_requests(request.user.pk, conversation_id, conversations.db)
                delete_state(request.user, qs)
                deleted, _ = qs.delete()
                conversations.delete()
            return Response({'status': 'deleted', 'count': deleted})
        with transaction.atomic():
            mark_runtime_requests_deleted(qs, request.user.pk)
            deleted, _ = qs.delete()
            Conversation.objects.filter(user=request.user, conversation_id=conversation_id).delete()
        return Response({'status': 'deleted', 'count': deleted})


class AIChatStreamView(APIView):
    """SSE 流式聊天 — 前端逐 token 渲染小宇回复。"""
    permission_classes = [IsMember]

    def post(self, request):
        import json
        import uuid as _uuid
        from django.http import StreamingHttpResponse
        from ai_engine.service import AIEngine

        user_message = request.data.get('message', '').strip()
        bot_id = request.data.get('bot_id')
        web_search = request.data.get('web_search', False)
        conversation_id = request.data.get('conversation_id')

        if not user_message:
            return Response({'error': 'Message is required'}, status=400)

        if conversation_id:
            try:
                conversation_id = _uuid.UUID(conversation_id)
            except (ValueError, AttributeError):
                conversation_id = _uuid.uuid4()
        else:
            conversation_id = _uuid.uuid4()

        bot = Bot.objects.filter(pk=bot_id, is_xiaoyu=True, is_active=True).first()
        if not bot:
            return Response({'error': 'Bot not found'}, status=404)
        interaction = chat_interaction(request.data)
        source_ids = _workbench_source_ids(request, bot)
        from .services.course_context import prepare_course_context, course_context_text, course_visual_messages
        external_video_context = prepare_external_video_context(request, bot, conversation_id)
        course_context = (prepare_course_context(request, bot, conversation_id)
                          if external_video_context is None else None)

        ulr = ulr_enabled() or interaction.get('interaction_mode') == 'quick_qa' or bool(request.data.get('ulp') or request.data.get('chat_materials'))
        # Legacy DSH does not carry the per-turn workbench source registry.
        user_llm_config = active_user_llm_config()
        if ulr or (not user_llm_config and settings.UNIMIND_DSH_XIAOYU_ENABLED
                   and not (course_context and course_context.get('workbench_project'))
                   and not _requires_workbench_runtime(request, bot, conversation_id, source_ids)):
            from .services.dsh_xiaoyu import response
            return response(request, bot, conversation_id, user_message, course_context=course_context,
                            external_video_context=external_video_context, ulr=ulr)

        from .services.learning_experiments import available_to
        from .services.runtime.session_tools import attach_to_chat
        experiment_prototype = available_to(request.user)
        reservation = _reserve_chat_request(
            request.user, request.data, bot, conversation_id=conversation_id if user_llm_config else None,
        )
        if not reservation.acquired:
            return _duplicate_chat_response(reservation, stream=True)

        try:
            # Save user message
            workbench_grounding = _save_chat_project(request, bot, conversation_id, source_ids)
            note_context, note_sources = prepare_note_context(
                request.user, bot, conversation_id, user_message,
                request.data.get('note_ids'), request.data.get('note_selection', ''),
            )
            metadata = {
                **note_message_metadata(note_context, note_sources, request.data.get('note_selection', '')),
                **learning_activity_metadata(request, conversation_id),
                'ui_language': request_language(request),
            }
            if workbench_grounding and workbench_grounding.sources:
                metadata['workbench_attachments'] = workbench_grounding.message_attachments
            if course_context:
                metadata['course_context'] = course_context
            if external_video_context:
                metadata['external_video_context'] = external_video_context
            from .services.chat_images import prepare_chat_images, tutoring_image_messages
            chat_images = prepare_chat_images(request.data.get('images'))
            if chat_images:
                metadata['chat_images'] = chat_images
            user_msg = AIChatMessage.objects.create(
                user=request.user, role='user', content=user_message,
                bot=bot, conversation_id=conversation_id,
                metadata=metadata,
            )

            record_event('ai_chat_start', user=request.user, properties={'bot_id': bot.pk})

            # Create pending assistant message (for refresh recovery)
            pending_msg = AIChatMessage.objects.create(
                user=request.user, role='assistant', content="[Thinking...]",
                bot=bot, conversation_id=conversation_id
            )

        except BaseException:
            from users.learning import release_ai_call
            release_ai_call(reservation)
            raise

        def _sync_setup():
            """All sync DB/ORM work — called once via sync_to_async."""
            history_msgs = chat_history(
                request.user,
                bot,
                conversation_id,
                exclude_ids=(user_msg.id, pending_msg.id),
            )

            project_history = list(history_msgs)
            if note_context:
                project_history = project_history + [{'role': 'user', 'content': note_context}]
            if course_context:
                project_history.append({'role': 'user', 'content': course_context_text(request, course_context)})
                visual = course_visual_messages(course_context)
                if visual:
                    project_history.append({'role': 'user', 'content': visual})
            if external_video_context:
                video_messages = [{'role': 'user', 'content': external_video_context_text(external_video_context)}]
                if visual := external_video_visual_messages(external_video_context):
                    video_messages.append({'role': 'user', 'content': visual})
                project_history = project_history + video_messages
            if chat_images:
                img_blocks = tutoring_image_messages(chat_images)
                if img_blocks:
                    project_history = project_history + [{'role': 'user', 'content': img_blocks}]

            from ai_assistant.services.memory_service import build_memory_context
            student_context, memory_context, adaptive_directives = '', '', ''
            if feature_access.can_use_learning_context(request.user):
                student_context = get_student_academic_context(request.user)
                memory_context, adaptive_directives = build_memory_context(request.user, user_message, bot_type=bot.bot_type,
                    chat_context={'conversation_id': str(conversation_id), 'message_id': user_msg.pk, 'bot_id': bot.pk})

            from ai_assistant.services.chat_dispatch import dispatch_bot_chat_sync
            from ai_assistant.services.runtime.tool_routing import route_chat_tools

            messages, tools, tool_executor, profile, variant_name = dispatch_bot_chat_sync(
                bot=bot,
                user=request.user,
                message=user_message,
                history=project_history,
                chat_context={'conversation_id': str(conversation_id), 'message_id': user_msg.pk, 'bot_id': bot.pk},
                institution=selected_institution(request.user),
                student_context=student_context,
                memory_context=memory_context,
                adaptive_directives=adaptive_directives,
                workbench_grounding=workbench_grounding,
            )
            if getattr(tool_executor, '_prism_clarification', False):
                return history_msgs, messages, [], tool_executor, profile, variant_name

            tools = route_chat_tools(profile, tools, tool_executor, user_message, history_msgs)

            # 工具白名单（防止 prompt injection 调用非预期工具）
            if experiment_prototype:
                tools = attach_to_chat(request.user, user_msg, messages, tools, tool_executor)
            tool_executor._allowed_tool_names = {t['function']['name'] for t in tools}

            return history_msgs, messages, tools, tool_executor, profile, variant_name

        async def generate():
            history_msgs = []
            ai_content = ''
            tool_executor = None
            sse_variant_name = 'baseline'
            started_at = time.monotonic()
            metrics_logger = logging.getLogger("agent_debug")
            metrics = {
                'setup_ms': None,
                'first_event_ms': None,
                'ttft_ms': None,
                'run_id': None,
                'terminal_calls': {},
                'content_chars': 0,
                'visual_count': 0,
                'logged': False,
            }

            def log_metrics(outcome):
                if metrics['logged']:
                    return
                metrics['logged'] = True
                calls = list(metrics['terminal_calls'].values())
                metrics_logger.info(
                    "[SSE metrics] outcome=%s run_id=%s user_id=%s bot_id=%s bot_type=%s "
                    "conversation_id=%s setup_ms=%s first_event_ms=%s ttft_ms=%s total_ms=%s "
                    "tool_count=%s tool_time_ms=%s failed_count=%s visual_count=%s content_chars=%s",
                    outcome,
                    metrics['run_id'],
                    request.user.id,
                    bot.id,
                    bot.bot_type,
                    conversation_id,
                    metrics['setup_ms'],
                    metrics['first_event_ms'],
                    metrics['ttft_ms'],
                    int((time.monotonic() - started_at) * 1000),
                    len(calls),
                    sum(int(call.get('duration_ms') or 0) for call in calls),
                    sum(1 for call in calls if call.get('status') == 'failed'),
                    metrics['visual_count'],
                    metrics['content_chars'],
                )

            try:
                user_event = {'type': 'user_message', 'message_id': user_msg.id, 'metadata': user_msg.metadata}
                yield f"data: {json.dumps(user_event, ensure_ascii=False)}\n\n"
                with use_user_llm_config(user_llm_config):
                    history_msgs, messages, tools, tool_executor, profile, sse_variant_name = await sync_to_async(_sync_setup)()
                metrics['setup_ms'] = int((time.monotonic() - started_at) * 1000)

                step_queue: asyncio.Queue = asyncio.Queue()
                event_loop = asyncio.get_running_loop()
                _SENTINEL = object()
                _result_container = [None]
                _engine_failed = threading.Event()
                _sent_any_message = False

                def on_step(event):
                    if event.get('type') == 'error':
                        _engine_failed.set()
                    event_loop.call_soon_threadsafe(step_queue.put_nowait, event)

                def on_message(text):
                    nonlocal _sent_any_message
                    _sent_any_message = True
                    event_loop.call_soon_threadsafe(
                        step_queue.put_nowait,
                        {"type": "message", "content": text},
                    )

                # 挂到 tool_executor，让工具内部也能发进度事件
                tool_executor.on_step = on_step

                def _run_agent():
                    try:
                        gated = getattr(tool_executor, '_prism_gate_result', None)
                        if gated:
                            _result_container[0] = gated
                            return
                        with use_user_llm_config(user_llm_config), _AI_CHAT_SEMAPHORE:
                            _result_container[0] = AIEngine.call_ai_with_streaming_tools(
                                messages=messages,
                                tools=tools,
                                tool_executor=tool_executor,
                                on_step=on_step,
                                on_message=on_message,
                                tool_choice="auto",
                                temperature=0.6,
                                max_tokens=8192 if experiment_prototype else 2500,
                                operation=f'assistant.chat.{bot.bot_type}',
                                max_tool_rounds=12,
                            )
                    except Exception as e:
                        logger.exception("Agent thread error: %s", e)
                        _engine_failed.set()
                        _result_container[0] = {"content": "AI 服务暂时不可用，请稍后再试。"}
                    finally:
                        event_loop.call_soon_threadsafe(step_queue.put_nowait, _SENTINEL)

                from ai_assistant.utils import _THREAD_POOL
                agent_future = _THREAD_POOL.submit(_run_agent)

                while True:
                    try:
                        event = await asyncio.wait_for(step_queue.get(), timeout=5)
                    except asyncio.TimeoutError:
                        yield ': heartbeat\n\n'
                        continue
                    if event is _SENTINEL:
                        break
                    _event_at = time.monotonic()
                    if metrics['first_event_ms'] is None:
                        metrics['first_event_ms'] = int((_event_at - started_at) * 1000)
                    if event.get('type') in ('text_delta', 'message') and metrics['ttft_ms'] is None:
                        metrics['ttft_ms'] = int((_event_at - started_at) * 1000)
                    if event.get('type') == 'step':
                        if event.get('run_id'):
                            metrics['run_id'] = event.get('run_id')
                        if event.get('status') in ('succeeded', 'failed'):
                            call_key = event.get('call_id') or (
                                f"{event.get('name')}:{event.get('round')}"
                            )
                            metrics['terminal_calls'].setdefault(call_key, event)
                    # ── 诊断日志：空卡片追踪 ──
                    if event.get("type") == "step":
                        _ev_vis = event.get("visual")
                        _ev_diag = ""
                        if _ev_vis:
                            _ev_payload = _ev_vis.get("payload", {}) if isinstance(_ev_vis, dict) else {}
                            _ev_diag = (
                                f"vtype={_ev_vis.get('type')} "
                                f"vcards={len(_ev_payload.get('cards', [])) if isinstance(_ev_payload, dict) else '?'} "
                                f"vtitle={repr(_ev_payload.get('title', '')) if isinstance(_ev_payload, dict) else '?'}"
                            )
                        logging.getLogger("agent_debug").info(
                            "SSE out step: name=%s status=%s has_visual=%s %s",
                            event.get("name"), event.get("status"), bool(_ev_vis), _ev_diag,
                        )
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

                agent_future.result(timeout=5)
                result = _result_container[0]

                if result is None:
                    try:
                        agent_future.result(timeout=10)
                    except Exception:
                        pass
                    result = _result_container[0]

                ai_content = ""
                is_error = _engine_failed.is_set()
                if result is None:
                    ai_content = "AI 正在处理中，请稍候重试。"
                    is_error = True
                elif isinstance(result, dict) and 'content' in result:
                    ai_content = result['content']
                elif result and 'choices' in result:
                    ai_content = result['choices'][0]['message']['content'] or ''

                error_patterns = ("AI 服务暂时不可用", "AI 暂时无法响应", "LLM_API_KEY")
                if not is_error:
                    is_error = any(p in ai_content for p in error_patterns) if ai_content else False
                metrics['content_chars'] = len(ai_content)

                metadata = {'note_sources': note_sources} if note_sources else {}
                if ai_content:
                    metadata.update(workbench_citation_metadata(ai_content, tool_executor))
                if getattr(tool_executor, '_prism_clarification', False):
                    metadata['prism_clarification'] = True
                if course_context:
                    metadata['course_context'] = course_context
                if external_video_context:
                    metadata['external_video_context'] = external_video_context
                visual_count = len(getattr(tool_executor, 'pending_visuals', []) or [])
                metrics['visual_count'] = visual_count
                if hasattr(tool_executor, '_last_generated') and tool_executor._last_generated:
                    metadata['generated_questions'] = tool_executor._last_generated
                    metadata['pipeline_task_id'] = getattr(tool_executor, '_last_pipeline_task_id', None)
                if hasattr(tool_executor, '_last_pipeline_task_id') and tool_executor._last_pipeline_task_id:
                    metadata['pipeline_task_id'] = tool_executor._last_pipeline_task_id
                visuals = (
                    tool_executor.pop_pending_visuals()
                    if hasattr(tool_executor, 'pop_pending_visuals') else []
                )
                if visuals:
                    metadata['visual'] = visuals[-1]  # Last visual for backward compat
                    if len(visuals) > 1:
                        metadata['all_visuals'] = visuals
                if not is_error and _complete_ai_result(result, ai_content, metadata):
                    from .services.project_learning import completed_learning_turn
                    metadata['learning_turn'] = completed_learning_turn(user_msg.pk)

                # Save assistant message even when ai_content is empty (tool-only responses)
                has_metadata = bool(metadata)
                should_save = (ai_content or has_metadata or _sent_any_message) and not is_error
                logger.info("[SSE done] ai_content_len=%s has_metadata=%s sent_any=%s is_error=%s should_save=%s visual_count=%s metadata_keys=%s",
                    len(ai_content), has_metadata, _sent_any_message, is_error, should_save,
                    visual_count,
                    list(metadata.keys()) if metadata else [])
                if should_save:
                    save_content = ai_content or ' '  # Empty content breaks some queries
                    # Update pending message instead of creating new one
                    def _update_pending():
                        pending_msg.content = save_content
                        if metadata:
                            pending_msg.metadata = metadata
                        pending_msg.save()
                    await sync_to_async(_update_pending)()
                    if hasattr(tool_executor, 'user'):
                        await sync_to_async(request.user.refresh_from_db)()

                else:
                    # Delete pending message if not saving
                    await sync_to_async(pending_msg.delete)()

                # 先同步生成标题，再 yield done（确保前端刷新时 title 已入库）
                conv_title = None
                try:
                    from ai_assistant.services.title_generator import sync_generate_title
                    if not metadata.get('prism_clarification'):
                        with use_user_llm_config(user_llm_config):
                            conv_title = await sync_to_async(sync_generate_title)(
                                str(conversation_id), request.user.id, bot.id
                            )
                except Exception:
                    logger.warning("Title generation failed before done", exc_info=True)

                from ai_assistant.services.chat_dispatch import build_tool_run_done_payload
                done_payload = build_tool_run_done_payload(
                    result,
                    done=True,
                    full_content=ai_content,
                    is_error=is_error,
                    has_intermediate=_sent_any_message,
                    message_id=pending_msg.id,
                )
                done_payload['user_message'] = user_event
                if metadata:
                    done_payload['metadata'] = metadata
                if conv_title:
                    done_payload['conversation_title'] = conv_title
                if not is_error and _complete_ai_result(result, ai_content, metadata):
                    from users.learning import confirm_ai_call
                    await sync_to_async(confirm_ai_call)(reservation, done_payload)
                    from .services.memory_core import record_completed_reply
                    from .services.prism_memory import safely
                    await sync_to_async(safely)(record_completed_reply, pending_msg)
                yield f"data: {json.dumps(done_payload, ensure_ascii=False)}\n\n"
                log_metrics('completed')

            except Exception as e:
                logger.exception("AI Chat Stream Error [%s]: %s", type(e).__name__, e)
                log_metrics('error')
                error_msg = "抱歉，连接中断，请稍后再试。"
                yield f"data: {json.dumps({'error': error_msg})}\n\n"
            finally:
                from users.learning import release_ai_call
                await sync_to_async(release_ai_call)(reservation)
                log_metrics('disconnect')
                try:
                    from ai_assistant.services.memory_service import (
                        extract_memories_async,
                        extract_memories_with_mem0,
                    )
                    full_history = history_msgs + [{'role': 'user', 'content': user_message}]
                    if (await sync_to_async(feature_access.can_use_learning_context)(request.user)
                            and not await sync_to_async(conversation_uses_notes)(request.user, conversation_id)):
                        await sync_to_async(extract_memories_async)(request.user, full_history, str(conversation_id),
                            source_message_id=user_msg.pk, answer_message_id=pending_msg.pk)
                        await sync_to_async(extract_memories_with_mem0)(request.user, full_history)
                except Exception:
                    logger.warning("Memory extraction failed (SSE)", exc_info=True)

                # MUTAR 轨迹记录（异步，不阻塞响应）
                try:
                    from ai_assistant.services.trajectory_recorder import record_trajectory
                    all_msgs = history_msgs + [
                        {'role': 'user', 'content': user_message},
                        {'role': 'assistant', 'content': ai_content, 'message_id': pending_msg.pk},
                    ]
                    if not getattr(tool_executor, '_prism_clarification', False):
                        record_trajectory(
                            user_id=request.user.id,
                            bot_id=bot.id,
                            conversation_id=str(conversation_id),
                            messages=all_msgs,
                            tool_calls=getattr(tool_executor, 'tool_call_log', []),
                            tool_outputs=getattr(tool_executor, 'tool_output_log', []),
                            prompt_variant=sse_variant_name,
                        )
                except Exception:
                    logger.warning("Trajectory recording failed (SSE)", exc_info=True)

                await sync_to_async(close_old_connections)()

        response = StreamingHttpResponse(
            generate(),
            content_type='text/event-stream',
        )
        from users.learning import release_ai_call
        # Django closes responses even when the client leaves before generator startup.
        response._resource_closers.append(lambda: release_ai_call(reservation))
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'
        return response


class AgentMemoryListCreateView(generics.ListCreateAPIView):
    serializer_class = AgentMemorySerializer
    permission_classes = [IsMember]

    def get_queryset(self):
        qs = AgentMemory.objects.filter(user=self.request.user).select_related('user')
        memory_type = self.request.query_params.get('type')
        if memory_type:
            qs = qs.filter(memory_type=memory_type)
        return qs

    def perform_create(self, serializer):
        serializer.save(user=self.request.user, source='manual')


class AgentMemoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = AgentMemorySerializer
    permission_classes = [IsMember]

    def get_queryset(self):
        return AgentMemory.objects.filter(user=self.request.user).select_related('user')


class SemanticMemoryListView(APIView):
    """List semantic memories for the current user from mem0."""
    permission_classes = [IsMember]

    def get(self, request):
        user = request.user
        institution = selected_institution(user)
        if not institution:
            return Response({"memories": []})

        try:
            from ai_assistant.services.tenant_memory import TenantMemoryManager
            limit = min(int(request.query_params.get('limit', 100)), 200)
            with closing(TenantMemoryManager(institution_id=institution.pk)) as manager:
                memories = manager.get_all(user_id=user.id, limit=limit)
            return Response({"memories": memories})
        except Exception:
            logger.exception("Failed to list semantic memories")
            return Response({"error": "获取记忆失败"}, status=500)


class SemanticMemoryDeleteView(APIView):
    """Delete a single semantic memory or clear all."""
    permission_classes = [IsMember]

    def delete(self, request, memory_id=None):
        user = request.user
        institution = selected_institution(user)
        if not institution:
            return Response({"error": "无机构信息"}, status=400)

        try:
            from ai_assistant.services.tenant_memory import TenantMemoryManager
            with closing(TenantMemoryManager(institution_id=institution.pk)) as manager:
                if memory_id:
                    if not manager.delete(memory_id, user_id=user.id):
                        return Response({"error": "记忆不存在"}, status=404)
                else:
                    manager.delete_all(user_id=user.id)
            return Response({"status": "ok"})
        except Exception:
            logger.exception("Failed to delete semantic memory")
            return Response({"error": "删除记忆失败"}, status=500)


class ActionCardInteractionView(APIView):
    """行动卡片交互追踪：记录点击/完成，查询完成状态。"""
    permission_classes = [IsMember]

    def get(self, request):
        """查询当前用户所有卡片完成状态。可选 ?type=quiz 过滤。"""
        from .models import ActionCardInteraction
        qs = ActionCardInteraction.objects.filter(user=request.user)
        action_type = request.query_params.get('type')
        if action_type:
            qs = qs.filter(card_action_type=action_type)

        interactions = qs.values(
            'card_action_url', 'card_title', 'card_action_type',
            'completed', 'clicked_at', 'completed_at',
        )
        return Response({"interactions": list(interactions)})

    def post(self, request):
        """记录或更新卡片交互。

        body: {card_title, card_action_type, card_action_url, card_icon?, card_description?, completed?, metadata?}
        如果 completed=true，同时更新 completed_at。
        """
        from .models import ActionCardInteraction
        from django.utils import timezone

        data = request.data
        url = data.get('card_action_url', '')
        if not url:
            return Response({"error": "card_action_url 必填"}, status=400)

        completed = data.get('completed', False)
        action_type = data.get('card_action_type', 'quiz')
        title = data.get('card_title', '')
        interaction, created = ActionCardInteraction.objects.update_or_create(
            user=request.user,
            card_action_url=url,
            card_action_type=action_type,
            **({'card_title': title} if action_type == 'reply' else {}),
            defaults={
                'card_title': title,
                'card_icon': data.get('card_icon', ''),
                'card_description': data.get('card_description', ''),
                'completed': completed,
                'completed_at': timezone.now() if completed else None,
                'metadata': data.get('metadata', {}),
            },
        )
        return Response({
            "id": interaction.id,
            "created": created,
            "completed": interaction.completed,
            "completed_at": interaction.completed_at.isoformat() if interaction.completed_at else None,
        })
