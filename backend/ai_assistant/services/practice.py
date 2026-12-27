import hashlib


def grading_version(question):
    from quizzes.services.practice_results import versioned_question_snapshot
    return versioned_question_snapshot(question)['ulr_grading_version']


def practice_grade_cache_key(session_id, question, answer):
    digest = hashlib.sha256(answer.strip().encode()).hexdigest()
    return f'practice:grade:{session_id}:{question.pk}:{grading_version(question)}:{digest}'
