from dataclasses import replace
import json
import math

import pytest

from quizzes.memorix.mastery import ASSISTANCE_WEIGHTS, MasteryConfig, StudentMasteryState, UnifiedMasteryEstimator


DAY = 86400.0


def test_hierarchical_priors_shrink_to_distinct_parent_kcs_and_survive_reconstruction():
    training = [(None, "hard", 0)] * 20 + [(None, "easy", 1)] * 20
    training += [("rare", "hard", 1), ("shared", "hard", 1), ("shared", "hard", 1), ("shared", "easy", 0)]
    config = MasteryConfig()
    model = UnifiedMasteryEstimator.fit_priors(iter(training), config=config)
    population = 23 / 44
    strength = config.prior_strength
    hard = (3 + strength * population) / (23 + strength)
    easy = (20 + strength * population) / (21 + strength)
    rare = (1 + strength * hard) / (1 + strength)
    shared = (2 + strength * (hard + easy) / 2) / (3 + strength)

    state = StudentMasteryState()
    assert model.config.global_prior == pytest.approx(population)
    assert config.global_prior == MasteryConfig().global_prior
    assert model.predict(state, "hard", question_id="rare") == pytest.approx(rare)
    assert rare < population
    assert model.predict(state, "easy", question_id="shared") == pytest.approx(shared)
    assert model.predict(state, "hard", question_id="shared") == pytest.approx(shared)
    assert model.predict(state, "hard", question_id="unseen") == pytest.approx(hard)
    assert model.predict(state, "unseen") == pytest.approx(population)

    reconstructed = UnifiedMasteryEstimator(
        config=model.config,
        kc_priors={key: 1 / (1 + math.exp(-(bias + model.g_logit))) for key, bias in model.kc_bias.items()},
        question_priors={key: 1 / (1 + math.exp(-(bias + model.g_logit))) for key, bias in model.question_bias.items()},
    )
    assert reconstructed.predict(state, "hard", question_id="rare") == pytest.approx(rare)
    assert reconstructed.predict(state, "easy", question_id="shared") == pytest.approx(shared)


@pytest.mark.parametrize("correct", [True, False])
def test_recent_momentum_depends_on_surprise_and_elapsed_time(correct):
    config = MasteryConfig(lr_global=0)
    model = UnifiedMasteryEstimator(config, question_priors={"hard": 0.15, "easy": 0.85})
    hard_state, easy_state = StudentMasteryState(), StudentMasteryState()
    assert model.update(hard_state, "kc", correct, question_id="hard", ts_sec=0) == pytest.approx(0.15)
    assert model.update(easy_state, "kc", correct, question_id="easy", ts_sec=0) == pytest.approx(0.85)
    surprised, expected = (hard_state, easy_state) if correct else (easy_state, hard_state)
    assert abs(surprised.theta_recent) > abs(expected.theta_recent) > 0

    def recent_logit(timestamp):
        probability = model.predict(surprised, "unseen", ts_sec=timestamp)
        return math.log(probability / (1 - probability)) - model.g_logit

    before = surprised.to_dict()
    assert recent_logit(3600 * config.recent_half_life_hours) == pytest.approx(recent_logit(0) / 2)
    assert recent_logit(7 * DAY) == pytest.approx(0)
    assert surprised.to_dict() == before
    fresh = StudentMasteryState()
    model.update(fresh, "new", True, ts_sec=7 * DAY)
    model.update(surprised, "new", True, ts_sec=7 * DAY)
    assert surprised.theta_recent == pytest.approx(fresh.theta_recent)
    assert surprised.last_ts_sec == 7 * DAY


def test_adaptive_steps_shrink_to_a_nonzero_floor():
    config = MasteryConfig(w_global=0, w_recent=0, w_kc=0, w_log_wins=0, w_log_fails=0)
    model = UnifiedMasteryEstimator(config)
    fresh = StudentMasteryState()
    practiced = StudentMasteryState(total_attempts=10, kc_wins={"kc": 10})
    veteran = StudentMasteryState(total_attempts=10**6, kc_fails={"kc": 10**6})
    for state in (fresh, practiced, veteran):
        model.update(state, "kc", True)

    assert fresh.theta_global > practiced.theta_global > veteran.theta_global > 0
    assert fresh.theta_kc["kc"] > practiced.theta_kc["kc"] > veteran.theta_kc["kc"] > 0
    assert veteran.theta_global == pytest.approx(fresh.theta_global * config.lr_floor_fraction)
    assert veteran.theta_kc["kc"] == pytest.approx(fresh.theta_kc["kc"] * config.lr_floor_fraction)


def test_practice_opportunity_updates_kc_without_changing_diagnostic_residual():
    config = MasteryConfig(global_prior=0.5)
    model = UnifiedMasteryEstimator(config)
    succeeded, missed = StudentMasteryState(), StudentMasteryState()
    assert model.update(succeeded, "kc", True) == 0.5
    assert model.update(missed, "kc", False) == 0.5
    assert succeeded.theta_global == pytest.approx(-missed.theta_global)
    assert succeeded.theta_recent == pytest.approx(-missed.theta_recent)
    assert succeeded.theta_kc["kc"] == pytest.approx(config.lr_kc * 0.75)
    assert missed.theta_kc["kc"] == pytest.approx(config.lr_kc * -0.25)


def test_retrievals_increase_stability_independently_of_mastery_level():
    model = UnifiedMasteryEstimator(MasteryConfig(w_log_wins=0, w_log_fails=0))
    once = StudentMasteryState(theta_kc={"kc": 1.0}, kc_wins={"kc": 1.0}, last_kc_ts_sec={"kc": 0.0})
    consolidated = replace(once, kc_wins={"kc": 12.0})
    now = model.predict(once, "kc", ts_sec=0)
    assert model.predict(consolidated, "kc", ts_sec=0) == now
    assert model.predict(once, "kc", ts_sec=30 * DAY) < model.predict(consolidated, "kc", ts_sec=30 * DAY) < now


@pytest.mark.parametrize("correct", [True, False])
def test_recent_practice_reweights_equal_cumulative_history(correct):
    config = MasteryConfig(lr_global=0, lr_kc=0, w_recent=0)
    model = UnifiedMasteryEstimator(config)
    recent, old = StudentMasteryState(), StudentMasteryState()
    model.update(recent, "kc", correct, ts_sec=20 * DAY)
    model.update(old, "kc", correct, ts_sec=0)
    recent_score = model.predict(recent, "kc", ts_sec=20 * DAY)
    old_score = model.predict(old, "kc", ts_sec=20 * DAY)
    direction = 1 if correct else -1
    late_delta = model.predict(recent, "kc", ts_sec=100 * DAY) - model.predict(old, "kc", ts_sec=100 * DAY)
    assert 0 < late_delta * direction < (recent_score - old_score) * direction
    assert model.predict(recent, "kc", ts_sec=500 * DAY) == pytest.approx(model.predict(old, "kc", ts_sec=500 * DAY))


@pytest.mark.parametrize("correct", [True, False])
def test_question_memory_is_specific_and_fades_on_the_next_repeat(correct):
    config = MasteryConfig(lr_global=0, lr_kc=0, w_recent=0)
    model = UnifiedMasteryEstimator(config)
    state = StudentMasteryState()
    model.update(state, "kc", correct, question_id="seen", ts_sec=0)
    seen = model.predict(state, "kc", question_id="seen", ts_sec=0)
    unseen = model.predict(state, "kc", question_id="new", ts_sec=0)
    assert (seen - unseen) * (1 if correct else -1) > 0
    assert model.predict(state, "kc", question_id="seen", ts_sec=100 * DAY) == pytest.approx(
        model.predict(state, "kc", question_id="new", ts_sec=100 * DAY)
    )


def test_assistance_weights_and_secondary_steps_preserve_independent_evidence():
    assert ASSISTANCE_WEIGHTS == {"independent": 1.0, "hint": 0.35, "guided": 0.0, "unknown": 0.0}
    model = UnifiedMasteryEstimator(kc_graph={"kc": [("neighbor", 1.0)]})
    state = StudentMasteryState()
    model.update(state, "kc", True, question_id=12, ts_sec=0, assistance="hint")
    before = json.loads(json.dumps(state.to_dict(), allow_nan=False))
    assert before["total_attempts"] == before["kc_wins"]["kc"] == 0.35
    assert before["last_ts_sec"] == 0
    assert before["question_memory"]["kc"]["12"][1] == 0
    for assistance in ("guided", "unknown"):
        for correct in (True, False):
            score = model.predict(state, "kc", question_id=12, ts_sec=DAY)
            assert model.update(state, "kc", correct, question_id=12, ts_sec=DAY, assistance=assistance) == score
            assert state.to_dict() == before

    model.update(state, "second", False, question_id=12, ts_sec=0, primary_step=False)
    assert state.total_attempts == 0.35
    assert state.kc_fails["second"] == 1.0
    assert state.theta_recent == pytest.approx(before["theta_recent"], abs=1e-6)
    assert state.theta_global == pytest.approx(before["theta_global"], abs=1e-6)


def test_large_graph_retains_only_its_strongest_normalized_neighbors():
    model = UnifiedMasteryEstimator(kc_graph={"kc": [(index, float(index)) for index in range(1, 101)]})
    edges = model.kc_graph["kc"]
    assert len(edges) == 64
    assert {neighbor for neighbor, _ in edges} == set(range(37, 101))
    assert sum(weight for _, weight in edges) == pytest.approx(1.0)
    state = StudentMasteryState()
    model.update(state, "kc", True)
    assert set(state.theta_kc) == {"kc", *range(37, 101)}


def test_question_credit_is_order_invariant_with_overlapping_graph_edges():
    config = MasteryConfig(global_prior=0.5)
    model = UnifiedMasteryEstimator(
        config,
        kc_priors={"a": 0.4, "b": 0.6},
        kc_graph={"a": [("b", 1), ("neighbor", 1)], "b": [("a", 1), ("neighbor", 2)]},
    )
    states = [StudentMasteryState(theta_kc={"a": 0.35, "b": -0.2, "neighbor": 3.99}) for _ in range(2)]
    weights = {"a": 1, "b": 3}
    p = model.predict_question(states[0], ["a", "b"], question_id="q", ts_sec=0, kc_weights=weights)
    for state, kcs in zip(states, (["a", "b"], ["b", "a"])):
        before = state.to_dict()
        assert model.predict_question(state, kcs, question_id="q", ts_sec=0, kc_weights=weights) == p
        assert state.to_dict() == before
        assert model.update_question(
            state, kcs, True, question_id="q", ts_sec=0, assistance="hint", kc_weights=weights,
        ) == p
    assert states[0] == states[1]
    state = states[0]
    residual = 0.35 * (1 - p)
    assert state.total_attempts == state.question_attempts["q"] == 0.35
    assert state.last_ts_sec == 0
    assert state.theta_global == pytest.approx(config.lr_global * residual)
    assert state.theta_question["q"] == pytest.approx(residual)
    assert state.kc_wins == pytest.approx({"a": 0.35 / 4, "b": 0.35 * 3 / 4})
    assert json.loads(json.dumps(state.to_dict(), allow_nan=False))["question_memory"]["a"]["q"] == [
        round(residual, 6), 0,
    ]


def test_single_kc_and_duplicate_labels_use_identical_state_updates():
    model = UnifiedMasteryEstimator(question_discriminations={"q": 1.5}, kc_graph={"a": [("b", 1)]})
    states = [StudentMasteryState() for _ in range(3)]
    for ts_sec, label in ((0, True), (3600, False), (None, True), (DAY, True)):
        options = {"question_id": "q", "ts_sec": ts_sec}
        score = model.predict(states[0], "a", **options)
        assert model.update(states[0], "a", label, **options) == score
        for state, kcs in zip(states[1:], (["a"], ["a", "a"])):
            assert model.predict_question(state, kcs, **options) == score
            assert model.update_question(state, kcs, label, **options) == score
        assert states[0] == states[1] == states[2]


def test_question_level_prior_counts_split_one_observation_across_distinct_kcs():
    config = MasteryConfig(prior_strength=2.0)
    model = UnifiedMasteryEstimator.fit_question_priors(
        [
            ("shared", ("a", "a", "b"), 1, "first", 0),
            ("single", ("a",), 0, ("second", 0)),
        ],
        config=config,
    )
    state = StudentMasteryState()
    parent_a = 1.5 / 3.5
    parent_b = 1.5 / 2.5
    assert model.config.global_prior == 0.5
    assert model.predict(state, "a") == pytest.approx(parent_a)
    assert model.predict(state, "b") == pytest.approx(parent_b)
    assert model.predict_question(state, ["b", "a"], question_id="shared") == pytest.approx(
        (1 + parent_a + parent_b) / 3,
    )
    assert model.question_discriminations == {}


def test_discrimination_replay_is_isolated_from_the_students_future_answers(monkeypatch):
    points_by_item = []

    def record_points(points, intercept, regularization):
        points_by_item.append(points)
        return 1.0

    monkeypatch.setattr(UnifiedMasteryEstimator, "_fit_discrimination", staticmethod(record_points))

    def fit(future_answer):
        points_by_item.clear()
        UnifiedMasteryEstimator.fit_question_priors([
            ("start", ("a",), 1, "first", 0),
            ("probe", ("a",), 0, "first", None),
            ("future", ("a",), future_answer, "first", DAY),
            ("start", ("a",), 0, "second", 0),
            ("future", ("a",), 1, "second", DAY),
        ], fit_discrimination=True)
        # The only one-point item is the probe.
        return next(points[0][0] for points in points_by_item if len(points) == 1)

    assert fit(0) == fit(1) > 0


@pytest.mark.parametrize("scale,half_life", enumerate((3600, DAY, 7 * DAY, 30 * DAY, None)))
def test_each_practice_scale_decays_lazily_and_keeps_only_timed_finite_evidence(scale, half_life):
    config = MasteryConfig(
        global_prior=0.5, w_global=0, w_recent=0, w_kc=0, w_question_memory=0,
        practice_scale_weights=tuple(float(index == scale) for index in range(5)),
    )
    model = UnifiedMasteryEstimator(config)
    state = StudentMasteryState()
    model.update_question(state, ["a", "b"], True, ts_sec=0)
    model.update_question(state, ["a", "b"], False, ts_sec=None, assistance="hint")
    assert state.kc_practice_buckets["a"] == ((0.5, 0.0),) * 4
    assert state.kc_recent["a"] == (0.5, 0.0)
    assert state.kc_wins["a"] == 0.5
    assert state.kc_fails["a"] == 0.175
    assert state.last_practice_ts_sec["a"] == 0

    before = state.to_dict()
    t = half_life or 100 * DAY
    p = model.predict(state, "a", ts_sec=t)
    logit = math.log(p / (1 - p))
    if half_life is None:
        assert logit == pytest.approx(config.w_log_wins * math.log1p(0.5) - config.w_log_fails * math.log1p(0.175))
    else:
        assert logit == pytest.approx(config.w_log_wins * math.log1p(0.25))
    assert state.to_dict() == before
    assert model.update_question(state, ["a"], False, ts_sec=t) == p
    if half_life is not None:
        assert state.kc_practice_buckets["a"][scale] == (0.25, 1.0)


def test_bounded_discrimination_finds_nll_minimum_and_leaves_cold_default():
    intercept, strength = 0.3, 25.0
    separation = [(-1.0, False), (1.0, True)] * 25
    noisy = [(-0.75, True), (0.75, False), (-0.75, False), (0.75, True)] * 8

    def objective(slope, points):
        values = [(intercept + slope * ability, label) for ability, label in points]
        return sum(math.log1p(math.exp(z)) - label * z for z, label in values) + strength / 2 * (slope - 1) ** 2

    fit = UnifiedMasteryEstimator._fit_discrimination
    steep, flat = fit(separation, intercept, strength), fit(noisy, intercept, strength)
    assert 0.5 < flat < 1 < steep < 2
    for slope, points in ((steep, separation), (flat, noisy)):
        assert objective(slope, points) < min(objective(slope - 0.0001, points), objective(slope + 0.0001, points))
    assert fit(separation * 100, intercept, strength) == 2.0
    assert fit(noisy * 100, intercept, strength) == 0.5
    assert fit([], intercept, strength) == 1.0
    assert abs(fit(separation[:1], intercept, strength) - 1.0) < abs(steep - 1.0)

    config = MasteryConfig(w_global=1)
    model = UnifiedMasteryEstimator(
        config, question_priors={"steep": 0.2, "cold": 0.2}, question_discriminations={"steep": 10.0},
    )
    state = StudentMasteryState(theta_global=0.5)
    for qid, slope in (("steep", 2.0), ("cold", 1.0)):
        score = model.predict_question(state, ["a", "b"], question_id=qid)
        assert math.log(score / (1 - score)) == pytest.approx(math.log(0.2 / 0.8) + slope * 0.5)


@pytest.mark.django_db
def test_service_shrinks_and_bounds_opt_in_item_discrimination(user):
    from django.utils import timezone
    from quizzes.memorix.service import estimate_user_mastery
    from quizzes.models import ExamQuestionResult, ItemParameter, KnowledgePoint, Question, QuizExam
    from users.models import Institution

    inst = Institution.objects.create(name="Memorix", slug="memorix")
    other = Institution.objects.create(name="Other", slug="other")
    user.institution = inst
    user.save(update_fields=["institution"])

    kc = KnowledgePoint.objects.create(name="Memorix KC", subject="数学")
    history, supported, weak, clamped, cold = [
        Question.objects.create(knowledge_point=kc, text=label, correct_answer="A")
        for label in ("history", "supported", "weak", "clamped", "cold")
    ]
    ItemParameter.objects.create(question=supported, institution=inst, discrimination=2, responses_count=200)
    ItemParameter.objects.create(question=weak, institution=inst, discrimination=2, responses_count=1)
    ItemParameter.objects.create(question=clamped, institution=inst, discrimination=10, responses_count=200)
    ItemParameter.objects.create(question=cold, institution=inst, discrimination=2, responses_count=0)
    ItemParameter.objects.create(question=cold, institution=other, discrimination=2, responses_count=1000)
    exam = QuizExam.objects.create(user=user, status="graded", total_questions=1, graded_count=1)
    now = timezone.now()
    ExamQuestionResult.objects.create(
        exam=exam, question=history, position=1, status="graded", is_correct=True, graded_at=now,
        score=1, max_score=1,
    )
    ids = [question.id for question in (supported, weak, clamped, cold)]
    default = estimate_user_mastery(user, ids, now=now)["predictions"]
    opted_in = estimate_user_mastery(user, ids, now=now, use_item_discrimination=True)["predictions"]
    assert len(set(default.values())) == 1
    assert opted_in[cold.id] == default[cold.id]
    assert opted_in[cold.id] < opted_in[weak.id] < opted_in[supported.id] < opted_in[clamped.id]

    model = UnifiedMasteryEstimator(question_priors={clamped.id: 0.5}, question_discriminations={clamped.id: 2.0})
    state = StudentMasteryState()
    model.update(state, kc.id, True, question_id=history.id, ts_sec=now.timestamp())
    assert opted_in[clamped.id] == round(model.predict(state, kc.id, question_id=clamped.id, ts_sec=now.timestamp()), 4)


@pytest.mark.django_db
def test_scheduler_uses_item_level_mastery_without_a_graph(user, monkeypatch):
    from django.utils import timezone
    from quizzes.memorix.service import estimate_user_mastery
    from quizzes.models import ExamQuestionResult, KnowledgePoint, Question, QuizExam
    from quizzes.services import memorix_scheduler
    from users.models import Institution

    primary, secondary = KnowledgePoint.objects.bulk_create([
        KnowledgePoint(name='债券定价'), KnowledgePoint(name='折现'),
    ])
    other = Institution.objects.create(name='Other', slug='other-memorix-kc')
    foreign_kc = KnowledgePoint.objects.create(name='利率期限结构', institution=other)
    practiced = Question.objects.create(knowledge_point=primary, text='折现计价')
    practiced.secondary_knowledge_points.set([primary, secondary])
    # A bulk import bypasses the related manager's validation.
    Question.secondary_knowledge_points.through.objects.create(question=practiced, knowledgepoint=foreign_kc)
    transfer = Question.objects.create(knowledge_point=secondary, text='现金流折现')
    novel = Question.objects.create(text='未关联知识点的题目')
    exam = QuizExam.objects.create(user=user, status='graded', total_questions=1, graded_count=1)
    now = timezone.now()
    graded_at = now - timezone.timedelta(days=10)
    ExamQuestionResult.objects.create(
        exam=exam, question=practiced, position=1, status='graded', is_correct=True,
        score=10, max_score=10, graded_at=graded_at,
    )
    candidates = [transfer.id, novel.id]

    estimator = UnifiedMasteryEstimator()
    state = StudentMasteryState()
    estimator.update_question(
        state, [primary.id, secondary.id], True, question_id=practiced.id, ts_sec=graded_at.timestamp(),
    )
    expected = {
        qid: round(estimator.predict_question(state, kcs, question_id=qid, ts_sec=now.timestamp()), 4)
        for qid, kcs in [(transfer.id, (secondary.id,)), (novel.id, (f'q:{novel.id}',))]
    }
    assert estimator.config.practice_scale_weights[2] > 0
    assert estimator.config.practice_scale_weights[3] > 0
    assert estimate_user_mastery(user, candidates, now=now)['predictions'] == expected
    assert expected[transfer.id] > expected[novel.id]

    monkeypatch.setattr(memorix_scheduler, '_build_adjacency_from_edges', lambda: {})
    assert memorix_scheduler._field_rerank(candidates, user, now) == [novel.id, transfer.id]


@pytest.mark.django_db
def test_secondary_knowledge_point_related_managers_require_shared_institution():
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from quizzes.models import KnowledgePoint, Question
    from users.models import Institution

    institution = Institution.objects.create(name='Partner', slug='memorix-partner')
    question = Question.objects.create(text='折现计价', institution=institution)
    valid_kc = KnowledgePoint.objects.create(name='债券定价', institution=institution)
    foreign_kc = KnowledgePoint.objects.create(name='公共知识点')
    question.secondary_knowledge_points.add(valid_kc)

    with pytest.raises(ValidationError), transaction.atomic():
        question.secondary_knowledge_points.set([foreign_kc])
    with pytest.raises(ValidationError), transaction.atomic():
        foreign_kc.secondary_questions.add(question)

    assert list(question.secondary_knowledge_points.all()) == [valid_kc]
