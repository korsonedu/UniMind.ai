from django.contrib.auth import get_user_model
from django.db import transaction

from notes.models import Note
from quizzes.models import MisconceptionMirrorAttempt


def get_captured_misconception(user, scope_key):
    return MisconceptionMirrorAttempt.objects.filter(user=user, scope_key=scope_key).first()


@transaction.atomic
def capture_misconception(user, scope_key, payload, *, exam_result=None, question_id=None):
    get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)
    attempt = get_captured_misconception(user, scope_key)
    if attempt is not None:
        return attempt

    resolved_at = None
    if exam_result is not None:
        # Opening an older result after a successful rematch must not reactivate the bug.
        wrong_at = exam_result.graded_at or exam_result.exam.created_at
        resolved_at = MisconceptionMirrorAttempt.objects.filter(
            user=user, bug_id=payload['bug_id'], resolved_at__gte=wrong_at,
        ).order_by('-resolved_at').values_list('resolved_at', flat=True).first()

    return MisconceptionMirrorAttempt.objects.create(
        user=user, scope_key=scope_key, exam_result=exam_result,
        question_id=question_id if exam_result is None else exam_result.question_id or question_id,
        bug_id=payload['bug_id'], bug_name=payload['bug_name'], payload=payload, resolved_at=resolved_at,
    )


def saved_misconception_note(attempt):
    receipt = MisconceptionMirrorAttempt.objects.filter(
        user_id=attempt.user_id, bug_id=attempt.bug_id, saved_note_id__isnull=False,
    ).order_by('pk').first()
    if receipt is None:
        return None, False
    exists = Note.objects.filter(pk=receipt.saved_note_id, user_id=attempt.user_id, deleted_at__isnull=True).exists()
    return receipt, exists


def diagnosis_response(attempt):
    payload = attempt.payload | {
        'challenge_id': attempt.pk,
        'cleared': attempt.resolved_at is not None,
        'note_saved': False,
    }
    if attempt.resolved_at:
        receipt, payload['note_saved'] = saved_misconception_note(attempt)
        if payload['note_saved']:
            payload['anti_pitfall_rule'] = receipt.payload['anti_pitfall_rule']
    return payload


def mirror_attempt_states(user):
    return MisconceptionMirrorAttempt.objects.filter(user=user).order_by('-pk').values(
        'bug_id', 'bug_name', 'exam_result_id', 'resolved_at',
    )


def summarize_misconception_bugs(attempts):
    active = {}
    cleared = {}
    for attempt in attempts:
        bug = {'bug_id': attempt['bug_id'], 'bug_name': attempt['bug_name']}
        group = cleared if attempt['resolved_at'] else active
        group.setdefault(bug['bug_id'], bug)
    return {
        'active_bugs': list(active.values()),
        'cleared_bugs': [bug for bug_id, bug in cleared.items() if bug_id not in active],
    }
