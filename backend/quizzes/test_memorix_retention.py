from dataclasses import replace

import pytest

from quizzes.memorix.mastery import StudentMasteryState
from quizzes.memorix.retention import MonotonicRetentionEstimator, RetentionConfig


DAY = 86_400


@pytest.mark.parametrize("correct", [True, False])
def test_retention_is_nonincreasing_for_fixed_history_and_refreshes_on_practice(correct):
    estimator = MonotonicRetentionEstimator.fit_question_priors([
        ("item", ("kc", "secondary"), 0),
        ("item", ("kc", "secondary"), 1),
    ])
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
    config = RetentionConfig()
    estimator = MonotonicRetentionEstimator(config)
    zero = MonotonicRetentionEstimator(replace(config, forgetting_logit=0))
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
