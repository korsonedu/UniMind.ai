"""Regression & correctness tests for IRT MAP estimation, Memorix online gradients,
UnifiedMasteryEstimator (Memorix-KT), and MisconceptionDiagnoser.
"""
import numpy as np
import pytest

from quizzes.memorix.mastery import MasteryConfig, StudentMasteryState, UnifiedMasteryEstimator
from quizzes.memorix.optimizer import MemorixOptimizer, W_COST_SENS, W_WEIBULL_K
from quizzes.services.irt_estimator import IRTEstimator, ItemEstimate
from quizzes.services.misconception_diagnosis import MisconceptionDiagnoser, MisconceptionEntry


@pytest.mark.django_db
def test_field_update_preserves_other_parameters(monkeypatch):
    from quizzes.memorix import field
    from quizzes.models import MemorixFieldConfig
    from users.models import Institution
    monkeypatch.setattr(field, '_get_redis', lambda: None)
    institution = Institution.objects.create(name='测试', slug='field-update')
    config = MemorixFieldConfig.objects.create(institution=institution, beta_e=.01, beta_a=1, eta=.05)
    field.set_field_params(institution.pk, {'decay': .04})
    config.refresh_from_db()
    assert (config.decay, config.beta_e, config.beta_a, config.eta) == (.04, .01, 1, .05)


def test_replay_defers_same_exam_and_late_feedback():
    from quizzes.memorix.mastery import replay_attempts
    from unittest.mock import Mock

    model = Mock()
    sequence = [(1, (1,), 0, 10, 30), (2, (1,), 1, 15, 15), (3, (1,), 0, 15, 25),
                (4, (1,), 1, 20, 40), (5, (1,), 1, 35, 42)]
    assert [model.update_question.call_count for _ in replay_attempts(model, sequence)] == [0, 0, 0, 1, 3]


def test_irt_estimate_user_ability_distinguishes_hard_vs_easy_items():
    items = {
        1: ItemEstimate(1.5, -2.0, 0.1, 100),  # easy
        2: ItemEstimate(1.5, -1.5, 0.1, 100),  # easy
        3: ItemEstimate(1.5, 0.0, 0.1, 100),   # medium
        4: ItemEstimate(1.5, 0.5, 0.1, 100),   # medium
        5: ItemEstimate(1.5, 2.0, 0.1, 100),   # hard
        6: ItemEstimate(1.5, 2.5, 0.1, 100),   # hard
    }
    # Both students have identical 50% (2/4) accuracy, on an easier vs harder test form:
    easy_form_50pct = [
        {"question_id": 1, "is_correct": True},
        {"question_id": 2, "is_correct": True},
        {"question_id": 3, "is_correct": False},
        {"question_id": 4, "is_correct": False},
    ]
    hard_form_50pct = [
        {"question_id": 3, "is_correct": True},
        {"question_id": 4, "is_correct": True},
        {"question_id": 5, "is_correct": False},
        {"question_id": 6, "is_correct": False},
    ]
    all_correct = [{"question_id": i, "is_correct": True} for i in range(1, 5)]
    all_wrong = [{"question_id": i, "is_correct": False} for i in range(1, 5)]

    theta_easy_form = IRTEstimator.estimate_user_ability(easy_form_50pct, items)
    theta_hard_form = IRTEstimator.estimate_user_ability(hard_form_50pct, items)
    theta_all_ok = IRTEstimator.estimate_user_ability(all_correct, items)
    theta_all_bad = IRTEstimator.estimate_user_ability(all_wrong, items)

    # Previously both returned 0.0 (= 6*0.5 - 3), completely ignoring item difficulty b
    assert theta_hard_form > 0.3 > -0.3 > theta_easy_form
    assert theta_all_ok > theta_hard_form
    assert theta_all_bad < theta_easy_form
    assert -3.0 < theta_all_bad < 0.0 < theta_all_ok < 3.0


def test_memorix_optimizer_gradient_updates_stability_weights_and_uses_regret():
    opt = MemorixOptimizer()
    r_pred = opt.predict_retrievability(stability=2.5, elapsed_days=3.0)
    grad = opt._compute_gradient(
        grade=3, elapsed_days=3.0, stability=2.5, difficulty=5.0,
        retrievability_pred=r_pred, y=1.0,
    )
    nonzero = [i for i, v in enumerate(grad) if abs(v) > 1e-12]
    assert W_WEIBULL_K in nonzero
    # Must update stability/difficulty weights as well (previously only index 17 was nonzero)
    assert len(nonzero) >= 5

    # Higher review opportunity cost alpha should yield a shorter or equal/different regret-adjusted schedule
    opt_low_cost = MemorixOptimizer()
    opt_low_cost.weights[W_COST_SENS] = 0.01
    opt_high_cost = MemorixOptimizer()
    opt_high_cost.weights[W_COST_SENS] = 0.40
    t_low = opt_low_cost.schedule_next_review(stability=10.0, difficulty=5.0, target_retrievability=0.80)
    t_high = opt_high_cost.schedule_next_review(stability=10.0, difficulty=5.0, target_retrievability=0.80)
    assert t_low > 0 and t_high > 0
    assert t_high <= t_low


def test_unified_mastery_estimator_calibration_decay_and_graph_transfer():
    est = UnifiedMasteryEstimator.fit_priors(
        interactions=[
            ("q_easy", "kc_a", 1), ("q_easy", "kc_a", 1), ("q_easy", "kc_a", 1),
            ("q_hard", "kc_b", 0), ("q_hard", "kc_b", 0), ("q_hard", "kc_b", 0),
        ],
        kc_graph={"kc_a": [("kc_b", 0.9)], "kc_b": [("kc_a", 0.9)]},
    )
    st = StudentMasteryState()
    p_easy = est.predict(st, "kc_a", question_id="q_easy", ts_sec=0.0)
    p_hard = est.predict(st, "kc_b", question_id="q_hard", ts_sec=0.0)
    assert p_easy > p_hard

    # Success on kc_a raises prediction on both kc_a and graph-connected kc_b
    est.update(st, "kc_a", True, question_id="q_easy", ts_sec=0.0)
    p_b_after = est.predict(st, "kc_b", question_id="q_hard", ts_sec=10.0)
    assert p_b_after > p_hard

    # Temporal forgetting: 60 days later, positive kc_a mastery residual decays
    p_a_now = est.predict(st, "kc_a", question_id="q_easy", ts_sec=60.0)
    p_a_later = est.predict(st, "kc_a", question_id="q_easy", ts_sec=60 * 86400.0)
    assert p_a_now > p_a_later

    # Guided assistance does not inflate independent mastery
    st_guided = StudentMasteryState()
    est.update(st_guided, "kc_a", True, assistance="guided", ts_sec=0.0)
    assert st_guided.theta_global == 0.0 and st_guided.theta_kc["kc_a"] == 0.0
    assert isinstance(st.to_dict(), dict)


def test_misconception_diagnoser_bilingual_bm25_and_llm_rerank():
    catalog = [
        MisconceptionEntry("m1", "Adds numerators and denominators directly when adding fractions", "Math", "Fractions"),
        MisconceptionEntry("m2", "Forgets to flip inequality sign when multiplying by a negative number", "Math", "Algebra"),
        MisconceptionEntry("m3", "计算久期时把票息现金流当成终值直接相加，忽略折现因子", "Finance", "Duration"),
    ]
    diag = MisconceptionDiagnoser(catalog)
    en_hits = diag.retrieve("fraction addition 1/2 + 1/3 = 2/5 adding numerators and denominators", top_k=2)
    assert en_hits[0]["misconception_id"] == "m1"

    zh_hits = diag.retrieve("计算久期忘记折现直接把票息相加", top_k=2)
    assert zh_hits[0]["misconception_id"] == "m3"

    reranked = diag.diagnose_with_llm(
        question="Solve -2x > 6",
        correct_answer="x < -3",
        student_answer="x > -3",
        llm_call=lambda _p: '{"reasoning": "Did not flip inequality sign", "ranked_ids": ["m2"]}',
        top_k=2,
    )
    assert reranked["candidates"][0]["misconception_id"] == "m2"


def test_multimodal_vision_routing_and_image_validation():
    import base64
    import pytest
    from rest_framework.exceptions import ValidationError
    from ai_engine.config import FALLBACK_FAST, get_vision_model_for_task, messages_contain_images
    from ai_assistant.services.chat_images import chat_image_messages, prepare_chat_images

    text_msgs = [{"role": "user", "content": "解释久期"}]
    img_msgs = [{"role": "user", "content": [
        {"type": "text", "text": "帮我看看这道题"},
        {"type": "image_url", "image_url": {"url": "https://cdn.example.com/q1.png"}},
    ]}]
    assert not messages_contain_images(text_msgs)
    assert messages_contain_images(img_msgs)
    # Even for a pro-tier operation (e.g. quizzes.grade), vision routing must use vision-capable model (deepseek-v4-flash)
    v_cfg = get_vision_model_for_task("quizzes.grade")
    assert v_cfg["model"] == FALLBACK_FAST

    # Valid PNG magic bytes data URL + safe HTTPS URL
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode()
    sanitized = prepare_chat_images([f"data:image/png;base64,{png_b64}", "https://oss.example.com/p.jpg"])
    assert len(sanitized) == 2
    blocks = chat_image_messages(sanitized)
    assert len(blocks) == 2 and blocks[0]["type"] == "image_url"

    # Reject SSRF / non-HTTPS / spoofed bytes / >3 images
    with pytest.raises(ValidationError):
        prepare_chat_images(["http://127.0.0.1/secret.png"])
    with pytest.raises(ValidationError):
        prepare_chat_images(["https://127.0.0.1/internal.png"])
    with pytest.raises(ValidationError):
        prepare_chat_images(["data:image/png;base64," + base64.b64encode(b"not-a-png").decode()])
    with pytest.raises(ValidationError):
        prepare_chat_images(["https://a.com/1.png"] * 4)


@pytest.mark.django_db
def test_estimate_user_mastery_and_wrong_question_misconception_breakdown(user, settings):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    from django.utils import timezone
    from quizzes.memorix.service import estimate_user_mastery
    from quizzes.models import ExamQuestionResult, KnowledgePoint, Question, QuizExam, UserQuestionStatus
    from quizzes.services.wrong_question_insights import build_wrong_question_insights

    kp = KnowledgePoint.objects.create(name="债券久期与凸性", subject="金融431")
    q1 = Question.objects.create(knowledge_point=kp, text="当市场利率上升时，计算修正久期对债券价格的影响", correct_answer="A")
    q2 = Question.objects.create(knowledge_point=kp, text="计算零息债券的麦考利久期", correct_answer="B")
    exam = QuizExam.objects.create(user=user, status="graded", total_questions=2, graded_count=2)
    now = timezone.now()
    ExamQuestionResult.objects.create(
        exam=exam, question=q1, position=1, status="graded", is_correct=False,
        score=0, max_score=10, graded_at=now,
        feedback="混淆了麦考利久期与修正久期，且忽略利率上升时债券价格下跌的反向关系",
    )
    ExamQuestionResult.objects.create(
        exam=exam, question=q2, position=2, status="graded", is_correct=True,
        score=10, max_score=10, graded_at=now,
    )
    UserQuestionStatus.objects.create(user=user, question=q1, wrong_count=2, reps=2)

    mastery = estimate_user_mastery(user, [q1.id, q2.id], now=now)
    assert mastery["history_count"] == 2
    assert 0.0 < mastery["predictions"][q1.id] < 1.0
    assert 0.0 < mastery["predictions"][q2.id] < 1.0

    insights = build_wrong_question_insights(user, top_k=3)
    assert "misconception_breakdown" in insights
    assert len(insights["misconception_breakdown"]) >= 1
    assert insights["misconception_breakdown"][0]["misconception_id"] == "fin_duration_convexity_sign"


@pytest.mark.django_db
def test_mastery_uses_peer_attempts_and_submission_order(user, django_user_model, settings):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    from datetime import timedelta
    from django.utils import timezone
    from quizzes.memorix.service import estimate_user_mastery
    from quizzes.models import ExamQuestionResult, KnowledgePoint, Question, QuizExam

    peer = django_user_model.objects.create(username='mastery-peer')
    point = KnowledgePoint.objects.create(name='折现率')
    observed = Question.objects.create(knowledge_point=point, text='已作答题', difficulty_level='hard')
    cold = Question.objects.create(knowledge_point=point, text='冷启动题', difficulty_level='hard')
    now = timezone.now()

    def record(owner, question, submission, grading, correct):
        exam = QuizExam.objects.create(user=owner)
        QuizExam.objects.filter(pk=exam.pk).update(created_at=submission)
        ExamQuestionResult.objects.create(exam=exam, question=question, status='graded',
            graded_at=grading, is_correct=correct, score=int(correct), max_score=1)

    first = now - timedelta(days=3)
    second = now - timedelta(days=2)
    early_grade = now - timedelta(days=1)
    record(peer, observed, first, early_grade, False)
    first_prediction = estimate_user_mastery(user, [cold.pk], now=now)['predictions'][cold.pk]
    assert first_prediction < 0.55
    record(peer, observed, second, early_grade, True)
    assert estimate_user_mastery(user, [cold.pk], now=now)['predictions'][cold.pk] > first_prediction

    record(user, observed, first, now, False)
    record(user, cold, second, early_grade, True)
    before = estimate_user_mastery(user, [cold.pk], now=early_grade)
    after = estimate_user_mastery(user, [cold.pk], now=now)
    assert (before['history_count'], after['history_count']) == (1, 2)
    assert after['knowledge_mastery'][point.pk]['observed_at'] == second.timestamp()



def test_memorix_v3_weibull90_unbiased_gradient_and_rating_reconciliation():
    from quizzes.ai_workflow import _reconcile_memorix_rating
    from quizzes.memorix.optimizer import MEMORIX_DEFAULT_WEIGHTS

    # 1. Weibull-90 scale anchor: R(S) == 0.90 identically for any k
    for k in (0.5, 0.823, 1.0, 1.8):
        opt = MemorixOptimizer()
        opt.weights[W_WEIBULL_K] = k
        assert abs(opt.predict_retrievability(10.0, 10.0) - 0.90) < 1e-9

    # 2. Unbiased gradient: no sign-locked monotonic drift on calibrated reviews
    opt = MemorixOptimizer()
    rng = np.random.default_rng(2026)
    cards = [[2.4, 5.0] for _ in range(30)]
    g8_pos = g8_neg = 0
    for step in range(400):
        c = cards[step % len(cards)]
        el = float(rng.uniform(0.5, max(1.0, c[0] * 1.5)))
        r = opt.predict_retrievability(c[0], el)
        y = 1 if rng.random() < r else 0
        grade = 3 if y == 1 else 1
        grad = opt._compute_gradient(grade, el, c[0], c[1], r, float(y))
        if grad[8] > 1e-12:
            g8_pos += 1
        elif grad[8] < -1e-12:
            g8_neg += 1
        opt.update(grade, el, c[0], c[1], r)
        c[0], c[1] = opt.update_stability(grade, c[0], c[1], r)
        c[0] = min(c[0], 60.0)
    assert g8_pos > 0 and g8_neg > 0
    assert abs(opt.ema_weights[8] - MEMORIX_DEFAULT_WEIGHTS[8]) < 0.25

    # 3. Score <-> memorix_rating reconciliation rejects contradictory 0-score + rating=4
    assert _reconcile_memorix_rating(0.0, 4) == 1
    assert _reconcile_memorix_rating(0.59, 4) == 1
    assert _reconcile_memorix_rating(0.65, 4) == 2
    assert _reconcile_memorix_rating(0.85, 4) == 3
    assert _reconcile_memorix_rating(1.0, 4) == 4
    assert _reconcile_memorix_rating(1.0, 4, is_objective=True) == 3


def test_memorix_kt_v3_distinguishes_same_kc_items_and_time_gaps():
    est = UnifiedMasteryEstimator(
        kc_priors={"kc1": 0.70},
        question_priors={"A": 0.70, "B": 0.70},
    )
    # Student 1: fails A, passes B; Student 2: fails B, passes A -> predicting A must differ!
    s1, s2 = StudentMasteryState(), StudentMasteryState()
    est.update_question(s1, ("kc1",), False, question_id="A", ts_sec=1000.0)
    est.update_question(s1, ("kc1",), True, question_id="B", ts_sec=1000.0)
    est.update_question(s2, ("kc1",), False, question_id="B", ts_sec=1000.0)
    est.update_question(s2, ("kc1",), True, question_id="A", ts_sec=1000.0)
    p1_a = est.predict_question(s1, ("kc1",), question_id="A", ts_sec=2000.0)
    p2_a = est.predict_question(s2, ("kc1",), question_id="A", ts_sec=2000.0)
    assert p2_a > p1_a + 0.10

    # Time-aware momentum: dt==0 carries stronger local momentum than 14 days later
    s_time = StudentMasteryState()
    est.update_question(s_time, ("kc1",), False, question_id="A", ts_sec=1000.0)
    p_same_ts = est.predict_question(s_time, ("kc1",), question_id="B", ts_sec=1000.0)
    p_14d_later = est.predict_question(s_time, ("kc1",), question_id="B", ts_sec=1000.0 + 14 * 86400.0)
    assert p_14d_later > p_same_ts + 0.03


@pytest.mark.django_db
def test_memorix_service_matches_optimizer_transition_and_uses_ema(user):
    from datetime import timedelta
    from django.utils import timezone
    from quizzes.memorix.service import MemorixService
    from quizzes.models import KnowledgePoint, MemorixProfile, Question, UserQuestionStatus

    kp = KnowledgePoint.objects.create(name="CAPM", subject="金融431")
    q = Question.objects.create(knowledge_point=kp, text="CAPM 贝塔系数", correct_answer="A")
    status = UserQuestionStatus.objects.create(user=user, question=q)

    # First review
    status = MemorixService.update_status(user.id, status, rating=3)
    assert status.reps == 1
    assert status.next_review_at is not None

    # Simulate 3 days later and verify service matches optimizer.update_stability exactly
    prev_s, prev_d = status.stability, status.difficulty
    three_days_ago = timezone.now() - timedelta(days=3)
    UserQuestionStatus.objects.filter(pk=status.pk).update(last_review=three_days_ago)
    status.refresh_from_db()

    profile = MemorixProfile.objects.get(user=user)
    opt = MemorixOptimizer()
    expected_r = opt.predict_retrievability(prev_s, 3.0, use_ema=True)
    expected_s, expected_d = opt.update_stability(3, prev_s, prev_d, expected_r, use_ema=True)

    status = MemorixService.update_status(user.id, status, rating=3)
    assert abs(status.difficulty - expected_d) < 0.05
    assert abs(status.stability - expected_s) < 0.25
    profile.refresh_from_db()
    assert profile.total_reviews_used == 1


@pytest.mark.django_db
def test_memorix_snapshot_roundtrip_hotload_causal_guard_and_new_question_merge(user, settings, tmp_path):
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    from datetime import timedelta
    from django.utils import timezone
    from quizzes.memorix.service import estimate_user_mastery
    from quizzes.memorix.snapshot_trainer import clear_snapshot_cache, snapshot_path
    from quizzes.models import ExamQuestionResult, KnowledgePoint, Question, QuizExam

    settings.MEMORIX_SNAPSHOT_DIR = str(tmp_path)
    clear_snapshot_cache()

    kp = KnowledgePoint.objects.create(name="收益率曲线", subject="金融431")
    q1 = Question.objects.create(knowledge_point=kp, text="即期利率", correct_answer="A")
    q2 = Question.objects.create(knowledge_point=kp, text="远期利率", correct_answer="B")
    q_new = Question.objects.create(knowledge_point=kp, text="新增题", correct_answer="C", difficulty_level="hard")

    # Build a synthetic population model and persist as pickle-free .npz snapshot
    rng = np.random.default_rng(7)
    seqs = []
    for u_i in range(40):
        th = float(rng.normal(0, 1))
        seq = []
        for step in range(8):
            q = q1.id if step % 2 == 0 else q2.id
            p = 1.0 / (1.0 + np.exp(-(th + (0.6 if q == q1.id else -0.6))))
            seq.append((q, (kp.id,), int(rng.random() < p), float(1000 + step * 60)))
        seqs.append(seq)
    fitted = UnifiedMasteryEstimator.fit_population(
        seqs[:30], latent_dim=4, n_irt_iters=6, n_mirt_iters=4,
        fit_pair_transitions=False, readout_mode="linear", calibration_sequences=seqs[30:],
    )

    now = timezone.now()
    cutoff = now - timedelta(hours=1)
    from quizzes.services.assessment_policy import EVIDENCE_SCHEMA
    from quizzes.memorix.snapshot_trainer import load_institution_snapshot
    fitted.save_snapshot(snapshot_path(None), metadata={"scope_id": None, "trained_cutoff": cutoff.isoformat()})
    assert load_institution_snapshot(None, as_of=now) is None
    clear_snapshot_cache()
    snap_file = fitted.save_snapshot(
        snapshot_path(None),
        metadata={"evidence_schema": EVIDENCE_SCHEMA, "scope_id": None, "trained_cutoff": cutoff.isoformat(), "latent_dim": 4},
    )
    reloaded, meta = UnifiedMasteryEstimator.load_snapshot(snap_file)
    assert meta["latent_dim"] == 4
    s_a, s_b = StudentMasteryState(), StudentMasteryState()
    assert abs(
        fitted.update_question(s_a, (kp.id,), True, question_id=q1.id, ts_sec=100.0)
        - reloaded.update_question(s_b, (kp.id,), True, question_id=q1.id, ts_sec=100.0)
    ) < 1e-5
    assert abs(
        fitted.predict_question(s_a, (kp.id,), question_id=q2.id, ts_sec=160.0)
        - reloaded.predict_question(s_b, (kp.id,), question_id=q2.id, ts_sec=160.0)
    ) < 1e-5

    # Record one attempt for user and verify hot-load at now (after cutoff) + unseen q_new merge
    exam = QuizExam.objects.create(user=user, status="completed")
    QuizExam.objects.filter(pk=exam.pk).update(created_at=now - timedelta(minutes=10))
    ExamQuestionResult.objects.create(
        exam=exam, question=q1, position=1, status="graded",
        is_correct=True, score=10, max_score=10, graded_at=now - timedelta(minutes=5),
    )

    res_hot = estimate_user_mastery(user, [q1.id, q2.id, q_new.id], now=now)
    assert res_hot["model_source"] == "snapshot"
    assert set(res_hot["predictions"].keys()) == {q1.id, q2.id, q_new.id}
    assert all(0.0 < v < 1.0 for v in res_hot["predictions"].values())

    # Causal safety: querying BEFORE snapshot trained_cutoff must NOT use future snapshot
    res_past = estimate_user_mastery(user, [q1.id, q2.id], now=cutoff - timedelta(minutes=1))
    assert res_past["model_source"] == "online_fallback"
    clear_snapshot_cache()


