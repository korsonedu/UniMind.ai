from django.db import transaction
from django.db.models import F, Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from ai_assistant.models import AIChatMessage, Conversation
from core.authentication import CookieTokenAuthentication
from core.interface_language import ui_text
from users.permissions import IsMember
from .access import accessible_bot, notebook_ids
from .awareness import after_note_save, enqueue, xiaoyu_bot
from .exports import export_note, export_notebook
from .links import index_links
from .models import ConversationNoteReference, Note, NoteRevision, Notebook, NoteLink, Tag, NoteAISettings, NoteUnderstanding
from .serializers import NoteSerializer, NotebookSerializer


class PrivateNotesView:
    authentication_classes = [CookieTokenAuthentication]
    permission_classes = [IsMember]
    pagination_class = None


class NotebookListView(PrivateNotesView, generics.ListCreateAPIView):
    serializer_class = NotebookSerializer

    def get_queryset(self):
        return Notebook.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class NotebookDetailView(PrivateNotesView, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = NotebookSerializer
    http_method_names = ['get', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        return Notebook.objects.filter(user=self.request.user)

    @transaction.atomic
    def patch(self, request, *args, **kwargs):
        # Serialize tree edits so two moves cannot create a cycle together.
        list(Notebook.objects.filter(user=request.user).select_for_update())
        return self.partial_update(request, *args, **kwargs)

    @transaction.atomic
    def delete(self, request, *args, **kwargs):
        list(Notebook.objects.filter(user=request.user).select_for_update())
        return self.destroy(request, *args, **kwargs)

    def perform_destroy(self, notebook):
        moved_ids = list(Note.objects.filter(user=notebook.user, notebook=notebook).values_list('pk', flat=True))
        Note.objects.filter(user=notebook.user, notebook=notebook).update(
            notebook=notebook.parent, version=F('version') + 1, updated_at=timezone.now())
        notebook.children.filter(user=notebook.user).update(parent=notebook.parent)
        notebook.delete()
        for note in Note.objects.filter(pk__in=moved_ids):
            after_note_save(note)


class NoteListView(PrivateNotesView, generics.ListCreateAPIView):
    serializer_class = NoteSerializer

    def get_queryset(self):
        params = self.request.query_params
        qs = Note.objects.filter(user=self.request.user, deleted_at__isnull=params.get('trash') != '1')
        if params.get('q'):
            qs = qs.filter(Q(title__icontains=params['q']) | Q(content__icontains=params['q']))
        if params.get('notebook') == 'unfiled':
            qs = qs.filter(notebook__isnull=True)
        elif params.get('notebook'):
            value = serializers.IntegerField(min_value=1).run_validation(params['notebook'])
            qs = qs.filter(notebook_id__in=notebook_ids(self.request.user, [value]))
        if params.get('tag'):
            qs = qs.filter(tags__user=self.request.user, tags__name=params['tag'])
        if params.get('favorite') in ('1', 'true'):
            qs = qs.filter(is_favorite=True)
        links = NoteLink.objects.filter(source__user=self.request.user, source__deleted_at__isnull=True
                                        ).select_related('source').order_by('-source__updated_at', '-source_id')
        return qs.prefetch_related('tags', Prefetch('incoming_links', queryset=links,
                                                    to_attr='visible_backlinks')).distinct()

    @transaction.atomic
    def perform_create(self, serializer):
        note = serializer.save()
        index_links(note)
        after_note_save(note)


class CourseReplyNoteView(PrivateNotesView, APIView):
    @transaction.atomic
    def post(self, request, message_id):
        from courses.access import visible_courses

        message = get_object_or_404(AIChatMessage.objects.select_for_update(),
            pk=message_id, user=request.user, role='assistant')
        context = message.metadata.get('course_context')
        if not context or not message.content.strip() or message.content == '[Thinking...]':
            raise serializers.ValidationError('请等待课程回答完成后再保存。')
        course = get_object_or_404(visible_courses(request), pk=context['course_id'])
        if note_id := message.metadata.get('saved_note_id'):
            note = Note.objects.filter(pk=note_id, user=request.user).first()
            if note and note.deleted_at:
                raise NotFound('笔记在回收站中，请先恢复。')
            if note:
                return Response(NoteSerializer(note, context={'request': request}).data)
        previous = AIChatMessage.objects.filter(user=request.user, bot=message.bot,
            conversation_id=message.conversation_id, id__lt=message.pk)
        question_id = (message.metadata.get('learning_turn') or {}).get('message_id')
        if not question_id:
            question_id = previous.order_by('-id').values_list('pk', flat=True).first()
        question = previous.filter(pk=question_id, role='user', metadata__course_context__course_id=course.pk).first()

        def clock(seconds):
            seconds = int(seconds)
            return f'{seconds // 60:02d}:{seconds % 60:02d}'

        position = context['video_seconds']
        start, end = context['start_seconds'], context['end_seconds']
        content = (f'{ui_text("课程：")}{context["course_title"]}\n\n'
            f'{ui_text("提问位置：")}[{clock(position)}](/course/{course.pk}?t={position:g})\n\n'
            f'{ui_text("讲稿参考：")}[{clock(start)}–{clock(end)}](/course/{course.pk}?t={start:g})\n\n'
            + (f'## {ui_text("问题")}\n\n{question.content}\n\n' if question else '')
            + f'## {ui_text("小宇讲解")}\n\n{message.content}')
        serializer = NoteSerializer(data={'title': f'{context["course_title"]} · {clock(position)}',
            'content': content}, context={'request': request})
        serializer.is_valid(raise_exception=True)
        note = serializer.save()
        index_links(note)
        after_note_save(note)
        message.metadata['saved_note_id'] = note.pk
        message.save(update_fields=['metadata'])
        return Response(NoteSerializer(note, context={'request': request}).data, status=status.HTTP_201_CREATED)


class NoteDetailView(PrivateNotesView, generics.RetrieveAPIView):
    serializer_class = NoteSerializer

    def get_queryset(self):
        return Note.objects.filter(user=self.request.user).prefetch_related('tags')

    def post(self, request, *args, **kwargs):
        from users.learning import confirm_ai_call, release_ai_call, reserve_ai_call
        from .revise import revise

        note = self.get_object()
        accessible_bot(request.user)
        if note.deleted_at or note.exclude_from_ai or not note.content.strip():
            raise serializers.ValidationError('这篇笔记目前不能交给小宇修改。')
        if len(note.content) > 12000:
            raise serializers.ValidationError('暂时支持修改 12000 字以内的笔记。')
        if note.version != request.data.get('version'):
            return Response({'detail': '笔记已更新，请重新打开。'}, status=status.HTTP_409_CONFLICT)
        instruction = serializers.CharField(max_length=1000).run_validation(request.data.get('instruction'))
        reservation = reserve_ai_call(request.user)
        try:
            content = revise(note.content, instruction)
            with transaction.atomic():
                accessible_bot(request.user)
                response = self.save_change(note, {'content': content, 'version': note.version})
                if response.status_code == status.HTTP_200_OK:
                    confirm_ai_call(reservation)
                    return response
        except Exception:
            release_ai_call(reservation)
            raise
        release_ai_call(reservation)
        return response

    def patch(self, request, *args, **kwargs):
        return self.save_change(self.get_object(), request.data)

    @transaction.atomic
    def save_change(self, note, payload):
        request = self.request
        if note.deleted_at:
            raise serializers.ValidationError('请先恢复笔记。')
        if 'version' not in payload:
            raise serializers.ValidationError({'version': '保存时必须提供版本号。'})
        serializer = self.get_serializer(note, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        version = data.pop('version')
        if version != note.version:
            return Response({'detail': '笔记已在其他位置更新，请重新加载。'}, status=status.HTTP_409_CONFLICT)
        tags = data.pop('tags', None)
        changed = Note.objects.filter(pk=note.pk, user=request.user, version=version, deleted_at__isnull=True).update(
            **data, version=F('version') + 1, updated_at=timezone.now())
        if not changed:
            return Response({'detail': '笔记已在其他位置更新，请保留本地内容后重新加载。'}, status=status.HTTP_409_CONFLICT)
        if data.get('title', note.title) != note.title or data.get('content', note.content) != note.content:
            NoteRevision.snapshot(note)
        if data.get('exclude_from_ai'):
            note.conversation_references.all().delete()
            NoteUnderstanding.objects.filter(note=note).delete()
        note.refresh_from_db()
        if tags is not None:
            NoteSerializer.save_tags(note, tags)
        index_links(note)
        after_note_save(note)
        return Response(self.get_serializer(note).data)

    @transaction.atomic
    def delete(self, request, *args, **kwargs):
        note = get_object_or_404(self.get_queryset().select_for_update(), pk=kwargs['pk'])
        if request.query_params.get('permanent') == '1':
            if note.deleted_at is None:
                raise serializers.ValidationError('只能永久删除回收站中的笔记。')
            for message in AIChatMessage.objects.select_for_update().filter(
                    user=request.user, metadata__saved_note_id=note.pk):
                message.metadata.pop('saved_note_id', None)
                message.save(update_fields=['metadata'])
            note.delete()
        else:
            Note.objects.filter(pk=note.pk, deleted_at__isnull=True).update(
                deleted_at=timezone.now(), updated_at=timezone.now(), version=F('version') + 1)
            NoteUnderstanding.objects.filter(note=note).update(status='invalid', result={})
        return Response(status=status.HTTP_204_NO_CONTENT)


class NoteHistoryView(PrivateNotesView, APIView):
    def get(self, request, pk):
        note = get_object_or_404(Note, pk=pk, user=request.user, deleted_at__isnull=True)
        if 'version' not in request.query_params:
            return Response(list(note.revisions.values('version', 'updated_at', 'title')))
        version = serializers.IntegerField(min_value=1).run_validation(request.query_params['version'])
        previous = get_object_or_404(note.revisions, version=version)
        from difflib import unified_diff
        old = [previous.title, *previous.content.split('\n')]
        new = [note.title, *note.content.split('\n')]
        changes = list(unified_diff(old, new, lineterm=''))[2:]
        return Response({'title': previous.title, 'content': previous.content, 'changes': changes, 'current': note.version})


class RestoreNoteView(PrivateNotesView, APIView):
    def post(self, request, pk):
        note = get_object_or_404(Note, user=request.user, pk=pk)
        Note.objects.filter(pk=pk, deleted_at__isnull=False).update(
            deleted_at=None, updated_at=timezone.now(), version=F('version') + 1)
        note.refresh_from_db()
        after_note_save(note)
        return Response(NoteSerializer(note, context={'request': request}).data)


class NoteExportView(PrivateNotesView, APIView):
    def get(self, request, pk):
        return export_note(get_object_or_404(Note, user=request.user, pk=pk, deleted_at__isnull=True))


class NotebookExportView(PrivateNotesView, APIView):
    def get(self, request, pk):
        return export_notebook(get_object_or_404(Notebook, user=request.user, pk=pk))


class TagListView(PrivateNotesView, APIView):
    def get(self, request):
        return Response(list(Tag.objects.filter(user=request.user).values('id', 'name')))


class ReferenceInputSerializer(serializers.Serializer):
    bot = serializers.IntegerField(min_value=1)
    conversation_id = serializers.UUIDField()
    note_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=30, required=False)


class ReferencesView(PrivateNotesView, APIView):
    @transaction.atomic
    def handle(self, request, write=False):
        params = ReferenceInputSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        bot = accessible_bot(request.user, params.validated_data['bot'])
        conversation_id = params.validated_data['conversation_id']
        if AIChatMessage.objects.filter(conversation_id=conversation_id).exclude(user=request.user, bot=bot).exists():
            raise NotFound('会话不存在。')
        note_ids = []
        if write:
            payload = ReferenceInputSerializer(data={**params.validated_data, 'note_ids': request.data.get('note_ids')})
            payload.is_valid(raise_exception=True)
            note_ids = list(dict.fromkeys(payload.validated_data['note_ids']))
            if Note.objects.filter(user=request.user, pk__in=note_ids, exclude_from_ai=False, deleted_at__isnull=True).count() != len(note_ids):
                raise serializers.ValidationError({'note_ids': '笔记不存在、已删除或不属于你。'})
            conversation, _ = Conversation.objects.get_or_create(
                conversation_id=conversation_id, defaults={'user': request.user, 'bot': bot})
        else:
            conversation = Conversation.objects.filter(conversation_id=conversation_id).first()
            if conversation is None:
                return Response({'note_ids': []})
        if conversation.user_id != request.user.pk or conversation.bot_id != bot.pk:
            raise NotFound('会话不存在。')
        refs = ConversationNoteReference.objects.filter(user=request.user, bot=bot, conversation=conversation)
        if write:
            # Lock the same conversation for concurrent replacements of its references.
            Conversation.objects.select_for_update().get(pk=conversation.pk)
            refs.delete()
            ConversationNoteReference.objects.bulk_create([
                ConversationNoteReference(user=request.user, bot=bot, conversation=conversation, note_id=pk) for pk in note_ids])
        return Response({'note_ids': list(refs.filter(note__exclude_from_ai=False, note__deleted_at__isnull=True).order_by('note_id').values_list('note_id', flat=True))})

    def get(self, request):
        return self.handle(request)

    def put(self, request):
        return self.handle(request, write=True)


class NoteAISettingsView(PrivateNotesView, APIView):
    @staticmethod
    def data(settings):
        return {'enabled': settings.enabled, 'acknowledged': settings.acknowledged}

    def get(self, request):
        settings = NoteAISettings.objects.filter(user=request.user).first()
        return Response(self.data(settings) if settings else {'enabled': False, 'acknowledged': False})

    @transaction.atomic
    def patch(self, request):
        enabled = serializers.BooleanField().run_validation(request.data.get('enabled'))
        if enabled and not xiaoyu_bot(request.user):
            raise PermissionDenied('当前账号不能使用小宇。')
        settings, _ = NoteAISettings.objects.get_or_create(user=request.user)
        settings = NoteAISettings.objects.select_for_update().get(pk=settings.pk)
        changed = settings.enabled != enabled
        settings.acknowledged = True
        if changed:
            settings.enabled = enabled
            settings.epoch += 1
            NoteUnderstanding.objects.filter(note__user=request.user).update(status='invalid', result={})
        settings.save()
        if enabled:
            from .tasks import understand_user_notes
            transaction.on_commit(lambda: enqueue(understand_user_notes, request.user.pk, settings.epoch))
        return Response(self.data(settings))


class NoteLookupView(PrivateNotesView, APIView):
    def get(self, request):
        qs = Note.objects.filter(user=request.user, deleted_at__isnull=True)
        if request.query_params.get('for_ai') == '1':
            qs = qs.filter(exclude_from_ai=False)
        if 'ids' in request.query_params:
            raw = request.query_params['ids']
            values = raw.split(',') if raw else []
            ids = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=30).run_validation(values)
            qs = qs.filter(pk__in=ids)
        else:
            query = request.query_params.get('q', '').strip()[:300]
            if query:
                qs = qs.filter(Q(title__icontains=query) | Q(content__icontains=query))
        return Response(list(qs.values('id', 'title', 'notebook', 'version')[:30 if 'ids' in request.query_params else 20]))
