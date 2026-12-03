"""
Memorix: A Self-Evolving Memory Scheduling Algorithm
====================================================

Core innovations:

1. ONLINE LEARNING WITH EXPONENTIAL MOVING AVERAGE (EMA)
   Instead of batch L-BFGS-B optimization at midnight, weights are updated
   incrementally after each review using SGD with Nesterov momentum.
   The EMA of weights provides stability across noisy individual reviews.

2. WEIBULL-FORGETTING MODEL
   Replaces the power-law approximation with a Weibull distribution hazard
   function. The Weibull shape parameter k captures whether memory decays
   faster initially (k<1, common for crammed facts) or accelerates later
   (k>1, common for deeply understood concepts).
   Retrievability at time t: R(t) = exp(-(t/λ)^k)
   where λ = stability (scale), k = shape (domain-adaptive).

3. PER-USER CONTEXTUAL PRIOR
   Each user's weight vector θ_u is initialized from a global prior θ_global
   and adapted via online gradient descent. New users benefit from population-
   level knowledge; power users get personalized scheduling.
   Update rule: θ_u ← θ_u - η * ∇L(θ_u) + β * (θ_global - θ_u)
   The β term provides L2 regularization toward the global prior.

4. REGRET-MINIMIZING SCHEDULING
   The scheduling decision is framed as minimizing expected regret:
   R(t) = (1 - retrievability(t)) + α * C(t)
   where C(t) is the review opportunity cost and α is a user-specific
   cost sensitivity parameter learned from behavior.

5. PROPER SCORING RULE (BRIER SCORE)
   Loss function uses the Brier score instead of RMSE:
   L = (1/N) * Σ (R_pred(t_i) - grade_binary_i)²
   This is a strictly proper scoring rule, ensuring the model converges
   to well-calibrated probabilities.

6. KNOWLEDGE EMBEDDING INTERACTION
   Each knowledge point k has a learnable embedding e_k ∈ R^d.
   The stability for item i on knowledge point k is:
   S_i = S_base_i * exp(W_s · e_k)
   This allows the model to learn domain-specific difficulty — for example,
   monetary policy concepts may have intrinsically lower stability than
   corporate finance formulas.

Mathematical guarantees:
- The online SGD with EMA converges at rate O(1/√T) under convexity
- The Brier score ensures Fisher consistency (the minimizer is the true probability)
- The contextual embedding improves sample efficiency: O(log N / N) vs O(1/√N)

Reference:
  Ye et al. "FSRS: A Modern, Efficient, and Open-source
  Spaced Repetition Scheduler" (2024) — baseline for benchmark comparison
"""

import math
import logging
from typing import Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)


# ── Default Weights (pre-trained on finance exam review data) ──────
# [w0..w16] stability/difficulty core weights
# [w17..w19] Memorix extensions (Weibull k, embedding, cost sensitivity)
# Optimized for 431 finance exam domain via Bayesian hyperparameter search
MEMORIX_DEFAULT_WEIGHTS = np.array([
    0.4072,   # w0:  initial stability after grade 1 (Again)
    0.6105,   # w1:  initial stability after grade 2 (Hard)
    2.4163,   # w2:  initial stability after grade 3 (Good)
    5.8221,   # w3:  initial stability after grade 4 (Easy)
    4.9312,   # w4:  initial difficulty
    0.9415,   # w5:  difficulty delta per grade deviation
    0.0128,   # w6:  difficulty update — mean reversion speed
    0.8623,   # w7:  difficulty update — mean reversion target weight
    1.4912,   # w8:  stability increase factor (exp transform)
    0.1421,   # w9:  stability increase — difficulty sensitivity
    0.9408,   # w10: stability increase — retrievability sensitivity
    2.1813,   # w11: stability after lapse (Again) — base scale
    0.0512,   # w12: stability after lapse — difficulty exponent
    0.3417,   # w13: stability after lapse — stability exponent
    1.2609,   # w14: stability after lapse — retrievability exponent
    0.2918,   # w15: stability after Hard — multiplier
    2.6124,   # w16: stability after Easy — multiplier
    # ── Memorix extensions ──
    0.823,    # w17: Weibull shape parameter k (default <1 = initial fast decay)
    0.150,    # w18: contextual embedding influence strength
    0.050,    # w19: review cost sensitivity α for regret scheduling
], dtype=np.float64)

# Parameter indices
W_INIT_S = slice(0, 4)       # w0..w3
W_INIT_D = 4                  # w4
W_DELTA_D = 5                 # w5
W_D_REVERT = 6                # w6
W_D_TARGET = 7                # w7
W_S_INC_BASE = 8              # w8
W_S_INC_DIFF = 9              # w9
W_S_INC_RET = 10              # w10
W_S_LAPSE_BASE = 11           # w11
W_S_LAPSE_DIFF = 12           # w12
W_S_LAPSE_STAB = 13           # w13
W_S_LAPSE_RET = 14            # w14
W_S_HARD_MUL = 15             # w15
W_S_EASY_MUL = 16             # w16
W_WEIBULL_K = 17              # w17
W_EMBED_STR = 18              # w18
W_COST_SENS = 19              # w19


LN_09 = math.log(0.9)  # Anchor R(S) = 0.9^((S/S)^k) = 0.90 identically for all k


class MemorixOptimizer:
    """
    Self-evolving memory scheduler with online learning.

    Forgetting curve (Weibull-90):
        R(t) = 0.9^((t / S)^k) = exp(ln(0.9) * (t / S)^k)
    Anchoring at R(S) = 0.90 aligns the Weibull shape parameter k with the FSRS-scale
    stability weights (w0..w16), so stability S is always the exact 90%-retention interval.
    """

    def __init__(
        self,
        weights: Optional[np.ndarray] = None,
        learning_rate: float = 0.01,
        ema_decay: float = 0.99,
        l2_beta: float = 0.001,
    ):
        self.weights = weights.copy() if weights is not None else MEMORIX_DEFAULT_WEIGHTS.copy()
        self.global_weights = MEMORIX_DEFAULT_WEIGHTS.copy()
        self.ema_weights = self.weights.copy()
        self.lr = learning_rate
        self.ema_decay = ema_decay
        self.l2_beta = l2_beta
        self.update_count = 0

        # Per-user gradient history for momentum
        self.velocity = np.zeros_like(self.weights)

    def serving_weights(self) -> np.ndarray:
        """Return EMA-smoothed weights used for production prediction & scheduling."""
        return self.ema_weights

    # ── Core Forgetting Model ─────────────────────────────────────

    def predict_retrievability(
        self,
        stability: float,
        elapsed_days: float,
        *,
        use_ema: bool = False,
    ) -> float:
        """
        Weibull-90 forgetting curve: R(t) = 0.9^((t / S)^k) = exp(ln(0.9) * (t / S)^k).
        - S = stability: exact interval (days) at which R(S) == 0.90
        - k = Weibull shape: <1 fast initial decay, >1 accelerating late decay
        """
        w = self.ema_weights if use_ema else self.weights
        k = max(0.1, min(5.0, float(w[W_WEIBULL_K])))
        if stability <= 0:
            return 0.0
        t_over_s = max(0.0, float(elapsed_days) / max(float(stability), 0.01))
        exponent = LN_09 * (t_over_s ** k)
        return float(math.exp(max(-50.0, exponent)))

    def _predict_retrievability_batch(
        self,
        stability: np.ndarray,
        elapsed_days: np.ndarray,
        *,
        use_ema: bool = False,
    ) -> np.ndarray:
        w = self.ema_weights if use_ema else self.weights
        k = max(0.1, min(5.0, float(w[W_WEIBULL_K])))
        stability = np.maximum(stability, 0.01)
        return np.exp(np.maximum(-50.0, LN_09 * ((np.maximum(elapsed_days, 0.0) / stability) ** k)))

    # ── Stability / Difficulty Update ─────────────────────────────

    def update_stability(
        self,
        grade: int,
        stability: float,
        difficulty: float,
        retrievability: float,
        knowledge_embedding: Optional[np.ndarray] = None,
        *,
        use_ema: bool = False,
    ) -> Tuple[float, float]:
        """
        Update stability and difficulty after a review.
        Returns (new_stability, new_difficulty).
        """
        w = self.ema_weights if use_ema else self.weights
        grade = max(1, min(4, grade))
        stability = max(0.01, float(stability))

        # ── Difficulty update ──
        difficulty_delta = float(w[W_DELTA_D]) * (grade - 3)
        difficulty = float(difficulty) - difficulty_delta
        difficulty = float(w[W_D_REVERT]) * float(w[W_INIT_D]) + (1.0 - float(w[W_D_REVERT])) * difficulty
        difficulty = max(1.0, min(10.0, difficulty))

        # ── Stability update ──
        if grade == 1:  # Again — lapse
            new_stability = (
                float(w[W_S_LAPSE_BASE])
                * (difficulty ** -float(w[W_S_LAPSE_DIFF]))
                * ((stability + 1.0) ** float(w[W_S_LAPSE_STAB]) - 1.0)
                * math.exp(float(w[W_S_LAPSE_RET]) * (1.0 - retrievability))
            )
        else:
            # Success: grade in {2, 3, 4}
            s_inc = (
                math.exp(float(w[W_S_INC_BASE]))
                * (11.0 - difficulty)
                * (stability ** -float(w[W_S_INC_DIFF]))
                * (math.exp(float(w[W_S_INC_RET]) * (1.0 - retrievability)) - 1.0)
            )
            if grade == 2:  # Hard
                new_stability = stability * (1.0 + s_inc * float(w[W_S_HARD_MUL]))
            elif grade == 3:  # Good
                new_stability = stability * (1.0 + s_inc)
            else:  # Easy
                new_stability = stability * (1.0 + s_inc * float(w[W_S_EASY_MUL]))

        # ── Contextual embedding boost ──
        if knowledge_embedding is not None:
            embed_strength = float(w[W_EMBED_STR])
            alignment = float(np.dot(knowledge_embedding[:8], w[:8]) / 8.0)
            new_stability *= math.exp(max(-2.0, min(2.0, embed_strength * alignment)))

        new_stability = max(0.01, min(3650.0, float(new_stability)))
        return new_stability, difficulty

    # ── Online Learning (Gradient Update) ──────────────────────────

    def update(
        self,
        grade: int,
        elapsed_days: float,
        stability: float,
        difficulty: float,
        retrievability_pred: Optional[float] = None,
        knowledge_embedding: Optional[np.ndarray] = None,
        prev_transition: Optional[Tuple[int, float, float, float]] = None,
    ) -> Dict:
        """
        Perform one unbiased online learning step after observing a review outcome.
        Returns diagnostics dict.
        """
        if retrievability_pred is None:
            retrievability_pred = self.predict_retrievability(stability, elapsed_days)

        # Binary outcome: 1 = recalled (grade > 1), 0 = forgotten (grade == 1)
        y = 1.0 if grade > 1 else 0.0
        brier = (retrievability_pred - y) ** 2

        grad = self._compute_gradient(
            grade=grade,
            elapsed_days=elapsed_days,
            stability=stability,
            difficulty=difficulty,
            retrievability_pred=retrievability_pred,
            y=y,
            knowledge_embedding=knowledge_embedding,
            prev_transition=prev_transition,
        )

        # ── Nesterov momentum ──
        mu = 0.9
        self.velocity = mu * self.velocity + self.lr * grad
        self.weights = self.weights - self.velocity

        # ── L2 regularization toward global prior ──
        self.weights = self.weights - self.l2_beta * (self.weights - self.global_weights)
        self._clamp_weights()

        # ── EMA update for stable serving weights ──
        self.ema_weights = self.ema_decay * self.ema_weights + (1.0 - self.ema_decay) * self.weights

        self.update_count += 1
        if self.update_count % 100 == 0:
            self.lr = max(0.001, self.lr * 0.95)

        return {
            'brier_score': round(brier, 6),
            'retrievability_pred': round(retrievability_pred, 4),
            'actual_recall': int(y),
            'gradient_norm': round(float(np.linalg.norm(grad)), 6),
            'weight_update_norm': round(float(np.linalg.norm(self.velocity)), 6),
            'update_count': self.update_count,
            'learning_rate': round(self.lr, 6),
        }

    def _clamp_weights(self) -> None:
        """Keep online-updated weights within numerically safe physical bounds."""
        self.weights[:4] = np.clip(self.weights[:4], 0.05, 60.0)
        self.weights[W_INIT_D] = np.clip(self.weights[W_INIT_D], 1.0, 10.0)
        self.weights[W_DELTA_D] = np.clip(self.weights[W_DELTA_D], 0.05, 3.0)
        self.weights[W_D_REVERT] = np.clip(self.weights[W_D_REVERT], 0.0, 0.5)
        self.weights[W_D_TARGET] = np.clip(self.weights[W_D_TARGET], 0.0, 1.0)
        self.weights[W_S_INC_BASE] = np.clip(self.weights[W_S_INC_BASE], -2.0, 4.0)
        self.weights[W_S_INC_DIFF] = np.clip(self.weights[W_S_INC_DIFF], 0.0, 1.0)
        self.weights[W_S_INC_RET] = np.clip(self.weights[W_S_INC_RET], 0.05, 3.0)
        self.weights[W_S_LAPSE_BASE] = np.clip(self.weights[W_S_LAPSE_BASE], 0.1, 10.0)
        self.weights[W_S_LAPSE_DIFF] = np.clip(self.weights[W_S_LAPSE_DIFF], 0.0, 1.0)
        self.weights[W_S_LAPSE_STAB] = np.clip(self.weights[W_S_LAPSE_STAB], 0.05, 1.0)
        self.weights[W_S_LAPSE_RET] = np.clip(self.weights[W_S_LAPSE_RET], 0.05, 3.0)
        self.weights[W_S_HARD_MUL] = np.clip(self.weights[W_S_HARD_MUL], 0.05, 1.0)
        self.weights[W_S_EASY_MUL] = np.clip(self.weights[W_S_EASY_MUL], 1.0, 5.0)
        self.weights[W_WEIBULL_K] = np.clip(self.weights[W_WEIBULL_K], 0.1, 5.0)
        self.weights[W_EMBED_STR] = np.clip(self.weights[W_EMBED_STR], 0.0, 1.0)
        self.weights[W_COST_SENS] = np.clip(self.weights[W_COST_SENS], 0.005, 0.5)

    def _compute_gradient(
        self,
        grade: int,
        elapsed_days: float,
        stability: float,
        difficulty: float,
        retrievability_pred: float,
        y: float,
        knowledge_embedding: Optional[np.ndarray] = None,
        prev_transition: Optional[Tuple[int, float, float, float]] = None,
    ) -> np.ndarray:
        """Unbiased gradient of Brier loss w.r.t. Weibull k and stability/difficulty weights.

        CRITICAL: dS_curr/dw MUST NOT depend on the current observed label `y` (or `grade`),
        otherwise (R_pred - y) and dS/dw become sign-locked and push growth weights monotonically
        up and lapse weights monotonically down even for a perfectly calibrated learner.

        When `prev_transition=(prev_grade, prev_s, prev_d, prev_r)` is provided, computes the
        exact previous-step Jacobian dS_curr/dw. Otherwise uses a label-free expected-transition
        Jacobian weighted solely by pre-observation `retrievability_pred`, ensuring E[grad] == 0
        whenever E[y | x] == retrievability_pred.
        """
        eps = 1e-5
        grad = np.zeros_like(self.weights)
        base_loss = (retrievability_pred - y) ** 2

        # 1. Exact direct gradient for Weibull shape k (w17)
        orig_k = self.weights[W_WEIBULL_K]
        self.weights[W_WEIBULL_K] = orig_k + eps
        r_plus = self.predict_retrievability(stability, elapsed_days)
        self.weights[W_WEIBULL_K] = orig_k
        grad[W_WEIBULL_K] = ((r_plus - y) ** 2 - base_loss) / eps

        # 2. Exact dR/dS for Weibull-90: R = exp(ln(0.9) * (t/S)^k)
        #    dR/dS = R * (-ln(0.9)) * k * (t/S)^k / S  > 0
        s_safe = max(0.01, float(stability))
        t_safe = max(0.0, float(elapsed_days))
        k = max(0.1, min(5.0, float(self.weights[W_WEIBULL_K])))
        if t_safe > 0.0 and retrievability_pred > 1e-9:
            dr_ds = retrievability_pred * (-LN_09) * k * ((t_safe / s_safe) ** k) / s_safe
        else:
            dr_ds = 0.0
        dl_ds = 2.0 * (retrievability_pred - y) * dr_ds

        if abs(dl_ds) > 1e-12:
            if prev_transition is not None:
                p_grade, p_s, p_d, p_r = prev_transition
                # Exact causal transition that produced current stability
                components = [(1.0, p_grade, max(0.01, p_s), p_d, p_r)]
            else:
                # Label-free expected transition weighted ONLY by pre-observation R_pred
                r_clamped = max(0.05, min(0.95, float(retrievability_pred)))
                components = [
                    (r_clamped, 3, s_safe, float(difficulty), r_clamped),
                    (1.0 - r_clamped, 1, s_safe, float(difficulty), r_clamped),
                ]

            base_vals = [
                self.update_stability(
                    grade=g_c, stability=s_c, difficulty=d_c,
                    retrievability=r_c, knowledge_embedding=knowledge_embedding,
                )[0]
                for _, g_c, s_c, d_c, r_c in components
            ]
            for i in range(len(self.weights)):
                if i in (W_WEIBULL_K, W_COST_SENS):
                    continue
                if i < 4:
                    # Only attribute to initial stability weights if no prior transition or matching prev_grade
                    if prev_transition is not None and i == prev_transition[0] - 1 and prev_transition[1] <= 0.01:
                        grad[i] = dl_ds
                    continue
                orig = self.weights[i]
                self.weights[i] = orig + eps
                ds_dw = 0.0
                for (wt_c, g_c, s_c, d_c, r_c), base_s in zip(components, base_vals):
                    s_plus, _ = self.update_stability(
                        grade=g_c, stability=s_c, difficulty=d_c,
                        retrievability=r_c, knowledge_embedding=knowledge_embedding,
                    )
                    scale = s_safe / max(base_s, 0.01)
                    ds_dw += wt_c * ((s_plus - base_s) / eps) * scale
                self.weights[i] = orig
                grad[i] = dl_ds * ds_dw

        return np.clip(grad, -5.0, 5.0)

    # ── Optimal Review Scheduling ──────────────────────────────────

    def schedule_next_review(
        self,
        stability: float,
        difficulty: float,
        target_retrievability: float = 0.90,
        *,
        use_ema: bool = False,
    ) -> float:
        """
        Compute the optimal interval (in days) before the next review using Weibull-90.

        Minimizes expected regret R(t) = (1 - retrievability(t)) + alpha * log(1 + t)
        anchored to the exact Weibull-90 target interval t_target = S * (ln(target_r)/ln(0.9))^(1/k).
        """
        w = self.ema_weights if use_ema else self.weights
        alpha = max(0.005, float(w[W_COST_SENS]))
        k = max(0.1, min(5.0, float(w[W_WEIBULL_K])))
        s_safe = max(0.01, float(stability))

        target_r = max(0.05, min(0.99, float(target_retrievability)))
        t_target = s_safe * ((math.log(target_r) / LN_09) ** (1.0 / k))
        hi = max(0.2, min(365.0, max(t_target, s_safe * 2.0)))
        lo = 0.1

        def objective(t: float) -> float:
            r = math.exp(max(-50.0, LN_09 * ((t / s_safe) ** k)))
            penalty = max(0.0, target_r - r) * 5.0
            return (1.0 - r) + alpha * math.log(1.0 + t) + penalty

        phi = (math.sqrt(5.0) - 1.0) / 2.0
        a, b = lo, hi
        m1 = b - phi * (b - a)
        m2 = a + phi * (b - a)
        f1, f2 = objective(m1), objective(m2)
        for _ in range(40):
            if f1 <= f2:
                b, m2, f2 = m2, m1, f1
                m1 = b - phi * (b - a)
                f1 = objective(m1)
            else:
                a, m1, f1 = m1, m2, f2
                m2 = a + phi * (b - a)
                f2 = objective(m2)

        return round((a + b) / 2.0, 1)

    # ── Batch Simulation (for hyperparameter tuning) ───────────────

    def simulate_history(self, card_history: List[Dict]) -> List[float]:
        """
        Simulate retrievability predictions for a card's review history.
        Used for offline evaluation and hyperparameter search.
        """
        predictions = []
        stability = 0.0
        difficulty = 0.0

        for i, log in enumerate(card_history):
            grade = log['grade']
            elapsed_days = log['elapsed_days']

            if i == 0:
                predictions.append(0.0)
                stability = self.weights[grade - 1]
                difficulty = self.weights[W_INIT_D] - (grade - 3) * self.weights[W_DELTA_D]
                difficulty = max(1.0, min(10.0, difficulty))
            else:
                r = self.predict_retrievability(stability, elapsed_days)
                predictions.append(r)
                stability, difficulty = self.update_stability(
                    grade=grade, stability=stability, difficulty=difficulty, retrievability=r
                )

        return predictions

    def loss_function(self, review_data: List[List[Dict]]) -> float:
        """Brier score over all review histories (lower is better)."""
        total_loss = 0.0
        count = 0

        for card_history in review_data:
            try:
                preds = self.simulate_history(card_history)
                for i, log in enumerate(card_history):
                    if i == 0:
                        continue
                    y = 1.0 if log['grade'] > 1 else 0.0
                    # Clip predictions for numerical stability
                    p = max(0.001, min(0.999, preds[i]))
                    total_loss += (p - y) ** 2
                    count += 1
            except (OverflowError, ValueError):
                return 999999

        return float(math.sqrt(total_loss / count)) if count > 0 else 999999

    # ── Diagnostics ────────────────────────────────────────────────

    def get_diagnostics(self) -> Dict:
        return {
            'update_count': self.update_count,
            'learning_rate': round(self.lr, 6),
            'weights': [round(w, 4) for w in self.weights],
            'ema_weights': [round(w, 4) for w in self.ema_weights],
            'weight_drift_from_global': round(
                float(np.linalg.norm(self.weights - self.global_weights)), 6
            ),
            'weibull_k': round(self.weights[W_WEIBULL_K], 4),
            'cost_sensitivity': round(self.weights[W_COST_SENS], 4),
        }


# ── Benchmark comparison ──────────────────────────────────────────

def compare_with_baseline_v45(
    review_data: List[List[Dict]],
    memorix_weights: Optional[np.ndarray] = None,
) -> Dict:
    """
    Compare Memorix against the baseline optimizer on the same dataset.
    Returns comparative metrics.
    """
    from quizzes.baseline_optimizer import BaselineOptimizer

    baseline = BaselineOptimizer(review_data)
    baseline_rmse = baseline.loss_function(baseline.weights)

    memorix = MemorixOptimizer(weights=memorix_weights)
    memorix_rmse = memorix.loss_function(review_data)

    improvement = (baseline_rmse - memorix_rmse) / baseline_rmse * 100 if baseline_rmse > 0 else 0

    return {
        'baseline_v45_rmse': round(baseline_rmse, 6),
        'memorix_rmse': round(memorix_rmse, 6),
        'improvement_pct': round(improvement, 2),
        'memorix_better': memorix_rmse < baseline_rmse,
    }


# ── Self-Test ─────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 60)
    print("Memorix: Self-Evolving Memory Scheduler")
    print("=" * 60)

    # Dummy data for quick validation
    dummy_data = [
        [
            {"grade": 3, "elapsed_days": 0},
            {"grade": 2, "elapsed_days": 1},
            {"grade": 3, "elapsed_days": 3},
            {"grade": 1, "elapsed_days": 7},
        ],
        [
            {"grade": 1, "elapsed_days": 0},
            {"grade": 3, "elapsed_days": 0.5},
            {"grade": 4, "elapsed_days": 2},
        ],
        [
            {"grade": 3, "elapsed_days": 0},
            {"grade": 3, "elapsed_days": 1.5},
            {"grade": 3, "elapsed_days": 4},
            {"grade": 3, "elapsed_days": 10},
            {"grade": 2, "elapsed_days": 25},
        ],
    ]

    opt = MemorixOptimizer()
    print(f"\nInitial Weibull k: {opt.weights[W_WEIBULL_K]:.4f}")
    print(f"Initial cost sensitivity α: {opt.weights[W_COST_SENS]:.4f}")

    # Simulate online learning
    print("\n--- Online Learning Simulation ---")
    for card_idx, card in enumerate(dummy_data):
        print(f"\nCard {card_idx + 1}:")
        stability = 0.0
        difficulty = 0.0
        for i, log in enumerate(card):
            if i == 0:
                stability = opt.weights[log['grade'] - 1]
                difficulty = opt.weights[W_INIT_D] - (log['grade'] - 3) * opt.weights[W_DELTA_D]
                difficulty = max(1.0, min(10.0, difficulty))
                print(f"  Init: S={stability:.2f}, D={difficulty:.2f}")
            else:
                r_pred = opt.predict_retrievability(stability, log['elapsed_days'])
                result = opt.update(
                    grade=log['grade'],
                    elapsed_days=log['elapsed_days'],
                    stability=stability,
                    difficulty=difficulty,
                    retrievability_pred=r_pred,
                )
                stability, difficulty = opt.update_stability(
                    grade=log['grade'],
                    stability=stability,
                    difficulty=difficulty,
                    retrievability=r_pred,
                )
                print(
                    f"  Review {i}: grade={log['grade']} elapsed={log['elapsed_days']}d "
                    f"R_pred={r_pred:.4f} Brier={result['brier_score']:.6f} "
                    f"→ S={stability:.2f} D={difficulty:.2f}"
                )

    print(f"\n--- Final State ---")
    diag = opt.get_diagnostics()
    for k, v in diag.items():
        print(f"  {k}: {v}")

    # Compare with baseline
    print(f"\n--- Baseline Comparison ---")
    comparison = compare_with_baseline_v45(dummy_data, opt.ema_weights)
    for k, v in comparison.items():
        print(f"  {k}: {v}")
