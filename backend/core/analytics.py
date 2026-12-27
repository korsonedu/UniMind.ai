"""平台数据分析工具函数。

所有业务事件记录和分析逻辑集中在此模块。
仅超管可访问分析数据，严格隔离。
"""

from django.db.models.functions import Coalesce

from .models import AnalyticsEvent


def record_event(event_type, user=None, institution=None, properties=None, *, occurred_at=None):
    """记录业务事件，同步写入。

    轻量操作，单条 INSERT，不影响主流程性能。
    """
    if user and not institution:
        institution = getattr(user, 'institution', None)
    event = AnalyticsEvent.objects.create(
        event_type=event_type,
        user=user,
        institution=institution,
        properties=properties or {},
    )
    if occurred_at:
        AnalyticsEvent.objects.filter(pk=event.pk).update(created_at=occurred_at,
            properties={**event.properties, 'received_at': event.created_at.isoformat()})


def learning_activity(start, end):
    from users.models import LearningSession

    events = AnalyticsEvent.objects.filter(
        created_at__date__range=(start, end), user__isnull=False,
        event_type__in=('user_login', 'ai_chat_start', 'quiz_attempt', 'course_view',
                        'course_complete', 'diagnostic_complete', 'checkin', 'personal_practice'),
    ).order_by()
    sessions = LearningSession.objects.filter(
        ended_at__date__range=(start, end), active_seconds__gt=0,
    ).order_by()
    return events, sessions


def active_account_ids(start, end):
    events, sessions = learning_activity(start, end)
    account = Coalesce('user__workspace_learner__account_id', 'user_id')
    return events.annotate(account=account).values_list('account', flat=True).union(
        sessions.annotate(account=account).values_list('account', flat=True),
    )


def practice_counts(results, *, paper, supplement=False):
    answered = [r for r in results if r.get('answer') is not None and r['answer'] != '']
    graded = [r for r in answered if r.get('max_score') and r.get('score') is not None]
    return {
        'papers': int(paper), 'answered': 0 if supplement else len(answered), 'graded': len(graded),
        'passed': sum(r['score'] >= r['max_score'] * .6 for r in graded),
    }


def record_personal_practice(user, results, *, paper, supplement=False, occurred_at=None):
    counts = practice_counts(results, paper=paper, supplement=supplement)
    if occurred_at:
        event = AnalyticsEvent.objects.create(event_type='personal_practice', user=user, properties=counts)
        AnalyticsEvent.objects.filter(pk=event.pk).update(created_at=occurred_at)
    else:
        record_event('personal_practice', user=user, properties=counts)
