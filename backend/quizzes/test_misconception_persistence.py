import json
from unittest.mock import Mock

import pytest

from quizzes.models import (
    ExamQuestionResult,
    KnowledgePoint,
    MisconceptionCatalog,
    Question,
    QuestionDistractorDiagnosis,
    QuizExam,
    UserQuestionStatus,
)
from quizzes.services.misconception_diagnosis import (
    batch_precompute_distractor_diagnoses,
    diagnose_exam_result_and_persist,
    diagnose_single_error,
    get_or_compute_distractor_diagnosis,
)
from quizzes.services.misconception_persistence import (
    get_cached_distractor_diagnosis,
    get_cached_exam_result_distractor_diagnosis,
)
from quizzes.services.practice_results import question_snapshot


pytestmark = pytest.mark.django_db


@pytest.fixture
def llm():
    return Mock(return_value=json.dumps({
        'ranked_indices': [1], 'catalog_match': True, 'confidence': 'medium',
        'error_derivation': '把第零期现金流折现了一次', 'error_operation': '对期初现金流重复折现',
        'alternative_hypothesis': '输入期数时多算了一期', 'distinguishing_probe': '第零期现金流应折现几次？',
        'first_error_quote': '−100 ÷ 1.1',
    }))


@pytest.fixture
def finance_question():
    point = KnowledgePoint.objects.create(name='现金流折现', subject='金融431')
    return Question.objects.create(
        knowledge_point=point, q_type='objective', text='第零期现金流的现值是多少？',
        options=['−100 元', '−90.91 元', '−110 元'], correct_answer='A',
    )


def make_result(user, question, *, answer='b', correct=False, status='graded'):
    return ExamQuestionResult.objects.create(
        exam=QuizExam.objects.create(user=user), question=question,
        user_answer=answer, score=10 if correct else 0, max_score=10,
        feedback='请按期间计算', analysis='期初现金流发生在 t = 0',
        status=status, is_correct=correct, question_snapshot=question_snapshot(question),
        error_metadata={
            'reasoning': '评分原因', 'suggested_focus': '核对现金流发生时点', 'misconception_diagnosis': None,
        },
    )


def test_distractor_cache_normalizes_options_and_reuses_only_current_content(finance_question, llm):
    first = get_or_compute_distractor_diagnosis(finance_question, ' b. −90.91 元 ', llm_call=llm)
    row = QuestionDistractorDiagnosis.objects.get(question=finance_question, option_key='B')
    assert row.catalog_fingerprint == first['catalog_fingerprint']
    assert row.catalog_match is True
    assert row.evidence_level == first['evidence_level'] == 'suspected_choice'
    assert first['distinguishing_probe'] == '第零期现金流应折现几次？'
    assert 'Student\'s selected wrong option: B' in llm.call_args.args[0][1]['content']
    assert get_or_compute_distractor_diagnosis(finance_question, '−90.91 元', llm_call=llm) == first
    assert get_cached_distractor_diagnosis(finance_question, 'B') == first
    assert llm.call_count == 1
    for invalid_key in ('', 'A', 'D', 'other'):
        assert get_cached_distractor_diagnosis(finance_question, invalid_key) is None
        with pytest.raises(ValueError, match='incorrect option'):
            get_or_compute_distractor_diagnosis(finance_question, invalid_key, llm_call=llm)
    assert llm.call_count == 1

    finance_question.text = '第零期现金流按上述条件折现后的现值是多少？'
    finance_question.save(update_fields=['text'])
    assert get_cached_distractor_diagnosis(finance_question, 'B') is None
    get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)
    updated = QuestionDistractorDiagnosis.objects.get(pk=row.pk)
    assert updated.question_fingerprint != row.question_fingerprint
    assert get_cached_distractor_diagnosis(finance_question, 'B') is not None
    assert llm.call_count == 2

    get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm, force_refresh=True)
    assert QuestionDistractorDiagnosis.objects.count() == 1
    assert llm.call_count == 3


@pytest.mark.usefixtures('seeded_misconception_catalog')
def test_catalog_change_creates_a_new_version_of_cached_diagnosis(finance_question, llm):
    first = get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)
    entry = MisconceptionCatalog.objects.filter(subject='金融431').first()
    entry.name += '（已校订）'
    entry.save(update_fields=['name'])

    second = get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)

    assert first['catalog_fingerprint'] != second['catalog_fingerprint']
    assert llm.call_count == 2
    assert QuestionDistractorDiagnosis.objects.filter(question=finance_question, option_key='B').count() == 2


def test_large_catalog_preserves_top_25_indices_and_caches_top_10_codes(finance_question, llm):
    MisconceptionCatalog.objects.bulk_create([
        MisconceptionCatalog(subject='金融431', code=f'test_{i:02}', name=f'测试错因 {i}')
        for i in range(26)
    ])
    prediction = json.loads(llm.return_value)
    prediction['ranked_indices'] = [1, 1, 1000, *range(2, 27)]
    llm.return_value = json.dumps(prediction)

    direct = diagnose_single_error(question=finance_question.text, subject='金融431', options=finance_question.options,
                                   correct_answer='A', student_answer='B', llm_call=llm)
    cached = get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)
    assert direct['ranked_indices'] == list(range(1, 26))
    assert len(direct['ranked_codes']) == 25
    assert cached['ranked_codes'] == direct['ranked_codes'][:10]
    assert QuestionDistractorDiagnosis.objects.get(question=finance_question).ranked_codes == cached['ranked_codes']


@pytest.mark.usefixtures('seeded_misconception_catalog')
def test_catalog_code_change_invalidates_cached_ranked_codes_without_changing_prefix(finance_question, llm):
    first = get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)
    entry = MisconceptionCatalog.objects.get(code=first['misconception_code'])
    entry.code += '_updated'
    entry.save(update_fields=['code'])

    assert get_cached_distractor_diagnosis(finance_question, 'B') is None
    second = get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)
    assert second['catalog_fingerprint'] == first['catalog_fingerprint']
    assert second['misconception_code'] == entry.code
    assert llm.call_count == 2
    assert QuestionDistractorDiagnosis.objects.filter(question=finance_question, option_key='B').count() == 1


def test_concurrent_miss_keeps_first_persisted_diagnosis(finance_question, llm):
    def finish_second_call_while_first_is_waiting(messages):
        get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)
        return llm.return_value.replace('medium', 'low')

    diagnosis = get_or_compute_distractor_diagnosis(
        finance_question, 'B', llm_call=finish_second_call_while_first_is_waiting,
    )

    assert diagnosis['confidence'] == 'medium'
    assert get_cached_distractor_diagnosis(finance_question, 'B') == diagnosis
    assert QuestionDistractorDiagnosis.objects.count() == 1


def test_async_persistence_merges_result_and_status_and_is_idempotent(user, finance_question, llm):
    result = make_result(user, finance_question)
    status = UserQuestionStatus.objects.create(
        user=user, question=finance_question, wrong_count=1,
        error_metadata={'reasoning': '上次评分原因', 'suggested_focus': '折现指数'},
    )

    diagnosis = diagnose_exam_result_and_persist(result.pk, llm_call=llm)
    result.refresh_from_db()
    status.refresh_from_db()

    assert get_cached_distractor_diagnosis(finance_question, 'B') == diagnosis
    assert result.error_metadata == {
        'reasoning': '评分原因', 'suggested_focus': '核对现金流发生时点', 'misconception_diagnosis': diagnosis,
    }
    assert status.error_metadata == {
        'reasoning': '上次评分原因', 'suggested_focus': '折现指数', 'misconception_diagnosis': diagnosis,
    }
    assert diagnose_exam_result_and_persist(result.pk, llm_call=llm) == diagnosis
    assert llm.call_count == 1
    second = make_result(user, finance_question, answer='−90.91 元')
    assert diagnose_exam_result_and_persist(second.pk, llm_call=llm) == diagnosis
    assert llm.call_count == 1


def test_subjective_diagnosis_persists_the_submitted_quote_and_preserves_newer_status(user, finance_question, llm):
    question = Question.objects.create(
        knowledge_point=finance_question.knowledge_point, q_type='subjective', subjective_type='calculate',
        text='计算第零期现金流现值，并简述步骤。', correct_answer='−100',
    )
    first = make_result(user, question, answer='−100 ÷ 1.1 = −90.91')
    newer = make_result(user, question, answer='−110', correct=False)
    llm.side_effect = [llm.return_value, llm.return_value.replace('medium', 'low')]

    newest_diagnosis = diagnose_exam_result_and_persist(newer.pk, llm_call=llm)
    old_diagnosis = diagnose_exam_result_and_persist(first.pk, llm_call=llm)

    assert old_diagnosis['evidence_level'] == 'verified_work'
    assert old_diagnosis['first_error_quote'] == '−100 ÷ 1.1'
    prompt = llm.call_args.args[0][1]['content']
    assert 'Student work: −100 ÷ 1.1 = −90.91' in prompt
    assert 'Grading feedback: 请按期间计算' in prompt
    assert 'Grading analysis: 期初现金流发生在 t = 0' in prompt
    first.refresh_from_db()
    assert first.error_metadata['misconception_diagnosis'] == old_diagnosis
    status = UserQuestionStatus.objects.get(user=user, question=question)
    assert status.error_metadata['misconception_diagnosis'] == newest_diagnosis
    assert QuestionDistractorDiagnosis.objects.count() == 0


def test_worker_uses_snapshot_and_keeps_edited_question_cache_independent(user, finance_question, llm):
    result = make_result(user, finance_question)
    old_text = finance_question.text
    finance_question.text = '第一期现金流的现值是多少？'
    finance_question.knowledge_point = KnowledgePoint.objects.create(name='指数运算', subject='高中数学')
    finance_question.save(update_fields=['text', 'knowledge_point'])
    get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)

    assert get_cached_exam_result_distractor_diagnosis(result, finance_question) is None
    diagnosis = diagnose_exam_result_and_persist(result.pk, llm_call=llm)

    assert diagnosis['evidence_level'] == 'suspected_choice'
    prompt = llm.call_args.args[0][1]['content']
    assert old_text in prompt
    assert finance_question.text not in prompt
    assert 'Subject: 金融431' in prompt
    assert llm.call_count == 2
    assert QuestionDistractorDiagnosis.objects.filter(question=finance_question).count() == 1


def test_result_reuses_subject_at_grading_after_knowledge_point_reclassification(user, finance_question, llm):
    result = make_result(user, finance_question)
    result.error_metadata['misconception_subject'] = '金融431'
    result.save(update_fields=['error_metadata'])
    point = finance_question.knowledge_point
    point.subject = '高中数学'
    point.save(update_fields=['subject'])
    get_or_compute_distractor_diagnosis(finance_question, 'B', llm_call=llm)

    assert get_cached_exam_result_distractor_diagnosis(result, finance_question) is None
    diagnosis = diagnose_exam_result_and_persist(result.pk, llm_call=llm)

    assert diagnosis['subject'] == '金融431'
    assert 'Subject: 金融431' in llm.call_args.args[0][1]['content']
    assert llm.call_count == 2
    assert QuestionDistractorDiagnosis.objects.filter(question=finance_question).count() == 1


def test_non_wrong_or_ungraded_results_skip_diagnosis(user, finance_question, llm):
    pending = make_result(user, finance_question, status='pending')
    failed = make_result(user, finance_question, status='failed')
    correct = make_result(user, finance_question, answer='A', correct=True)
    blank = make_result(user, finance_question, answer='')

    for result in (pending, failed, correct, blank):
        assert diagnose_exam_result_and_persist(result.pk, llm_call=llm) is None
        result.refresh_from_db()
        assert result.error_metadata['misconception_diagnosis'] is None
    llm.assert_not_called()


def test_batch_groups_same_scoped_prefix_and_diagnoses_one_distractor_per_call(finance_question, llm):
    math_point = KnowledgePoint.objects.create(name='四则运算', subject='高中数学')
    math = Question.objects.create(knowledge_point=math_point, text='计算 1 + 2 × 3',
                                   options=['7', '9', '5'], correct_answer='A')
    finance_two = Question.objects.create(
        knowledge_point=finance_question.knowledge_point, text='现金流发生在哪个期间？',
        options=['t = 0', 't = 1'], correct_answer='B',
    )
    queryset = Question.objects.filter(pk__in=[finance_question.pk, math.pk, finance_two.pk]).order_by('pk')[:3]

    assert batch_precompute_distractor_diagnoses(queryset, llm_call=llm) == {
        'questions': 3, 'cache_hits': 0, 'computed': 5,
    }
    inputs = [call.args[0] for call in llm.call_args_list]
    prefixes = [messages[0]['content'] for messages in inputs]
    assert prefixes[0] == prefixes[1] == prefixes[2]
    assert prefixes[3] == prefixes[4] != prefixes[0]
    assert [messages[1]['content'].count("Student's selected wrong option:") for messages in inputs] == [1] * 5
    assert set(QuestionDistractorDiagnosis.objects.filter(question=finance_question).values_list('option_key', flat=True)) == {'B', 'C'}
    assert batch_precompute_distractor_diagnoses([math.pk, finance_two.pk, finance_question.pk], llm_call=llm) == {
        'questions': 3, 'cache_hits': 5, 'computed': 0,
    }
    assert llm.call_count == 5
