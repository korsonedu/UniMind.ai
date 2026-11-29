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
    assert (recent_score - old_score) * (1 if correct else -1) > 0
    assert model.predict(recent, "kc", ts_sec=100 * DAY) == pytest.approx(model.predict(old, "kc", ts_sec=100 * DAY))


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
