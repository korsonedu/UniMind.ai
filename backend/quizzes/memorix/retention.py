"""Offline, fixed-history repeat-item retention over the R1 mastery model."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite, sqrt

from .mastery import (
    MasteryConfig, UnifiedMasteryEstimator, _SECONDS_PER_DAY, _half_life_decay, _kc_shares, _sigmoid,
)


@dataclass
class RetentionConfig(MasteryConfig):
    retention_half_life_days: float = 7.0

    def __post_init__(self):
        if not isfinite(self.retention_half_life_days) or self.retention_half_life_days <= 0:
            raise ValueError("Retention half-life must be finite and positive")


@dataclass(frozen=True)
class RepeatLagResidual:
    magnitudes: dict
    repeat_support: dict
    prior_variance: float

    @classmethod
    def fit(cls, observations):
        """Fit zero-centered empirical-Bayes shrinkage on training repeats."""
        gradients, information, support = defaultdict(float), defaultdict(float), defaultdict(int)
        for item, lag_factor, base_probability, correct in observations:
            support[item] += 1
            gradients[item] += lag_factor * (base_probability - correct)
            information[item] += lag_factor**2 * base_probability * (1.0 - base_probability)
        # Under the local quadratic log likelihood, E[gradient²] = I + I² * prior variance.
        squared_information = sum(value**2 for value in information.values())
        variance = (
            max(0.0, sum(gradients[item]**2 - value for item, value in information.items()) / squared_information)
            if squared_information else 0.0
        )
        magnitudes = {
            item: gradient * variance / (1.0 + information[item] * variance)
            for item, gradient in gradients.items() if gradient > 0.0 and variance
        }
        return cls(magnitudes, dict(support), variance)


class MonotonicRetentionEstimator(UnifiedMasteryEstimator):
    """A lag residual on R1 mastery evaluated at the last observed interaction."""

    config_class = RetentionConfig

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.retention = RepeatLagResidual({}, {}, 0.0)

    def lag_factor(self, state, question_id, ts_sec):
        practice = state.question_attempts.get(question_id, 0.0)
        half_life = _SECONDS_PER_DAY * self.config.retention_half_life_days * sqrt(1.0 + practice)
        return 1.0 - _half_life_decay(ts_sec, state.last_question_ts_sec.get(question_id), half_life)

    def _retained_probability(self, state, shares, question_id, ts_sec):
        # Use all R1 features and hold their values fixed as forecast lag changes.
        bias, ability, _ = self._question_terms(state, shares, question_id, state.last_ts_sec)
        logit = bias + self.question_discriminations.get(question_id, 1.0) * ability
        if magnitude := self.retention.magnitudes.get(question_id):
            logit -= magnitude * self.lag_factor(state, question_id, ts_sec)
        return _sigmoid(logit)

    def predict_question(self, state, kc_ids, *, question_id=None, ts_sec=None, kc_weights=None):
        return self._retained_probability(state, _kc_shares(kc_ids, kc_weights), question_id, ts_sec)

    def _observe(self, state, shares, is_correct, question_id, ts_sec, assistance, primary_step):
        probability = self._retained_probability(state, shares, question_id, ts_sec)
        # Keep the R1 observation and all of its KC, momentum and item updates intact.
        super()._observe(state, shares, is_correct, question_id, ts_sec, assistance, primary_step)
        return probability
