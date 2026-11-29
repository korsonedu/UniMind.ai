"""Unified Online Knowledge Tracing & Memory Mastery Estimator (Memorix-KT).

Unifies UniMind's previously disconnected educational state signals into one
calibrated, O(KH)-per-question probabilistic mastery estimator:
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
from typing import Dict, Hashable, Iterable, List, Mapping, Optional, Tuple


ASSISTANCE_WEIGHTS = {
    "independent": 1.0,
    "hint": 0.35,
    "guided": 0.0,
    "unknown": 0.0,
}

_MAX_GRAPH_NEIGHBORS = 64
_SECONDS_PER_HOUR = 3600.0
_SECONDS_PER_DAY = 24.0 * _SECONDS_PER_HOUR
_FINITE_PRACTICE_HALF_LIVES = (3600, 86400, 7 * 86400, 30 * 86400)
_MIN_DISCRIMINATION, _MAX_DISCRIMINATION = 0.5, 2.0


def _kc_shares(kc_ids, kc_weights=None):
    unique = dict.fromkeys(kc_ids)
    if not unique:
        return ()
    if kc_weights is None:
        share = 1.0 / len(unique)
        return tuple((kc_id, share) for kc_id in unique)
    weights = {kc_id: float(kc_weights.get(kc_id, 0.0)) for kc_id in unique}
    if any(not math.isfinite(weight) or weight < 0 for weight in weights.values()):
        raise ValueError("KC weights must be finite and nonnegative")
    largest = max(weights.values())
    if largest == 0:
        raise ValueError("At least one KC must have positive weight")
    scaled = {kc_id: weight / largest for kc_id, weight in weights.items() if weight > 0}
    total = math.fsum(scaled.values())
    return tuple((kc_id, weight / total) for kc_id, weight in scaled.items())


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, x))))


def _logistic_residual(logit: float, correct: bool) -> float:
    # Evaluate the exact NLL derivative without clipping or exponential overflow.
    signed = -logit if correct else logit
    tail = math.exp(-abs(signed))
    return (tail if signed < 0 else 1.0) / (1.0 + tail) * (-1.0 if correct else 1.0)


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
    """Hyperparameters for UnifiedMasteryEstimator."""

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
    # Multipliers of w_log_wins / w_log_fails, in 1h, 1d, 7d, 30d, lifetime order.
    practice_scale_weights: Tuple[float, float, float, float, float] = (0.25, 0.465, 0.025, 0.01, 1.0)
    discrimination_regularization: float = 25.0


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
    kc_practice_buckets: Dict[Hashable, Tuple[Tuple[float, float], ...]] = field(default_factory=dict)
    last_practice_ts_sec: Dict[Hashable, float] = field(default_factory=dict)
    theta_question: Dict[Hashable, float] = field(default_factory=dict)
    question_attempts: Dict[Hashable, float] = field(default_factory=dict)
    last_question_ts_sec: Dict[Hashable, float] = field(default_factory=dict)
    # Expose the shared residual under each KC in the legacy serialized view.
    question_kcs: Dict[Hashable, set[Hashable]] = field(default_factory=dict)

    def to_dict(self) -> dict:
        memory = {
            str(k): {str(q): [round(value, 6), stamp] for q, (value, stamp) in questions.items()}
            for k, questions in self.question_memory.items()
        }
        for question, kcs in self.question_kcs.items():
            value = [round(self.theta_question[question], 6), self.last_question_ts_sec.get(question)]
            for kc in kcs:
                memory.setdefault(str(kc), {})[str(question)] = value.copy()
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
            "question_memory": memory,
            "kc_practice_buckets": {
                str(k): [[round(wins, 6), round(fails, 6)] for wins, fails in buckets]
                for k, buckets in self.kc_practice_buckets.items()
            },
            "last_practice_ts_sec": {str(k): v for k, v in self.last_practice_ts_sec.items()},
            "theta_question": {str(q): round(v, 6) for q, v in self.theta_question.items()},
            "question_attempts": {str(q): round(v, 6) for q, v in self.question_attempts.items()},
            "last_question_ts_sec": {str(q): v for q, v in self.last_question_ts_sec.items()},
        }


class UnifiedMasteryEstimator:
    """Online mastery predictor with constant-size evidence updates and bounded graph fan-out."""

    config_class = MasteryConfig

    def __init__(
        self,
        config: Optional[MasteryConfig] = None,
        kc_priors: Optional[Dict[Hashable, float]] = None,
        question_priors: Optional[Dict[Hashable, float]] = None,
        kc_graph: Optional[Dict[Hashable, List[Tuple[Hashable, float]]]] = None,
        question_discriminations: Optional[Dict[Hashable, float]] = None,
    ):
        self.config = config or self.config_class()
        self.g_logit = _logit(self.config.global_prior)
        self.kc_bias: Dict[Hashable, float] = {
            k: _logit(p) - self.g_logit for k, p in (kc_priors or {}).items()
        }
        self.question_bias: Dict[Hashable, float] = {
            q: _logit(p) - self.g_logit for q, p in (question_priors or {}).items() if q is not None
        }
        self.question_discriminations = {
            q: min(_MAX_DISCRIMINATION, max(_MIN_DISCRIMINATION, slope))
            for q, slope in (question_discriminations or {}).items() if q is not None and math.isfinite(slope)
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
        return cls.fit_question_priors(
            ((q, (kc,), correct) for q, kc, correct in interactions),
            config=config, kc_graph=kc_graph, fit_discrimination=False,
        )

    @classmethod
    def fit_question_priors(
        cls, question_events, *, config=None, kc_graph=None, fit_discrimination=False,
    ) -> "UnifiedMasteryEstimator":
        """Fit difficulty priors and optionally replay training histories to fit slopes.

        Events are (question, KCs, correct) or (question, KCs, correct, student, timestamp).
        The student/timestamp pair can also be passed as the fourth element.
        """
        if not fit_discrimination:
            return cls._fit_question_intercepts(question_events, config=config, kc_graph=kc_graph)

        sequences = defaultdict(list)

        def intercept_events():
            for q, kc_ids, correct, *context in question_events:
                kcs = tuple(kc_ids)
                if context:
                    student, ts_sec = context[0] if len(context) == 1 else context
                    sequences[student].append((q, kcs, correct, ts_sec))
                yield q, kcs, correct

        model = cls._fit_question_intercepts(intercept_events(), config=config, kc_graph=kc_graph)
        model.fit_question_discriminations(sequences)
        return model

    @classmethod
    def _fit_question_intercepts(cls, events, *, config, kc_graph) -> "UnifiedMasteryEstimator":
        cfg = config or cls.config_class()
        q_cnt: Dict[Hashable, List[int]] = defaultdict(lambda: [0, 0])
        c_cnt: Dict[Hashable, List[float]] = defaultdict(lambda: [0.0, 0.0])
        q_parents: Dict[Hashable, set[Hashable]] = defaultdict(set)
        tot_ok, tot_n = 0, 0
        for q, kc_ids, y, *_ in events:
            y_int = 1 if y else 0
            tot_ok += y_int
            tot_n += 1
            shares = _kc_shares(kc_ids)
            for kc_id, share in shares:
                c_cnt[kc_id][0] += y_int * share
                c_cnt[kc_id][1] += share
            if q is not None:
                q_cnt[q][0] += y_int
                q_cnt[q][1] += 1
                q_parents[q].update(kc_id for kc_id, _ in shares)
        gmean = (tot_ok / tot_n) if tot_n else cfg.global_prior
        m = cfg.prior_strength
        cfg_fitted = replace(cfg, global_prior=gmean)
        kc_priors = {c: (ok + m * gmean) / (n + m) for c, (ok, n) in c_cnt.items()}
        q_priors = {}
        for q, (ok, n) in q_cnt.items():
            parents = q_parents[q]
            parent_mean = math.fsum(kc_priors[parent] for parent in parents) / len(parents) if parents else gmean
            q_priors[q] = (ok + m * parent_mean) / (n + m)
        return cls(config=cfg_fitted, kc_priors=kc_priors, question_priors=q_priors, kc_graph=kc_graph)

    def fit_question_discriminations(self, student_sequences) -> None:
        """Fit slopes using student-isolated replay of training sequences.

        Supply mixed timed/untimed sequences in their original event order.
        """
        regularization = self.config.discrimination_regularization
        if not math.isfinite(regularization) or regularization <= 0:
            raise ValueError("Discrimination regularization must be finite and positive")

        students = list(student_sequences)
        if len(students) < 2:
            self.question_discriminations = {}
            return
        observations = defaultdict(list)
        for fold in (0, 1):
            held_in = students[1 - fold::2]
            replay = type(self)._fit_question_intercepts(
                (event for student in held_in for event in student_sequences[student]),
                config=self.config, kc_graph=self.kc_graph,
            )
            for student in students[fold::2]:
                state = StudentMasteryState()
                events = student_sequences[student]
                if all(event[3] is not None for event in events):
                    events = sorted(events, key=lambda event: event[3])
                for question, kcs, correct, ts_sec in events:
                    shares = _kc_shares(kcs)
                    bias, ability, memory = replay._question_terms(state, shares, question, ts_sec)
                    probability = _sigmoid(bias + ability)
                    replay._apply_update(state, shares, correct, question, ts_sec, 1.0, probability, memory, True)
                    if question in self.question_bias:
                        observations[question].append((ability, bool(correct)))
        self.question_discriminations = {
            q: self._fit_discrimination(points, self.g_logit + self.question_bias[q], regularization)
            for q, points in observations.items()
        }

    @staticmethod
    def _fit_discrimination(observations, intercept, regularization) -> float:
        def derivative(slope):
            return regularization * (slope - 1.0) + math.fsum(
                ability * _logistic_residual(intercept + slope * ability, correct)
                for ability, correct in observations
            )

        if not observations or derivative(1.0) == 0.0:
            return 1.0
        low, high = _MIN_DISCRIMINATION, _MAX_DISCRIMINATION
        if derivative(low) >= 0.0:
            return low
        if derivative(high) <= 0.0:
            return high
        for _ in range(25):
            middle = (low + high) / 2.0
            if derivative(middle) > 0.0:
                high = middle
            else:
                low = middle
        return (low + high) / 2.0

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

    def _recent_momentum(self, state: StudentMasteryState, ts_sec: Optional[float]) -> float:
        half_life = _SECONDS_PER_HOUR * self.config.recent_half_life_hours
        return state.theta_recent * _half_life_decay(ts_sec, state.last_ts_sec, half_life)

    def _finite_practice(self, state, kc_id, ts_sec):
        buckets = state.kc_practice_buckets.get(kc_id)
        stamp = state.last_practice_ts_sec.get(kc_id)
        if buckets is None:
            buckets = ((0.0, 0.0), state.kc_recent.get(kc_id, (0.0, 0.0)), (0.0, 0.0), (0.0, 0.0))
            stamp = state.last_kc_ts_sec.get(kc_id)
        if ts_sec is None or stamp is None or ts_sec <= stamp:
            return buckets
        elapsed = ts_sec - stamp
        decays = (2.0 ** (-elapsed / half_life) for half_life in _FINITE_PRACTICE_HALF_LIVES)
        return tuple((wins * decay, fails * decay) for (wins, fails), decay in zip(buckets, decays))

    def _practice_evidence(self, state, kc_id, ts_sec):
        cfg = self.config
        weights = cfg.practice_scale_weights
        lifetime = cfg.w_log_wins * math.log1p(state.kc_wins.get(kc_id, 0.0))
        lifetime -= cfg.w_log_fails * math.log1p(state.kc_fails.get(kc_id, 0.0))
        finite = self._finite_practice(state, kc_id, ts_sec)
        return weights[-1] * lifetime + cfg.w_recent_practice * sum(
            weight * (cfg.w_log_wins * math.log1p(wins) - cfg.w_log_fails * math.log1p(fails))
            for weight, (wins, fails) in zip(weights, finite) if weight
        )

    def _question_memory(self, state, shares, question_id, ts_sec):
        if question_id is None:
            return 0.0
        half_life = _SECONDS_PER_DAY * self.config.practice_half_life_days
        if question_id in state.theta_question:
            stamp = state.last_question_ts_sec.get(question_id)
            return state.theta_question[question_id] * _half_life_decay(ts_sec, stamp, half_life)
        # Read histories created with the previous per-KC representation.
        legacy_memory = []
        for kc_id, share in shares:
            residual, stamp = state.question_memory.get(kc_id, {}).get(question_id, (0.0, None))
            legacy_memory.append(share * residual * _half_life_decay(ts_sec, stamp, half_life))
        return math.fsum(legacy_memory)

    def _question_terms(self, state, shares, question_id, ts_sec):
        cfg = self.config
        if question_id in self.question_bias:
            item_bias = self.question_bias[question_id]
        else:
            item_bias = math.fsum(share * self.kc_bias.get(kc_id, 0.0) for kc_id, share in shares)

        kc_ability = []
        for kc_id, share in shares:
            mastery = state.theta_kc.get(kc_id, 0.0) * self._weibull_decay(state, kc_id, ts_sec)
            neighbors = self.kc_graph.get(kc_id, ())
            graph_delta = sum(edge * state.theta_kc.get(neighbor, 0.0) for neighbor, edge in neighbors)
            kc_ability.append(share * (
                cfg.w_kc * mastery + cfg.w_graph * graph_delta + self._practice_evidence(state, kc_id, ts_sec)
            ))

        memory = self._question_memory(state, shares, question_id, ts_sec)
        ability = (
            cfg.w_global * state.theta_global
            + cfg.w_recent * self._recent_momentum(state, ts_sec)
            + math.fsum(kc_ability)
            + cfg.w_question_memory * memory
        )
        return self.g_logit + item_bias, ability, memory

    def predict(
        self, state: StudentMasteryState, kc_id: Hashable, *,
        question_id: Optional[Hashable] = None, ts_sec: Optional[float] = None,
    ) -> float:
        """Predict one KC using the same model as a single-KC question."""
        return self.predict_question(state, (kc_id,), question_id=question_id, ts_sec=ts_sec)

    def predict_question(
        self, state: StudentMasteryState, kc_ids: Iterable[Hashable], *,
        question_id: Optional[Hashable] = None, ts_sec: Optional[float] = None,
        kc_weights: Optional[Mapping[Hashable, float]] = None,
    ) -> float:
        """Predict from distinct KCs, optionally weighted by a mapping keyed by KC ID."""
        bias, ability, _ = self._question_terms(state, _kc_shares(kc_ids, kc_weights), question_id, ts_sec)
        return _sigmoid(bias + self.question_discriminations.get(question_id, 1.0) * ability)

    def update(
        self, state: StudentMasteryState, kc_id: Hashable, is_correct: bool, *,
        question_id: Optional[Hashable] = None, ts_sec: Optional[float] = None,
        assistance: str = "independent", primary_step: bool = True,
    ) -> float:
        """Preserve the single-KC API, including its secondary-step update rate."""
        return self._observe(state, ((kc_id, 1.0),), is_correct, question_id, ts_sec, assistance, primary_step)

    def update_question(
        self, state: StudentMasteryState, kc_ids: Iterable[Hashable], is_correct: bool, *,
        question_id: Optional[Hashable] = None, ts_sec: Optional[float] = None,
        assistance: str = "independent", kc_weights: Optional[Mapping[Hashable, float]] = None,
    ) -> float:
        """Score the answer once and distribute the resulting practice credit among its KCs."""
        shares = _kc_shares(kc_ids, kc_weights)
        return self._observe(state, shares, is_correct, question_id, ts_sec, assistance, True)

    def _observe(self, state, shares, is_correct, question_id, ts_sec, assistance, primary_step):
        bias, ability, memory = self._question_terms(state, shares, question_id, ts_sec)
        probability = _sigmoid(bias + self.question_discriminations.get(question_id, 1.0) * ability)
        weight = ASSISTANCE_WEIGHTS.get(assistance, 1.0)
        if weight > 0:
            self._apply_update(state, shares, is_correct, question_id, ts_sec, weight, probability, memory, primary_step)
        return probability

    def _apply_update(self, state, shares, is_correct, question_id, ts_sec, weight, probability, memory, primary_step):
        cfg = self.config
        err = (float(bool(is_correct)) - probability) * weight
        practice_gain = probability * (1.0 - probability) * weight
        graph_updates = defaultdict(list)
        for kc_id, share in shares:
            wins = state.kc_wins.get(kc_id, 0.0)
            fails = state.kc_fails.get(kc_id, 0.0)
            lr_kc = _adaptive_step(cfg.lr_kc, cfg.kc_lr_decay, wins + fails, cfg.lr_floor_fraction)
            step = lr_kc if primary_step else 0.5 * lr_kc
            residual = state.theta_kc.get(kc_id, 0.0) * self._weibull_decay(state, kc_id, ts_sec)
            state.theta_kc[kc_id] = max(-4.0, min(4.0, residual + share * step * (err + practice_gain)))
            if primary_step:
                for neighbor, edge in self.kc_graph.get(kc_id, ()):
                    graph_updates[neighbor].append(share * cfg.lr_graph * edge * err)

            credit = share * weight
            if ts_sec is not None:
                buckets = self._finite_practice(state, kc_id, ts_sec)
                if is_correct:
                    buckets = tuple((win_count + credit, fail_count) for win_count, fail_count in buckets)
                else:
                    buckets = tuple((win_count, fail_count + credit) for win_count, fail_count in buckets)
                state.kc_practice_buckets[kc_id] = buckets
                state.kc_recent[kc_id] = buckets[1]
                previous_stamp = state.last_practice_ts_sec.get(kc_id, state.last_kc_ts_sec.get(kc_id, ts_sec))
                state.last_practice_ts_sec[kc_id] = max(ts_sec, previous_stamp)
                state.last_kc_ts_sec[kc_id] = max(ts_sec, state.last_kc_ts_sec.get(kc_id, ts_sec))
            if is_correct:
                state.kc_wins[kc_id] = wins + credit
            else:
                state.kc_fails[kc_id] = fails + credit

        if primary_step:
            for neighbor, updates in graph_updates.items():
                state.theta_kc[neighbor] = max(
                    -4.0, min(4.0, state.theta_kc.get(neighbor, 0.0) + math.fsum(updates)),
                )
            lr_global = _adaptive_step(cfg.lr_global, cfg.global_lr_decay, state.total_attempts, cfg.lr_floor_fraction)
            state.theta_global = max(-4.0, min(4.0, state.theta_global + lr_global * err))
            state.theta_recent = (
                cfg.recent_decay * self._recent_momentum(state, ts_sec) + 3.0 * (1.0 - cfg.recent_decay) * err
            )
            state.total_attempts += weight
            if ts_sec is not None:
                state.last_ts_sec = max(ts_sec, state.last_ts_sec if state.last_ts_sec is not None else ts_sec)
            if question_id is not None:
                state.theta_question[question_id] = memory + err
                state.question_attempts[question_id] = state.question_attempts.get(question_id, 0.0) + weight
                state.question_kcs.setdefault(question_id, set()).update(kc_id for kc_id, _ in shares)
                if ts_sec is not None:
                    state.last_question_ts_sec[question_id] = max(
                        ts_sec, state.last_question_ts_sec.get(question_id, ts_sec),
                    )
        elif question_id is not None:
            (kc_id, _), = shares
            questions = state.question_memory.setdefault(kc_id, {})
            old_memory, stamp = questions.get(question_id, (0.0, None))
            decay = _half_life_decay(ts_sec, stamp, _SECONDS_PER_DAY * cfg.practice_half_life_days)
            if ts_sec is not None and (stamp is None or ts_sec > stamp):
                stamp = ts_sec
            questions[question_id] = old_memory * decay + err, stamp
