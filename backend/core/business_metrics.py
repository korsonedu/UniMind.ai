from collections import Counter, defaultdict
from datetime import timedelta

from django.db.models import Count, Exists, F, OuterRef, Q
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from ai_assistant.models import AIChatMessage, ProjectQuestionExamAttempt
from courses.models import LearningActivity
from quizzes.models import ExamQuestionResult, QuizExam
from users.models import LearningSession, User
from .models import AnalyticsEvent


def graded_counts():
    return dict(graded=Count('pk', filter=Q(status='graded', max_score__gt=0)),
                passed=Count('pk', filter=Q(status='graded', max_score__gt=0, score__gte=F('max_score') * .6)))


def quiz_metrics(start, end):
    metrics = defaultdict(Counter)
    exams = QuizExam.objects.filter(created_at__date__range=(start, end))
    for day, org, count in exams.annotate(day=TruncDate('created_at')).order_by().values_list(
            'day', 'user__workspace_learner__workspace_id').annotate(n=Count('pk')):
        metrics[day, bool(org)]['papers'] += count
    answers = ExamQuestionResult.objects.filter(exam__created_at__date__range=(start, end)).exclude(
        user_answer__regex=r'^\s*$')
    for row in answers.annotate(day=TruncDate('exam__created_at')).order_by().values(
            'day', 'exam__user__workspace_learner__workspace_id').annotate(
            answered=Count('pk'), pending=Count('pk', filter=Q(status='pending')),
            failed=Count('pk', filter=Q(status='failed')), **graded_counts()):
        key = row.pop('day'), bool(row.pop('exam__user__workspace_learner__workspace_id'))
        metrics[key].update(row)
    for day, rows in ProjectQuestionExamAttempt.objects.filter(created_at__date__range=(start, end)).annotate(
            day=TruncDate('created_at')).values_list('day', 'results').iterator():
        graded = [r for r in rows if r.get('score') is not None and r.get('max_score')]
        metrics[day, False].update(papers=1, answered=len(rows), graded=len(graded),
            passed=sum(r['score'] >= r['max_score'] * .6 for r in graded))
    for day, org, counts in AnalyticsEvent.objects.filter(event_type='personal_practice',
            created_at__date__range=(start, end)).annotate(day=TruncDate('created_at')).values_list(
            'day', 'user__workspace_learner__workspace_id', 'properties').iterator():
        metrics[day, bool(org)].update(counts)
    return metrics


def learning_metrics(start, end):
    # Account-level learning days. A workspace identity belongs to its registering account.
    days = defaultdict(set)
    cohort = defaultdict(list)
    for pk, joined in User.objects.filter(workspace_learner__isnull=True,
            date_joined__date__range=(start, end)).values_list('pk', 'date_joined').iterator():
        cohort[timezone.localdate(joined)].append(pk)
    sources = [
        (QuizExam.objects.filter(pk__in=ExamQuestionResult.objects.filter(status='graded').exclude(
            user_answer__regex=r'^\s*$').values('exam_id')), 'created_at'),
        (ProjectQuestionExamAttempt.objects.filter(answered_count__gt=0), 'created_at'),
        (AnalyticsEvent.objects.filter(Q(event_type='personal_practice', properties__answered__gt=0)
            | Q(event_type='diagnostic_complete', properties__total_questions__gt=0)), 'created_at'),
        (LearningSession.objects.filter(kind='video', active_seconds__gt=0), 'ended_at'),
        (LearningActivity.objects.filter(watched_seconds__gt=0), 'created_at'),
        (AIChatMessage.objects.filter(role='assistant', metadata__learning_turn__completed=True).exclude(
            content=''), 'timestamp'),
    ]
    for source, field in sources:
        rows = source.filter(**{field + '__date__range': (start, end)}).annotate(
            account=Coalesce('user__workspace_learner__account_id', 'user_id'), day=TruncDate(field))
        for account, day in rows.order_by().values_list('account', 'day').distinct().iterator():
            days[account].add(day)

    video, revisit = defaultdict(set), defaultdict(set)
    sessions = LearningSession.objects.filter(kind='video', active_seconds__gt=0, course__isnull=False)
    activity = LearningActivity.objects.filter(watched_seconds__gt=0)
    pair = {'user_id': OuterRef('user_id'), 'course_id': OuterRef('course_id')}
    earlier = (Exists(sessions.filter(**pair, ended_at__date__lt=OuterRef('day')))
               | Exists(activity.filter(**pair, created_at__date__lt=OuterRef('day'))))
    for source, field in ((sessions, 'ended_at'), (activity, 'created_at')):
        plays = source.filter(**{field + '__date__range': (start, end)}).annotate(
            day=TruncDate(field), account=Coalesce('user__workspace_learner__account_id', 'user_id'),
            returning=earlier)
        for day, account, returning in plays.values_list('day', 'account', 'returning').iterator():
            video[day].add(account)
            if returning:
                revisit[day].add(account)
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        records = [days[pk] for pk in cohort[day]]
        yield day, [len(video[day]), len(revisit[day]), len(records), sum(bool(r) for r in records),
            sum(len(r) >= 2 for r in records), *[
                sum(day + timedelta(days=n) in r and min(r) < day + timedelta(days=n) for r in records)
                if day + timedelta(days=n) <= end else None for n in (1, 7, 30)]]
