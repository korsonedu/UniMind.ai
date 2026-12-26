from quizzes.models import MisconceptionMirrorAttempt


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
