"""Offline integration of the seeded catalog, provider request, tasks and insights API."""

import json
from importlib import import_module
from unittest.mock import Mock

import pytest
from django.apps import apps
from django.db import connection

from quizzes.models import ExamQuestionResult, KnowledgePoint, MisconceptionCatalog, Question, QuizExam, UserQuestionStatus
from quizzes.services.misconception_diagnosis import CORE_SUBJECT_MISCONCEPTIONS, build_static_catalog_prefix
from quizzes.tasks import diagnose_exam_result_misconception_task, precompute_distractor_diagnoses_task
from users.models import CourseStudentStatus


pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('seeded_misconception_catalog')]


def test_seed_migration_preserves_row_identity_when_reapplied():
    migration = import_module('quizzes.migrations.0062_seed_core_misconception_catalog')
    expected = {
        entry.misconception_id: (entry.name, entry.subject, entry.topic, entry.description)
        for entry in CORE_SUBJECT_MISCONCEPTIONS
    }
    seeded = MisconceptionCatalog.objects.filter(code__in=expected)
    assert len(expected) == 20
    assert {row.code: (row.name, row.subject, row.topic, row.description) for row in seeded} == expected
    original_ids = dict(seeded.values_list('code', 'pk'))
    seeded.update(is_active=False)
    migration.seed_core_misconception_catalog(apps, connection.schema_editor())
    migration.seed_core_misconception_catalog(apps, connection.schema_editor())
    assert dict(seeded.filter(is_active=True).values_list('code', 'pk')) == original_ids


@pytest.mark.parametrize('runtime', ['legacy', 'ulr'])
def test_warmup_to_wrong_answer_to_insights_uses_one_call_per_distractor(
    user, auth_client, settings, monkeypatch, runtime,
):
    settings.UNIMIND_LEARNING_RUNTIME = runtime
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setenv('LLM_API_KEY', 'offline-test')
    monkeypatch.setenv('LLM_BASE_URL', 'https://mock.invalid')
    monkeypatch.delenv('AI_MISCONCEPTION_REASONING_EFFORT', raising=False)
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    kp = KnowledgePoint.objects.create(subject='高中数学', name='分数加法')
    question = Question.objects.create(
        knowledge_point=kp, text='1/2 + 1/3 等于多少？', options=['5/6', '2/5', '1/5'], correct_answer='A',
    )
    prefix = build_static_catalog_prefix(kp.subject)
    code = 'gen_fraction_add_denom'
    index = next(i for i, entry in enumerate(prefix.entries, 1) if entry.misconception_id == code)
    probe = '你是怎样得到分母 5 的？'
    payload = {
        'ranked_indices': [index], 'catalog_match': True, 'confidence': 'medium',
        'error_derivation': '把分母 2 和 3 直接相加。', 'error_operation': '异分母相加时直接相加分母。',
        'alternative_hypothesis': '可能猜选了一个分母为 5 的选项。', 'distinguishing_probe': probe,
        'reason_for_top1': '该步骤与分数加减的错因条目吻合。',
    }
    response = Mock(status_code=200)
    response.json.return_value = {
        'model': 'offline-flash', 'choices': [
            {'finish_reason': 'stop', 'message': {'content': json.dumps(payload, ensure_ascii=False)}},
        ],
    }
    transport = Mock(return_value=response)
    monkeypatch.setattr('ai_engine.service._session.post', transport)
    precompute_distractor_diagnoses_task.run([question.pk])
    assert transport.call_count == 2
    body_b, body_c = (call.kwargs['json'] for call in transport.call_args_list)
    for body in (body_b, body_c):
        assert body['messages'][0] == {'role': 'system', 'content': prefix.system_message}
        assert body['reasoning_effort'] == 'high'
        assert body['response_format'] == {'type': 'json_object'}
        assert body['max_completion_tokens'] == 16384
    assert body_b['messages'][1] != body_c['messages'][1]
    assert set(question.distractor_diagnoses.values_list('option_key', flat=True)) == {'B', 'C'}

    exam = QuizExam.objects.create(user=user, status='completed', total_questions=1, graded_count=1)
    result = ExamQuestionResult.objects.create(
        exam=exam, question=question, status='graded', is_correct=False, score=0, max_score=10, user_answer='B',
    )
    status = UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)
    diagnose_exam_result_misconception_task.run(result.pk)
    diagnose_exam_result_misconception_task.run(result.pk)
    status.refresh_from_db()
    result.refresh_from_db()
    diagnosis = result.error_metadata['misconception_diagnosis']
    assert status.error_metadata['misconception_diagnosis'] == diagnosis
    assert diagnosis['misconception_code'] == code
    assert diagnosis['model_used'] == 'offline-flash'

    insights = auth_client.get('/api/quizzes/wrong-questions/insights/')
    assert insights.status_code == 200
    assert insights.data['misconception_breakdown'][0]['misconception_id'] == code
    assert [item['distinguishing_probe'] for item in insights.data['suspected_misconceptions']] == [probe]
    assert not insights.data['verified_misconceptions']
    assert not insights.data['open_misconceptions']
    assert transport.call_count == 2
