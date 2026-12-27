import json
from datetime import timedelta
from django.utils.crypto import salted_hmac
from django.utils import timezone
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import APIException
from core.utils import get_content_institution_id
from quizzes.models import UserQuestionStatus, UserKnowledgeState
from .question_normalizer import normalize_objective_answer

DIAGNOSTIC_QUESTION_COUNT = 10
DIAGNOSTIC_TIME_LIMIT_SECONDS = 300


class DiagnosticQuestionReference(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    version = serializers.CharField(required=False)


class DiagnosticAnswerInput(serializers.Serializer):
    question = DiagnosticQuestionReference()
    answer = serializers.CharField(allow_blank=True, trim_whitespace=False)


def _version(question):
    fields = [question.pk, question.text, question.options, question.correct_answer, question.knowledge_point_id]
    return salted_hmac('diagnostic.question', json.dumps(fields, sort_keys=True), algorithm='sha256').hexdigest()


def _display(question):
    return {
        'id': question.pk, 'version': _version(question),
        'question_text': question.text, 'q_type': question.q_type, 'options': question.options or [],
        'knowledge_point_id': question.knowledge_point_id,
        '_kp_name': question.knowledge_point.name if question.knowledge_point_id else '',
    }


def generate_diagnostic_questions(institution_id):
    """从题库随机抽取诊断题目（仅受管内容范围，不足时返回更少量）。"""
    from quizzes.models import Question

    qs = Question.objects.select_related('knowledge_point').filter(
        q_type='objective',
        institution_id=institution_id,
    ).exclude(correct_answer__isnull=True).exclude(correct_answer='').order_by('?')[:DIAGNOSTIC_QUESTION_COUNT]
    return [_display(q) for q in qs]


def grade_diagnostic_answers(answers, user=None):
    """评分诊断答案，返回结果和知识点分析。诊断只接受受管范围内的客观题。"""
    from quizzes.models import Question

    serializer = DiagnosticAnswerInput(
        data=answers, many=True, allow_empty=False,
        max_length=DIAGNOSTIC_QUESTION_COUNT,
    )
    serializer.is_valid(raise_exception=True)
    answers = serializer.validated_data
    question_ids = [item['question']['id'] for item in answers]
    if len(set(question_ids)) != len(question_ids):
        raise serializers.ValidationError({'answers': '诊断题目不能重复。'})
    questions = Question.objects.select_for_update(of=('self',)).filter(
        pk__in=question_ids,
        institution_id=get_content_institution_id(user),
        q_type='objective',
    ).select_related('knowledge_point').order_by('pk').in_bulk()
    if len(questions) != len(question_ids):
        raise serializers.ValidationError({'answers': '题目不存在、不适用于诊断或无访问权限。'})

    results = []
    kp_scores = {}  # kp_id -> {correct, total, kp_name}

    for item in answers:
        question = questions[item['question']['id']]
        version = item['question'].get('version')
        if version and version != _version(question):
            error = APIException('诊断题目已更新，请重新生成后作答。', code='diagnostic_changed')
            error.status_code = 409
            raise error
        user_answer = item['answer']
        if not str(user_answer or '').strip():
            continue
        kp_id = question.knowledge_point_id
        kp_name = question.knowledge_point.name if kp_id else ''
        correct_answer = question.correct_answer
        is_correct = _check_objective_answer(user_answer, correct_answer, question.options)
        score = 1.0 if is_correct else 0.0

        result = {
            'question_id': question.pk,
            'question_text': question.text,
            'user_answer': user_answer,
            'correct_answer': correct_answer,
            'is_correct': is_correct,
            'score': score,
            'feedback': '',
            'knowledge_point_id': kp_id,
            'knowledge_point_name': kp_name,
        }
        results.append(result)

        if kp_id:
            if kp_id not in kp_scores:
                kp_scores[kp_id] = {'correct': 0, 'total': 0, 'kp_name': kp_name}
            kp_scores[kp_id]['total'] += 1
            if is_correct:
                kp_scores[kp_id]['correct'] += 1

    return results, kp_scores


def _check_objective_answer(user_answer, correct_answer, options=None):
    """客观题精确匹配。"""
    if not user_answer or not correct_answer:
        return False
    # Older clients submit the displayed option rather than its letter.
    if isinstance(options, list):
        options = {chr(65 + i): str(text).strip() for i, text in enumerate(options)}

    def letter(value):
        text = value.strip()
        if len(text) != 1 or text.upper() not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            for key, option in (options or {}).items():
                if text and text == option:
                    return key
        return normalize_objective_answer(text)

    return letter(user_answer) == letter(correct_answer)


@transaction.atomic
def initialize_memorix_from_diagnostic(user, kp_scores, results):
    from core.analytics import record_event
    if not results:
        raise serializers.ValidationError({'answers': '请先作答。'})
    now = timezone.now()
    for row in results:
        correct = row['is_correct']
        state, _ = UserQuestionStatus.objects.get_or_create(user=user, question_id=row['question_id'])
        UserQuestionStatus.objects.filter(pk=state.pk, reps=0).update(
            stability=5.0 if correct else 1.0, difficulty=5.0, reps=1,
            lapses=int(not correct), last_review=now, next_review_at=now + timedelta(days=3 if correct else 1),
            last_correct=correct, wrong_count=int(not correct),
        )
    record_event('diagnostic_complete', user=user, properties={
        'total_score': sum(row['is_correct'] for row in results), 'total_questions': len(results),
        'estimates': {str(k): v['correct'] / v['total'] for k, v in kp_scores.items()},
    })


def generate_reassessment(user, previous_diagnostic_id=None):
    """生成重新评估题目 — 聚焦之前薄弱的知识点，排除已掌握内容。"""
    from quizzes.models import Question, UserKnowledgeState

    # 获取用户知识点掌握状态
    weak_kp_ids, mastered = set(), set()
    from core.models import AnalyticsEvent
    latest = AnalyticsEvent.objects.filter(user=user, event_type='diagnostic_complete').first()
    if latest:
        mastered.update(int(pk) for pk, ratio in latest.properties.get('estimates', {}).items() if ratio >= .8)
        weak_kp_ids.update(int(pk) for pk, ratio in latest.properties.get('estimates', {}).items() if ratio < .8)
    known_states = UserKnowledgeState.objects.filter(user=user)
    for state in known_states:
        if state.mastery_score is not None and state.mastery_score >= 80:
            mastered.add(state.knowledge_point_id)
            weak_kp_ids.discard(state.knowledge_point_id)
            continue  # 已掌握，跳过
        if state.mastery_score is not None:
            mastered.discard(state.knowledge_point_id)
            weak_kp_ids.add(state.knowledge_point_id)

    scope_id = get_content_institution_id(user)
    qs = Question.objects.filter(
        q_type='objective',
        institution_id=scope_id,
    ).exclude(
        correct_answer__isnull=True
    ).exclude(correct_answer='')

    qs = qs.exclude(knowledge_point_id__in=mastered)
    # 优先从弱知识点抽题
    if weak_kp_ids:
        qs = qs.filter(knowledge_point_id__in=weak_kp_ids)

    questions = list(qs.order_by('?')[:DIAGNOSTIC_QUESTION_COUNT])

    # 不够则放宽限制（保持内容范围）
    if len(questions) < DIAGNOSTIC_QUESTION_COUNT:
        remaining = DIAGNOSTIC_QUESTION_COUNT - len(questions)
        existing_ids = [q.id for q in questions]
        qs_extra = Question.objects.filter(
            q_type='objective',
            institution_id=scope_id,
        ).exclude(knowledge_point_id__in=mastered).exclude(id__in=existing_ids).exclude(
            correct_answer__isnull=True
        ).exclude(correct_answer='')
        extra = list(qs_extra.order_by('?')[:remaining])
        questions += extra

    return [_display(q) for q in questions]
