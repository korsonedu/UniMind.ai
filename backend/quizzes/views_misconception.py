"""Read a learner's wrong attempt and issue a short practice rematch."""

import logging

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_assistant.models import ConversationProject
from ai_assistant.services.language import request_language
from ai_engine.service import AICallError
from core.utils import apply_institution_filter
from quizzes.models import ExamQuestionResult, Question
from quizzes.services.misconception_diagnosis import normalize_diagnosis_answer, normalize_diagnosis_options
from quizzes.services.misconception_mirror import generate_misconception_mirror, mirror_bug_id, mirror_fingerprint
from quizzes.services.misconception_mirror_state import (
    capture_misconception,
    diagnosis_response,
    get_captured_misconception,
)
from quizzes.services.misconception_persistence import (
    get_cached_distractor_diagnosis,
    get_cached_exam_result_distractor_diagnosis,
)
from quizzes.services.practice_results import question_result_payload, question_snapshot
from users.views import IsMember


logger = logging.getLogger(__name__)
_MAX_ID = 2**63 - 1


class MisconceptionDiagnoseInput(serializers.Serializer):
    question_id = serializers.IntegerField(min_value=1, max_value=_MAX_ID, required=False, allow_null=True)
    exam_id = serializers.IntegerField(min_value=1, max_value=_MAX_ID, required=False, allow_null=True)
    project_id = serializers.IntegerField(min_value=1, max_value=_MAX_ID, required=False, allow_null=True)
    position = serializers.IntegerField(min_value=1, max_value=2**31 - 1, required=False)


class SubmittedQuestionInput(serializers.Serializer):
    question_text = serializers.CharField(max_length=20000, required=False, allow_blank=True)
    user_answer = serializers.CharField(max_length=20000, required=False, allow_blank=True, trim_whitespace=False)
    correct_answer = serializers.CharField(max_length=20000, required=False, allow_blank=True, trim_whitespace=False)


def _owned_exam_result(user, data):
    results = ExamQuestionResult.objects.filter(exam_id=data['exam_id'], exam__user=user).select_related(
        'question__knowledge_point',
    )
    if question_id := data.get('question_id'):
        results = results.filter(question_id=question_id)
    if position := data.get('position'):
        results = results.filter(position=position)
    elif not question_id:
        if not data['question_text'].strip():
            raise serializers.ValidationError({'question_text': '请提供原题文本或题目位置。'})
        results = results.filter(question__isnull=True, question_snapshot__text=data['question_text'])
    matches = list(results[:2])
    if not matches:
        raise Http404
    if len(matches) != 1:
        raise serializers.ValidationError('题目位置不唯一，请刷新练习结果。')
    result = matches[0]
    if result.status != 'graded' or result.is_correct:
        raise serializers.ValidationError('只能诊断已经批改且答错的题目。')
    return result


def _exam_context(result):
    review = question_result_payload(result)
    snapshot = result.question_snapshot or {}
    return {
        'question': review['question_text'],
        'options': snapshot.get('options') or review['options'],
        'user_answer': review['user_answer'],
        'correct_answer': review['correct_answer'],
        'topic': review['kp_name'],
        'response_type': review['response_type'] or review['q_type'],
        'criteria': snapshot.get('criteria') or snapshot.get('grading_points') or (
            result.question.grading_points if result.question else ''
        ),
        'rubric': snapshot.get('rubric'),
        'feedback': review['feedback'],
        'analysis': review['analysis'],
    }


def _prior_exam_diagnosis(result):
    metadata = result.error_metadata or {}
    if not isinstance(metadata, dict):
        return {}
    diagnosis = metadata.get('misconception_diagnosis')
    if isinstance(diagnosis, dict) and diagnosis:
        return diagnosis
    if metadata.get('misconception_id') or metadata.get('misconception_label'):
        return {
            'misconception_code': metadata.get('misconception_id'),
            'misconception_name': metadata.get('misconception_label'),
        }
    if result.question is not None:
        return get_cached_exam_result_distractor_diagnosis(result, result.question) or {}
    return {}


def _standalone_context(request, data):
    if question_id := data.get('question_id'):
        questions = apply_institution_filter(Question.objects.select_related('knowledge_point'), request.user, request=request)
        question = get_object_or_404(questions, pk=question_id)
        snapshot = question_snapshot(question)
        source = {
            'question': snapshot['text'],
            'options': snapshot['options'],
            'correct_answer': snapshot['correct_answer'],
            'topic': snapshot['kp_name'],
            'response_type': snapshot['q_type'],
            'criteria': snapshot['grading_points'],
            'rubric': question.rubric,
            'analysis': snapshot['ai_answer'],
        }
    else:
        question = None
        source = {'question': data.get('question_text', ''), 'options': [],
                  'correct_answer': data.get('correct_answer', ''), 'topic': ''}
        if not source['correct_answer'].strip():
            raise serializers.ValidationError({'correct_answer': '请提供参考答案。'})
    user_answer = data.get('user_answer', '')
    if not user_answer.strip():
        raise serializers.ValidationError({'user_answer': '请提供原始作答。'})
    options = normalize_diagnosis_options(source['options'])
    given = normalize_diagnosis_answer(user_answer, options) if options else user_answer.strip()
    expected = normalize_diagnosis_answer(source['correct_answer'], options) if options else source['correct_answer'].strip()
    if given == expected:
        raise serializers.ValidationError('只能诊断答错的题目。')
    return source | {'user_answer': user_answer}, question


def _has_reference(source):
    answer = source['correct_answer'].strip()
    if source.get('response_type') == 'objective' and (options := normalize_diagnosis_options(source['options'])):
        return bool(options.get(normalize_diagnosis_answer(answer, options)))
    return bool(answer or source.get('criteria') or source.get('rubric') or source.get('analysis'))


class MisconceptionDiagnoseView(APIView):
    permission_classes = [IsMember]

    def post(self, request):
        serializer = MisconceptionDiagnoseInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if project_id := data.get('project_id'):
            get_object_or_404(ConversationProject.objects.only('pk'), pk=project_id, user=request.user)

        result = None
        question = None
        if data.get('exam_id'):
            if not data.get('question_id') and not data.get('position'):
                text = serializers.CharField(max_length=20000, allow_blank=True, trim_whitespace=False)
                data['question_text'] = text.run_validation(request.data.get('question_text', ''))
            result = _owned_exam_result(request.user, data)
            scope_key = f'exam:{result.pk}'
        else:
            question_fields = SubmittedQuestionInput(data=request.data)
            question_fields.is_valid(raise_exception=True)
            data |= question_fields.validated_data
            source, question = _standalone_context(request, data)
            scope_key = 'question:' + mirror_fingerprint(data.get('question_id'), source)

        captured = get_captured_misconception(request.user, scope_key)
        if captured is not None:
            return Response(diagnosis_response(captured))

        diagnosis = {}
        if result is not None:
            source = _exam_context(result)
            diagnosis = _prior_exam_diagnosis(result)
        elif question is not None:
            diagnosis = get_cached_distractor_diagnosis(question, source['user_answer']) or {}
        if not source['question'].strip():
            raise serializers.ValidationError({'question_text': '请提供原题文本。'})
        if not source['user_answer'].strip() or not _has_reference(source):
            return Response({'code': 'diagnosis_unavailable', 'detail': '题目缺少可用于生成换壳题的作答或批改依据。'},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        language = request_language(request)
        try:
            payload = generate_misconception_mirror(source, diagnosis, language=language)
        except (AICallError, ValueError) as exc:
            logger.warning('Misconception rematch unavailable (%s)', str(getattr(exc, 'error_category', 'invalid_output')))
            unavailable = {'code': 'diagnosis_unavailable', 'detail': '暂时无法生成换壳题，请重试。'}
            label = str(diagnosis.get('misconception_name') or diagnosis.get('error_operation') or '').strip()
            if label:
                unavailable |= {'bug_name': label[:16], 'bug_id': mirror_bug_id(diagnosis, label, source['topic'])}
            return Response(unavailable, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        captured = capture_misconception(
            request.user, scope_key, payload, exam_result=result, question_id=data.get('question_id'),
        )
        return Response(diagnosis_response(captured))
