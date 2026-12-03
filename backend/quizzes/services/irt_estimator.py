"""
IRT 3PL 参数估计服务。

实现三参数 Logistic 模型的题目参数 (a, b, c) 和学生能力 (θ) 估计。
使用 scipy.optimize.minimize 做 MLE，通过 GradingRecord 积累的答题数据驱动。

仅当某题目的 GradingRecord 数 >= MIN_RESPONSES 时触发估计。
"""

import logging
import math
from dataclasses import dataclass
from typing import Optional

import numpy as np
from django.utils import timezone

logger = logging.getLogger(__name__)

# 估计所需最少答题记录数
MIN_RESPONSES = 50


@dataclass
class ItemEstimate:
    discrimination: float  # a 参数，区分度
    difficulty: float      # b 参数，难度
    guessing: float        # c 参数，猜测概率
    responses_count: int


class IRTEstimator:
    """3PL IRT 参数估计器。所有方法为静态方法。"""

    # ── 3PL 模型 ──────────────────────────────────────

    @staticmethod
    def p_correct(theta: float, a: float, b: float, c: float) -> float:
        """3PL 概率：c + (1-c) / (1 + exp(-a*(theta - b)))"""
        logit = -a * (theta - b)
        # 数值稳定：clamp logit 避免溢出
        logit = max(-50.0, min(50.0, logit))
        return c + (1.0 - c) / (1.0 + math.exp(logit))

    # ── 题目参数估计 ──────────────────────────────────

    @staticmethod
    def estimate_item_parameters(responses: list[dict]) -> Optional[ItemEstimate]:
        """
        估计单题的 3PL 参数 (a, b, c)。

        responses: [{'theta': float, 'is_correct': bool}, ...]
        要求 len(responses) >= MIN_RESPONSES。

        使用 MLE（L-BFGS-B）最大化 log-likelihood。
        """
        if len(responses) < MIN_RESPONSES:
            return None

        try:
            from scipy.optimize import minimize
        except ImportError:
            logger.warning("scipy not installed, skipping IRT estimation")
            return None

        thetas = np.array([r['theta'] for r in responses])
        corrects = np.array([1.0 if r['is_correct'] else 0.0 for r in responses])

        def neg_log_lik(params):
            a, b, c = params
            # 参数约束
            a = max(0.2, min(5.0, a))
            b = max(-3.0, min(3.0, b))
            c = max(0.0, min(0.5, c))

            p = c + (1.0 - c) / (1.0 + np.exp(-a * (thetas - b)))
            p = np.clip(p, 1e-6, 1.0 - 1e-6)  # 避免 log(0)
            ll = corrects * np.log(p) + (1.0 - corrects) * np.log(1.0 - p)
            return -np.sum(ll)

        # 初始值：a=1.0, b=0.0, c=0.25
        result = minimize(
            neg_log_lik,
            x0=[1.0, 0.0, 0.25],
            bounds=[(0.2, 5.0), (-3.0, 3.0), (0.0, 0.5)],
            method='L-BFGS-B',
        )

        a, b, c = result.x
        return ItemEstimate(
            discrimination=round(float(a), 3),
            difficulty=round(float(b), 3),
            guessing=round(float(c), 3),
            responses_count=len(responses),
        )

    # ── 学生能力估计 ──────────────────────────────────

    @staticmethod
    def estimate_user_ability(
        responses: list[dict],
        item_params: dict[int, ItemEstimate],
        prior_std: float = 1.0,
    ) -> Optional[float]:
        """
        给定题目参数，使用联合似然 + 标准正态先验（MAP）估计单个学生的 θ（能力）。

        responses: [{'question_id': int, 'is_correct': bool}, ...]
        item_params: {question_id: ItemEstimate, ...}

        只使用有 IRT 参数的题目；联合最小化：
          -Σ [y_i log P_i(θ) + (1 - y_i) log(1 - P_i(θ))] + θ² / (2 * prior_std²)
        """
        valid = [
            (item_params[r['question_id']], 1.0 if r['is_correct'] else 0.0)
            for r in responses
            if r['question_id'] in item_params
        ]
        if len(valid) < 3:
            return None

        try:
            from scipy.optimize import minimize_scalar
        except ImportError:
            return None

        inv_var = 1.0 / (prior_std ** 2) if prior_std and prior_std > 0 else 0.0

        def joint_neg_log_posterior(theta: float) -> float:
            total = 0.5 * inv_var * (theta ** 2)
            for ip, correct in valid:
                p = IRTEstimator.p_correct(theta, ip.discrimination, ip.difficulty, ip.guessing)
                p = max(1e-6, min(1.0 - 1e-6, p))
                total -= correct * math.log(p) + (1.0 - correct) * math.log(1.0 - p)
            return total

        result = minimize_scalar(joint_neg_log_posterior, bounds=(-3.0, 3.0), method='bounded')
        return round(float(result.x), 4)

    # ── 批处理入口 ────────────────────────────────────

    @staticmethod
    def run_batch_estimation(min_responses: int = MIN_RESPONSES, dry_run: bool = False,
                             institution_id: int = None):
        """
        全量批处理入口（机构隔离）。

        1. 对满足 MIN_RESPONSES 的题目按机构估计 a/b/c → ItemParameter
        2. 对每道有 ItemParameter 的题目的作答学生估计 θ → UserAbility

        institution_id: 指定机构（None = 所有机构逐个处理）
        """
        from django.contrib.auth import get_user_model
        from quizzes.models import GradingRecord, ItemParameter, UserAbility, Question
        from users.models import Institution

        User = get_user_model()

        institutions = Institution.objects.filter(is_active=True)
        if institution_id:
            institutions = institutions.filter(id=institution_id)

        result = {'items_estimated': 0, 'users_estimated': 0, 'institutions': 0}

        for inst in institutions:
            inst_result = IRTEstimator._estimate_for_institution(
                inst, min_responses, dry_run
            )
            result['items_estimated'] += inst_result['items_estimated']
            result['users_estimated'] += inst_result['users_estimated']
            result['institutions'] += 1

        items_est = result['items_estimated']
        users_est = result['users_estimated']
        inst_count = result['institutions']
        result['message'] = (
            f'完成：{items_est} 道题目的 IRT 参数已估计，'
            f'{users_est} 名学生能力已估计，'
            f'覆盖 {inst_count} 个机构'
        )
        return result

    @staticmethod
    def _estimate_for_institution(inst, min_responses: int, dry_run: bool):
        """单个机构的无泄露联合交替 MAP 2PL/3PL IRT 参数估计。

        先跨全量作答记录联合交替估计学生全局能力 θ_u 与题目难度/区分度 (a_q, b_q)，
        彻底消除旧版用同题 UserQuestionStatus.stability 初始化 θ 造成的目标泄露；
        再对样本量 >= min_responses 的题目做 3PL MLE 精估，并回估分知识点学生能力。
        """
        from quizzes.models import GradingRecord, ItemParameter, UserAbility, Question

        # Step 1: 收集该机构的所有 GradingRecord（单次查询，无 N+1）
        records = list(
            GradingRecord.objects.filter(
                user__institution=inst,
                question_id__isnull=False,
            ).values_list('user_id', 'question_id', 'is_correct')
        )
        if not records:
            return {
                'items_estimated': 0,
                'users_estimated': 0,
                'message': '没有满足最小答题数要求的题目',
                'min_responses': min_responses,
            }

        # Step 2: 跨题联合交替 MAP 2PL 估计学生全局 θ_u（严格无同题泄露）
        u_map: dict[int, int] = {}
        q_map: dict[int, int] = {}
        u_idx_list: list[int] = []
        q_idx_list: list[int] = []
        y_list: list[float] = []
        for uid, qid, ok in records:
            ui = u_map.setdefault(uid, len(u_map))
            qi = q_map.setdefault(qid, len(q_map))
            u_idx_list.append(ui)
            q_idx_list.append(qi)
            y_list.append(1.0 if ok else 0.0)

        u_arr = np.asarray(u_idx_list, dtype=np.int32)
        q_arr = np.asarray(q_idx_list, dtype=np.int32)
        y_arr = np.asarray(y_list, dtype=np.float64)
        n_u, n_q = len(u_map), len(q_map)

        gmean = float(np.clip(y_arr.mean(), 0.02, 0.98))
        mu = math.log(gmean / (1.0 - gmean))
        theta_vec = np.zeros(n_u, dtype=np.float64)
        b_vec = np.zeros(n_q, dtype=np.float64)
        a_vec = np.ones(n_q, dtype=np.float64)

        for it in range(10):
            z = np.clip(mu + a_vec[q_arr] * theta_vec[u_arr] + b_vec[q_arr], -20.0, 20.0)
            p = 1.0 / (1.0 + np.exp(-z))
            w = np.clip(p * (1.0 - p), 1e-4, 0.25)
            err = y_arr - p
            g_b = np.bincount(q_arr, weights=err, minlength=n_q) - 5.0 * b_vec
            h_b = np.bincount(q_arr, weights=w, minlength=n_q) + 5.0
            b_vec += np.clip(g_b / h_b, -1.5, 1.5)

            z = np.clip(mu + a_vec[q_arr] * theta_vec[u_arr] + b_vec[q_arr], -20.0, 20.0)
            p = 1.0 / (1.0 + np.exp(-z))
            w = np.clip(p * (1.0 - p), 1e-4, 0.25)
            err = y_arr - p
            aq = a_vec[q_arr]
            g_u = np.bincount(u_arr, weights=err * aq, minlength=n_u) - 1.0 * theta_vec
            h_u = np.bincount(u_arr, weights=w * aq * aq, minlength=n_u) + 1.0
            theta_vec += np.clip(g_u / h_u, -1.5, 1.5)

            th_m = float(theta_vec.mean())
            th_s = max(float(theta_vec.std()), 1e-6)
            b_vec += a_vec * th_m
            theta_vec = (theta_vec - th_m) / th_s
            a_vec *= th_s

            if it >= 2:
                z = np.clip(mu + a_vec[q_arr] * theta_vec[u_arr] + b_vec[q_arr], -20.0, 20.0)
                p = 1.0 / (1.0 + np.exp(-z))
                w = np.clip(p * (1.0 - p), 1e-4, 0.25)
                err = y_arr - p
                th = theta_vec[u_arr]
                g_a = np.bincount(q_arr, weights=err * th, minlength=n_q) - 15.0 * (a_vec - 1.0)
                h_a = np.bincount(q_arr, weights=w * th * th, minlength=n_q) + 15.0
                a_vec = np.clip(a_vec + np.clip(g_a / h_a, -0.5, 0.5), 0.2, 3.5)

        user_theta = {uid: float(np.clip(theta_vec[ui], -3.0, 3.0)) for uid, ui in u_map.items()}
        question_responses: dict[int, list[dict]] = {}
        for uid, qid, ok in records:
            question_responses.setdefault(qid, []).append({
                'theta': user_theta[uid],
                'is_correct': bool(ok),
            })

        # Step 3: 对样本充足的题目做 3PL 精估
        estimated_items: dict[int, ItemEstimate] = {}
        for qid, responses in question_responses.items():
            if len(responses) < min_responses:
                continue
            est = IRTEstimator.estimate_item_parameters(responses)
            if est is None:
                continue
            estimated_items[qid] = est
            if not dry_run:
                ItemParameter.objects.update_or_create(
                    question_id=qid,
                    institution_id=inst.id,
                    defaults={
                        'discrimination': est.discrimination,
                        'difficulty': est.difficulty,
                        'guessing': est.guessing,
                        'responses_count': est.responses_count,
                        'last_estimated_at': timezone.now(),
                    },
                )
            logger.info(
                "IRT item %d: a=%.3f b=%.3f c=%.3f (n=%d)",
                qid, est.discrimination, est.difficulty, est.guessing, est.responses_count,
            )

        if not estimated_items:
            return {
                'items_estimated': 0,
                'users_estimated': 0,
                'message': '没有满足最小答题数要求的题目',
                'min_responses': min_responses,
            }

        # Step 4: 基于估计的题目参数回估学生全局 & 分知识点能力
        user_responses: dict[int, list[dict]] = {}
        for uid, qid, ok in records:
            if qid in estimated_items:
                user_responses.setdefault(uid, []).append({
                    'question_id': qid,
                    'is_correct': bool(ok),
                })

        question_kp = dict(
            Question.objects.filter(id__in=list(estimated_items.keys()))
            .values_list('id', 'knowledge_point_id')
        )

        users_estimated = 0
        for uid, responses in user_responses.items():
            global_theta = IRTEstimator.estimate_user_ability(responses, estimated_items)
            if global_theta is None:
                continue

            kp_responses: dict[int, list[dict]] = {}
            for r in responses:
                kp_id = question_kp.get(r['question_id'])
                if kp_id:
                    kp_responses.setdefault(kp_id, []).append(r)

            if not dry_run:
                for kp_id, kp_resps in kp_responses.items():
                    kp_theta = IRTEstimator.estimate_user_ability(kp_resps, estimated_items)
                    final_theta = kp_theta if kp_theta is not None else global_theta
                    UserAbility.objects.update_or_create(
                        user_id=uid,
                        knowledge_point_id=kp_id,
                        institution_id=inst.id,
                        defaults={
                            'theta': final_theta,
                            'responses_count': len(kp_resps),
                        },
                    )
                    users_estimated += 1

        return {
            'items_estimated': len(estimated_items),
            'users_estimated': users_estimated,
            'total_questions': len(question_responses),
            'message': f'完成：{len(estimated_items)} 道题目的 IRT 参数已估计',
        }
