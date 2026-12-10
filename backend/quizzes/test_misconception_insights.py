from unittest.mock import Mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from ai_engine.service import AIEngine
from quizzes.models import (
    ExamQuestionResult,
    KnowledgePoint,
    MisconceptionCatalog,
    Question,
    QuestionDistractorDiagnosis,
    QuizExam,
    UserQuestionStatus,
)
from quizzes.services import misconception_diagnosis, wrong_question_insights
from quizzes.services.misconception_diagnosis import build_static_catalog_prefix
from quizzes.services.misconception_persistence import distractor_question_fingerprint
from users.models import CourseStudentStatus


pytestmark = pytest.mark.django_db
_MISSING_DIAGNOSIS = object()


@pytest.fixture(autouse=True)
def prohibit_live_diagnosis(monkeypatch):
    call = Mock(side_effect=AssertionError("Insights cannot call the AI engine."))
    monkeypatch.setattr(AIEngine, "call_ai", call)
    yield
    call.assert_not_called()


def _question(knowledge_point=None, *, text="比较选项中的规律", q_type="objective"):
    return Question.objects.create(
        text=text,
        knowledge_point=knowledge_point,
        q_type=q_type,
        options=["甲", "乙", "丙", "丁"] if q_type == "objective" else None,
        correct_answer="A" if q_type == "objective" else "答题步骤",
    )


def _wrong_result(user, question, *, diagnosis=_MISSING_DIAGNOSIS, user_answer="B", feedback="", status="graded"):
    return ExamQuestionResult.objects.create(
        exam=QuizExam.objects.create(user=user),
        question=question,
        user_answer=user_answer,
        score=0,
        max_score=10,
        feedback=feedback,
        status=status,
        is_correct=False,
        error_metadata={} if diagnosis is _MISSING_DIAGNOSIS else {"misconception_diagnosis": diagnosis},
    )


def _block_legacy(monkeypatch):
    legacy = Mock(side_effect=AssertionError("Persisted diagnoses do not need BM25."))
    monkeypatch.setattr(misconception_diagnosis, "get_default_diagnoser", legacy)
    return legacy


def test_insights_prefers_latest_graded_result_and_reads_status_and_open_diagnoses(user, monkeypatch):
    legacy = _block_legacy(monkeypatch)
    verified_question = _question(q_type="subjective")
    suspected_question = _question()
    open_question = _question(q_type="subjective")
    tutoring_question = _question()

    verified = {
        "catalog_match": True,
        "misconception_code": "distribution",
        "misconception_name": "去括号时遗漏负号",
        "subject": "通用数学",
        "topic": "代数展开与符号",
        "evidence_level": "verified_work",
        "error_operation": "去括号时漏乘 −1。",
        "first_error_quote": "−(x+1)=−x+1",
        "confidence": "high",
    }
    suspected = {
        **verified,
        "evidence_level": "suspected_choice",
        "distinguishing_probe": "请说说你是怎样去括号的？",
        "alternative_hypothesis": "可能抄漏了括号外的负号。",
        "confidence": "medium",
    }
    open_diagnosis = {
        "catalog_match": False,
        "misconception_code": "",
        "misconception_name": "",
        "evidence_level": "verified_work",
        "error_operation": "从两次测量的平均值中重复扣除了偏差。",
    }
    tutoring = {
        **verified,
        "evidence_level": "verified_tutoring",
    }
    older = {**verified, "misconception_code": "older", "error_operation": "旧诊断"}

    _wrong_result(user, verified_question, diagnosis=older)
    _wrong_result(user, verified_question, diagnosis=verified, feedback="负号算错")
    _wrong_result(user, verified_question, status="pending")
    _wrong_result(user, open_question, diagnosis=open_diagnosis)
    UserQuestionStatus.objects.create(
        user=user, question=verified_question, wrong_count=4, error_metadata={"misconception_diagnosis": older},
    )
    UserQuestionStatus.objects.create(
        user=user, question=suspected_question, wrong_count=3, error_metadata={"misconception_diagnosis": suspected},
    )
    UserQuestionStatus.objects.create(user=user, question=open_question, wrong_count=2)
    UserQuestionStatus.objects.create(
        user=user, question=tutoring_question, wrong_count=1, error_metadata={"misconception_diagnosis": tutoring},
    )

    with CaptureQueriesContext(connection) as queries:
        insights = wrong_question_insights.build_wrong_question_insights(user, top_k=1)

    assert len(queries) == 2
    assert insights["overview"] == {"wrong_questions": 4, "wrong_attempts": 10}
    assert insights["verified_misconceptions"] == [
        {**verified, "question_id": verified_question.pk, "wrong_attempts": 4},
        {**tutoring, "question_id": tutoring_question.pk, "wrong_attempts": 1},
    ]
    assert insights["suspected_misconceptions"] == [
        {**suspected, "question_id": suspected_question.pk, "wrong_attempts": 3},
    ]
    assert insights["open_misconceptions"] == [
        {**open_diagnosis, "question_id": open_question.pk, "wrong_attempts": 2},
    ]
    assert insights["misconception_breakdown"] == [
        {
            "misconception_id": "distribution",
            "name": "去括号时遗漏负号",
            "subject": "通用数学",
            "topic": "代数展开与符号",
            "error_operation": "去括号时漏乘 −1。",
            "question_ids": [verified_question.pk, suspected_question.pk, tutoring_question.pk],
            "wrong_attempts": 8,
            "question_count": 3,
        }
    ]
    assert insights["cause_breakdown"][0]["cause_key"] == "expression"
    assert insights["knowledge_point_breakdown"][0]["question_count"] == 4
    assert insights["recommended_drills"]
    legacy.assert_not_called()


@pytest.mark.usefixtures('seeded_misconception_catalog')
def test_insights_reads_current_catalog_cache_in_bulk(user, monkeypatch):
    legacy = _block_legacy(monkeypatch)
    kp = KnowledgePoint.objects.create(name="久期", subject="金融431")
    prefix = build_static_catalog_prefix(kp.subject)
    entry = next(entry for entry in prefix.entries if entry.misconception_id == "fin_duration_convexity_sign")
    questions = [_question(kp), _question(kp)]
    for question, diagnosis in zip(questions, (_MISSING_DIAGNOSIS, None)):
        _wrong_result(user, question, user_answer=" b ", diagnosis=diagnosis)
        UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)
        QuestionDistractorDiagnosis.objects.create(
            question=question,
            option_key="B",
            catalog_fingerprint=prefix.catalog_sha256,
            question_fingerprint=distractor_question_fingerprint(question),
            misconception_code=entry.misconception_id,
            misconception_name=entry.name,
            subject=entry.subject,
            topic=entry.topic,
            ranked_codes=[entry.misconception_id],
            catalog_match=True,
            distinguishing_probe="利率上升时，这只债券价格往哪个方向变动？",
            alternative_hypothesis="学生可能选错了利率的方向。",
            confidence="medium",
        )

    with CaptureQueriesContext(connection) as queries:
        insights = wrong_question_insights.build_wrong_question_insights(user)

    suspected = insights["suspected_misconceptions"]
    assert [item["question_id"] for item in suspected] == [question.pk for question in questions]
    assert all(item["confidence"] == "medium" and item["distinguishing_probe"] for item in suspected)
    breakdown = insights["misconception_breakdown"][0]
    assert breakdown["question_count"] == 2
    assert breakdown["evidence_level"] == "suspected_choice"
    assert breakdown["distinguishing_probe"] == suspected[0]["distinguishing_probe"]
    assert breakdown["confidence"] == "medium"
    assert sum("quizzes_misconceptioncatalog" in query["sql"] for query in queries) == 1
    assert sum("quizzes_questiondistractordiagnosis" in query["sql"] for query in queries) == 1
    legacy.assert_not_called()


@pytest.mark.parametrize("q_type", ["objective", "subjective"])
def test_insights_get_immediately_after_grading_does_not_use_legacy_or_stale_status(
    user, auth_client, monkeypatch, q_type,
):
    legacy = _block_legacy(monkeypatch)
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    question = _question(q_type=q_type)
    stale = {
        "catalog_match": True, "misconception_code": "stale",
        "evidence_level": "suspected_choice", "error_operation": "上一次的错因",
    }
    _wrong_result(user, question, diagnosis=stale)
    _wrong_result(user, question, diagnosis=None, feedback="公式计算有误")
    UserQuestionStatus.objects.create(
        user=user, question=question, wrong_count=2, error_metadata={"misconception_diagnosis": stale},
    )

    response = auth_client.get(reverse("wrong-questions-insights"))

    assert response.status_code == 200
    insights = response.json()
    assert insights["overview"] == {"wrong_questions": 1, "wrong_attempts": 2}
    assert insights["cause_breakdown"][0]["cause_key"] == "calculation"
    assert insights["misconception_breakdown"] == []
    assert insights["verified_misconceptions"] == []
    assert insights["suspected_misconceptions"] == []
    assert insights["open_misconceptions"] == []
    legacy.assert_not_called()


def test_insights_rejects_cached_code_after_rename_with_identical_prefix(user, monkeypatch):
    legacy = _block_legacy(monkeypatch)
    catalog_row = MisconceptionCatalog.objects.create(
        code="old_code", name="先乘后加的顺序颠倒", subject="自定义科目", topic="运算顺序",
    )
    kp = KnowledgePoint.objects.create(name="运算顺序", subject=catalog_row.subject)
    question = _question(kp)
    _wrong_result(user, question, diagnosis=None)
    UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)
    old_prefix = build_static_catalog_prefix(kp.subject)
    QuestionDistractorDiagnosis.objects.create(
        question=question,
        option_key="B",
        catalog_fingerprint=old_prefix.catalog_sha256,
        question_fingerprint=distractor_question_fingerprint(question),
        misconception_code=catalog_row.code,
        misconception_name=catalog_row.name,
        subject=catalog_row.subject,
        topic=catalog_row.topic,
        ranked_codes=[catalog_row.code],
        catalog_match=True,
    )
    catalog_row.code = "new_code"
    catalog_row.save(update_fields=["code"])
    assert build_static_catalog_prefix(kp.subject).catalog_text == old_prefix.catalog_text

    insights = wrong_question_insights.build_wrong_question_insights(user)

    assert insights["misconception_breakdown"] == []
    assert insights["suspected_misconceptions"] == []
    legacy.assert_not_called()


def test_insights_falls_back_to_subject_scoped_bm25_and_ignores_stale_cache(user):
    kp = KnowledgePoint.objects.create(name="符号", subject="高中数学")
    question = _question(kp, text="CAPM 系统性风险与市场风险溢价，使用贝塔系数。去括号漏改负号。")
    _wrong_result(user, question)
    UserQuestionStatus.objects.create(user=user, question=question, wrong_count=2)
    QuestionDistractorDiagnosis.objects.create(
        question=question,
        option_key="B",
        catalog_fingerprint=build_static_catalog_prefix(kp.subject).catalog_sha256,
        question_fingerprint="stale",
        misconception_code="stale",
        misconception_name="题目编辑前的诊断",
        catalog_match=True,
    )

    insights = wrong_question_insights.build_wrong_question_insights(user)

    assert insights["misconception_breakdown"] == [
        {
            "misconception_id": "gen_sign_distribution",
            "name": "去括号或移项时漏改负号，或展开(a+b)^2时遗漏交叉项2ab",
            "subject": "通用数学",
            "topic": "代数展开与符号",
            "question_ids": [question.pk],
            "wrong_attempts": 2,
            "question_count": 1,
        }
    ]
    assert insights["verified_misconceptions"] == []
    assert insights["suspected_misconceptions"] == []
    assert insights["open_misconceptions"] == []


def test_insights_returns_empty_diagnostic_lists_without_wrong_questions(user, monkeypatch):
    legacy = _block_legacy(monkeypatch)

    insights = wrong_question_insights.build_wrong_question_insights(user)

    assert insights == {
        "overview": {"wrong_questions": 0, "wrong_attempts": 0},
        "cause_breakdown": [],
        "misconception_breakdown": [],
        "verified_misconceptions": [],
        "suspected_misconceptions": [],
        "open_misconceptions": [],
        "knowledge_point_breakdown": [],
        "recommended_drills": [],
    }
    legacy.assert_not_called()
