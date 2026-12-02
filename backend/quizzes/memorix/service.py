"""
MemorixService — Production bridge between MemorixOptimizer and Django models.

Core algorithm:
  - Weibull forgetting curve:  R(t) = exp(-(t/λ)^k)
  - Online SGD with Nesterov momentum after every review
  - Brier score loss (strictly proper scoring rule)
  - Regret-minimizing review scheduling
  - Per-user weight vectors persisted in MemorixProfile.weights

Usage:
    status = MemorixService.update_status(user_id, status, rating)
"""

import math
import logging
from collections import Counter, defaultdict
from typing import Optional

import numpy as np
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from core.utils import get_content_institution_id
from quizzes.models import (
    GradingRecord, ItemParameter, KnowledgePoint, MemorixProfile, Question, ReviewLog, UserQuestionStatus,
)
from users.models import User
from quizzes.memorix.mastery import MasteryConfig, StudentMasteryState, UnifiedMasteryEstimator, _logit, _sigmoid
from quizzes.memorix.optimizer import (
    LN_09,
    MEMORIX_DEFAULT_WEIGHTS,
    MemorixOptimizer,
    W_DELTA_D,
    W_INIT_D,
    W_WEIBULL_K,
)

logger = logging.getLogger(__name__)


def _get_optimizer(user_id: int, profile=None) -> MemorixOptimizer:
    if profile is None:
        profile = MemorixProfile.objects.filter(user_id=user_id).first()
    weights = profile.weights if profile and len(profile.weights or []) == 20 else MEMORIX_DEFAULT_WEIGHTS
    opt = MemorixOptimizer(weights=np.array(weights, dtype=np.float64))
    state = profile.optimizer_state if profile else {}
    if state:
        opt.weights = np.array(state['weights'], dtype=np.float64)
        opt.ema_weights = np.array(state['ema_weights'], dtype=np.float64)
        opt.velocity = np.array(state['velocity'], dtype=np.float64)
        opt.update_count = state['update_count']
        opt.lr = state['learning_rate']
    return opt


def _save_weights(profile: MemorixProfile, opt: MemorixOptimizer):
    """Save all online learning state together with its EMA serving weights."""
    profile.weights = opt.ema_weights.tolist()
    profile.optimizer_state = {
        'weights': opt.weights.tolist(),
        'ema_weights': opt.ema_weights.tolist(),
        'velocity': opt.velocity.tolist(),
        'update_count': opt.update_count,
        'learning_rate': opt.lr,
    }
    profile.total_reviews_used = opt.update_count
    profile.last_optimized_at = timezone.now()
    profile.save(update_fields=['weights', 'optimizer_state', 'total_reviews_used', 'last_optimized_at'])


def load_optimizer(user_id: int) -> MemorixOptimizer:
    """Load one fresh per-user optimizer snapshot for batch predictions."""
    return _get_optimizer(user_id)


def predict_retrievability(
    stability: float,
    elapsed_days: float,
    user_id: Optional[int] = None,
    optimizer: Optional[MemorixOptimizer] = None,
) -> float:
    """
    Weibull-90 forgetting curve: R(t) = 0.9^((t/S)^k) = exp(ln(0.9) * (t/S)^k).
    Uses EMA serving weights when an optimizer/user is provided.
    """
    if stability <= 0:
        return 0.0
    if optimizer is None and user_id:
        optimizer = _get_optimizer(user_id)
    if optimizer is not None:
        return optimizer.predict_retrievability(stability, elapsed_days, use_ema=True)
    k = float(MEMORIX_DEFAULT_WEIGHTS[W_WEIBULL_K])
    t_over_s = max(0.0, float(elapsed_days) / max(float(stability), 0.01))
    return float(math.exp(max(-50.0, LN_09 * (t_over_s ** k))))


class MemorixService:
    """Production interface for Memorix scheduling operations (single source of truth with MemorixOptimizer)."""

    @staticmethod
    @transaction.atomic
    def update_status(user_id: int, status: UserQuestionStatus, rating: int) -> UserQuestionStatus:
        """
        Update a UserQuestionStatus using MemorixOptimizer's unified Weibull-90
        stability/difficulty transition & regret-minimizing schedule, then perform
        an unbiased online SGD update.

        rating: 1=Again, 2=Hard, 3=Good, 4=Easy
        """
        # Every learning write uses the same user -> status -> profile lock order.
        User.objects.select_for_update().get(pk=user_id)
        status = UserQuestionStatus.objects.select_for_update().get(pk=status.pk, user_id=user_id)
        profile, _ = MemorixProfile.objects.get_or_create(user_id=user_id)
        profile = MemorixProfile.objects.select_for_update().get(pk=profile.pk)
        opt = _get_optimizer(user_id, profile=profile)
        w_serve = opt.serving_weights()
        now = timezone.now()
        rating = max(1, min(4, rating))

        # ── Compute elapsed days since last review ──
        if status.reps == 0 or not status.last_review:
            elapsed_days = 0.0
        else:
            elapsed_days = max(0.0, (now - status.last_review).total_seconds() / 86400.0)

        previous_stability = status.stability
        previous_difficulty = status.difficulty
        first_review = status.reps == 0
        retrievability = (
            0.0 if first_review else opt.predict_retrievability(previous_stability, elapsed_days, use_ema=True)
        )

        if first_review:
            # ── Initial learning (Weibull-90: R(S) == 0.90) ──
            status.stability = float(w_serve[rating - 1])  # w0..w3
            status.difficulty = float(w_serve[W_INIT_D]) - (rating - 3) * float(w_serve[W_DELTA_D])
            status.difficulty = max(1.0, min(10.0, status.difficulty))
            status.reps = 1
            if rating == 1:
                status.lapses += 1
            status.last_review = now
            interval_days = max(1, round(opt.schedule_next_review(status.stability, status.difficulty, use_ema=True)))
            status.next_review_at = now + timezone.timedelta(days=interval_days)
        else:
            # ── Unified transition via MemorixOptimizer (eliminates service/optimizer drift) ──
            new_s, new_d = opt.update_stability(
                grade=rating,
                stability=previous_stability,
                difficulty=previous_difficulty,
                retrievability=retrievability,
                use_ema=True,
            )
            status.stability = new_s
            status.difficulty = new_d
            if rating == 1:
                status.lapses += 1
            status.reps += 1
            status.last_review = now
            interval_days = max(1, round(opt.schedule_next_review(status.stability, status.difficulty, use_ema=True)))
            status.next_review_at = now + timezone.timedelta(days=interval_days)

        status.save()

        kp_id = status.question.knowledge_point_id
        if kp_id:
            ReviewLog.objects.create(
                user_id=user_id,
                knowledge_point_id=kp_id,
                grade=rating,
                elapsed_days=elapsed_days,
                predicted_retrievability=retrievability,
            )

        if not first_review:
            opt.update(
                grade=rating,
                elapsed_days=elapsed_days,
                stability=previous_stability,
                difficulty=previous_difficulty,
                retrievability_pred=retrievability,
            )
            _save_weights(profile, opt)

        # ── Memorix-Field: update u_i on BOTH success and failure ──
        if kp_id and getattr(settings, 'MEMORIX_FIELD_ENABLED', False):
            inst_id = status.user.institution_id
            is_correct = rating >= 2
            r_eff = (0.85 if is_correct else 0.25) if first_review else retrievability

            def propagate():
                from quizzes.memorix.field import update_u_on_review
                try:
                    update_u_on_review(user_id, kp_id, is_correct, r_eff, institution_id=inst_id)
                except Exception:
                    logger.exception('Memorix field update failed for user %s', user_id)

            transaction.on_commit(propagate)

        return status

    @staticmethod
    def predict_retrievability(
        stability: float,
        elapsed_days: float,
        user_id: Optional[int] = None,
        optimizer: Optional[MemorixOptimizer] = None,
    ) -> float:
        """Weibull forgetting curve: R(t) = exp(-(t/λ)^k)."""
        return predict_retrievability(stability, elapsed_days, user_id, optimizer)

    @staticmethod
    @transaction.atomic
    def flush_user_weights(user_id: int):
        """Online updates are durable already; preserve the explicit flush API."""
        User.objects.select_for_update().get(pk=user_id)
        profile = MemorixProfile.objects.select_for_update().filter(user_id=user_id).first()
        if profile:
            _save_weights(profile, _get_optimizer(user_id, profile=profile))


def question_mastery_points(questions):
    """Read the primary and explicitly tagged leaf points in each question's content scope."""
    by_id = {question.pk: question for question in questions if question.pk}
    primary_ids = {q.knowledge_point_id for q in by_id.values() if q.knowledge_point_id}
    primary_scopes = dict(KnowledgePoint.objects.filter(pk__in=primary_ids).values_list('pk', 'institution_id'))
    links = {
        qid: [q.knowledge_point_id] if q.knowledge_point_id in primary_scopes
        and primary_scopes[q.knowledge_point_id] == q.institution_id else []
        for qid, q in by_id.items()
    }
    edges = Question.additional_knowledge_points.through.objects.filter(
        question_id__in=by_id, knowledgepoint__level='kp',
    ).order_by('knowledgepoint_id')
    for qid, point, institution in edges.values_list('question_id', 'knowledgepoint_id', 'knowledgepoint__institution_id'):
        question = by_id[qid]
        if institution == question.institution_id and point != question.knowledge_point_id:
            links[qid].append(point)
    return links


def _hierarchical_priors(user, now, scope_id, questions, points, known_kcs, default_global_prior):
    """Fit empirical population prior + hierarchical multi-KC/item priors + 2PL/3PL IRT params."""
    from ai_assistant.services.state.sdtm.assessment_memory import graded_results_at

    nearby = Question.objects.filter(institution_id=scope_id).filter(
        Q(pk__in=questions)
        | Q(knowledge_point_id__in=known_kcs)
        | Q(additional_knowledge_points__in=known_kcs),
    ).values('pk').distinct()
    counts = graded_results_at(now).filter(question_id__in=nearby).exclude(exam__user=user).order_by().values(
        'question_id', 'question__knowledge_point_id', 'question__q_type', 'question__subjective_type',
    ).annotate(n=Count('pk'), correct=Count('pk', filter=Q(is_correct=True)))

    # Map additional KCs for peer questions so multi-KC questions contribute to all linked KCs
    peer_extra = defaultdict(list)
    peer_qids = [row['question_id'] for row in counts]
    if peer_qids:
        for qid, kp_id in Question.additional_knowledge_points.through.objects.filter(
            question_id__in=peer_qids, knowledgepoint__institution_id=scope_id, knowledgepoint__level='kp',
        ).values_list('question_id', 'knowledgepoint_id'):
            peer_extra[qid].append(kp_id)

    kc_n, kc_correct, format_n, format_correct = Counter(), Counter(), Counter(), Counter()
    item_counts = {}
    tot_ok, tot_n = 0, 0
    for row in counts:
        qid = row['question_id']
        n_val, ok_val = row['n'], row['correct']
        tot_n += n_val
        tot_ok += ok_val
        item_counts[qid] = (ok_val, n_val)
        linked = []
        primary_kp = row['question__knowledge_point_id']
        if primary_kp is not None:
            linked.append(primary_kp)
        for extra_kp in peer_extra.get(qid, ()):
            if extra_kp != primary_kp:
                linked.append(extra_kp)
        if not linked:
            linked = [None]
        for kp in linked:
            key = (kp, row['question__q_type'], row['question__subjective_type'] or '')
            kc_n[kp] += n_val
            kc_correct[kp] += ok_val
            format_n[key] += n_val
            format_correct[key] += ok_val

    # Empirical-Bayes population global_prior (replaces hardcoded 0.70 when peer data exists)
    global_prior = (tot_ok + 20.0 * default_global_prior) / (tot_n + 20.0)

    kc_priors = {kp: (kc_correct[kp] + 10 * global_prior) / (kc_n[kp] + 10) for kp in known_kcs}
    own_irt_evidence = GradingRecord.objects.filter(
        user=user, question_id=OuterRef('question_id'), graded_at__lte=OuterRef('last_estimated_at'),
    )
    irt_params = {
        qid: (discrimination, difficulty, guessing, samples)
        for qid, discrimination, difficulty, guessing, samples in ItemParameter.objects.filter(
            question_id__in=questions, institution_id=scope_id, responses_count__gt=0,
            last_estimated_at__lte=now,
        ).filter(~Exists(own_irt_evidence))
        .values_list('question_id', 'discrimination', 'difficulty', 'guessing', 'responses_count')
    }
    item_priors = {}
    item_discriminations = {}
    item_guessing = {}
    for qid, question in questions.items():
        formats = [(kp, question.q_type, question.subjective_type or '') for kp in points[qid] or [None]]
        parent = sum(
            (format_correct[key] + 10 * kc_priors.get(key[0], global_prior)) / (format_n[key] + 10)
            for key in formats
        ) / len(formats)
        item_correct, item_n = item_counts.get(qid, (0, 0))
        elo_delta = Question.DIFFICULTY_MAP['normal'] - question.difficulty
        prior = _sigmoid(_logit(parent) + math.log(10) * elo_delta / 800)
        if qid in irt_params:
            disc, difficulty, guessing, samples = irt_params[qid]
            item_discriminations[qid] = max(0.25, min(3.0, float(disc)))
            if guessing and guessing > 0:
                item_guessing[qid] = min(0.30, float(guessing))
            if not item_n:
                item_correct, item_n = samples * _sigmoid(-difficulty), samples
        item_priors[qid] = (item_correct + 15 * prior) / (item_n + 15)
    return global_prior, kc_priors, item_priors, item_discriminations, item_guessing


def estimate_user_mastery(
    user,
    question_ids=None,
    *,
    now=None,
    kc_graph=None,
    max_history: int = 300,
    use_snapshot: bool = True,
) -> dict:
    """Replay one observation per graded answer, then predict the scoped candidate questions.

    When a causally valid institution snapshot exists (trained via `train_memorix_snapshots_task`),
    hot-loads its fitted 2PL/MIRT/readout parameters and merges live hierarchical priors for any
    newly added questions; otherwise falls back seamlessly to online zero-fit Memorix-KT v3.
    """
    from ai_assistant.services.state.sdtm.assessment_memory import read_mastery_attempts
    from quizzes.memorix.snapshot_trainer import load_institution_snapshot

    now = now or timezone.now()
    now_ts = now.timestamp()
    candidate_ids = list(dict.fromkeys(question_ids or []))
    scope_id = get_content_institution_id(user)

    history = read_mastery_attempts(user, as_of=now, limit=max_history)
    question_ids = set(candidate_ids) | {attempt.question_id for attempt in history}
    questions = Question.objects.filter(pk__in=question_ids, institution_id=scope_id).only(
        'knowledge_point_id', 'institution_id', 'q_type', 'subjective_type', 'difficulty',
    ).in_bulk()
    points = question_mastery_points(questions.values())
    mentioned = {point for attempt in history for point in attempt.knowledge_point_ids}
    known_kcs = set(KnowledgePoint.objects.filter(pk__in=mentioned, institution_id=scope_id).values_list('pk', flat=True))
    known_kcs.update(point for linked in points.values() for point in linked)

    scoped_graph = {
        kp: [(neighbor, weight) for neighbor, weight in neighbors if neighbor in known_kcs]
        for kp, neighbors in (kc_graph or {}).items()
        if kp in known_kcs
    }

    loaded = load_institution_snapshot(scope_id, as_of=now, kc_graph=scoped_graph) if use_snapshot else None
    if loaded is not None:
        estimator, snap_meta = loaded
        model_source = 'snapshot'
        # Merge live hierarchical priors for any brand-new questions/KCs added after snapshot cutoff
        unseen_q = {qid: q for qid, q in questions.items() if qid not in estimator.question_bias}
        unseen_kc = {kp for kp in known_kcs if kp not in estimator.kc_bias}
        if unseen_q or unseen_kc:
            _, live_kc, live_item, live_disc, live_guess = _hierarchical_priors(
                user, now, scope_id, unseen_q, points, unseen_kc | known_kcs, estimator.config.global_prior,
            )
            for kp in unseen_kc:
                if kp in live_kc:
                    estimator.kc_bias[kp] = _logit(live_kc[kp]) - estimator.g_logit
            for qid in unseen_q:
                if qid in live_item:
                    estimator.question_bias[qid] = _logit(live_item[qid]) - estimator.g_logit
                if qid in live_disc:
                    estimator.question_disc[qid] = live_disc[qid]
                if qid in live_guess:
                    estimator.question_guess[qid] = live_guess[qid]
    else:
        model_source = 'online_fallback'
        base_config = MasteryConfig()
        global_prior, kc_priors, item_priors, item_disc, item_guess = _hierarchical_priors(
            user, now, scope_id, questions, points, known_kcs, base_config.global_prior,
        )
        config = MasteryConfig(global_prior=global_prior)
        estimator = UnifiedMasteryEstimator(
            config=config,
            kc_priors=kc_priors,
            question_priors=item_priors,
            question_discriminations=item_disc,
            question_guessing=item_guess,
            kc_graph=scoped_graph,
        )

    state = StudentMasteryState()
    for attempt in history:
        qid = attempt.question_id
        estimator.update_question(
            state, [point for point in attempt.knowledge_point_ids if point in known_kcs] or [f'q:{qid}'],
            attempt.is_correct, question_id=qid, ts_sec=attempt.submitted_at.timestamp(),
        )

    predictions = {
        qid: round(estimator.predict_question(state, points[qid] or [f'q:{qid}'], question_id=qid, ts_sec=now_ts), 4)
        for qid in candidate_ids if qid in points
    }
    return {
        'theta_global': round(state.theta_global, 4),
        'history_count': len(history),
        'model_source': model_source,
        'predictions': predictions,
        'knowledge_points': {qid: points[qid] for qid in predictions},
        'knowledge_mastery': {
            kp: {'score': round(100 * estimator.predict(state, kp, ts_sec=now_ts), 2),
                 'observed_at': state.last_kc_ts_sec[kp]}
            for kp in known_kcs if kp in state.last_kc_ts_sec
        },
    }
