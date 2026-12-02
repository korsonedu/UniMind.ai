from unittest.mock import patch

import pytest
from django.db import connection
from kombu.exceptions import OperationalError

from quizzes.ai_workflow import _grade_claimed_exam
from quizzes.models import ExamQuestionResult, KnowledgePoint, Question, QuizExam, UserQuestionStatus
from quizzes.services.misconception_persistence import get_or_compute_distractor_diagnosis
from quizzes.services.practice_results import question_snapshot
from quizzes.tasks import diagnose_exam_result_misconception_task, precompute_distractor_diagnoses_task
from users.models import CourseStudentStatus


@pytest.fixture
def grading_case(user, settings, monkeypatch):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.MISCONCEPTION_DIAGNOSIS_ASYNC_ENABLED = True
    settings.CELERY_TASK_ALWAYS_EAGER = False
    settings.CELERY_BROKER_URL = 'memory://'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)

    def create(q_type, *, subject=None):
        point = KnowledgePoint.objects.create(name='分配律', subject=subject) if subject is not None else None
        question = Question.objects.create(
            text='展开 2(x+3)。',
            q_type=q_type,
            options=['2x + 6', '2x + 3'] if q_type == 'objective' else None,
            correct_answer='A' if q_type == 'objective' else '2x + 6',
            knowledge_point=point,
        )
        exam = QuizExam.objects.create(user=user, total_questions=1, status='grading')
        item = ExamQuestionResult.objects.create(
            exam=exam, question=question, score=0, max_score=10,
            user_answer=' b ' if q_type == 'objective' else '2(x+3) = 2x+3',
            question_snapshot=question_snapshot(question),
        )
        return exam, item

    def grade_wrong(question, answer, **kwargs):
        return {
            'score': 0, 'max_score': 10, 'feedback': '检查括号。', 'analysis': '逐项分配。',
            'error_analysis': {'type': 'calculation', 'reasoning': '漏乘常数项', 'suggested_focus': '分配律'},
            'memorix_rating': 1, 'normalized_score': 0, 'is_correct': False,
        }

    monkeypatch.setattr('quizzes.ai_workflow._grade_answer', grade_wrong)
    monkeypatch.setattr('quizzes.ai_workflow._queue_experience_verification', lambda *args: None)
    return create


def test_grading_attaches_current_distractor_diagnosis_from_db(
    user, grading_case, django_capture_on_commit_callbacks,
):
    exam, item = grading_case('objective')
    diagnosis = get_or_compute_distractor_diagnosis(
        item.question, 'B',
        llm_call=lambda messages: '{"catalog_match": false, "error_operation": "漏乘常数项", '
        '"distinguishing_probe": "括号里的常数项应该乘几？", "ranked_indices": [1]}',
    )
    status = UserQuestionStatus.objects.create(
        user=user, question=item.question, error_metadata={'reasoning': '原有状态信息'},
    )

    with (
        patch.object(diagnose_exam_result_misconception_task, 'delay') as publish,
        patch('ai_engine.service.AIEngine.call_ai') as llm,
        django_capture_on_commit_callbacks(execute=True),
    ):
        _grade_claimed_exam(user, exam, force_ulr=False)

    item.refresh_from_db()
    status.refresh_from_db()
    assert item.status == 'graded'
    attached = item.error_metadata['misconception_diagnosis']
    assert attached['error_operation'] == diagnosis['error_operation'] == '漏乘常数项'
    assert attached['distinguishing_probe'] == '括号里的常数项应该乘几？'
    assert item.error_metadata['reasoning'] == '漏乘常数项'
    assert item.error_metadata['suggested_focus'] == '分配律'
    assert status.error_metadata == {'reasoning': '原有状态信息', 'misconception_diagnosis': attached}
    publish.assert_not_called()
    llm.assert_not_called()


@pytest.mark.parametrize('q_type', ['objective', 'subjective'])
def test_grading_cache_miss_dispatches_after_commit(
    user, grading_case, django_capture_on_commit_callbacks, q_type,
):
    exam, item = grading_case(q_type, subject=' 高中数学 ')
    old_diagnosis = {'evidence_level': 'suspected_choice', 'error_operation': '旧尝试的错因'}
    status = UserQuestionStatus.objects.create(
        user=user, question=item.question,
        error_metadata={'reasoning': '原有状态信息', 'misconception_diagnosis': old_diagnosis},
    )

    def publish_graded_item(result_id):
        graded_item = ExamQuestionResult.objects.get(pk=result_id)
        assert graded_item.status == 'graded'
        assert graded_item.error_metadata['misconception_diagnosis'] is None
        assert graded_item.error_metadata['misconception_subject'] == '高中数学'
        assert graded_item.question_snapshot == item.question_snapshot

    with (
        patch.object(diagnose_exam_result_misconception_task, 'delay', side_effect=publish_graded_item) as publish,
        patch('ai_engine.service.AIEngine.call_ai') as llm,
    ):
        with django_capture_on_commit_callbacks(execute=True):
            _grade_claimed_exam(user, exam, force_ulr=False)
            publish.assert_not_called()
        publish.assert_called_once_with(item.pk)
        llm.assert_not_called()

    exam.refresh_from_db()
    status.refresh_from_db()
    assert exam.status == 'completed'
    assert status.error_metadata == {'reasoning': '原有状态信息'}


def test_grading_succeeds_when_diagnosis_broker_is_unavailable(
    user, grading_case, django_capture_on_commit_callbacks,
):
    exam, item = grading_case('subjective')

    with (
        patch.object(diagnose_exam_result_misconception_task, 'delay', side_effect=OperationalError('offline')) as publish,
        django_capture_on_commit_callbacks(execute=True),
    ):
        _grade_claimed_exam(user, exam, force_ulr=False)

    publish.assert_called_once_with(item.pk)
    item.refresh_from_db()
    exam.refresh_from_db()
    assert (exam.status, item.status, item.score, item.is_correct) == ('completed', 'graded', 0, False)
    assert item.error_metadata == {
        'reasoning': '漏乘常数项', 'suggested_focus': '分配律', 'misconception_diagnosis': None,
    }


@pytest.mark.parametrize('helper', [
    'get_cached_exam_result_distractor_diagnosis', 'sync_status_misconception_diagnosis',
])
def test_grading_succeeds_when_diagnosis_storage_is_unavailable(
    user, grading_case, django_capture_on_commit_callbacks, helper,
):
    exam, item = grading_case('objective')
    get_or_compute_distractor_diagnosis(
        item.question, 'B',
        llm_call=lambda _: '{"catalog_match": false, "error_operation": "漏乘常数项", '
                           '"distinguishing_probe": "分配律对哪几项起作用？"}',
    )

    def query_unavailable_diagnosis_storage(*args):
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1 FROM test_missing_misconception_storage')

    with (
        patch(f'quizzes.services.misconception_persistence.{helper}', side_effect=query_unavailable_diagnosis_storage),
        patch.object(diagnose_exam_result_misconception_task, 'delay') as publish,
        django_capture_on_commit_callbacks(execute=True),
    ):
        _grade_claimed_exam(user, exam, force_ulr=False)

    item.refresh_from_db()
    exam.refresh_from_db()
    assert (exam.status, item.status, item.score) == ('completed', 'graded', 0)
    assert item.error_metadata == {
        'reasoning': '漏乘常数项', 'suggested_focus': '分配律', 'misconception_diagnosis': None,
    }
    publish.assert_called_once_with(item.pk)


@pytest.mark.parametrize(('setting', 'value'), [
    ('MISCONCEPTION_DIAGNOSIS_ASYNC_ENABLED', False),
    ('CELERY_TASK_ALWAYS_EAGER', True),
    ('CELERY_BROKER_URL', ''),
])
def test_grading_does_not_publish_without_async_diagnosis(
    user, grading_case, settings, django_capture_on_commit_callbacks, setting, value,
):
    setattr(settings, setting, value)
    exam, item = grading_case('subjective')

    with (
        patch.object(diagnose_exam_result_misconception_task, 'delay') as publish,
        django_capture_on_commit_callbacks(execute=True),
    ):
        _grade_claimed_exam(user, exam, force_ulr=False)

    publish.assert_not_called()
    item.refresh_from_db()
    assert item.status == 'graded'


def test_misconception_tasks_delegate_to_persistence_services():
    with patch('quizzes.services.misconception_persistence.diagnose_exam_result_and_persist') as diagnose:
        assert diagnose_exam_result_misconception_task.run(13) is None
    diagnose.assert_called_once_with(13)

    metrics = {'questions': 2, 'cache_hits': 1, 'computed': 3}
    with patch('quizzes.services.misconception_persistence.batch_precompute_distractor_diagnoses', return_value=metrics) as precompute:
        assert precompute_distractor_diagnoses_task.run([1, 2]) == metrics
    precompute.assert_called_once_with([1, 2])
