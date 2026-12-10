import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from notes.models import Note
from quizzes.models import ExamQuestionResult, Question, QuizExam, UserQuestionStatus
from quizzes.services.misconception_mirror_state import capture_misconception, diagnosis_response
from users.models import CourseStudentStatus


pytestmark = pytest.mark.django_db

BUG = {'bug_id': 'catalog:fin_duration_convexity_sign', 'bug_name': '混淆票息与久期'}
RULE = '其余条件相同，票息越低，现金流的加权回收时间越长。'


@pytest.fixture(autouse=True)
def _quiz_member(user):
    return CourseStudentStatus.objects.create(user=user, is_course_student=True)


def _payload(*, rule=RULE):
    return {
        **BUG,
        'anti_pitfall_rule': rule,
        'rematch': {'question': '哪笔付款的加权回收时间更短？', 'options': [
            {'key': 'A', 'text': '分期付款', 'is_correct': True, 'feedback': '分期使一部分现金先到账。'},
            {'key': 'B', 'text': '到期付清', 'is_correct': False, 'feedback': '现金会在最后一天才到账。'},
        ]},
    }


def _wrong_result(user, question):
    return ExamQuestionResult.objects.create(
        exam=QuizExam.objects.create(user=user), question=question, user_answer='B', score=0, max_score=1,
        status='graded', is_correct=False, graded_at=timezone.now(),
        error_metadata={'misconception_diagnosis': {
            'catalog_match': True, 'misconception_code': 'fin_duration_convexity_sign',
            'misconception_name': BUG['bug_name'], 'evidence_level': 'suspected_choice',
        }},
    )


def _capture(user, result, **kwargs):
    return capture_misconception(user, f'exam:{result.pk}', _payload(**kwargs), exam_result=result)


def _resolve(client, **data):
    return client.post(reverse('misconception-resolve'), {**BUG, 'save_note': True, **data}, format='json')


def test_resolve_updates_insights_and_stores_one_canonical_private_note(auth_client, user):
    question = Question.objects.create(text='两张债券中谁的久期更长？', correct_answer='A')
    result = _wrong_result(user, question)
    status = UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)
    challenge = _capture(user, result)
    body = {'exam_id': result.exam_id, 'question_id': question.pk, 'anti_pitfall_rule': '客户端自填的口诀'}

    before = auth_client.get(reverse('wrong-questions-insights')).json()
    assert before['active_bugs'] == [BUG]
    assert len(before['misconception_breakdown']) == 1

    first = _resolve(auth_client, **body)
    assert first.status_code == 200
    assert first.json() == {
        'cleared': True, 'active_bugs': [], 'cleared_bugs': [BUG], 'note_saved': True, 'anti_pitfall_rule': RULE,
    }
    note = Note.objects.get(user=user)
    assert note.content == RULE
    assert note.title == f'防坑口诀 · {BUG["bug_name"]}'
    repeated = _resolve(auth_client, **body)
    assert repeated.json() == first.json()
    assert Note.objects.get(user=user).pk == note.pk
    challenge.refresh_from_db()
    assert challenge.resolved_at is not None
    assert challenge.saved_note_id == note.pk
    status.refresh_from_db()
    assert not status.is_mastered
    assert status.wrong_count == 1

    after = auth_client.get(reverse('wrong-questions-insights')).json()
    assert after['overview'] == before['overview']
    assert after['active_bugs'] == []
    assert after['cleared_bugs'] == [BUG]
    assert after['misconception_breakdown'] == []
    assert after['suspected_misconceptions'] == []


def test_text_only_resolve_checks_selected_option_and_can_save_note_on_later_retry(auth_client, user):
    challenge = capture_misconception(user, 'unlinked:question', _payload())
    wrong_option = _resolve(auth_client, challenge_id=challenge.pk, option_key='B')
    assert wrong_option.status_code == 400
    challenge.refresh_from_db()
    assert challenge.resolved_at is None
    assert not Note.objects.exists()

    cleared = _resolve(auth_client, challenge_id=challenge.pk, option_key='A', save_note=False)
    assert cleared.status_code == 200
    assert cleared.json()['cleared_bugs'] == [BUG]
    assert not cleared.json()['note_saved']
    assert not Note.objects.exists()

    saved = _resolve(auth_client)
    assert saved.status_code == 200
    assert saved.json()['note_saved']
    note = Note.objects.get(user=user)
    note.delete()
    repeated = _resolve(auth_client, challenge_id=challenge.pk)
    assert repeated.status_code == 200
    assert not repeated.json()['note_saved']
    assert not Note.objects.exists()


def test_clearing_one_occurrence_updates_shared_bug_and_a_later_wrong_answer_can_reopen(auth_client, user):
    first_result = _wrong_result(user, None)
    second_result = _wrong_result(user, None)
    first = _capture(user, first_result)
    older_uncaptured_result = _wrong_result(user, None)
    second = _capture(user, second_result, rule='另一个场景里的口诀')

    cleared = _resolve(auth_client, challenge_id=first.pk)
    assert cleared.json()['cleared_bugs'] == [BUG]
    second.refresh_from_db()
    assert diagnosis_response(second)['cleared']
    assert diagnosis_response(second)['anti_pitfall_rule'] == RULE
    older_uncaptured = _capture(user, older_uncaptured_result)
    assert diagnosis_response(older_uncaptured)['cleared']

    later = _capture(user, _wrong_result(user, None), rule='新的场景里的口诀')
    assert not diagnosis_response(later)['cleared']
    retry_first = _resolve(auth_client, challenge_id=first.pk)
    assert retry_first.json()['cleared']
    assert retry_first.json()['active_bugs'] == [BUG]
    assert retry_first.json()['cleared_bugs'] == []

    retry_later = _resolve(auth_client, challenge_id=later.pk)
    assert retry_later.json()['cleared_bugs'] == [BUG]
    assert retry_later.json()['anti_pitfall_rule'] == RULE
    assert Note.objects.get(user=user).content == RULE


def test_resolve_requires_login_and_can_only_clear_own_issued_challenge(auth_client, user, django_user_model):
    own = _capture(user, _wrong_result(user, None))
    other = django_user_model.objects.create_user(username='other', email='other@example.com')
    foreign = _capture(other, _wrong_result(other, None))
    assert _resolve(APIClient(), challenge_id=own.pk).status_code in (401, 403)
    assert _resolve(auth_client, challenge_id=foreign.pk).status_code == 404
    assert _resolve(auth_client, challenge_id=own.pk, exam_id=foreign.exam_result.exam_id).status_code == 404
    foreign.refresh_from_db()
    assert foreign.resolved_at is None
    assert not Note.objects.exists()
