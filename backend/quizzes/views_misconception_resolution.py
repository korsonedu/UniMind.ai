from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant.services.language import request_language
from notes.awareness import after_note_save
from notes.links import index_links
from notes.serializers import NoteSerializer
from quizzes.models import MisconceptionMirrorAttempt
from quizzes.services.misconception_mirror_state import (
    mirror_attempt_states,
    saved_misconception_note,
    summarize_misconception_bugs,
)
from users.permissions import IsMember


_MAX_ID = 2**63 - 1


class MisconceptionResolveInput(serializers.Serializer):
    bug_id = serializers.CharField(max_length=128)
    exam_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=_MAX_ID)
    question_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=_MAX_ID)
    position = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=2**31 - 1)
    challenge_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=_MAX_ID)
    option_key = serializers.CharField(required=False, max_length=8)
    save_note = serializers.BooleanField(default=False)


class MisconceptionResolveView(APIView):
    permission_classes = [IsMember]

    @transaction.atomic
    def post(self, request):
        serializer = MisconceptionResolveInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)
        attempts = MisconceptionMirrorAttempt.objects.filter(user=user, bug_id=data['bug_id'])
        target = attempts
        if data.get('exam_id') is not None:
            target = target.filter(exam_result__exam_id=data['exam_id'])
        if data.get('question_id') is not None:
            target = target.filter(question_id=data['question_id'])
        if data.get('position') is not None:
            target = target.filter(exam_result__position=data['position'])
        if data.get('challenge_id') is not None:
            target = target.filter(pk=data['challenge_id'])
        elif data.get('exam_id') is None:
            target = target.filter(exam_result__isnull=True, question_id=data.get('question_id'))
        attempt = target.order_by('-pk').first()
        if attempt is None:
            raise NotFound()

        english = request_language(request) == 'en'
        selected = data.get('option_key')
        if selected is not None and not any(
            option['key'] == selected and option['is_correct'] for option in attempt.payload['rematch']['options']
        ):
            message = 'Choose the correct answer to the rematch.' if english else '请选择换壳题的正确答案。'
            raise serializers.ValidationError({'option_key': message})

        if attempt.resolved_at is None:
            attempts.filter(resolved_at__isnull=True).update(resolved_at=timezone.now())

        receipt, note_saved = saved_misconception_note(attempt)
        if data['save_note'] and receipt is None:
            note = NoteSerializer(data={
                'title': f'{"Pitfall reminder" if english else "防坑口诀"} · {attempt.bug_name}',
                'content': attempt.payload['anti_pitfall_rule'],
            }, context={'request': request})
            note.is_valid(raise_exception=True)
            saved = note.save()
            index_links(saved)
            after_note_save(saved)
            attempt.saved_note_id = saved.pk
            attempt.save(update_fields=['saved_note_id'])
            receipt, note_saved = attempt, True

        return Response(summarize_misconception_bugs(mirror_attempt_states(user)) | {
            'cleared': True,
            'note_saved': note_saved,
            'anti_pitfall_rule': (receipt if note_saved else attempt).payload['anti_pitfall_rule'],
        })
