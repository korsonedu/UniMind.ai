"""Read time-scoped assessment evidence from its original grading records."""
from datetime import datetime
from typing import NamedTuple

from django.db.models import F, Q, Value
from django.db.models.functions import Coalesce

from core.utils import get_content_institution_id
from quizzes.models import ExamQuestionResult


def resolved_results_at(as_of):
    """Both submission and a recorded outcome time must be visible at the cutoff."""
    return ExamQuestionResult.objects.filter(status__in=('graded', 'failed'), exam__created_at__lte=as_of).annotate(
        available_at=Coalesce('graded_at', 'exam__grading_completed_at'),
    ).filter(available_at__lte=as_of, available_at__gte=F('exam__created_at'))


def graded_results_at(as_of, *, include_hints=False):
    # Only the online estimator can weight hints. Training and peer priors are unweighted.
    allowed = ('independent', 'hint') if include_hints else ('independent',)
    return resolved_results_at(as_of).annotate(
        has_snapshot_point=Q(question_snapshot__has_key='kp_id'),
        assistance=Coalesce('exam__mastery_assistance', 'exam__learning_task__assistance', Value('independent')),
    ).filter(status='graded', assistance__in=allowed)


POINT_FIELDS = ('question__knowledge_point_id', 'question_snapshot__kp_id', 'has_snapshot_point', 'mastery_knowledge_point_ids')


def mastery_points(current_point, snapshot_point, has_snapshot_point, linked):
    if linked is None:
        linked = [snapshot_point if has_snapshot_point else current_point]
    return tuple(point for point in linked if type(point) is int and point > 0)


class MasteryAttempt(NamedTuple):
    result_id: int
    question_id: int
    knowledge_point_ids: tuple[int, ...]
    submitted_at: datetime
    available_at: datetime
    is_correct: bool
    assistance: str


def read_mastery_attempts(user, *, as_of, limit=None):
    """Return each visible attempt in submission order, including repeat attempts."""
    rows = graded_results_at(as_of, include_hints=True).filter(
        exam__user=user, question_id__isnull=False,
        question__institution_id=get_content_institution_id(user),
    ).annotate(
        submitted_at=F('exam__created_at'),
    ).order_by('-submitted_at', '-exam_id', '-position', '-id').values_list(
        'pk', 'question_id', *POINT_FIELDS, 'submitted_at', 'available_at', 'is_correct', 'assistance',
    )
    attempts = []
    for result_id, question_id, *fields, submitted, available, correct, assistance in rows[:limit].iterator():
        points = mastery_points(*fields)
        attempts.append(MasteryAttempt(result_id, question_id, points, submitted, available, correct, assistance))
    attempts.reverse()
    return attempts
