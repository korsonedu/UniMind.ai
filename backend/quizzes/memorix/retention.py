"""Offline estimator for calibrated, non-increasing repeat-item retention."""

import math
from dataclasses import dataclass

from .mastery import MasteryConfig, UnifiedMasteryEstimator, _SECONDS_PER_DAY, _half_life_decay


@dataclass
class RetentionConfig(MasteryConfig):
    w_recent: float = 0.0
    practice_scale_weights: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 1.0)
    forgetting_logit: float = 0.25
    retention_half_life_days: float = 1.0

    def __post_init__(self):
        if not math.isfinite(self.forgetting_logit) or self.forgetting_logit < 0:
            raise ValueError("Forgetting magnitude must be finite and nonnegative")
        if not math.isfinite(self.retention_half_life_days) or self.retention_half_life_days <= 0:
            raise ValueError("Retention half-life must be finite and positive")


class MonotonicRetentionEstimator(UnifiedMasteryEstimator):
    """Separate durable mastery from the elapsed-time cost of recalling a practiced item."""

    config_class = RetentionConfig

    def _weibull_decay(self, state, kc_id, ts_sec):
        # KC mastery is durable. Only item retention changes with elapsed time.
        return 1.0

    def _question_terms(self, state, shares, question_id, ts_sec):
        bias, ability, memory = super()._question_terms(state, shares, question_id, None)
        practice = state.question_attempts.get(question_id, 0.0)
        half_life = _SECONDS_PER_DAY * self.config.retention_half_life_days * math.sqrt(1.0 + practice)
        remaining = _half_life_decay(ts_sec, state.last_question_ts_sec.get(question_id), half_life)
        return bias, ability - self.config.forgetting_logit * (1.0 - remaining), memory
