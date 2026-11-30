import pytest

from quizzes.memorix.mastery import MasteryConfig, StudentMasteryState, UnifiedMasteryEstimator
from quizzes.memorix.retention import MonotonicRetentionEstimator, RepeatLagResidual


DAY = 86_400


@pytest.mark.parametrize("correct", [True, False])
def test_retention_is_nonincreasing_for_fixed_history_and_refreshes_on_practice(correct):
    estimator = MonotonicRetentionEstimator.fit_question_priors([
        ("item", ("kc", "secondary"), 0),
        ("item", ("kc", "secondary"), 1),
    ])
    estimator.retention = RepeatLagResidual.fit([("item", 0.8, 0.8, 0)] * 30)
    state = StudentMasteryState()
    kcs = ("kc", "secondary")
    estimator.update_question(state, kcs, correct, question_id="item", ts_sec=0)

    def predict(stamp):
        return estimator.predict_question(state, kcs, question_id="item", ts_sec=stamp)

    before = state.to_dict()
    forecasts = [predict(stamp) for stamp in (0, 3600, DAY, 7 * DAY, 30 * DAY)]
    assert all(earlier > later for earlier, later in zip(forecasts, forecasts[1:]))
    assert state.to_dict() == before
    assert predict(None) == forecasts[0]

    assert estimator.update_question(state, kcs, not correct, question_id="item", ts_sec=DAY) == forecasts[2]
    assert state.last_question_ts_sec["item"] == DAY
    assert state.question_attempts["item"] == 2
    assert predict(DAY) > predict(7 * DAY)


def test_cold_item_and_zero_forgetting_are_independent_of_elapsed_time():
    estimator = MonotonicRetentionEstimator()
    estimator.retention = RepeatLagResidual.fit([("known", 0.8, 0.8, 0)] * 30)
    zero = MonotonicRetentionEstimator()
    state = StudentMasteryState()
    estimator.update(state, "kc", False, question_id="known", ts_sec=0)
    assert zero.predict(state, "kc", question_id="known", ts_sec=0) == estimator.predict(
        state, "kc", question_id="known", ts_sec=0,
    )
    assert zero.predict(state, "kc", question_id="known", ts_sec=0) == zero.predict(
        state, "kc", question_id="known", ts_sec=30 * DAY,
    )
    assert estimator.predict(state, "kc", question_id="new", ts_sec=0) == estimator.predict(
        state, "kc", question_id="new", ts_sec=30 * DAY,
    )


def test_repeat_support_shrinks_the_residual_toward_zero():
    residual = RepeatLagResidual.fit([("sparse", 0.5, 0.8, 0)] + [("dense", 0.5, 0.8, 0)] * 30)
    assert residual.repeat_support == {"sparse": 1, "dense": 30}
    assert 0 < residual.magnitudes["sparse"] < residual.magnitudes["dense"]
    assert "unseen" not in residual.magnitudes
    assert RepeatLagResidual.fit([]).prior_variance == 0


def test_retention_does_not_change_r1_features_or_observations():
    model = MonotonicRetentionEstimator()
    baseline = UnifiedMasteryEstimator()
    model.retention = RepeatLagResidual.fit([("known", 0.8, 0.8, 0)] * 30)
    assert model.config.practice_scale_weights == MasteryConfig().practice_scale_weights
    actual, expected = StudentMasteryState(), StudentMasteryState()
    for question, correct, stamp in (("known", True, 0), ("other", False, DAY), ("known", False, 8 * DAY)):
        params = {"question_id": question, "ts_sec": stamp}
        predicted = model.predict_question(actual, ("kc", "secondary"), **params)
        assert model.update_question(actual, ("kc", "secondary"), correct, **params) == predicted
        baseline.update_question(expected, ("kc", "secondary"), correct, **params)
        assert actual.to_dict() == expected.to_dict()
