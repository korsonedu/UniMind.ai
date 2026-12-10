import datetime
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from core.utils import get_content_institution_id
from quizzes.models import UserQuestionStatus, Question
from users.views import IsMember
from quizzes.services.misconception_mirror_state import mirror_attempt_states, summarize_misconception_bugs
from quizzes.services.wrong_question_insights import build_wrong_question_insights
from quizzes.services.memorix_scheduler import get_memorix_session_plan


def _resolve_scoped_question(request):
    raw_id = request.data.get('question_id')
    try:
        question_id = int(raw_id)
    except (TypeError, ValueError):
        return None, Response({'detail': 'question_id 无效'}, status=status.HTTP_400_BAD_REQUEST)
    question = Question.objects.filter(
        pk=question_id, institution_id=get_content_institution_id(request.user),
    ).first()
    if question is None:
        return None, Response({'detail': '题目不存在'}, status=status.HTTP_404_NOT_FOUND)
    return question, None


class ToggleFavoriteView(APIView):
    permission_classes = [IsMember]
    def post(self, request):
        question, error = _resolve_scoped_question(request)
        if error:
            return error
        status_obj, _ = UserQuestionStatus.objects.get_or_create(user=request.user, question=question)
        UserQuestionStatus.objects.filter(id=status_obj.id).update(is_favorite=~F('is_favorite'))
        status_obj.refresh_from_db(fields=['is_favorite'])
        return Response({'is_favorite': status_obj.is_favorite})


class ToggleMasteredView(APIView):
    permission_classes = [IsMember]
    def post(self, request):
        question, error = _resolve_scoped_question(request)
        if error:
            return error
        status_obj, _ = UserQuestionStatus.objects.get_or_create(user=request.user, question=question)
        UserQuestionStatus.objects.filter(id=status_obj.id).update(is_mastered=~F('is_mastered'))
        status_obj.refresh_from_db(fields=['is_mastered'])
        return Response({'is_mastered': status_obj.is_mastered})


class WrongQuestionInsightsView(APIView):
    permission_classes = [IsMember]

    def get(self, request):
        try:
            top_k = int(request.query_params.get('top_k', 3))
        except (ValueError, TypeError):
            top_k = 3
        top_k = max(1, min(top_k, 8))
        attempts = list(mirror_attempt_states(request.user))
        payload = build_wrong_question_insights(user=request.user, top_k=top_k, mirror_attempts=attempts)
        payload.update(summarize_misconception_bugs(attempts))
        return Response(payload)


class QuizStatsView(APIView):
    permission_classes = [IsMember]

    def get(self, request):
        user = request.user
        now = timezone.now()
        scope_id = get_content_institution_id(request.user)

        all_status_qs = UserQuestionStatus.objects.filter(
            user=user, question__institution_id=scope_id,
        )
        status_qs = all_status_qs.filter(reps__gt=0)
        active_status_qs = status_qs.filter(is_mastered=False)

        review_count = active_status_qs.filter(next_review_at__lte=now).count()

        at_risk_count = active_status_qs.filter(
            stability__lt=7,
            next_review_at__lte=now + datetime.timedelta(days=3),
            next_review_at__gt=now
        ).count()

        attempted_ids = all_status_qs.filter(
            Q(reps__gt=0) | Q(is_mastered=True)
        ).values_list('question_id', flat=True)
        new_questions_count = Question.objects.filter(
            institution_id=scope_id
        ).exclude(id__in=attempted_ids).count()

        plan = get_memorix_session_plan(user=user, minutes=25)

        return Response({
            'review_goal': review_count,
            'new_questions': new_questions_count,
            'at_risk_count': at_risk_count,
            'recommended_questions': plan['recommended_questions'],
            'estimated_minutes': plan['estimated_minutes'],
            'weak_focus_count': plan['weak_focus_count'],
        })
