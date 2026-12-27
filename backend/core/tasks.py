"""平台数据聚合任务。

每日凌晨运行，从各业务表聚合统计数据写入 DailyPlatformStats。
"""

from celery import shared_task
from django.utils import timezone
from datetime import timedelta

from core.analytics import active_account_ids, learning_activity


def _activity_metrics(day):
    from core.models import AnalyticsEvent
    from users.models import Workspace

    events, sessions = learning_activity(day, day)
    field = 'user__workspace_learner__workspace_id'
    workspaces = events.filter(**{f'{field}__isnull': False}).values(field).union(
        sessions.filter(**{f'{field}__isnull': False}).values(field),
    )
    courses = AnalyticsEvent.objects.filter(created_at__date=day)
    return {
        'dau': active_account_ids(day, day).count(),
        'active_institutions': Workspace.objects.filter(pk__in=workspaces).count(),
        'course_views': courses.filter(event_type='course_view').count(),
        'course_completions': courses.filter(event_type='course_complete').count(),
    }


@shared_task(soft_time_limit=300, time_limit=360)
def aggregate_daily_platform_stats():
    """聚合昨日平台数据，写入 DailyPlatformStats。"""
    from core.models import DailyPlatformStats, AnalyticsEvent
    from users.models import User, Workspace
    from quizzes.models import ExamQuestionResult
    from ai_assistant.models import AIChatMessage
    from users.models_learning import AIUsageReservation

    today = timezone.localdate()
    yesterday = today - timedelta(days=1)

    # ── 用户 ──
    accounts = User.objects.filter(workspace_learner__isnull=True)
    total_users = accounts.filter(date_joined__date__lte=yesterday).count()
    new_users = accounts.filter(date_joined__date=yesterday).count()

    from courses.models import LearningActivity
    late_days = set(LearningActivity.objects.filter(received_at__date=yesterday, created_at__date__lt=yesterday)
                    .values_list('created_at__date', flat=True))
    if late_days:
        # Recompute only existing snapshots whose rolling windows include late playbacks.
        dates = DailyPlatformStats.objects.filter(date__gte=min(late_days), date__lt=yesterday)
        for day in dates.values_list('date', flat=True):
            fields = _activity_metrics(day) if day in late_days else {}
            if any(day - timedelta(days=6) <= d <= day for d in late_days):
                fields['wau'] = active_account_ids(day - timedelta(days=6), day).count()
            if any(day - timedelta(days=29) <= d <= day for d in late_days):
                fields['mau'] = active_account_ids(day - timedelta(days=29), day).count()
            if fields:
                DailyPlatformStats.objects.filter(date=day).update(**fields)
    wau = active_account_ids(yesterday - timedelta(days=6), yesterday).count()
    mau = active_account_ids(yesterday - timedelta(days=29), yesterday).count()

    total_institutions = Workspace.objects.filter(created_at__date__lte=yesterday).count()
    new_institutions = Workspace.objects.filter(created_at__date=yesterday).count()

    from core.business_metrics import quiz_metrics
    # Recompute the submission day after a late grade.
    dates = set(ExamQuestionResult.objects.filter(graded_at__date=yesterday,
        exam__created_at__date__lt=yesterday).values_list('exam__created_at__date', flat=True))
    for day in sorted(dates | {yesterday}):
        metrics = quiz_metrics(day, day)
        totals = metrics[day, True] + metrics[day, False]
        quiz_attempts = totals['papers']
        quiz_correct_rate = totals['passed'] / (totals['graded'] or 1)
        if day != yesterday:
            DailyPlatformStats.objects.filter(date=day).update(quiz_attempts=quiz_attempts,
                quiz_correct_rate=round(quiz_correct_rate, 4))

    diagnostic_completions = (
        AnalyticsEvent.objects
        .filter(event_type='diagnostic_complete', created_at__date=yesterday)
        .count()
    )

    # ── AI ──
    ai_chat_sessions = AIChatMessage.objects.filter(
        bot__is_xiaoyu=True, role='user', timestamp__date=yesterday,
    ).order_by().values('user_id', 'conversation_id').distinct().count()
    ai_calls_total = AIUsageReservation.objects.filter(status='succeeded', conversation_id__isnull=False, updated_at__date=yesterday).count()

    # ── 留存率 ──
    # 次日留存：前天登录的用户中，昨天也登录的比例
    day1_retention = _calc_retention(yesterday, days_back=1)
    day7_retention = _calc_retention(yesterday, days_back=7)
    day30_retention = _calc_retention(yesterday, days_back=30)

    # ── 写入 ──
    DailyPlatformStats.objects.update_or_create(
        date=yesterday,
        defaults={
            'total_users': total_users,
            'new_users': new_users,
            **_activity_metrics(yesterday),
            'wau': wau,
            'mau': mau,
            'total_institutions': total_institutions,
            'new_institutions': new_institutions,
            'quiz_attempts': quiz_attempts,
            'quiz_correct_rate': round(quiz_correct_rate, 4),
            'diagnostic_completions': diagnostic_completions,
            'ai_chat_sessions': ai_chat_sessions,
            'ai_calls_total': ai_calls_total,
            'day1_retention': round(day1_retention, 4),
            'day7_retention': round(day7_retention, 4),
            'day30_retention': round(day30_retention, 4),
        },
    )
    return f"Aggregated stats for {yesterday}"


def _calc_retention(target_date, days_back):
    """计算留存率：days_back 天前登录的用户中，target_date 也登录的比例。"""
    from core.models import AnalyticsEvent

    cohort_date = target_date - timedelta(days=days_back)
    cohort_users = set(
        AnalyticsEvent.objects
        .filter(event_type='user_login', created_at__date=cohort_date)
        .values_list('user', flat=True)
    )
    if not cohort_users:
        return 0
    retained = (
        AnalyticsEvent.objects
        .filter(event_type='user_login', created_at__date=target_date, user__in=cohort_users)
        .values('user')
        .distinct()
        .count()
    )
    return retained / len(cohort_users)
