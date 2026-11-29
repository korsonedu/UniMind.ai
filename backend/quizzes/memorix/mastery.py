"""Unified Online Knowledge Tracing & Memory Mastery Estimator (Memorix-KT).

Unifies UniMind's previously disconnected educational state signals into one
calibrated, O(1)-per-step probabilistic mastery estimator:
  1. Hierarchical empirical-Bayes item & knowledge-point difficulty priors
  2. Cross-KC global student ability θ_global + fast session momentum θ_recent
  3. Per-KC mastery residual θ_kc with Weibull temporal forgetting decay
  4. Memorix-Field graph residual propagation across related knowledge points
  5. Cumulative and recent practice evidence & BEP assistance weights
"""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from heapq import nlargest
import math
from typing import Dict, Hashable, Iterable, List, Optional, Tuple


ASSISTANCE_WEIGHTS = {
    "independent": 1.0,
    "hint": 0.35,
    "guided": 0.0,
    "unknown": 0.0,
}

_MAX_GRAPH_NEIGHBORS = 64
_SECONDS_PER_HOUR = 3600.0
_SECONDS_PER_DAY = 24.0 * _SECONDS_PER_HOUR


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, x))))


def _logit(p: float) -> float:
    p = min(max(float(p), 0.015), 0.985)
    return math.log(p / (1.0 - p))


def _half_life_decay(ts_sec: Optional[float], last_ts_sec: Optional[float], half_life_sec: float) -> float:
    if ts_sec is None or last_ts_sec is None or ts_sec <= last_ts_sec:
        return 1.0
    return 2.0 ** (-(ts_sec - last_ts_sec) / half_life_sec)


def _adaptive_step(rate: float, decay: float, attempts: float, floor: float) -> float:
    return rate * max(floor, 1.0 / math.sqrt(1.0 + decay * attempts))


@dataclass
class MasteryConfig:
    """Hyperparameters for UnifiedMasteryEstimator (calibrated, zero-NN O(1) online KT)."""

    global_prior: float = 0.70
    prior_strength: float = 5.0
    # Prediction weights
    w_global: float = 0.90
    w_recent: float = 0.35
    w_kc: float = 0.72
    w_graph: float = 0.35
    w_log_wins: float = 0.14
    w_log_fails: float = 0.20
    # Online update rates
    lr_global: float = 0.36
    lr_kc: float = 0.32
    lr_graph: float = 0.06
    recent_decay: float = 0.80
    # Weibull temporal decay for per-KC mastery residual
    weibull_lambda_days: float = 30.0
    weibull_k: float = 0.823
    recent_half_life_hours: float = 2.0
    global_lr_decay: float = 0.04
    kc_lr_decay: float = 0.05
    lr_floor_fraction: float = 0.5
    stability_growth: float = 1.0
    practice_half_life_days: float = 1.0
    w_recent_practice: float = 1.0
    w_question_memory: float = 0.5


@dataclass
class StudentMasteryState:
    """Mutable per-student online mastery state (JSON-serializable via to_dict)."""

    theta_global: float = 0.0
    theta_recent: float = 0.0
    theta_kc: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    kc_wins: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    kc_fails: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    last_kc_ts_sec: Dict[Hashable, float] = field(default_factory=dict)
    last_ts_sec: Optional[float] = None
    total_attempts: float = 0.0
    kc_recent: Dict[Hashable, Tuple[float, float]] = field(default_factory=dict)
    question_memory: Dict[Hashable, Dict[Hashable, Tuple[float, Optional[float]]]] = field(
        default_factory=dict,
    )

    def to_dict(self) -> dict:
        return {
            "theta_global": round(self.theta_global, 6),
            "theta_recent": round(self.theta_recent, 6),
            "theta_kc": {str(k): round(v, 6) for k, v in self.theta_kc.items()},
            "kc_wins": {str(k): round(v, 6) for k, v in self.kc_wins.items()},
            "kc_fails": {str(k): round(v, 6) for k, v in self.kc_fails.items()},
            "last_kc_ts_sec": {str(k): v for k, v in self.last_kc_ts_sec.items()},
            "last_ts_sec": self.last_ts_sec,
            "total_attempts": round(self.total_attempts, 6),
            "kc_recent": {
                str(k): [round(wins, 6), round(fails, 6)] for k, (wins, fails) in self.kc_recent.items()
            },
            "question_memory": {
                str(k): {str(q): [round(value, 6), stamp] for q, (value, stamp) in questions.items()}
                for k, questions in self.question_memory.items()
            },
        }


class UnifiedMasteryEstimator:
    """Online mastery predictor with constant-size evidence updates and bounded graph fan-out."""

    def __init__(
        self,
        config: Optional[MasteryConfig] = None,
        kc_priors: Optional[Dict[Hashable, float]] = None,
        question_priors: Optional[Dict[Hashable, float]] = None,
        kc_graph: Optional[Dict[Hashable, List[Tuple[Hashable, float]]]] = None,
    ):
        self.config = config or MasteryConfig()
        self.g_logit = _logit(self.config.global_prior)
        self.kc_bias: Dict[Hashable, float] = {
            k: _logit(p) - self.g_logit for k, p in (kc_priors or {}).items()
        }
        self.question_bias: Dict[Hashable, float] = {
            q: _logit(p) - self.g_logit for q, p in (question_priors or {}).items()
        }
        self.kc_graph: Dict[Hashable, List[Tuple[Hashable, float]]] = {}
        for src, edges in (kc_graph or {}).items():
            pos = [(dst, float(w)) for dst, w in edges if w > 0]
            if len(pos) > _MAX_GRAPH_NEIGHBORS:
                pos = nlargest(_MAX_GRAPH_NEIGHBORS, pos, key=lambda edge: edge[1])
            tot = sum(w for _, w in pos)
            if tot > 0:
                self.kc_graph[src] = [(dst, w / tot) for dst, w in pos]

    @classmethod
    def fit_priors(
        cls,
        interactions: Iterable[Tuple[Optional[Hashable], Hashable, int]],
        *,
        config: Optional[MasteryConfig] = None,
        kc_graph: Optional[Dict[Hashable, List[Tuple[Hashable, float]]]] = None,
    ) -> "UnifiedMasteryEstimator":
        """Shrink KC priors toward the population rate and item priors toward their distinct KC parents."""
        cfg = config or MasteryConfig()
        q_cnt: Dict[Hashable, List[int]] = defaultdict(lambda: [0, 0])
        c_cnt: Dict[Hashable, List[int]] = defaultdict(lambda: [0, 0])
        q_parents: Dict[Hashable, set[Hashable]] = defaultdict(set)
        tot_ok, tot_n = 0, 0
        for q, c, y in interactions:
            y_int = 1 if y else 0
            tot_ok += y_int
            tot_n += 1
            c_cnt[c][0] += y_int
            c_cnt[c][1] += 1
            if q is not None:
                q_cnt[q][0] += y_int
                q_cnt[q][1] += 1
                q_parents[q].add(c)
        gmean = (tot_ok / tot_n) if tot_n else cfg.global_prior
        m = cfg.prior_strength
        cfg_fitted = replace(cfg, global_prior=gmean)
        kc_priors = {c: (ok + m * gmean) / (n + m) for c, (ok, n) in c_cnt.items()}
        q_priors = {}
        for q, (ok, n) in q_cnt.items():
            parents = q_parents[q]
            parent_mean = math.fsum(kc_priors[parent] for parent in parents) / len(parents)
            q_priors[q] = (ok + m * parent_mean) / (n + m)
        return cls(config=cfg_fitted, kc_priors=kc_priors, question_priors=q_priors, kc_graph=kc_graph)

    def _weibull_decay(self, state: StudentMasteryState, kc_id: Hashable, ts_sec: Optional[float]) -> float:
        if ts_sec is None or kc_id not in state.last_kc_ts_sec:
            return 1.0
        dt_days = max(0.0, (ts_sec - state.last_kc_ts_sec[kc_id]) / _SECONDS_PER_DAY)
        if dt_days <= 0.0:
            return 1.0
        lam = max(0.1, self.config.weibull_lambda_days)
        lam *= 1.0 + self.config.stability_growth * math.log1p(state.kc_wins.get(kc_id, 0.0))
        k = max(0.1, min(5.0, self.config.weibull_k))
        return math.exp(-((dt_days / lam) ** k))

    def _item_bias(self, question_id: Optional[Hashable], kc_id: Hashable) -> float:
        if question_id is not None and question_id in self.question_bias:
            return self.question_bias[question_id]
        return self.kc_bias.get(kc_id, 0.0)

    def _recent_momentum(self, state: StudentMasteryState, ts_sec: Optional[float]) -> float:
        half_life = _SECONDS_PER_HOUR * self.config.recent_half_life_hours
        return state.theta_recent * _half_life_decay(ts_sec, state.last_ts_sec, half_life)

    def _recent_practice(self, state: StudentMasteryState, kc_id: Hashable, ts_sec: Optional[float]) -> Tuple[float, float]:
        wins, fails = state.kc_recent.get(kc_id, (0.0, 0.0))
        half_life = _SECONDS_PER_DAY * self.config.practice_half_life_days
        decay = _half_life_decay(ts_sec, state.last_kc_ts_sec.get(kc_id), half_life)
        return wins * decay, fails * decay

    def _question_memory(
        self, state: StudentMasteryState, kc_id: Hashable, question_id: Optional[Hashable], ts_sec: Optional[float],
    ) -> float:
        questions = state.question_memory.get(kc_id)
        if question_id is None or questions is None or question_id not in questions:
            return 0.0
        residual, last_ts_sec = questions[question_id]
        half_life = _SECONDS_PER_DAY * self.config.practice_half_life_days
        return residual * _half_life_decay(ts_sec, last_ts_sec, half_life)

    def predict(
        self,
        state: StudentMasteryState,
        kc_id: Hashable,
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
    ) -> float:
        """Predict calibrated probability P(correct) ∈ (0, 1)."""
        cfg = self.config
        b_item = self._item_bias(question_id, kc_id)
        decay = self._weibull_decay(state, kc_id, ts_sec)
        nbs = self.kc_graph.get(kc_id, ())
        graph_delta = sum(w * state.theta_kc[nb] for nb, w in nbs if nb in state.theta_kc)
        recent_wins, recent_fails = self._recent_practice(state, kc_id, ts_sec)
        recent_practice = cfg.w_log_wins * math.log1p(recent_wins) - cfg.w_log_fails * math.log1p(recent_fails)
        z = (
            self.g_logit
            + b_item
            + cfg.w_global * state.theta_global
            + cfg.w_recent * self._recent_momentum(state, ts_sec)
            + cfg.w_kc * (state.theta_kc.get(kc_id, 0.0) * decay)
            + cfg.w_graph * graph_delta
            + cfg.w_log_wins * math.log1p(state.kc_wins.get(kc_id, 0.0))
            - cfg.w_log_fails * math.log1p(state.kc_fails.get(kc_id, 0.0))
            + cfg.w_recent_practice * recent_practice
            + cfg.w_question_memory * self._question_memory(state, kc_id, question_id, ts_sec)
        )
        return _sigmoid(z)

    def update(
        self,
        state: StudentMasteryState,
        kc_id: Hashable,
        is_correct: bool,
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
        assistance: str = "independent",
        primary_step: bool = True,
    ) -> float:
        """Return the prior prediction, then update evidence and credit a KC learning opportunity.

        The KC practice gain peaks at intermediate success probabilities, where practice
        has room to help and the learner is able to attempt the skill. The likelihood
        residual still determines the sign of the update for both successes and errors.
        """
        cfg = self.config
        y = 1.0 if is_correct else 0.0
        p_pred = self.predict(state, kc_id, question_id=question_id, ts_sec=ts_sec)
        weight = ASSISTANCE_WEIGHTS.get(assistance, 1.0)
        if weight <= 0.0:
            return p_pred

        decay = self._weibull_decay(state, kc_id, ts_sec)
        err = (y - p_pred) * weight
        wins = state.kc_wins.get(kc_id, 0.0)
        fails = state.kc_fails.get(kc_id, 0.0)
        recent_wins, recent_fails = self._recent_practice(state, kc_id, ts_sec)
        lr_kc = _adaptive_step(cfg.lr_kc, cfg.kc_lr_decay, wins + fails, cfg.lr_floor_fraction)
        step = lr_kc if primary_step else 0.5 * lr_kc
        practice_gain = p_pred * (1.0 - p_pred) * weight
        state.theta_kc[kc_id] = max(
            -4.0, min(4.0, state.theta_kc.get(kc_id, 0.0) * decay + step * (err + practice_gain)),
        )

        if primary_step:
            lr_global = _adaptive_step(cfg.lr_global, cfg.global_lr_decay, state.total_attempts, cfg.lr_floor_fraction)
            state.theta_global = max(-4.0, min(4.0, state.theta_global + lr_global * err))
            state.theta_recent = (
                cfg.recent_decay * self._recent_momentum(state, ts_sec) + 3.0 * (1.0 - cfg.recent_decay) * err
            )
            state.total_attempts += weight
            if ts_sec is not None and (state.last_ts_sec is None or ts_sec > state.last_ts_sec):
                state.last_ts_sec = ts_sec
            # Propagate residual update along Memorix-Field knowledge graph
            for nb, w in self.kc_graph.get(kc_id, ()):
                state.theta_kc[nb] = max(-4.0, min(4.0, state.theta_kc.get(nb, 0.0) + cfg.lr_graph * w * err))
        if ts_sec is not None and ts_sec >= state.last_kc_ts_sec.get(kc_id, ts_sec):
            state.last_kc_ts_sec[kc_id] = ts_sec
        if question_id is not None:
            memory = self._question_memory(state, kc_id, question_id, ts_sec)
            questions = state.question_memory.setdefault(kc_id, {})
            _, last_ts_sec = questions.get(question_id, (0.0, None))
            if ts_sec is not None and (last_ts_sec is None or ts_sec > last_ts_sec):
                last_ts_sec = ts_sec
            questions[question_id] = (memory + err, last_ts_sec)
        if is_correct:
            state.kc_wins[kc_id] = wins + weight
            recent_wins += weight
        else:
            state.kc_fails[kc_id] = fails + weight
            recent_fails += weight
        state.kc_recent[kc_id] = recent_wins, recent_fails
        return p_pred
