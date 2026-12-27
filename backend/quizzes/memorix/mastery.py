"""Unified Online Knowledge Tracing & Memory Mastery Estimator (Memorix-KT v3).

Rebuilds UniMind's mastery engine from first principles to unify:
  1. Deconfounded hierarchical 2PL IRT item priors (a_q, b_q) + 3PL guessing floor c_q
  2. Dual-timescale online Bayesian Laplace student ability (long-term + medium drifting)
     with adaptive precision step sizes (solves cold-start slowness & long-sequence drift)
  3. Time-aware multi-scale momentum (explicit dt==0 batch, 10m, 2h, 7d exponential decay)
  4. Online Multi-Timescale Kernel Attention / MIRT in O(d) per step:
       u_long, u_batch, u_sess, u_week, u_pos, u_neg in R^d  -->  dot(u^(k), v_q)
     (closed-form monotonic exponential-decay linear attention over item latent factors)
  5. Online Bayesian per-KC residuals with precision shrinkage, Weibull temporal decay,
     and Memorix-Field knowledge-graph propagation (no uncalibrated win/fail distortion)
  6. Exact per-question repeat memory (recency, outcome, count, residual EMA)
  7. Graceful operation across all regimes:
     - Cold-start / small institution (zero-fit analytical Bayesian 2PL + temporal + KC + repeat)
     - Large population (fit_population: joint 2PL + d-dim MIRT + pair transitions + calibrated
       pure-NumPy linear or tiny MLP readout, zero PyTorch dependency at inference)
"""

from collections import defaultdict
from dataclasses import asdict, dataclass, field
import heapq
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, Hashable, Iterable, List, Optional, Sequence, Tuple

import numpy as np


from quizzes.services.assessment_policy import ASSISTANCE_WEIGHTS

FEATURE_NAMES: Tuple[str, ...] = (
    "b_q",
    "a_q",
    "a_theta_long",
    "a_theta_med",
    "theta_long",
    "std_theta_long",
    "c_guess_boost",
    "dot_long",
    "dot_batch",
    "dot_sess",
    "dot_week",
    "dot_pos",
    "dot_neg",
    "sim_prev_err",
    "sim_prev_err_dt0",
    "pair_shift",
    "m_batch",
    "m_vfast",
    "m_fast",
    "m_med",
    "m_raw_batch",
    "prev_err_dt0",
    "prev_err2_dt0",
    "prev_err_gap",
    "dt0",
    "item_dt0_bias",
    "log_dt",
    "short_gap",
    "long_gap",
    "log_batch_pos",
    "batch_err_mean",
    "batch_y_centered",
    "kc_mean",
    "kc_min",
    "kc_fast_mean",
    "kc_last_dt0",
    "kc_last_recent",
    "same_kc_prev_err",
    "kc_seen_frac",
    "kc_log_count",
    "log_step",
    "mean_total_err",
    "streak_dt0",
    "q_rep_flag",
    "q_rep_log_cnt",
    "q_rep_same_ts",
    "q_rep_imm_same",
    "q_rep_ly_signed",
    "q_rep_last_30d",
    "q_rep_last_1d",
    "q_rep_last_same_ts",
    "q_rep_rate_resid",
    "q_rep_ema_err",
    "q_rep_log_dt",
    "q_rep_first_y",
    "q_rep_x_bq",
)
NUM_FEATURES = len(FEATURE_NAMES)


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, x))))


def _sigmoid_np(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -20.0, 20.0)))


def _silu_np(x: np.ndarray) -> np.ndarray:
    return x * _sigmoid_np(x)


def _logit(p: float) -> float:
    p = min(max(float(p), 0.015), 0.985)
    return math.log(p / (1.0 - p))


@dataclass
class MasteryConfig:
    """Hyperparameters for UnifiedMasteryEstimator v3 (calibrated online Bayesian MIRT-KT)."""

    global_prior: float = 0.70
    prior_strength: float = 10.0
    # Analytical fallback readout weights (used when no population readout is fitted)
    w_global: float = 0.72
    w_med_global: float = 0.28
    w_batch: float = 0.55
    w_vfast: float = 0.20
    w_fast: float = 0.42
    w_med: float = 0.30
    w_recent: float = 0.35  # kept for backward-compat config inspection
    w_kc: float = 0.90
    w_graph: float = 0.40
    w_mirt_long: float = 0.85
    w_mirt_batch: float = 0.35
    w_mirt_sess: float = 0.20
    w_item_repeat: float = 0.75
    w_item_repeat_wrong: float = 1.05
    # Online Bayesian Kalman process-noise & prior precisions
    global_prior_prec: float = 1.0
    global_proc_noise: float = 0.0005
    med_proc_noise: float = 0.015
    kc_prior_prec: float = 3.5
    kc_proc_noise: float = 0.015
    graph_prop_rate: float = 0.08
    mirt_prior_prec: float = 2.0
    mirt_proc_noise: float = 0.0015
    # Time-aware exponential decay constants (seconds)
    batch_decay_same_ts: float = 0.78
    vfast_tau_sec: float = 600.0
    fast_tau_sec: float = 7200.0
    med_tau_sec: float = 7.0 * 86400.0
    # Weibull temporal decay for per-KC mastery residual
    weibull_lambda_days: float = 30.0
    weibull_k: float = 0.823


@dataclass
class StudentMasteryState:
    """Mutable per-student online mastery state (JSON-serializable via to_dict)."""

    # Long-term & medium-horizon Bayesian global ability
    theta_global: float = 0.0
    prec_global: float = 1.0
    theta_med: float = 0.0
    prec_med: float = 1.0
    # Time-aware multi-scale scalar momentum
    m_batch: float = 0.0
    m_raw_batch: float = 0.0
    m_vfast: float = 0.0
    m_fast: float = 0.0
    m_med: float = 0.0
    # Per-KC Bayesian state
    theta_kc: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    kc_prec: Dict[Hashable, float] = field(default_factory=dict)
    kc_fast: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    kc_wins: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    kc_fails: Dict[Hashable, float] = field(default_factory=lambda: defaultdict(float))
    kc_count: Dict[Hashable, int] = field(default_factory=lambda: defaultdict(int))
    kc_last_y: Dict[Hashable, float] = field(default_factory=dict)
    last_kc_ts_sec: Dict[Hashable, float] = field(default_factory=dict)
    # Exact per-question repeat history: q -> [cnt, wins, last_y, last_err, last_ts, ema_err, first_y]
    item_history: Dict[Hashable, List] = field(default_factory=dict)
    # Online MIRT / AKT-Kernel vectors in R^d (lazily initialized when latent_dim > 0)
    u_long: Optional[np.ndarray] = None
    u_prec: Optional[np.ndarray] = None
    u_batch: Optional[np.ndarray] = None
    u_sess: Optional[np.ndarray] = None
    u_week: Optional[np.ndarray] = None
    u_pos: Optional[np.ndarray] = None
    u_neg: Optional[np.ndarray] = None
    # Sequence & session context
    last_ts_sec: Optional[float] = None
    last_question_id: Optional[Hashable] = None
    last_y: float = -1.0
    last_err: float = 0.0
    prev_err: float = 0.0
    last_kcs: Tuple[Hashable, ...] = ()
    last_vq: Optional[np.ndarray] = None
    batch_pos: int = 0
    batch_ok: int = 0
    batch_err_sum: float = 0.0
    step_count: int = 0
    total_err: float = 0.0
    streak: int = 0

    @property
    def theta_recent(self) -> float:
        return self.m_batch + self.m_fast

    def _ensure_mirt(self, d: int, prior_prec: float) -> None:
        if d > 0 and (self.u_long is None or len(self.u_long) != d):
            self.u_long = np.zeros(d, dtype=np.float64)
            self.u_prec = np.full(d, prior_prec, dtype=np.float64)
            self.u_batch = np.zeros(d, dtype=np.float64)
            self.u_sess = np.zeros(d, dtype=np.float64)
            self.u_week = np.zeros(d, dtype=np.float64)
            self.u_pos = np.zeros(d, dtype=np.float64)
            self.u_neg = np.zeros(d, dtype=np.float64)

    def to_dict(self) -> dict:
        out = {
            "theta_global": round(self.theta_global, 6),
            "prec_global": round(self.prec_global, 6),
            "theta_med": round(self.theta_med, 6),
            "theta_recent": round(self.theta_recent, 6),
            "m_batch": round(self.m_batch, 6),
            "m_fast": round(self.m_fast, 6),
            "m_med": round(self.m_med, 6),
            "theta_kc": {str(k): round(v, 6) for k, v in self.theta_kc.items()},
            "kc_wins": {str(k): round(v, 6) for k, v in self.kc_wins.items()},
            "kc_fails": {str(k): round(v, 6) for k, v in self.kc_fails.items()},
            "last_kc_ts_sec": {str(k): v for k, v in self.last_kc_ts_sec.items()},
            "step_count": self.step_count,
            "item_history_count": len(self.item_history),
        }
        if self.u_long is not None:
            out["u_long"] = [round(float(x), 5) for x in self.u_long]
        return out


@dataclass
class LinearReadout:
    """Pure-NumPy standardized logistic regression readout."""

    mean: np.ndarray
    std: np.ndarray
    beta: np.ndarray  # shape (1 + NUM_FEATURES,)

    def predict_one(self, feat: np.ndarray) -> float:
        z = float(self.beta[0] + np.dot((feat - self.mean) / self.std, self.beta[1:]))
        return _sigmoid(z)

    def predict_batch(self, X: np.ndarray) -> np.ndarray:
        z = self.beta[0] + ((X - self.mean) / self.std) @ self.beta[1:]
        return _sigmoid_np(z)


@dataclass
class MLPReadout:
    """Pure-NumPy 2-layer SiLU MLP readout (zero PyTorch dependency at inference)."""

    mean: np.ndarray
    std: np.ndarray
    W1: np.ndarray
    b1: np.ndarray
    W2: np.ndarray
    b2: np.ndarray
    W3: np.ndarray
    b3: np.ndarray

    def predict_one(self, feat: np.ndarray) -> float:
        h = (feat - self.mean) / self.std
        h = _silu_np(h @ self.W1 + self.b1)
        h = _silu_np(h @ self.W2 + self.b2)
        z = float((h @ self.W3 + self.b3).item())
        return _sigmoid(z)

    def predict_batch(self, X: np.ndarray) -> np.ndarray:
        preds = np.empty(len(X), dtype=np.float32)
        for s in range(0, len(X), 32768):
            e = min(len(X), s + 32768)
            h = (X[s:e] - self.mean) / self.std
            h = _silu_np(h @ self.W1 + self.b1)
            h = _silu_np(h @ self.W2 + self.b2)
            preds[s:e] = _sigmoid_np((h @ self.W3 + self.b3).ravel())
        return preds


Attempt = (Tuple[Hashable, Tuple[Hashable, ...], int, Optional[float]]
           | Tuple[Hashable, Tuple[Hashable, ...], int, float, float])


def replay_attempts(model, sequence):
    """Expose only outcomes visible before the next submission, including during calibration."""
    state = StudentMasteryState()
    pending = []
    for index, (item, kcs, y, submitted, *available) in enumerate(sequence):
        if not kcs:
            continue
        while pending and pending[0][0] < submitted:
            _, _, question, points, result, ts = heapq.heappop(pending)
            model.update_question(state, points, bool(result), question_id=question, ts_sec=ts)
        yield state, item, kcs, y, submitted
        if available:
            heapq.heappush(pending, (available[0], index, item, kcs, y, submitted))
        else:
            model.update_question(state, kcs, bool(y), question_id=item, ts_sec=submitted)


class UnifiedMasteryEstimator:
    """Calibrated online mastery predictor unifying 2PL/MIRT, AKT-Kernel, Weibull decay & BEP."""

    def __init__(
        self,
        config: Optional[MasteryConfig] = None,
        kc_priors: Optional[Dict[Hashable, float]] = None,
        question_priors: Optional[Dict[Hashable, float]] = None,
        kc_graph: Optional[Dict[Hashable, List[Tuple[Hashable, float]]]] = None,
        *,
        question_discriminations: Optional[Dict[Hashable, float]] = None,
        question_guessing: Optional[Dict[Hashable, float]] = None,
        question_dt0_bias: Optional[Dict[Hashable, float]] = None,
        item_vectors: Optional[Dict[Hashable, np.ndarray]] = None,
        kc_vectors: Optional[Dict[Hashable, np.ndarray]] = None,
        pair_transitions: Optional[Dict[Tuple[Hashable, Hashable], Tuple[float, float]]] = None,
        readout: Optional[object] = None,
        global_logit_override: Optional[float] = None,
        question_bias_override: Optional[Dict[Hashable, float]] = None,
        kc_bias_override: Optional[Dict[Hashable, float]] = None,
    ):
        self.config = config or MasteryConfig()
        self.g_logit = (
            float(global_logit_override)
            if global_logit_override is not None
            else _logit(self.config.global_prior)
        )
        if kc_bias_override is not None:
            self.kc_bias: Dict[Hashable, float] = dict(kc_bias_override)
        else:
            self.kc_bias = {
                k: _logit(p) - self.g_logit for k, p in (kc_priors or {}).items()
            }
        if question_bias_override is not None:
            self.question_bias: Dict[Hashable, float] = dict(question_bias_override)
        else:
            self.question_bias = {
                q: _logit(p) - self.g_logit for q, p in (question_priors or {}).items()
            }
        self.question_disc: Dict[Hashable, float] = {
            q: max(0.15, min(3.5, float(a)))
            for q, a in (question_discriminations or {}).items()
        }
        self.question_guess: Dict[Hashable, float] = {
            q: max(0.0, min(0.35, float(c)))
            for q, c in (question_guessing or {}).items()
        }
        self.question_dt0_bias: Dict[Hashable, float] = dict(question_dt0_bias or {})
        self.item_vectors: Dict[Hashable, np.ndarray] = dict(item_vectors or {})
        self.kc_vectors: Dict[Hashable, np.ndarray] = dict(kc_vectors or {})
        self.pair_transitions: Dict[Tuple[Hashable, Hashable], Tuple[float, float]] = dict(
            pair_transitions or {}
        )
        self.readout = readout

        # Detect latent MIRT dimensionality
        sample_vec = next(iter(self.item_vectors.values()), None)
        if sample_vec is None:
            sample_vec = next(iter(self.kc_vectors.values()), None)
        self.latent_dim: int = int(len(sample_vec)) if sample_vec is not None else 0
        self._zero_vec = np.zeros(self.latent_dim, dtype=np.float64) if self.latent_dim else None

        # Normalize outgoing neighbor weights per KC
        self.kc_graph: Dict[Hashable, List[Tuple[Hashable, float]]] = {}
        for src, edges in (kc_graph or {}).items():
            pos = [(dst, float(w)) for dst, w in edges if w > 0]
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
        """Fit empirical-Bayes population priors from (question_id, kc_id, correct) tuples."""
        cfg = config or MasteryConfig()
        q_cnt: Dict[Hashable, List[int]] = defaultdict(lambda: [0, 0])
        c_cnt: Dict[Hashable, List[int]] = defaultdict(lambda: [0, 0])
        q_kcs: Dict[Hashable, set] = defaultdict(set)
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
                q_kcs[q].add(c)
        gmean = (tot_ok / tot_n) if tot_n else cfg.global_prior
        m = cfg.prior_strength
        cfg_fitted = MasteryConfig(**{**cfg.__dict__, "global_prior": gmean})
        kc_priors = {c: (ok + m * gmean) / (n + m) for c, (ok, n) in c_cnt.items()}
        q_priors = {}
        for q, (ok, n) in q_cnt.items():
            parent = sum(kc_priors[c] for c in q_kcs[q]) / len(q_kcs[q]) if q_kcs[q] else gmean
            q_priors[q] = (ok + 15.0 * parent) / (n + 15.0)
        return cls(config=cfg_fitted, kc_priors=kc_priors, question_priors=q_priors, kc_graph=kc_graph)

    @classmethod
    def fit_population(
        cls,
        sequences: Sequence[Sequence[Attempt]],
        *,
        config: Optional[MasteryConfig] = None,
        kc_graph: Optional[Dict[Hashable, List[Tuple[Hashable, float]]]] = None,
        latent_dim: int = 24,
        n_irt_iters: int = 12,
        n_mirt_iters: int = 12,
        fit_pair_transitions: bool = True,
        readout_mode: Optional[str] = "linear",
        calibration_sequences: Optional[
            Sequence[Sequence[Attempt]]
        ] = None,
        seed: int = 20261203,
    ) -> "UnifiedMasteryEstimator":
        """Fit joint deconfounded 2PL IRT + d-dim MIRT + pair transitions + optional readout.

        Each sequence is a chronological list of `(question_id, kc_ids_tuple, correct_01, ts_sec[, available_at])`
        belonging to one training student. If `calibration_sequences` is supplied, the readout
        is fitted strictly out-of-fold on those students; otherwise readout is skipped unless
        explicitly requested on a held-out calibration split.
        """
        cfg = config or MasteryConfig()
        # Index unique items & KCs
        q_to_idx: Dict[Hashable, int] = {}
        kc_to_idx: Dict[Hashable, int] = {}
        idx_to_q: List[Hashable] = []
        idx_to_kc: List[Hashable] = []

        u_list: List[int] = []
        q_list: List[int] = []
        kc0_list: List[int] = []
        y_list: List[float] = []
        ts_list: List[float] = []
        available_list: List[float] = []
        bounds: List[int] = [0]

        for u_id, seq in enumerate(sequences):
            if not seq:
                continue
            for item, kcs, y, ts, *available in seq:
                if not kcs:
                    continue
                qi = q_to_idx.get(item)
                if qi is None:
                    qi = len(idx_to_q)
                    q_to_idx[item] = qi
                    idx_to_q.append(item)
                k0 = kcs[0]
                ki = kc_to_idx.get(k0)
                if ki is None:
                    ki = len(idx_to_kc)
                    kc_to_idx[k0] = ki
                    idx_to_kc.append(k0)
                for kc in kcs[1:]:
                    if kc not in kc_to_idx:
                        kc_to_idx[kc] = len(idx_to_kc)
                        idx_to_kc.append(kc)
                u_list.append(u_id)
                q_list.append(qi)
                kc0_list.append(ki)
                y_list.append(1.0 if y else 0.0)
                ts_list.append(float(ts) if ts is not None else -1.0)
                available_list.append(available[0] if available else -1.0)
            bounds.append(len(q_list))

        n_events = len(y_list)
        if n_events == 0:
            return cls(config=cfg, kc_graph=kc_graph)

        n_u = len(sequences)
        n_q = len(idx_to_q)
        n_kc = len(idx_to_kc)
        u_arr = np.asarray(u_list, dtype=np.int32)
        q_arr = np.asarray(q_list, dtype=np.int32)
        kc0_arr = np.asarray(kc0_list, dtype=np.int32)
        y_arr = np.asarray(y_list, dtype=np.float32)
        ts_arr = np.asarray(ts_list, dtype=np.float64)
        bounds_arr = np.asarray(bounds, dtype=np.int64)

        gmean = float(np.clip(y_arr.mean(), 0.02, 0.98))
        mu = float(math.log(gmean / (1.0 - gmean)))
        cfg_fitted = MasteryConfig(**{**cfg.__dict__, "global_prior": gmean})

        # Hierarchical KC priors
        kc_cnt = np.bincount(kc0_arr, minlength=n_kc)
        kc_ok = np.bincount(kc0_arr, weights=y_arr, minlength=n_kc)
        kc_p = (kc_ok + cfg.prior_strength * gmean) / (kc_cnt + cfg.prior_strength)
        kc_b = np.log(np.clip(kc_p, 0.015, 0.985) / (1.0 - np.clip(kc_p, 0.015, 0.985))) - mu

        q_cnt = np.bincount(q_arr, minlength=n_q)
        q_kc0 = np.zeros(n_q, dtype=np.int32)
        q_kc0[q_arr] = kc0_arr
        b_prior = kc_b[q_kc0]

        # 1. Joint MAP 2PL IRT: logit P(y=1) = mu + a_q * theta_u + b_q
        theta = np.zeros(n_u, dtype=np.float64)
        b = b_prior.copy()
        a = np.ones(n_q, dtype=np.float64)
        reg_u, reg_b, reg_a = 1.0, 8.0, 25.0

        for it in range(n_irt_iters):
            z = mu + a[q_arr] * theta[u_arr] + b[q_arr]
            p = _sigmoid_np(z)
            w = np.clip(p * (1.0 - p), 1e-4, 0.25)
            err = y_arr - p
            g_b = np.bincount(q_arr, weights=err, minlength=n_q) - reg_b * (b - b_prior)
            h_b = np.bincount(q_arr, weights=w, minlength=n_q) + reg_b
            b += np.clip(g_b / h_b, -1.5, 1.5)

            z = mu + a[q_arr] * theta[u_arr] + b[q_arr]
            p = _sigmoid_np(z)
            w = np.clip(p * (1.0 - p), 1e-4, 0.25)
            err = y_arr - p
            aq = a[q_arr]
            g_u = np.bincount(u_arr, weights=err * aq, minlength=n_u) - reg_u * theta
            h_u = np.bincount(u_arr, weights=w * aq * aq, minlength=n_u) + reg_u
            theta += np.clip(g_u / h_u, -1.5, 1.5)

            active_u = np.bincount(u_arr, minlength=n_u) > 0
            th_m = float(theta[active_u].mean()) if active_u.any() else 0.0
            th_s = max(float(theta[active_u].std()) if active_u.any() else 1.0, 1e-6)
            b += a * th_m
            theta = (theta - th_m) / th_s
            a *= th_s

            if it >= 2 and n_events >= 500:
                z = mu + a[q_arr] * theta[u_arr] + b[q_arr]
                p = _sigmoid_np(z)
                w = np.clip(p * (1.0 - p), 1e-4, 0.25)
                err = y_arr - p
                th = theta[u_arr]
                g_a = np.bincount(q_arr, weights=err * th, minlength=n_q) - reg_a * (a - 1.0)
                h_a = np.bincount(q_arr, weights=w * th * th, minlength=n_q) + reg_a
                a = np.clip(a + np.clip(g_a / h_a, -0.5, 0.5), 0.15, 3.5)

        # 3PL low-ability guessing floor hint
        z2 = mu + a[q_arr] * theta[u_arr] + b[q_arr]
        p2 = _sigmoid_np(z2)
        low_mask = p2 < 0.35
        q_low_n = np.bincount(q_arr[low_mask], minlength=n_q)
        q_low_err = np.bincount(q_arr[low_mask], weights=(y_arr[low_mask] - p2[low_mask]), minlength=n_q)
        c_guess = np.clip(q_low_err / (q_low_n + 40.0), 0.0, 0.30)

        # 2. Optional d-dim residual MIRT factors
        item_vectors: Dict[Hashable, np.ndarray] = {}
        kc_vectors: Dict[Hashable, np.ndarray] = {}
        dot = np.zeros(n_events, dtype=np.float32)

        if latent_dim > 0 and n_events >= 2000 and n_mirt_iters > 0:
            rng = np.random.default_rng(seed)
            base_z = z2.astype(np.float32)
            U = rng.normal(0.0, 0.12, (n_u, latent_dim)).astype(np.float32)
            V = rng.normal(0.0, 0.12, (n_q, latent_dim)).astype(np.float32)
            reg_um, reg_vm = 2.0, 10.0
            chunk = 500_000

            for _ in range(n_mirt_iters):
                for s in range(0, n_events, chunk):
                    e = min(n_events, s + chunk)
                    dot[s:e] = np.einsum("ij,ij->i", U[u_arr[s:e]], V[q_arr[s:e]])
                p = _sigmoid_np(base_z + dot).astype(np.float32)
                err = (y_arr - p).astype(np.float32)
                w = np.clip(p * (1.0 - p), 1e-4, 0.25).astype(np.float32)

                for k in range(latent_dim):
                    uk = U[u_arr, k]
                    g = np.bincount(q_arr, weights=err * uk, minlength=n_q) - reg_vm * V[:, k]
                    h = np.bincount(q_arr, weights=w * uk * uk, minlength=n_q) + reg_vm
                    V[:, k] += np.clip(g / h, -0.5, 0.5).astype(np.float32)

                for s in range(0, n_events, chunk):
                    e = min(n_events, s + chunk)
                    dot[s:e] = np.einsum("ij,ij->i", U[u_arr[s:e]], V[q_arr[s:e]])
                p = _sigmoid_np(base_z + dot).astype(np.float32)
                err = (y_arr - p).astype(np.float32)
                w = np.clip(p * (1.0 - p), 1e-4, 0.25).astype(np.float32)

                for k in range(latent_dim):
                    vk = V[q_arr, k]
                    g = np.bincount(u_arr, weights=err * vk, minlength=n_u) - reg_um * U[:, k]
                    h = np.bincount(u_arr, weights=w * vk * vk, minlength=n_u) + reg_um
                    U[:, k] += np.clip(g / h, -0.5, 0.5).astype(np.float32)

                stds = np.maximum(U.std(axis=0), 1e-4)
                U /= stds
                V *= stds

            for s in range(0, n_events, chunk):
                e = min(n_events, s + chunk)
                dot[s:e] = np.einsum("ij,ij->i", U[u_arr[s:e]], V[q_arr[s:e]])

            V_kc = np.zeros((n_kc, latent_dim), dtype=np.float32)
            kc_wsum = np.zeros(n_kc, dtype=np.float32)
            for qi in range(n_q):
                if q_cnt[qi] > 0:
                    item_vectors[idx_to_q[qi]] = V[qi].astype(np.float64)
                    wt = math.log1p(q_cnt[qi])
                    ki = q_kc0[qi]
                    V_kc[ki] += wt * V[qi]
                    kc_wsum[ki] += wt
            V_kc /= np.maximum(kc_wsum[:, None], 1.0)
            for ki in range(n_kc):
                if kc_wsum[ki] > 0:
                    kc_vectors[idx_to_kc[ki]] = V_kc[ki].astype(np.float64)

        # 3. Item-specific dt==0 bias & consecutive dt==0 item-pair transitions
        dt = np.empty(n_events, dtype=np.float64)
        dt[1:] = ts_arr[1:] - ts_arr[:-1]
        valid_prev = np.ones(n_events, dtype=bool)
        valid_prev[bounds_arr[:-1][bounds_arr[:-1] < n_events]] = False
        valid_prev[1:] &= np.asarray(available_list[:-1]) < ts_arr[1:]
        dt[~valid_prev] = -1.0
        dt0_mask = valid_prev & (ts_arr >= 0) & (dt == 0.0)

        p_full = _sigmoid_np(z2 + dot)
        err_full = y_arr - p_full
        w_full = np.clip(p_full * (1.0 - p_full), 1e-4, 0.25)
        q_dt0_bias_arr = np.bincount(q_arr[dt0_mask], weights=err_full[dt0_mask], minlength=n_q) / (
            np.bincount(q_arr[dt0_mask], weights=w_full[dt0_mask], minlength=n_q) + 30.0
        )
        question_dt0_bias = {
            idx_to_q[qi]: float(q_dt0_bias_arr[qi])
            for qi in range(n_q)
            if abs(q_dt0_bias_arr[qi]) > 1e-4
        }

        pair_transitions: Dict[Tuple[Hashable, Hashable], Tuple[float, float]] = {}
        if fit_pair_transitions and dt0_mask.any():
            p0 = _sigmoid_np(mu + b[q_arr])
            err0 = y_arr - p0
            idxs = np.flatnonzero(dt0_mask)
            pq = q_arr[idxs - 1].astype(np.int64)
            cq = q_arr[idxs].astype(np.int64)
            stride = int(n_q) + 1
            keys = pq * stride + cq
            uniq, inv = np.unique(keys, return_inverse=True)
            cnt = np.bincount(inv)
            y_prev = y_arr[idxs - 1]
            e_cur = err0[idxs]
            s1 = np.bincount(inv, weights=e_cur * y_prev) / (np.bincount(inv, weights=y_prev) + 25.0)
            s0 = np.bincount(inv, weights=e_cur * (1.0 - y_prev)) / (
                np.bincount(inv, weights=(1.0 - y_prev)) + 25.0
            )
            for k_i in np.flatnonzero(cnt >= 5):
                key_val = int(uniq[k_i])
                pair_transitions[(idx_to_q[key_val // stride], idx_to_q[key_val % stride])] = (
                    float(s0[k_i]),
                    float(s1[k_i]),
                )

        model = cls(
            config=cfg_fitted,
            kc_graph=kc_graph,
            question_discriminations={idx_to_q[qi]: float(a[qi]) for qi in range(n_q)},
            question_guessing={idx_to_q[qi]: float(c_guess[qi]) for qi in range(n_q) if c_guess[qi] > 1e-4},
            question_dt0_bias=question_dt0_bias,
            item_vectors=item_vectors,
            kc_vectors=kc_vectors,
            pair_transitions=pair_transitions,
            global_logit_override=mu,
            question_bias_override={idx_to_q[qi]: float(b[qi]) for qi in range(n_q)},
            kc_bias_override={idx_to_kc[ki]: float(kc_b[ki]) for ki in range(n_kc)},
        )

        if calibration_sequences is not None and readout_mode in ("linear", "mlp"):
            model.fit_readout(calibration_sequences, mode=readout_mode, seed=seed)

        return model

    def fit_readout(
        self,
        sequences: Sequence[Sequence[Attempt]],
        *,
        mode: str = "linear",
        l2: float = 150.0,
        seed: int = 20261203,
    ) -> None:
        """Fit a calibrated pure-NumPy linear or tiny MLP readout on held-out calibration students."""
        feats: List[np.ndarray] = []
        labels: List[float] = []
        saved_readout = self.readout
        self.readout = None
        try:
            for seq in sequences:
                for st, item, kcs, y, ts in replay_attempts(self, seq):
                    f, _ = self._extract_features_and_cache(st, kcs, question_id=item, ts_sec=ts)
                    feats.append(f)
                    labels.append(1.0 if y else 0.0)
        finally:
            self.readout = saved_readout

        if len(labels) < 100:
            return

        X = np.asarray(feats, dtype=np.float32)
        y = np.asarray(labels, dtype=np.float64)
        mean = X.mean(axis=0).astype(np.float64)
        std = np.maximum(X.std(axis=0), 1e-4).astype(np.float64)

        if mode == "linear":
            Xs = np.column_stack((np.ones(len(X), dtype=np.float64), (X - mean) / std))
            beta = np.zeros(Xs.shape[1], dtype=np.float64)
            pen = np.eye(Xs.shape[1], dtype=np.float64) * float(l2)
            pen[0, 0] = 0.0
            for _ in range(10):
                p = _sigmoid_np(Xs @ beta)
                g = Xs.T @ (p - y) + pen @ beta
                w = np.clip(p * (1.0 - p), 1e-4, 0.25)
                H = (Xs.T * w) @ Xs + pen
                beta -= np.linalg.solve(H, g)
            self.readout = LinearReadout(mean=mean, std=std, beta=beta)
        elif mode == "mlp":
            import torch
            import torch.nn as nn

            torch.manual_seed(seed)
            Xt = torch.from_numpy(((X - mean) / std).astype(np.float32))
            yt = torch.from_numpy(y.astype(np.float32))
            net = nn.Sequential(
                nn.Linear(X.shape[1], 64),
                nn.SiLU(),
                nn.Linear(64, 32),
                nn.SiLU(),
                nn.Linear(32, 1),
            )
            opt = torch.optim.AdamW(net.parameters(), lr=2.5e-3, weight_decay=2e-3)
            sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=8)
            loss_fn = nn.BCEWithLogitsLoss()
            bs = 4096
            n = len(Xt)
            for _ in range(8):
                perm = torch.randperm(n)
                for s in range(0, n, bs):
                    idx = perm[s : s + bs]
                    opt.zero_grad()
                    loss = loss_fn(net(Xt[idx]).squeeze(-1), yt[idx])
                    loss.backward()
                    opt.step()
                sched.step()
            self.readout = MLPReadout(
                mean=mean.astype(np.float32),
                std=std.astype(np.float32),
                W1=net[0].weight.detach().numpy().T.astype(np.float32),
                b1=net[0].bias.detach().numpy().astype(np.float32),
                W2=net[2].weight.detach().numpy().T.astype(np.float32),
                b2=net[2].bias.detach().numpy().astype(np.float32),
                W3=net[4].weight.detach().numpy().T.astype(np.float32),
                b3=net[4].bias.detach().numpy().astype(np.float32),
            )
        else:
            raise ValueError(f"Unsupported readout mode: {mode}")

    # ── Helpers ──────────────────────────────────────────────────

    def _weibull_decay(self, state: StudentMasteryState, kc_id: Hashable, ts_sec: Optional[float]) -> float:
        if ts_sec is None or kc_id not in state.last_kc_ts_sec:
            return 1.0
        dt_days = max(0.0, (ts_sec - state.last_kc_ts_sec[kc_id]) / 86400.0)
        if dt_days <= 0.0:
            return 1.0
        lam = max(0.1, self.config.weibull_lambda_days)
        k = max(0.1, min(5.0, self.config.weibull_k))
        return math.exp(-((dt_days / lam) ** k))

    def _item_bias(self, question_id: Optional[Hashable], kc_id: Hashable) -> float:
        if question_id is not None and question_id in self.question_bias:
            return self.question_bias[question_id]
        return self.kc_bias.get(kc_id, 0.0)

    def _question_params(
        self, question_id: Optional[Hashable], kcs: Tuple[Hashable, ...]
    ) -> Tuple[float, float, float, float, Optional[np.ndarray]]:
        if question_id is not None and question_id in self.question_bias:
            bq = self.question_bias[question_id]
            aq = self.question_disc.get(question_id, 1.0)
            cq = self.question_guess.get(question_id, 0.0)
            q_d0b = self.question_dt0_bias.get(question_id, 0.0)
        else:
            bq = sum(self.kc_bias.get(k, 0.0) for k in kcs) / len(kcs)
            aq = self.question_disc.get(question_id, 1.0) if question_id is not None else 1.0
            cq = self.question_guess.get(question_id, 0.0) if question_id is not None else 0.0
            q_d0b = 0.0

        vq: Optional[np.ndarray] = None
        if self.latent_dim > 0:
            if question_id is not None and question_id in self.item_vectors:
                vq = self.item_vectors[question_id]
            else:
                vecs = [self.kc_vectors[k] for k in kcs if k in self.kc_vectors]
                vq = (sum(vecs) / len(vecs)) if vecs else self._zero_vec
        return bq, aq, cq, q_d0b, vq

    def _time_decays(self, state: StudentMasteryState, ts_sec: Optional[float]):
        cfg = self.config
        dt = (
            (ts_sec - state.last_ts_sec)
            if (ts_sec is not None and state.last_ts_sec is not None and ts_sec >= state.last_ts_sec)
            else None
        )
        if dt is None:
            # No timestamps provided: gentle step-based fallback
            return None, 0.0, 0.0, 0.78, 0.90, 0.94, 0.96
        if dt == 0.0:
            return 0.0, 1.0, cfg.batch_decay_same_ts, 0.80, 0.90, 0.96, 0.97
        d_vf = 0.75 * math.exp(-dt / cfg.vfast_tau_sec)
        d_f = 0.88 * math.exp(-dt / cfg.fast_tau_sec)
        d_m = 0.95 * math.exp(-dt / cfg.med_tau_sec)
        d_pn = 0.96 * math.exp(-dt / (14.0 * 86400.0))
        return dt, 0.0, 0.0, d_vf, d_f, d_m, d_pn

    def _extract_features_and_cache(
        self,
        state: StudentMasteryState,
        kcs: Tuple[Hashable, ...],
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
    ) -> Tuple[np.ndarray, dict]:
        cfg = self.config
        nk = len(kcs)
        bq, aq, cq, q_d0b, vq = self._question_params(question_id, kcs)
        dt, dt0, d_b, d_vf, d_f, d_m, d_pn = self._time_decays(state, ts_sec)

        m_batch = state.m_batch * d_b
        m_raw_batch = state.m_raw_batch * d_b
        m_vfast = state.m_vfast * d_vf
        m_fast = state.m_fast * d_f
        m_med = state.m_med * d_m
        batch_pos = (state.batch_pos + 1) if dt0 else 0

        # MIRT / AKT-Kernel dot products
        dot_long = dot_batch = dot_sess = dot_week = dot_pos = dot_neg = sim_prev = 0.0
        if self.latent_dim > 0 and vq is not None:
            state._ensure_mirt(self.latent_dim, cfg.mirt_prior_prec)
            dot_long = float(np.dot(state.u_long, vq))
            dot_batch = float(np.dot(state.u_batch, vq)) * d_b
            dot_sess = float(np.dot(state.u_sess, vq)) * d_f
            dot_week = float(np.dot(state.u_week, vq)) * d_m
            dot_pos = float(np.dot(state.u_pos, vq)) * d_pn
            dot_neg = float(np.dot(state.u_neg, vq)) * d_pn
            if state.last_vq is not None:
                sim_prev = float(np.dot(state.last_vq, vq))

        pair_shift = 0.0
        if dt0 and state.last_question_id is not None and question_id is not None:
            ps = self.pair_transitions.get((state.last_question_id, question_id))
            if ps is not None:
                pair_shift = ps[1] if state.last_y > 0.5 else ps[0]

        # Per-KC Bayesian residuals + Weibull decay + KC-graph propagation
        kc_vals = []
        graph_delta = 0.0
        kc_fast_mean = kc_seen_frac = kc_last_dt0 = kc_last_rec = kc_cnt_mean = 0.0
        for kc in kcs:
            dec = self._weibull_decay(state, kc, ts_sec)
            kc_vals.append(state.theta_kc.get(kc, 0.0) * dec)
            nbs = self.kc_graph.get(kc, ())
            if nbs:
                graph_delta += sum(
                    w * state.theta_kc[nb] * self._weibull_decay(state, nb, ts_sec)
                    for nb, w in nbs
                    if nb in state.theta_kc
                )
            cnt = state.kc_count.get(kc, 0)
            if cnt > 0:
                kc_seen_frac += 1.0
                kc_cnt_mean += math.log1p(cnt)
                last_k_ts = state.last_kc_ts_sec.get(kc)
                dt_k = (
                    max(0.0, ts_sec - last_k_ts)
                    if (ts_sec is not None and last_k_ts is not None)
                    else 1e9
                )
                kc_fast_mean += state.kc_fast.get(kc, 0.0) * math.exp(-dt_k / (3.0 * 86400.0))
                ly_k = state.kc_last_y.get(kc, 0.5)
                if dt_k == 0.0:
                    kc_last_dt0 += 1.0 if ly_k > 0.5 else -1.0
                elif dt_k < 3600.0:
                    kc_last_rec += (1.0 if ly_k > 0.5 else -1.0) * math.exp(-dt_k / 1800.0)
        kc_mean = sum(kc_vals) / nk
        kc_min = min(kc_vals)
        graph_delta /= nk
        kc_seen_frac /= nk
        kc_cnt_mean /= nk
        kc_fast_mean /= nk
        kc_last_dt0 /= nk
        kc_last_rec /= nk
        same_kc_prev = 1.0 if (state.last_kcs and any(k in state.last_kcs for k in kcs)) else 0.0

        # Exact item repeat memory
        qh = state.item_history.get(question_id) if question_id is not None else None
        if qh is not None:
            q_c, q_w, q_ly, _q_lerr, q_lts, q_ema, q_fy = qh
            dt_q_sec = max(0.0, ts_sec - q_lts) if (ts_sec is not None and q_lts is not None) else 0.0
            dt_q_days = dt_q_sec / 86400.0
            q_rep_flag = 1.0
            q_rep_cnt = math.log1p(q_c)
            q_rep_same_ts = 1.0 if (ts_sec is not None and q_lts is not None and dt_q_sec == 0.0) else 0.0
            q_rep_imm_same = 1.0 if (state.last_question_id == question_id) else 0.0
            q_rep_ly_signed = 2.0 * q_ly - 1.0
            q_rep_last_30d = q_rep_ly_signed * math.exp(-dt_q_days / 30.0)
            q_rep_last_1d = q_rep_ly_signed * math.exp(-dt_q_days / 1.0)
            q_rep_last_same_ts = q_rep_ly_signed * q_rep_same_ts
            q_rep_rate = (q_w - q_c * _sigmoid(self.g_logit + bq)) / (q_c + 2.0)
            q_rep_ema = q_ema
            q_rep_log_dt = math.log1p(dt_q_days)
            q_rep_fy = 2.0 * q_fy - 1.0
        else:
            q_rep_flag = q_rep_cnt = q_rep_same_ts = q_rep_imm_same = 0.0
            q_rep_ly_signed = q_rep_last_30d = q_rep_last_1d = q_rep_last_same_ts = 0.0
            q_rep_rate = q_rep_ema = q_rep_log_dt = q_rep_fy = 0.0

        log_dt = math.log1p(dt) if dt is not None else 0.0
        short_gap = 1.0 if (dt is not None and 0.0 < dt <= 60.0) else 0.0
        long_gap = 1.0 if (dt is not None and dt > 86400.0) else 0.0

        z_2pl = self.g_logit + bq + aq * state.theta_global
        p_2pl_mirt = _sigmoid(z_2pl + dot_long)

        feat = np.array(
            (
                bq,
                aq,
                aq * state.theta_global,
                aq * state.theta_med,
                state.theta_global,
                1.0 / math.sqrt(max(state.prec_global, 1e-4)),
                cq * (1.0 - p_2pl_mirt),
                dot_long,
                dot_batch,
                dot_sess,
                dot_week,
                dot_pos,
                dot_neg,
                sim_prev * state.last_err,
                sim_prev * state.last_err * dt0,
                pair_shift,
                m_batch,
                m_vfast,
                m_fast,
                m_med,
                m_raw_batch,
                state.last_err * dt0,
                state.prev_err * dt0,
                state.last_err * (1.0 - dt0),
                dt0,
                q_d0b * dt0,
                log_dt,
                short_gap,
                long_gap,
                math.log1p(batch_pos),
                (state.batch_err_sum / (batch_pos + 1.0)) if dt0 else 0.0,
                (state.batch_ok / batch_pos - 0.8) if (dt0 and batch_pos > 0) else 0.0,
                kc_mean,
                kc_min,
                kc_fast_mean,
                kc_last_dt0,
                kc_last_rec,
                same_kc_prev * state.last_err,
                kc_seen_frac,
                kc_cnt_mean,
                math.log1p(state.step_count),
                state.total_err / (state.step_count + 5.0),
                max(-6, min(6, state.streak)) * dt0,
                q_rep_flag,
                q_rep_cnt,
                q_rep_same_ts,
                q_rep_imm_same,
                q_rep_ly_signed,
                q_rep_last_30d,
                q_rep_last_1d,
                q_rep_last_same_ts,
                q_rep_rate,
                q_rep_ema,
                q_rep_log_dt,
                q_rep_fy,
                q_rep_flag * bq,
            ),
            dtype=np.float32,
        )

        cache = {
            "bq": bq,
            "aq": aq,
            "cq": cq,
            "vq": vq,
            "dt0": dt0,
            "d_b": d_b,
            "d_vf": d_vf,
            "d_f": d_f,
            "d_m": d_m,
            "d_pn": d_pn,
            "m_batch": m_batch,
            "m_vfast": m_vfast,
            "m_fast": m_fast,
            "m_med": m_med,
            "dot_long": dot_long,
            "dot_batch": dot_batch,
            "dot_sess": dot_sess,
            "kc_mean": kc_mean,
            "graph_delta": graph_delta,
            "q_rep_flag": q_rep_flag,
            "q_rep_last_30d": q_rep_last_30d,
            "q_rep_cnt": q_rep_cnt,
            "pair_shift": pair_shift,
        }
        return feat, cache

    def _analytical_predict(self, state: StudentMasteryState, cache: dict) -> float:
        cfg = self.config
        aq = cache["aq"]
        z = (
            self.g_logit
            + cache["bq"]
            + aq * (cfg.w_global * state.theta_global + cfg.w_med_global * state.theta_med)
            + cfg.w_batch * cache["m_batch"]
            + cfg.w_vfast * cache["m_vfast"]
            + cfg.w_fast * cache["m_fast"]
            + cfg.w_med * cache["m_med"]
            + cfg.w_kc * cache["kc_mean"]
            + cfg.w_graph * cache["graph_delta"]
            + cfg.w_mirt_long * cache["dot_long"]
            + cfg.w_mirt_batch * cache["dot_batch"]
            + cfg.w_mirt_sess * cache["dot_sess"]
            + 0.35 * cache["pair_shift"]
        )
        if cache["q_rep_flag"] > 0.5:
            q_sig = cache["q_rep_last_30d"]
            z += (cfg.w_item_repeat if q_sig >= 0 else cfg.w_item_repeat_wrong) * q_sig
        p = _sigmoid(z)
        cq = cache["cq"]
        return (cq + (1.0 - cq) * p) if cq > 0.0 else p

    def _predict_with_cache(
        self,
        state: StudentMasteryState,
        kcs: Tuple[Hashable, ...],
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
    ) -> Tuple[float, dict]:
        feat, cache = self._extract_features_and_cache(
            state, kcs, question_id=question_id, ts_sec=ts_sec
        )
        if self.readout is not None:
            p = self.readout.predict_one(feat)
            if cache["graph_delta"] != 0.0:
                p = _sigmoid(_logit(p) + self.config.w_graph * cache["graph_delta"])
            return p, cache
        return self._analytical_predict(state, cache), cache

    def _apply_observation(
        self,
        state: StudentMasteryState,
        kcs: Tuple[Hashable, ...],
        is_correct: bool,
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
        assistance: str = "independent",
        primary_step: bool = True,
        cache: Optional[dict] = None,
    ) -> None:
        weight = ASSISTANCE_WEIGHTS.get(assistance, 0.0)
        if weight <= 0.0:
            return
        cfg = self.config
        y = 1.0 if is_correct else 0.0
        if cache is None:
            _, cache = self._extract_features_and_cache(
                state, kcs, question_id=question_id, ts_sec=ts_sec
            )
        bq = cache["bq"]
        aq = cache["aq"]
        vq = cache["vq"]
        dt0 = cache["dt0"]
        nk = len(kcs)
        sh = 1.0 / nk

        # 1. Advance time-decayed momentum & MIRT kernel states
        if primary_step:
            state.m_batch *= cache["d_b"]
            state.m_raw_batch *= cache["d_b"]
            state.m_vfast *= cache["d_vf"]
            state.m_fast *= cache["d_f"]
            state.m_med *= cache["d_m"]
            if dt0:
                state.batch_pos += 1
            else:
                state.batch_pos = 0
                state.batch_ok = 0
                state.batch_err_sum = 0.0

            if self.latent_dim > 0 and vq is not None:
                state._ensure_mirt(self.latent_dim, cfg.mirt_prior_prec)
                state.u_batch *= cache["d_b"]
                state.u_sess *= cache["d_f"]
                state.u_week *= cache["d_m"]
                state.u_pos *= cache["d_pn"]
                state.u_neg *= cache["d_pn"]

            # 2. Online Bayesian Laplace update for global long-term & medium ability
            p_l = _sigmoid(self.g_logit + bq + aq * state.theta_global)
            w_l = max(1e-4, p_l * (1.0 - p_l)) * weight
            state.prec_global = (
                1.0 / (1.0 / max(state.prec_global, 1e-4) + cfg.global_proc_noise)
                + w_l * aq * aq
            )
            state.theta_global = max(
                -4.0,
                min(4.0, state.theta_global + aq * (y - p_l) * weight / state.prec_global),
            )

            p_m = _sigmoid(self.g_logit + bq + aq * state.theta_med)
            w_m = max(1e-4, p_m * (1.0 - p_m)) * weight
            state.prec_med = (
                1.0 / (1.0 / max(state.prec_med, 1e-4) + cfg.med_proc_noise)
                + w_m * aq * aq
            )
            state.theta_med = max(
                -4.0,
                min(4.0, state.theta_med + aq * (y - p_m) * weight / state.prec_med),
            )

            # 3. Online MIRT & multi-timescale AKT-Kernel vector updates
            dot_l = float(np.dot(state.u_long, vq)) if (self.latent_dim > 0 and vq is not None) else 0.0
            z_cur = self.g_logit + bq + aq * state.theta_global + dot_l
            p_cur = _sigmoid(z_cur)
            err_cur = (y - p_cur) * weight
            w_cur = max(1e-4, p_cur * (1.0 - p_cur)) * weight

            if self.latent_dim > 0 and vq is not None:
                state.u_prec = (
                    1.0 / (1.0 / state.u_prec + cfg.mirt_proc_noise) + w_cur * (vq * vq)
                )
                state.u_long = np.clip(state.u_long + (err_cur * vq) / state.u_prec, -3.5, 3.5)
                state.u_batch += 0.45 * err_cur * vq
                state.u_sess += 0.25 * err_cur * vq
                state.u_week += 0.12 * err_cur * vq
                if is_correct:
                    state.u_pos += 0.20 * err_cur * vq
                else:
                    state.u_neg += 0.20 * err_cur * vq

            # 4. Time-aware scalar momentum updates
            state.m_batch += 0.55 * err_cur
            state.m_raw_batch += 0.40 * (2.0 * y - 1.0) * weight
            state.m_vfast += 0.35 * err_cur
            state.m_fast += 0.22 * err_cur
            state.m_med += 0.10 * err_cur
        else:
            z_cur = self.g_logit + bq + aq * state.theta_global + cache["dot_long"]
            p_cur = _sigmoid(z_cur)
            err_cur = (y - p_cur) * weight

        # 5. Online Bayesian per-KC residual updates (with Weibull decay + precision shrinkage)
        z_kc = z_cur + cache["kc_mean"]
        p_kc = _sigmoid(z_kc)
        err_kc = (y - p_kc) * weight * (1.0 if primary_step else 0.5)
        w_kc = max(1e-4, p_kc * (1.0 - p_kc)) * weight * (1.0 if primary_step else 0.5)
        for kc in kcs:
            dec = self._weibull_decay(state, kc, ts_sec)
            prev_pr = state.kc_prec.get(kc, cfg.kc_prior_prec)
            # Inflate uncertainty when forgetting occurs
            eff_pr = prev_pr * (dec * dec) + cfg.kc_prior_prec * (1.0 - dec * dec)
            pr_k = 1.0 / (1.0 / max(eff_pr, 1e-4) + cfg.kc_proc_noise) + w_kc * sh
            state.kc_prec[kc] = pr_k
            state.theta_kc[kc] = max(
                -3.5, min(3.5, state.theta_kc.get(kc, 0.0) * dec + (err_kc * sh) / pr_k)
            )
            state.kc_fast[kc] = 0.65 * state.kc_fast.get(kc, 0.0) + 0.35 * err_cur * sh
            state.kc_count[kc] = state.kc_count.get(kc, 0) + 1
            state.kc_last_y[kc] = y
            if ts_sec is not None:
                state.last_kc_ts_sec[kc] = ts_sec
            if is_correct:
                state.kc_wins[kc] = state.kc_wins.get(kc, 0.0) + weight * sh
            else:
                state.kc_fails[kc] = state.kc_fails.get(kc, 0.0) + weight * sh

        # 6. Memorix-Field knowledge-graph residual propagation
        if primary_step and self.kc_graph:
            for kc in kcs:
                for nb, gw in self.kc_graph.get(kc, ()):
                    delta = cfg.graph_prop_rate * gw * err_kc * sh
                    state.theta_kc[nb] = max(-3.5, min(3.5, state.theta_kc.get(nb, 0.0) + delta))

        # 7. Exact per-question repeat memory & sequence trackers
        if primary_step:
            if question_id is not None:
                qh = state.item_history.get(question_id)
                if qh is None:
                    state.item_history[question_id] = [1, int(is_correct), y, err_cur, ts_sec, err_cur, y]
                else:
                    qh[0] += 1
                    qh[1] += int(is_correct)
                    qh[2] = y
                    qh[3] = err_cur
                    qh[4] = ts_sec
                    qh[5] = 0.5 * qh[5] + 0.5 * err_cur

            state.prev_err = state.last_err
            state.last_err = err_cur
            state.last_y = y
            state.last_question_id = question_id
            state.last_ts_sec = ts_sec
            state.last_kcs = kcs
            state.last_vq = vq
            state.batch_ok += int(is_correct)
            state.batch_err_sum += err_cur
            state.step_count += 1
            state.total_err += err_cur
            state.streak = (
                (state.streak + 1 if state.streak > 0 else 1)
                if is_correct
                else (state.streak - 1 if state.streak < 0 else -1)
            )

    # ── Public Prediction & Online Update API ────────────────────

    def predict(
        self,
        state: StudentMasteryState,
        kc_id: Hashable,
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
    ) -> float:
        """Predict calibrated probability P(correct) in (0, 1)."""
        p, _ = self._predict_with_cache(state, (kc_id,), question_id=question_id, ts_sec=ts_sec)
        return p

    def predict_question(
        self,
        state: StudentMasteryState,
        kc_ids: Iterable[Hashable],
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
    ) -> float:
        kcs = tuple(dict.fromkeys(kc_ids))
        if not kcs:
            raise ValueError("Question must have at least one knowledge component")
        p, _ = self._predict_with_cache(state, kcs, question_id=question_id, ts_sec=ts_sec)
        return p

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
        """Update online mastery state after an observation; returns pre-update prediction."""
        p_pred, cache = self._predict_with_cache(
            state, (kc_id,), question_id=question_id, ts_sec=ts_sec
        )
        self._apply_observation(
            state,
            (kc_id,),
            is_correct,
            question_id=question_id,
            ts_sec=ts_sec,
            assistance=assistance,
            primary_step=primary_step,
            cache=cache,
        )
        return p_pred

    def update_question(
        self,
        state: StudentMasteryState,
        kc_ids: Iterable[Hashable],
        is_correct: bool,
        *,
        question_id: Optional[Hashable] = None,
        ts_sec: Optional[float] = None,
        assistance: str = "independent",
    ) -> float:
        """Predict once from all linked KCs before applying the shared answer observation."""
        kcs = tuple(dict.fromkeys(kc_ids))
        if not kcs:
            raise ValueError("Question must have at least one knowledge component")
        p_pred, cache = self._predict_with_cache(
            state, kcs, question_id=question_id, ts_sec=ts_sec
        )
        self._apply_observation(
            state,
            kcs,
            is_correct,
            question_id=question_id,
            ts_sec=ts_sec,
            assistance=assistance,
            primary_step=True,
            cache=cache,
        )
        return p_pred

    # ── Compact Secure Snapshot Persistence (.npz, allow_pickle=False) ──

    @staticmethod
    def _encode_key(key: Hashable) -> Any:
        if isinstance(key, (int, str)):
            return key
        if isinstance(key, tuple):
            return ["__tuple__", [UnifiedMasteryEstimator._encode_key(x) for x in key]]
        return str(key)

    @staticmethod
    def _decode_key(raw: Any) -> Hashable:
        if isinstance(raw, list) and len(raw) == 2 and raw[0] == "__tuple__":
            return tuple(UnifiedMasteryEstimator._decode_key(x) for x in raw[1])
        return raw

    def save_snapshot(self, path: os.PathLike | str, *, metadata: Optional[dict] = None) -> Path:
        """Atomically persist fitted 2PL/MIRT/pair/readout parameters to a pickle-free .npz file."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        q_keys = list(self.question_bias.keys())
        kc_keys = list(self.kc_bias.keys())
        iv_keys = list(self.item_vectors.keys())
        kv_keys = list(self.kc_vectors.keys())
        pair_items = [
            [self._encode_key(k[0]), self._encode_key(k[1]), float(v[0]), float(v[1])]
            for k, v in self.pair_transitions.items()
        ]

        readout_type = "none"
        arrays: Dict[str, np.ndarray] = {}
        if isinstance(self.readout, LinearReadout):
            readout_type = "linear"
            arrays["ro_mean"] = np.asarray(self.readout.mean, dtype=np.float32)
            arrays["ro_std"] = np.asarray(self.readout.std, dtype=np.float32)
            arrays["ro_beta"] = np.asarray(self.readout.beta, dtype=np.float32)
        elif isinstance(self.readout, MLPReadout):
            readout_type = "mlp"
            arrays["ro_mean"] = np.asarray(self.readout.mean, dtype=np.float32)
            arrays["ro_std"] = np.asarray(self.readout.std, dtype=np.float32)
            arrays["ro_W1"] = np.asarray(self.readout.W1, dtype=np.float32)
            arrays["ro_b1"] = np.asarray(self.readout.b1, dtype=np.float32)
            arrays["ro_W2"] = np.asarray(self.readout.W2, dtype=np.float32)
            arrays["ro_b2"] = np.asarray(self.readout.b2, dtype=np.float32)
            arrays["ro_W3"] = np.asarray(self.readout.W3, dtype=np.float32)
            arrays["ro_b3"] = np.asarray(self.readout.b3, dtype=np.float32)

        arrays["q_bias"] = np.asarray([self.question_bias[k] for k in q_keys], dtype=np.float32)
        arrays["q_disc"] = np.asarray([self.question_disc.get(k, 1.0) for k in q_keys], dtype=np.float32)
        arrays["q_guess"] = np.asarray([self.question_guess.get(k, 0.0) for k in q_keys], dtype=np.float32)
        arrays["q_dt0"] = np.asarray([self.question_dt0_bias.get(k, 0.0) for k in q_keys], dtype=np.float32)
        arrays["kc_bias"] = np.asarray([self.kc_bias[k] for k in kc_keys], dtype=np.float32)
        if iv_keys:
            arrays["item_vecs"] = np.asarray([self.item_vectors[k] for k in iv_keys], dtype=np.float32)
        if kv_keys:
            arrays["kc_vecs"] = np.asarray([self.kc_vectors[k] for k in kv_keys], dtype=np.float32)

        payload = {
            "schema_version": 3,
            "config": asdict(self.config),
            "g_logit": self.g_logit,
            "latent_dim": self.latent_dim,
            "readout_type": readout_type,
            "q_keys": [self._encode_key(k) for k in q_keys],
            "kc_keys": [self._encode_key(k) for k in kc_keys],
            "iv_keys": [self._encode_key(k) for k in iv_keys],
            "kv_keys": [self._encode_key(k) for k in kv_keys],
            "pairs": pair_items,
            "metadata": metadata or {},
        }
        arrays["meta_json"] = np.frombuffer(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            dtype=np.uint8,
        )

        # Atomic write in same directory so readers never see partial files
        fd, tmp_name = tempfile.mkstemp(prefix=".memorix_snap_", suffix=".npz", dir=str(target.parent))
        os.close(fd)
        try:
            with open(tmp_name, "wb") as fh:
                np.savez_compressed(fh, **arrays)
            os.replace(tmp_name, target)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return target

    @classmethod
    def load_snapshot(
        cls,
        path: os.PathLike | str,
        *,
        kc_graph: Optional[Dict[Hashable, List[Tuple[Hashable, float]]]] = None,
    ) -> Tuple["UnifiedMasteryEstimator", dict]:
        """Load a saved .npz snapshot without pickle and return `(estimator, metadata)`."""
        with np.load(str(path), allow_pickle=False) as data:
            payload = json.loads(data["meta_json"].tobytes().decode("utf-8"))
            if payload.get("schema_version") != 3:
                raise ValueError(f"Unsupported Memorix snapshot schema: {payload.get('schema_version')}")

            cfg_dict = payload["config"]
            valid_fields = set(MasteryConfig.__dataclass_fields__.keys())
            cfg = MasteryConfig(**{k: v for k, v in cfg_dict.items() if k in valid_fields})

            q_keys = [cls._decode_key(k) for k in payload["q_keys"]]
            kc_keys = [cls._decode_key(k) for k in payload["kc_keys"]]
            iv_keys = [cls._decode_key(k) for k in payload["iv_keys"]]
            kv_keys = [cls._decode_key(k) for k in payload["kv_keys"]]

            q_bias = {k: float(v) for k, v in zip(q_keys, data["q_bias"])}
            q_disc = {k: float(v) for k, v in zip(q_keys, data["q_disc"])}
            q_guess = {k: float(v) for k, v in zip(q_keys, data["q_guess"]) if v > 1e-6}
            q_dt0 = {k: float(v) for k, v in zip(q_keys, data["q_dt0"]) if abs(v) > 1e-6}
            kc_bias = {k: float(v) for k, v in zip(kc_keys, data["kc_bias"])}

            item_vectors: Dict[Hashable, np.ndarray] = {}
            if iv_keys and "item_vecs" in data:
                iv_mat = data["item_vecs"].astype(np.float64)
                item_vectors = {k: iv_mat[i] for i, k in enumerate(iv_keys)}

            kc_vectors: Dict[Hashable, np.ndarray] = {}
            if kv_keys and "kc_vecs" in data:
                kv_mat = data["kc_vecs"].astype(np.float64)
                kc_vectors = {k: kv_mat[i] for i, k in enumerate(kv_keys)}

            pairs = {
                (cls._decode_key(row[0]), cls._decode_key(row[1])): (float(row[2]), float(row[3]))
                for row in payload.get("pairs", ())
            }

            readout = None
            ro_type = payload.get("readout_type", "none")
            if ro_type == "linear":
                readout = LinearReadout(
                    mean=data["ro_mean"].astype(np.float64),
                    std=data["ro_std"].astype(np.float64),
                    beta=data["ro_beta"].astype(np.float64),
                )
            elif ro_type == "mlp":
                readout = MLPReadout(
                    mean=data["ro_mean"].astype(np.float32),
                    std=data["ro_std"].astype(np.float32),
                    W1=data["ro_W1"].astype(np.float32),
                    b1=data["ro_b1"].astype(np.float32),
                    W2=data["ro_W2"].astype(np.float32),
                    b2=data["ro_b2"].astype(np.float32),
                    W3=data["ro_W3"].astype(np.float32),
                    b3=data["ro_b3"].astype(np.float32),
                )

            estimator = cls(
                config=cfg,
                kc_graph=kc_graph,
                question_discriminations=q_disc,
                question_guessing=q_guess,
                question_dt0_bias=q_dt0,
                item_vectors=item_vectors,
                kc_vectors=kc_vectors,
                pair_transitions=pairs,
                readout=readout,
                global_logit_override=float(payload["g_logit"]),
                question_bias_override=q_bias,
                kc_bias_override=kc_bias,
            )
            return estimator, dict(payload.get("metadata", {}))
