import logging
from datetime import timedelta
from hashlib import blake2b

from celery import shared_task
from django.db import connection, transaction
from django.utils import timezone

from quizzes.ai_workflow import run_exam_grading
from quizzes.services.exam_grading_state import GRADING_HARD_LIMIT

logger = logging.getLogger(__name__)
QUESTION_PIPELINE_HARD_LIMIT = 660
QUESTION_PIPELINE_RECOVERY_DELAY = timedelta(seconds=QUESTION_PIPELINE_HARD_LIMIT + 60)
QUESTION_PIPELINE_QUEUE_ERROR = '任务暂未入队，请用原任务重试。'


@shared_task(name='quizzes.run_exam_grading_task', soft_time_limit=120, time_limit=GRADING_HARD_LIMIT)
def run_exam_grading_task(user_id: int, exam_id: int, questions_data=None):
    # Existing broker messages can still carry answers. Persisted results own grading input.
    run_exam_grading(user_id, exam_id)


@shared_task(name='quizzes.diagnose_exam_result_misconception_task', soft_time_limit=120, time_limit=180)
def diagnose_exam_result_misconception_task(exam_result_id: int):
    from quizzes.services.misconception_persistence import diagnose_exam_result_and_persist

    diagnose_exam_result_and_persist(exam_result_id)


@shared_task(name='quizzes.precompute_distractor_diagnoses_task', soft_time_limit=600, time_limit=660)
def precompute_distractor_diagnoses_task(question_ids: list[int]):
    from quizzes.services.misconception_persistence import batch_precompute_distractor_diagnoses

    return batch_precompute_distractor_diagnoses(question_ids)


def question_pipeline_delivery(task):
    payload = task.payload
    if task.task_type != 'ai_generate' or not isinstance(payload, dict) or payload.get('kind'):
        return None
    if payload.get('bulk_mode') is True:
        if not {'subject', 'total_target'} <= payload.keys():
            return None
        fields = ('subject', 'total_target', 'difficulty_dist', 'type_dist', 'kp_code', 'institution_only')
        arguments = {field: payload[field] for field in fields if field in payload}
        return run_bulk_pipeline_task, {**arguments, 'task_id': task.pk, 'institution_id': task.institution_id}
    if {'kp_ids', 'questions_per_kp'} <= payload.keys():
        fields = ('kp_ids', 'questions_per_kp', 'difficulty', 'types')
        arguments = {field: payload[field] for field in fields if field in payload}
        return run_adversarial_pipeline_task, {**arguments, 'task_id': task.pk}
    return None


def enqueue_question_pipeline(task, delivery):
    from quizzes.models import ContentPipelineTask

    worker, arguments = delivery
    queued_at = task.updated_at

    def publish():
        try:
            worker.delay(**arguments)
        except Exception:
            logger.exception('Question pipeline queue unavailable: task_id=%s', task.pk)
            ContentPipelineTask.objects.filter(pk=task.pk, status='running', updated_at=queued_at).update(
                error_message=QUESTION_PIPELINE_QUEUE_ERROR)

    transaction.on_commit(publish)


def _question_pipeline_lock_key(task_id):
    digest = blake2b(str(task_id).encode(), digest_size=8, person=b'question-pipe').digest()
    return int.from_bytes(digest, 'big', signed=True)


def lock_question_pipeline(task_id):
    if connection.vendor != 'postgresql':
        return True
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_xact_lock(%s)', [_question_pipeline_lock_key(task_id)])
        return cursor.fetchone()[0]


def question_pipeline_recovery_due(task):
    return task.status in ('pending', 'failed') or (task.status == 'running' and (
        task.error_message == QUESTION_PIPELINE_QUEUE_ERROR
        or task.updated_at <= timezone.now() - QUESTION_PIPELINE_RECOVERY_DELAY))


def question_pipeline_may_have_partial_result(task):
    if task.payload.get('bulk_mode') is not True or task.payload.get('requires_ulr') is True:
        return False
    stage = task.payload.get('current_stage')
    # The legacy worker recorded these stages before it could publish any questions.
    if stage in ('select_kps', 'kps_selected', 'quotas_assigned') and task.progress <= 8 and not task.result:
        return False
    return bool(task.progress or stage or task.result)


def resume_question_pipeline(task, delivery):
    from ai_assistant.services.ulr_config import ulr_enabled

    if not question_pipeline_recovery_due(task):
        return False
    if question_pipeline_may_have_partial_result(task):
        raise ValueError('旧批量出题可能已经入库，请先核对原任务结果。')
    if not lock_question_pipeline(task.pk):
        return False
    if ulr_enabled():
        task.payload['requires_ulr'] = True
    task.status = 'running'
    task.error_message = ''
    task.finished_at = None
    task.save(update_fields=['status', 'payload', 'error_message', 'finished_at', 'updated_at'])
    enqueue_question_pipeline(task, delivery)
    return True


def _run_queued_question_pipeline(task_id, worker_name, execute, *, redelivered):
    from ai_assistant.services.ulr_config import ulr_enabled
    from ai_assistant.services.ulr_structured import question_pipeline_runtime
    from ai_engine.observability import observe_background
    from quizzes.models import ContentPipelineTask

    postgres = connection.vendor == 'postgresql'
    if postgres:
        key = _question_pipeline_lock_key(task_id)
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [key])
            if not cursor.fetchone()[0]:
                if not redelivered:
                    return
                cursor.execute('SELECT pg_advisory_lock(%s)', [key])
    try:
        task = ContentPipelineTask.objects.select_related('institution').filter(pk=task_id, status='running').first()
        if task is None:
            return
        delivery = question_pipeline_delivery(task)
        if delivery is None or delivery[0].name != worker_name:
            logger.warning('Question pipeline task %s does not match the worker %s', task_id, worker_name)
            return
        native = task.payload.get('requires_ulr') is True or ulr_enabled()
        if native and question_pipeline_may_have_partial_result(task):
            logger.warning('Legacy bulk task %s has progress and needs review before ULR takeover', task_id)
            return
        if native and task.payload.get('requires_ulr') is not True:
            task.payload['requires_ulr'] = True
            task.save(update_fields=['payload', 'updated_at'])
        _, arguments = delivery
        arguments.pop('task_id')
        arguments.pop('institution_id', None)
        try:
            with question_pipeline_runtime(native), observe_background('ulr' if native else 'legacy', f'teaching:{task_id}'):
                execute(task, **arguments)
        except Exception as exc:
            logger.exception('Question pipeline task failed: task_id=%s', task_id)
            task.status = 'failed'
            task.error_message = str(exc)[:500]
            task.finished_at = timezone.now()
            task.save(update_fields=['status', 'error_message', 'finished_at', 'updated_at'])
    finally:
        if postgres:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [key])


# Keep accepting the original Celery arguments for messages already queued.
@shared_task(bind=True, name='quizzes.run_adversarial_pipeline_task', soft_time_limit=600, time_limit=QUESTION_PIPELINE_HARD_LIMIT)
def run_adversarial_pipeline_task(self, task_id: int, kp_ids: list, questions_per_kp: int, difficulty: str = "normal", types: list = None):
    from quizzes.models import KnowledgePoint
    from quizzes.services.adversarial_pipeline import _execute_pipeline

    def execute(task, kp_ids, questions_per_kp, difficulty='normal', types=None):
        kps = list(KnowledgePoint.objects.filter(id__in=kp_ids))
        _execute_pipeline(task, kps, questions_per_kp, difficulty=difficulty, types=types, institution=task.institution)

    return _run_queued_question_pipeline(task_id, self.name, execute,
        redelivered=(self.request.delivery_info or {}).get('redelivered'))


@shared_task(bind=True, name='quizzes.run_bulk_pipeline_task', soft_time_limit=600, time_limit=QUESTION_PIPELINE_HARD_LIMIT)
def run_bulk_pipeline_task(
    self,
    task_id: int,
    subject: str,
    total_target: int = 500,
    difficulty_dist: dict = None,
    type_dist: dict = None,
    kp_code: str = None,
    institution_id: int = None,
    institution_only: bool = False,
):
    from quizzes.services.bulk_pipeline import _execute_bulk_pipeline

    def execute(task, subject, total_target, difficulty_dist=None, type_dist=None, kp_code=None, institution_only=False):
        _execute_bulk_pipeline(
            task=task,
            subject=subject,
            total_target=total_target,
            difficulty_dist=difficulty_dist or {},
            type_dist=type_dist or {},
            kp_code=kp_code,
            institution=task.institution,
            institution_only=institution_only,
        )

    return _run_queued_question_pipeline(task_id, self.name, execute,
        redelivered=(self.request.delivery_info or {}).get('redelivered'))


# ═══════════════════════════════════════════
# Memorix-Field: 边权重学习
# ═══════════════════════════════════════════

import logging
from datetime import timedelta
from collections import defaultdict

MEMORIX_DYNAMIC_EDGE_PREFIX = "memorix:edge"
MIN_PAIR_SAMPLES = 10          # 最少样本量
DELTA_THRESHOLD = 0.10         # Δ 显著性阈值
DYNAMIC_EDGE_TTL = 86400 * 7   # Redis TTL 7 天


@shared_task(name='quizzes.learn_edge_weights_from_reviews', soft_time_limit=600, time_limit=660)
def learn_edge_weights_from_reviews():
    """
    从 ReviewLog 学习知识点间的转移概率，生成动态边写入 Redis。
    
    方法：对每个用户，按时间排序其复习记录。对于连续复习对 (A→B)，
    在 A 答对 (grade ≥ 3) 的前提下，计算：
      Δ = P(B_correct | A_good) - P(B_baseline)
    
    Δ >  +threshold → co_occur 边（A 帮助 B）
    Δ <  -threshold → confusion 边（A 干扰 B）
    
    显著边写入 Redis memorix:edge:{source}:{target}，TTL 7 天。
    连续 3 次稳定出现的边同步回 KnowledgeEdge 表。
    """
    from quizzes.models import ReviewLog, KnowledgeEdge

    now = timezone.now()
    window_start = now - timedelta(days=30)

    logs = list(
        ReviewLog.objects
        .filter(review_time__gte=window_start)
        .select_related('knowledge_point')
        .order_by('user_id', 'review_time')
        .only('user_id', 'knowledge_point_id', 'grade', 'review_time')
    )

    # 全局基线统计
    kp_total = defaultdict(int)
    kp_correct = defaultdict(int)
    # 转移统计：{source_kp: {target_kp: [correct, total]}}
    transitions = defaultdict(lambda: defaultdict(lambda: [0, 0]))

    prev_log = None
    for log in logs:
        kp_id = log.knowledge_point_id
        is_correct = log.grade >= 3

        kp_total[kp_id] += 1
        if is_correct:
            kp_correct[kp_id] += 1

        if prev_log is not None and prev_log.user_id == log.user_id:
            prev_kp = prev_log.knowledge_point_id
            prev_good = prev_log.grade >= 3
            if prev_kp != kp_id and prev_good:
                t = transitions[prev_kp][kp_id]
                t[1] += 1
                if is_correct:
                    t[0] += 1

        prev_log = log

    # 计算 Δ 并筛选
    dynamic_edges = []
    for source_kp, targets in transitions.items():
        for target_kp, (correct, total) in targets.items():
            if total < MIN_PAIR_SAMPLES:
                continue
            p_given = correct / total
            target_baseline = kp_correct[target_kp] / max(kp_total[target_kp], 1)
            delta = p_given - target_baseline

            if delta > DELTA_THRESHOLD:
                weight = min(1.0, round(delta * 2.0, 3))
                dynamic_edges.append((source_kp, target_kp, 'co_occur', weight))
            elif delta < -DELTA_THRESHOLD:
                weight = min(1.0, round(abs(delta) * 1.5, 3))
                dynamic_edges.append((source_kp, target_kp, 'confusion', weight))

    if not dynamic_edges:
        logger.info("learn_edge_weights: no significant edges (scanned %d logs)", len(logs))
        return {"edges_created": 0}

    # 写入 Redis
    try:
        from core.redis import get_redis_connection
        redis_conn = get_redis_connection("default")
    except Exception:
        logger.warning("learn_edge_weights: Redis unavailable")
        return {"edges_created": 0}

    pipe = redis_conn.pipeline()
    for source_id, target_id, edge_type, weight in dynamic_edges:
        key = f"{MEMORIX_DYNAMIC_EDGE_PREFIX}:{source_id}:{target_id}"
        pipe.hset(key, mapping={
            'source_id': str(source_id),
            'target_id': str(target_id),
            'type': edge_type,
            'weight': str(weight),
            'updated': now.isoformat(),
        })
        pipe.expire(key, DYNAMIC_EDGE_TTL)
    pipe.execute()

    # 稳定边同步回 DB
    stable_count = 0
    for source_id, target_id, edge_type, weight in dynamic_edges:
        edge_key = f"{MEMORIX_DYNAMIC_EDGE_PREFIX}:{source_id}:{target_id}"
        run_count_key = f"memorix:edge_rc:{source_id}:{target_id}"
        new_run_count = redis_conn.incr(run_count_key)
        redis_conn.expire(run_count_key, DYNAMIC_EDGE_TTL)
        if new_run_count >= 3:
            KnowledgeEdge.objects.update_or_create(
                source_id=source_id,
                target_id=target_id,
                edge_type=edge_type,
                defaults={
                    'weight': weight,
                    'source_type': 'data',
                    'is_active': True,
                },
            )
            stable_count += 1

    # 清除邻接表缓存（强制下次调度重建）
    from quizzes.services.memorix_scheduler import invalidate_adjacency_cache
    invalidate_adjacency_cache()

    logger.info("learn_edge_weights: %d edges → Redis, %d stable → DB",
                len(dynamic_edges), stable_count)
    return {"edges_created": len(dynamic_edges), "stable_synced": stable_count}


# ═══════════════════════════════════════════
# Memorix-Field: 每日扩散
# ═══════════════════════════════════════════

@shared_task(name='quizzes.diffuse_memorix_field_daily', soft_time_limit=600, time_limit=660)
def diffuse_memorix_field_daily():
    """
    对所有活跃用户的 u 向量执行一次图扩散步。

    u ← u + (-α·u + βe·L·u) × dt

    扫描 Redis 中所有 memorix:field:u:* 键，逐个用户扩散。
    应在边权重学习 (learn-memorix-edge-weights-daily) 之后执行，
    确保新学到的动态边被纳入扩散。
    """
    from quizzes.memorix.field import diffuse_all_active_users
    return diffuse_all_active_users()


# ═══════════════════════════════════════════
# Memorix-Field: 参数自进化
# ═══════════════════════════════════════════

# 自进化参数列表（按轮询顺序）
_FIELD_TUNABLE_PARAMS = ['decay', 'beta_e', 'beta_a', 'eta']
_FIELD_PERTURBATION_MULTIPLIERS = [1.1, 0.9]  # +10%, -10%
_BRIER_MIN_SAMPLES = 50          # Brier 最少样本量
_BRIER_WINDOW_DAYS = 7           # Brier 评估窗口


@shared_task(name='quizzes.evaluate_field_brier_daily', soft_time_limit=300, time_limit=360)
def evaluate_field_brier_daily():
    """
    每日计算各机构的 Field Brier score（7 天窗口 ReviewLog）。

    Brier = mean((predicted_R - actual_binary)²)
    predicted_R 取 ReviewLog.predicted_retrievability，
    actual 取 grade≥3 → 1 else 0。

    结果写入 MemorixFieldConfig.brier_score，供每周扰动对比。
    """
    from django.db.models import Avg, Count, Q
    from quizzes.models import ReviewLog, MemorixFieldConfig

    now = timezone.now()
    window_start = now - timedelta(days=_BRIER_WINDOW_DAYS)

    # 按机构聚合
    institution_stats = (
        ReviewLog.objects
        .filter(review_time__gte=window_start)
        .values('user__institution_id')
        .annotate(
            review_count=Count('id'),
        )
        .filter(review_count__gte=_BRIER_MIN_SAMPLES)
    )

    updated = 0
    for row in institution_stats:
        inst_id = row['user__institution_id']
        if not inst_id:
            continue

        # 逐条算 Brier（SQL 不直接支持幂运算，走 Python）
        logs = ReviewLog.objects.filter(
            user__institution_id=inst_id,
            review_time__gte=window_start,
        ).only('predicted_retrievability', 'grade')

        total = 0.0
        count = 0
        for log in logs:
            pred = log.predicted_retrievability or 0.5
            actual = 1.0 if (log.grade or 0) >= 3 else 0.0
            total += (pred - actual) ** 2
            count += 1

        if count < _BRIER_MIN_SAMPLES:
            continue

        brier = round(total / count, 6)

        MemorixFieldConfig.objects.update_or_create(
            institution_id=inst_id,
            defaults={
                'brier_score': brier,
                'reviews_evaluated': count,
                'last_evaluated_at': now,
            },
        )
        updated += 1

    logger.info("Field Brier evaluation: %d institutions updated", updated)
    return {"institutions_evaluated": updated}


@shared_task(name='quizzes.perturb_field_params_weekly', soft_time_limit=300, time_limit=360)
def perturb_field_params_weekly():
    """
    每周参数扰动：对开启了自进化的机构，尝试调整一个参数 ±10%。

    策略：
      1. 若机构有进行中的扰动 → 对比 Brier，接受改善/回退劣化
      2. 选择下一个 (参数, 方向) 组合，记录基线 Brier，应用扰动

    8 周完整周期（4 参数 × 2 方向），收敛后扰动幅度减半。
    """
    from django.conf import settings
    from quizzes.models import MemorixFieldConfig
    from quizzes.memorix.field import set_field_params, SAFE_BOUNDS

    auto_tune = getattr(settings, 'MEMORIX_FIELD_AUTO_TUNE_ENABLED', False)
    if not auto_tune:
        return {"status": "auto_tune_disabled"}

    now = timezone.now()
    configs = list(MemorixFieldConfig.objects.filter(institution__isnull=False))

    accepted_count = 0
    reverted_count = 0
    perturbed_count = 0

    for cfg in configs:
        history = cfg.perturbation_history or []

        # ── 步骤 1：评估进行中的扰动 ──
        if cfg.perturbation_param and cfg.last_perturbed_at:
            # 需要至少 6 天数据积累
            days_since = (now - cfg.last_perturbed_at).days
            if days_since < 6:
                continue

            brier_now = cfg.brier_score
            brier_before = cfg.perturbation_brier_before

            if brier_now is not None and brier_before is not None:
                if brier_now < brier_before:
                    # 改善 → 保留
                    history.append({
                        'param': cfg.perturbation_param,
                        'old': round(cfg.perturbation_original_value, 6),
                        'new': round(
                            cfg.perturbation_original_value * cfg.perturbation_multiplier, 6
                        ),
                        'brier_before': brier_before,
                        'brier_after': brier_now,
                        'accepted': True,
                        'at': now.isoformat(),
                    })
                    accepted_count += 1
                else:
                    # 劣化 → 回退
                    set_field_params(cfg.institution_id, {
                        cfg.perturbation_param: cfg.perturbation_original_value,
                    })
                    history.append({
                        'param': cfg.perturbation_param,
                        'old': round(
                            cfg.perturbation_original_value * cfg.perturbation_multiplier, 6
                        ),
                        'new': round(cfg.perturbation_original_value, 6),
                        'brier_before': brier_before,
                        'brier_after': brier_now,
                        'accepted': False,
                        'at': now.isoformat(),
                    })
                    reverted_count += 1

            # 清除扰动状态
            cfg.perturbation_param = None
            cfg.perturbation_multiplier = None
            cfg.perturbation_brier_before = None
            cfg.perturbation_original_value = None
            cfg.perturbation_history = history
            cfg.save(update_fields=[
                'perturbation_param', 'perturbation_multiplier',
                'perturbation_brier_before', 'perturbation_original_value',
                'perturbation_history',
            ])
            # 清缓存让下次读取生效
            from quizzes.memorix.field import invalidate_param_cache
            invalidate_param_cache(cfg.institution_id)

        # ── 步骤 2：发起新扰动 ──
        if not cfg.perturbation_param:
            # 选择下一个 (参数, 方向)
            cycle_idx = len(history) % (len(_FIELD_TUNABLE_PARAMS) * len(_FIELD_PERTURBATION_MULTIPLIERS))
            param_idx = cycle_idx // len(_FIELD_PERTURBATION_MULTIPLIERS)
            dir_idx = cycle_idx % len(_FIELD_PERTURBATION_MULTIPLIERS)

            param = _FIELD_TUNABLE_PARAMS[param_idx]
            multiplier = _FIELD_PERTURBATION_MULTIPLIERS[dir_idx]

            # 当前参数值
            current = getattr(cfg, param)
            new_value = round(current * multiplier, 6)

            # 安全边界检查
            lo, hi = SAFE_BOUNDS.get(param, (0, float('inf')))
            if new_value < lo or new_value > hi:
                # 跳过此方向，记录
                history.append({
                    'param': param,
                    'skipped': True,
                    'reason': f'{new_value} out of bounds [{lo}, {hi}]',
                    'at': now.isoformat(),
                })
                cfg.perturbation_history = history
                cfg.save(update_fields=['perturbation_history'])
                continue

            # 发起扰动
            set_field_params(cfg.institution_id, {param: new_value})

            cfg.perturbation_param = param
            cfg.perturbation_multiplier = multiplier
            cfg.perturbation_brier_before = cfg.brier_score
            cfg.perturbation_original_value = current
            cfg.last_perturbed_at = now
            cfg.save(update_fields=[
                'perturbation_param', 'perturbation_multiplier',
                'perturbation_brier_before', 'perturbation_original_value',
                'last_perturbed_at',
            ])

            perturbed_count += 1

    logger.info(
        "Field param perturbation: %d accepted, %d reverted, %d new perturbations",
        accepted_count, reverted_count, perturbed_count,
    )
    return {
        "accepted": accepted_count,
        "reverted": reverted_count,
        "perturbed": perturbed_count,
    }


@shared_task(
    soft_time_limit=900,
    time_limit=960,
    acks_late=True,
)
def estimate_irt_params_task():
    """每日 IRT 3PL 参数估计：对满足最小答题数的题目估计 a/b/c，对学生估计 θ。"""
    from quizzes.services.irt_estimator import IRTEstimator

    result = IRTEstimator.run_batch_estimation()
    logger.info("estimate_irt_params_task: %s", result)
    return result


@shared_task(
    soft_time_limit=1800,
    time_limit=1920,
    acks_late=True,
)
def train_memorix_snapshots_task(institution_id: int = None, dry_run: bool = False):
    """每日 Memorix-KT v3 机构快照训练（2PL + MIRT + 留出验证门禁 + 原子热发布）。"""
    from quizzes.memorix.snapshot_trainer import train_all_institutions

    result = train_all_institutions(institution_id=institution_id, dry_run=dry_run)
    logger.info(
        "train_memorix_snapshots_task: published=%d skipped=%d rejected=%d",
        result["published"],
        result["skipped"],
        result["rejected"],
    )
    return result


# ═══════════════════════════════════════════
# 语义边分析
# ═══════════════════════════════════════════

@shared_task(
    soft_time_limit=1800,
    time_limit=1920,
    acks_late=True,
)
def run_semantic_edge_analysis_task(subject: str, institution_id: int = None):
    """
    对指定学科的 KnowledgePoint 做全量 LLM 语义边分析。

    按 SEC 分组，逐批送 LLM 判断跨章节 KP 间的关系类型
    （prerequisite/similar/contrast/confusion/co_occur/derivation），
    结果写入 KnowledgeEdge（source_type='llm', is_active=False，待教师审核）。
    """
    from quizzes.services.semantic_edge_analyzer import run_semantic_edge_analysis

    try:
        result = run_semantic_edge_analysis(
            subject=subject,
            institution_id=institution_id,
        )
        logger.info("run_semantic_edge_analysis_task: subject=%s result=%s", subject, result)
        return result
    except Exception:
        logger.exception("run_semantic_edge_analysis_task failed: subject=%s", subject)
        raise
