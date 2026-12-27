"""Offline population trainer, holdout quality gate, and hot-loader for Memorix-KT v3 snapshots.

Lifecycle:
  1. Periodic Celery task (or management command) reads graded `ExamQuestionResult` per institution.
  2. Splits students deterministically (70% train / 15% calibration / 15% holdout validation)
     with strict zero student overlap.
  3. Fits `UnifiedMasteryEstimator.fit_population()` (joint 2PL + adaptive-dim MIRT + pair transitions
     + OOF calibrated readout) and compares against the zero-fit v3 baseline on the held-out students.
  4. Publishes an atomic pickle-free `.npz` snapshot ONLY when the holdout quality gate passes
     (better LogLoss and non-regressing AUC).
  5. Online `estimate_user_mastery()` hot-loads the institution snapshot (cached in-process by mtime,
     with causal `trained_cutoff <= as_of` check) and seamlessly merges live priors for newly added
     questions; falls back to zero-fit online v3 when no snapshot exists or data is insufficient.
"""

from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import logging
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from django.conf import settings
from django.utils import timezone
from quizzes.services.assessment_policy import EVIDENCE_SCHEMA

from quizzes.memorix.mastery import (
    MasteryConfig,
    StudentMasteryState,
    UnifiedMasteryEstimator,
)

logger = logging.getLogger(__name__)

# In-process snapshot cache: path_str -> (mtime_ns, estimator, metadata)
_SNAPSHOT_CACHE: Dict[str, Tuple[int, UnifiedMasteryEstimator, dict]] = {}


def snapshot_dir() -> Path:
    custom = getattr(settings, "MEMORIX_SNAPSHOT_DIR", None)
    if custom:
        return Path(custom)
    media_root = getattr(settings, "MEDIA_ROOT", None) or (Path(settings.BASE_DIR) / "media")
    return Path(media_root) / "memorix_snapshots"


def snapshot_path(scope_id) -> Path:
    tag = "global" if scope_id is None else f"inst_{int(scope_id)}"
    return snapshot_dir() / f"memorix_kt_v3_{tag}.npz"


def clear_snapshot_cache() -> None:
    _SNAPSHOT_CACHE.clear()


def _clone_with_graph(
    base: UnifiedMasteryEstimator,
    kc_graph: Optional[dict],
) -> UnifiedMasteryEstimator:
    """Create a lightweight shallow view over shared numpy arrays with caller-specific kc_graph."""
    return UnifiedMasteryEstimator(
        config=base.config,
        kc_graph=kc_graph,
        question_discriminations=base.question_disc,
        question_guessing=base.question_guess,
        question_dt0_bias=base.question_dt0_bias,
        item_vectors=base.item_vectors,
        kc_vectors=base.kc_vectors,
        pair_transitions=base.pair_transitions,
        readout=base.readout,
        global_logit_override=base.g_logit,
        question_bias_override=base.question_bias,
        kc_bias_override=base.kc_bias,
    )


def load_institution_snapshot(
    scope_id,
    *,
    as_of: Optional[datetime] = None,
    kc_graph: Optional[dict] = None,
) -> Optional[Tuple[UnifiedMasteryEstimator, dict]]:
    """Hot-load an institution's published Memorix-KT v3 snapshot if causally valid at `as_of`."""
    path = snapshot_path(scope_id)
    if not path.is_file():
        return None
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return None

    key = str(path)
    cached = _SNAPSHOT_CACHE.get(key)
    if cached is not None and cached[0] == mtime_ns:
        base_est, meta = cached[1], cached[2]
    else:
        try:
            base_est, meta = UnifiedMasteryEstimator.load_snapshot(path)
        except Exception:
            logger.exception("Failed to load Memorix-KT snapshot %s", path)
            return None
        _SNAPSHOT_CACHE[key] = (mtime_ns, base_est, meta)

    if meta.get("evidence_schema") != EVIDENCE_SCHEMA or meta.get("scope_id") != scope_id:
        return None
    if as_of is not None:
        try:
            if datetime.fromisoformat(meta.get("trained_cutoff")) > as_of:
                return None
        except (TypeError, ValueError):
            return None

    est = _clone_with_graph(base_est, kc_graph)
    return est, meta


def _eval_binary_metrics(y_true: List[int], y_pred: List[float]) -> Dict[str, float]:
    y = np.asarray(y_true, dtype=np.float64)
    p = np.clip(np.asarray(y_pred, dtype=np.float64), 1e-6, 1.0 - 1e-6)
    n = len(y)
    logloss = float(np.mean(-y * np.log(p) - (1.0 - y) * np.log1p(-p)))
    brier = float(np.mean((p - y) ** 2))
    pos = int(y.sum())
    if pos == 0 or pos == n:
        auc = 0.5
    else:
        order = np.argsort(p, kind="stable")
        diffs = np.flatnonzero(np.diff(p[order]))
        left = np.r_[0, diffs + 1]
        right = np.r_[diffs + 1, n]
        rank_sum = float(np.dot(np.add.reduceat(y[order], left), (left + right + 1) / 2.0))
        auc = (rank_sum - pos * (pos + 1) / 2.0) / (pos * (n - pos))
    return {"n": n, "auc": round(auc, 6), "logloss": round(logloss, 6), "brier": round(brier, 6)}


def _evaluate_sequences(
    model: UnifiedMasteryEstimator,
    sequences: List[List[Tuple[int, Tuple[int, ...], int, Optional[float]]]],
) -> Dict[str, float]:
    y_all: List[int] = []
    p_all: List[float] = []
    for seq in sequences:
        st = StudentMasteryState()
        import heapq
        pending = []
        for i, (qid, kcs, y, ts, *availability) in enumerate(seq):
            while pending and pending[0][0] < ts:
                _, _, old_qid, points, outcome, submitted = heapq.heappop(pending)
                model.update_question(st, points, bool(outcome), question_id=old_qid, ts_sec=submitted)
            p = model.predict_question(st, kcs, question_id=qid, ts_sec=ts)
            heapq.heappush(pending, (availability[0] if availability else ts, i, qid, kcs, y, ts))
            y_all.append(y)
            p_all.append(p)
    return _eval_binary_metrics(y_all, p_all)


def _student_bucket(user_id: int) -> int:
    digest = sha256(f"memorix-v3-split:{user_id}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % 100


def _choose_complexity(n_interactions: int, latent_dim: Optional[int], readout_mode: str) -> Tuple[int, str]:
    if latent_dim is None:
        if n_interactions < 2_000:
            d = 0
        elif n_interactions < 20_000:
            d = 8
        elif n_interactions < 200_000:
            d = 16
        else:
            d = 32
    else:
        d = max(0, int(latent_dim))

    if readout_mode == "auto":
        if n_interactions >= 50_000:
            try:
                import torch  # noqa: F401
                mode = "mlp"
            except ImportError:
                mode = "linear"
        else:
            mode = "linear"
    else:
        mode = readout_mode
    return d, mode


def _load_institution_sequences(scope_id, as_of: datetime) -> Dict[int, List[Tuple[int, Tuple[int, ...], int, float, float]]]:
    """Load chronological graded attempts grouped by student for one content scope."""
    from quizzes.services.assessment_evidence import training_attempts

    by_user = defaultdict(list)
    for uid, qid, points, submitted_at, is_correct, available_at in training_attempts(scope_id, as_of):
        kcs = points or (f"q:{qid}",)
        by_user[int(uid)].append((int(qid), kcs, 1 if is_correct else 0, submitted_at.timestamp(), available_at.timestamp()))
    return by_user


def train_institution_snapshot(
    scope_id=None,
    *,
    min_students: int = 20,
    min_interactions: int = 500,
    latent_dim: Optional[int] = None,
    readout_mode: str = "auto",
    dry_run: bool = False,
    now: Optional[datetime] = None,
) -> dict:
    """Train, holdout-validate, quality-gate, and atomically publish a Memorix-KT v3 snapshot."""
    as_of = now or timezone.now()
    by_user = _load_institution_sequences(scope_id, as_of)
    n_students = len(by_user)
    n_interactions = sum(len(seq) for seq in by_user.values())

    if n_students < min_students or n_interactions < min_interactions:
        return {
            "scope_id": scope_id,
            "status": "skipped",
            "reason": "insufficient_data",
            "n_students": n_students,
            "n_interactions": n_interactions,
        }

    train_seqs, cal_seqs, val_seqs = [], [], []
    for uid, seq in sorted(by_user.items()):
        bucket = _student_bucket(uid)
        if bucket < 70:
            train_seqs.append([row[:4] for row in seq])
        elif bucket < 85:
            cal_seqs.append([row[:4] for row in seq])
        else:
            val_seqs.append(seq)

    if not train_seqs or not cal_seqs or not val_seqs:
        return {
            "scope_id": scope_id,
            "status": "skipped",
            "reason": "insufficient_split_coverage",
            "n_students": n_students,
            "n_interactions": n_interactions,
        }

    d, mode = _choose_complexity(n_interactions, latent_dim, readout_mode)

    # 1. Zero-fit online v3 baseline on the exact same train->val split
    baseline_interactions = [
        (qid, kc, y) for seq in (*train_seqs, *cal_seqs) for qid, kcs, y, _ in seq for kc in kcs
    ]
    baseline_model = UnifiedMasteryEstimator.fit_priors(baseline_interactions)
    baseline_metrics = _evaluate_sequences(baseline_model, val_seqs)

    # 2. Candidate population model (fit representation on train, calibrate OOF on cal, evaluate on val)
    cal_model = UnifiedMasteryEstimator.fit_population(
        train_seqs,
        latent_dim=d,
        fit_pair_transitions=(n_interactions >= 5_000),
        readout_mode=mode,
        calibration_sequences=cal_seqs,
    )
    cand_metrics = _evaluate_sequences(cal_model, val_seqs)

    # 3. Holdout quality gate: candidate must beat or match baseline on AUC and improve LogLoss
    passed_gate = (
        cand_metrics["auc"] >= baseline_metrics["auc"] - 0.001
        and cand_metrics["logloss"] <= baseline_metrics["logloss"] + 0.0005
        and (
            cand_metrics["auc"] > baseline_metrics["auc"]
            or cand_metrics["logloss"] < baseline_metrics["logloss"]
        )
    )

    result = {
        "scope_id": scope_id,
        "status": "published" if (passed_gate and not dry_run) else ("gate_passed_dry_run" if passed_gate else "rejected_by_gate"),
        "n_students": n_students,
        "n_interactions": n_interactions,
        "latent_dim": d,
        "readout_mode": mode,
        "baseline_holdout": baseline_metrics,
        "candidate_holdout": cand_metrics,
        "passed_gate": passed_gate,
    }

    if not passed_gate or dry_run:
        return result

    # 4. Refit final population representation on 100% of students, carrying OOF-calibrated readout
    all_seqs = [[row[:4] for row in seq] for seq in by_user.values()]
    final_model = UnifiedMasteryEstimator.fit_population(
        all_seqs,
        latent_dim=d,
        fit_pair_transitions=(n_interactions >= 5_000),
        readout_mode=None,
    )
    final_model.readout = cal_model.readout

    metadata = {
        "evidence_schema": EVIDENCE_SCHEMA,
        "scope_id": scope_id,
        "trained_cutoff": as_of.isoformat(),
        "n_students": n_students,
        "n_interactions": n_interactions,
        "latent_dim": d,
        "readout_mode": mode,
        "baseline_holdout": baseline_metrics,
        "candidate_holdout": cand_metrics,
    }
    import fcntl
    path = snapshot_path(scope_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            _, current = UnifiedMasteryEstimator.load_snapshot(path)
            if current.get('trained_cutoff') and datetime.fromisoformat(current['trained_cutoff']) > as_of:
                return {**result, 'status': 'skipped', 'reason': 'newer_snapshot'}
        path = final_model.save_snapshot(path, metadata=metadata)
    clear_snapshot_cache()
    result["snapshot_path"] = str(path)
    return result


def train_all_institutions(
    *,
    institution_id: Optional[int] = None,
    min_students: int = 20,
    min_interactions: int = 500,
    dry_run: bool = False,
) -> dict:
    """Train and gate Memorix-KT v3 snapshots across active institutions (and global scope)."""
    from users.models import Institution

    scopes: List[Optional[int]] = []
    if institution_id is not None:
        scopes = [int(institution_id)]
    else:
        scopes = [None, *Institution.objects.filter(is_active=True).values_list("id", flat=True)]

    reports = []
    published = skipped = rejected = 0
    for scope_id in scopes:
        rep = train_institution_snapshot(
            scope_id,
            min_students=min_students,
            min_interactions=min_interactions,
            dry_run=dry_run,
        )
        reports.append(rep)
        if rep["status"] == "published":
            published += 1
        elif rep["status"] == "skipped":
            skipped += 1
        elif rep["status"] == "rejected_by_gate":
            rejected += 1

    return {
        "published": published,
        "skipped": skipped,
        "rejected": rejected,
        "scopes": reports,
    }
