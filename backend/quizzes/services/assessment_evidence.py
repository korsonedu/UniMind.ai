"""Read time-scoped assessment evidence from its original grading records."""
from datetime import datetime
from typing import NamedTuple

from django.db.models import Count, F, Q, Value
from django.db.models.functions import Coalesce

from core.utils import get_content_institution_id
from quizzes.models import ExamQuestionResult, KnowledgePoint, Question
from quizzes.services.assessment_policy import ASSISTANCE_WEIGHTS


def resolved_results_at(as_of):
    """Both submission and a recorded outcome time must be visible at the cutoff."""
    return ExamQuestionResult.objects.filter(status__in=('graded', 'failed'), exam__created_at__lte=as_of).annotate(
        available_at=Coalesce('graded_at', 'exam__grading_completed_at'),
    ).filter(available_at__lte=as_of, available_at__gte=F('exam__created_at'))


def graded_results_at(as_of, *, include_hints=False):
    # Only the online estimator can weight hints. Training and peer priors are unweighted.
    allowed = [kind for kind, weight in ASSISTANCE_WEIGHTS.items() if weight > 0] if include_hints else ('independent',)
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


def question_mastery_points(questions):
    """Read the primary and explicitly tagged leaf points in each question's content scope."""
    by_id = {question.pk: question for question in questions if question.pk}
    primary_ids = {q.knowledge_point_id for q in by_id.values() if q.knowledge_point_id}
    primary_scopes = dict(KnowledgePoint.objects.filter(pk__in=primary_ids).values_list('pk', 'institution_id'))
    links = {
        qid: [q.knowledge_point_id] if q.knowledge_point_id in primary_scopes
        and primary_scopes[q.knowledge_point_id] == q.institution_id else []
        for qid, q in by_id.items()
    }
    edges = Question.additional_knowledge_points.through.objects.filter(
        question_id__in=by_id, knowledgepoint__level='kp',
    ).order_by('knowledgepoint_id')
    for qid, point, institution in edges.values_list('question_id', 'knowledgepoint_id', 'knowledgepoint__institution_id'):
        question = by_id[qid]
        if institution == question.institution_id and point != question.knowledge_point_id:
            links[qid].append(point)
    return links


def peer_counts(user, now, scope_id, questions, known_kcs):
    nearby = Question.objects.filter(institution_id=scope_id).filter(
        Q(pk__in=questions)
        | Q(knowledge_point_id__in=known_kcs)
        | Q(additional_knowledge_points__in=known_kcs),
    ).values('pk').distinct()
    counts = graded_results_at(now).filter(question_id__in=nearby).exclude(exam__user=user).order_by().values(
        'question_id', *POINT_FIELDS, 'question__q_type', 'question__subjective_type',
    ).annotate(n=Count('pk'), correct=Count('pk', filter=Q(is_correct=True)))

    for row in counts.iterator():
        yield row, mastery_points(*(row[key] for key in POINT_FIELDS))


def training_attempts(scope_id, as_of):
    rows = graded_results_at(as_of).filter(question_id__isnull=False, question__institution_id=scope_id).order_by(
        'exam__user_id', 'exam__created_at', 'exam_id', 'position', 'id',
    ).values_list('exam__user_id', 'question_id', *POINT_FIELDS, 'exam__created_at', 'is_correct', 'available_at')
    for uid, qid, *fields, submitted_at, correct, available_at in rows.iterator(chunk_size=5000):
        yield uid, qid, mastery_points(*fields), submitted_at, correct, available_at
