import json
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from ai_engine.service import AICallError
from quizzes.models import ExamQuestionResult, MisconceptionMirrorAttempt, Question, QuizExam
from quizzes.services.practice_results import question_snapshot
from users.models import CourseStudentStatus, User


URL = '/api/quizzes/misconceptions/diagnose/'


@pytest.fixture(autouse=True)
def quiz_access(user, settings):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)


@pytest.fixture
def generated():
    return {
        'bug_name': '只乘括号首项',
        'mind_read': '我可能只记得先处理第一个数，就把第二个数留在了原地。',
        'old_mental_model': '提取倍数 → 只乘第一项',
        'correct_boundary': '每份的两个部分 → 都乘份数',
        'anti_pitfall_rule': '括号外的倍数要分配给括号内每一项。',
        'rematch': {
            'question': '食堂备三份套餐，每份两只鸡蛋和一片面包。一共需要几片面包？',
            'options': [
                {'key': 'B', 'text': '一片', 'is_correct': False, 'feedback': '每份套餐都需要面包。'},
                {'key': 'A', 'text': '三片', 'is_correct': True, 'feedback': '三份套餐里的面包也要乘三。'},
            ],
        },
    }


@pytest.fixture
def stored_result(user):
    question = Question.objects.create(text='把 2(x+3) 展开。', options=['2x+6', '2x+3'], correct_answer='A')
    exam = QuizExam.objects.create(user=user, status='completed', total_questions=1)
    return ExamQuestionResult.objects.create(
        exam=exam, question=question, status='graded', score=0, max_score=10, position=2, user_answer='B',
        question_snapshot=question_snapshot(question), error_metadata={'misconception_diagnosis': {
            'misconception_name': '遗漏分配常数项', 'misconception_code': 'MATH-DIST', 'catalog_match': True,
            'error_operation': '把系数只乘给括号首项', 'evidence_level': 'suspected_choice',
        }},
    )


def provider_reply(content):
    return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}


def test_diagnose_reuses_frozen_attempt_and_persisted_classification(auth_client, stored_result, generated):
    stored_result.question.text = '已更新成另一道题。'
    stored_result.question.correct_answer = 'B'
    stored_result.question.save()
    request = {'exam_id': stored_result.exam_id, 'question_id': stored_result.question_id, 'position': 2,
               'question_text': '客户端给出的假题目', 'user_answer': 'X' * 20001, 'correct_answer': '伪造答案'}
    with patch('ai_engine.service.AIEngine.call_provider', return_value=provider_reply(
        '```json\n' + json.dumps(generated, ensure_ascii=False) + '\n```',
    )) as provider:
        response = auth_client.post(URL, request, format='json')
        reopened = auth_client.post(URL, request, format='json')

    assert response.status_code == reopened.status_code == 200, response.data
    assert response.data == reopened.data
    assert response.data['bug_id'] == 'catalog:MATH-DIST'
    assert response.data['bug_name'] == '遗漏分配常数项'
    assert [item['key'] for item in response.data['rematch']['options']] == ['A', 'B']
    assert response.data['cleared'] is False
    assert MisconceptionMirrorAttempt.objects.get(pk=response.data['challenge_id']).exam_result_id == stored_result.pk
    provider.assert_called_once()
    context = json.loads(provider.call_args.kwargs['messages'][1]['content'])
    assert context['question'] == '把 2(x+3) 展开。'
    assert context['user_answer'] == 'B' and context['correct_answer'] == 'A'
    assert context['existing_diagnosis']['misconception_code'] == 'MATH-DIST'
    assert provider.call_args.kwargs['_response_format'] == {'type': 'json_object'}


@pytest.mark.parametrize('failure', ['transport', 'malformed', 'wrong_shape', 'original_question', 'unsafe_text'])
def test_diagnose_fallback_keeps_known_bug_and_does_not_capture_invalid_rematch(
    auth_client, stored_result, generated, failure,
):
    request = {'exam_id': stored_result.exam_id, 'question_id': stored_result.question_id}
    with patch('ai_engine.service.AIEngine.call_provider') as provider:
        if failure == 'transport':
            provider.side_effect = AICallError('provider information', error_category='network')
        elif failure == 'malformed':
            provider.return_value = provider_reply('not JSON')
        else:
            if failure == 'wrong_shape':
                generated['rematch']['options'][0]['is_correct'] = 'false'
            elif failure == 'original_question':
                generated['rematch']['question'] = '把 2(x+3) 展开?'
            else:
                generated['correct_boundary'] = '不安全的字符\x00'
            provider.return_value = provider_reply(json.dumps(generated))
        response = auth_client.post(URL, request, format='json')

    assert response.status_code == 503, response.data
    assert response.data == {'code': 'diagnosis_unavailable', 'detail': '暂时无法生成换壳题，请重试。',
                             'bug_name': '遗漏分配常数项', 'bug_id': 'catalog:MATH-DIST'}
    assert not MisconceptionMirrorAttempt.objects.exists()


def test_diagnose_supports_unbanked_practice_and_uses_locale(auth_client, user, generated):
    exam = QuizExam.objects.create(user=user, status='completed', total_questions=1)
    result = ExamQuestionResult.objects.create(
        exam=exam, status='graded', score=3, max_score=10, position=1, user_answer='for item in items:\n    total = item',
        question_snapshot={'q_type': 'subjective', 'response_type': 'code', 'text': '编程汇总一个列表的数值。',
                           'criteria': ['循环中累加每个值'], 'correct_answer': ''},
        feedback='每一轮覆盖旧值，最终只保留最后一项。',
    )
    standalone = {'question_text': '把 6(x+1) 展开。', 'user_answer': '6x+1', 'correct_answer': '6x+6'}
    with patch('ai_engine.service.AIEngine.call_provider', return_value=provider_reply(json.dumps(generated))) as provider:
        linked = auth_client.post(URL, {'exam_id': exam.pk, 'position': 1, 'question_id': None}, format='json',
                                  HTTP_ACCEPT_LANGUAGE='en')
        unlinked = auth_client.post(URL, standalone, format='json')

    assert linked.status_code == unlinked.status_code == 200, (linked.data, unlinked.data)
    assert MisconceptionMirrorAttempt.objects.get(pk=linked.data['challenge_id']).exam_result_id == result.pk
    assert MisconceptionMirrorAttempt.objects.get(pk=unlinked.data['challenge_id']).exam_result_id is None
    assert unlinked.data['bug_id'].startswith('open:')
    linked_messages = provider.call_args_list[0].kwargs['messages']
    assert 'English' in linked_messages[0]['content']
    context = json.loads(linked_messages[1]['content'])
    assert context['correct_answer'] == '' and context['criteria'] == ['循环中累加每个值']
    assert context['feedback'] == result.feedback and context['user_answer'] == result.user_answer


def test_diagnose_checks_authorization_and_requires_wrong_graded_attempt(auth_client, stored_result):
    foreign_owner = User.objects.create_user(username='foreign', email='foreign@example.net')
    foreign_exam = QuizExam.objects.create(user=foreign_owner, status='completed', total_questions=1)
    payload = {'exam_id': stored_result.exam_id, 'question_id': stored_result.question_id}
    with patch('ai_engine.service.AIEngine.call_provider') as provider:
        assert APIClient().post(URL, payload, format='json').status_code in (401, 403)
        assert auth_client.post(URL, {**payload, 'exam_id': foreign_exam.pk}, format='json').status_code == 404
        stored_result.is_correct = True
        stored_result.save(update_fields=['is_correct'])
        assert auth_client.post(URL, payload, format='json').status_code == 400
    provider.assert_not_called()
