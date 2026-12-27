"""
Memorix-Field Diffusion State Estimator.

基于 field-paper.md §2.2：维护 per-user 知识点激活向量 u，
每次成功复习后即时向邻居传播，每天一次全局扩散步。

核心方程:  du/dt = -α·u + βe·L·u
评分公式:  score_i = (1 - u_i) × (1 + βa × Σ_j w_ij × (1 - u_j))

参数自进化: 每机构独立参数集，每周扰动一个参数 ±10%，
对比 Brier score 决定接受/回退。Redis 热缓存 + DB 持久化 + settings 兜底。
"""
import json
import logging
from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

# ── Redis key patterns ──
FIELD_U_PREFIX = "memorix:field:u"             # per-user hash: {kp_id: u_value}
FIELD_LAST_DIFFUSION = "memorix:field:last"     # hash: {user_id: iso_timestamp}
MEMORIX_DYNAMIC_EDGE_PREFIX = "memorix:edge"
FIELD_PARAMS_KEY = "memorix:field:params"        # Per-institution cache key prefix

# ── 默认参数（论文 §4.1 最优值）──
DEFAULT_DECAY = 0.02       # α:  自然衰减率/天
DEFAULT_BETA_E = 0.005     # βe: 扩散强度（§4.3: 0.001 已饱和）
DEFAULT_BETA_A = 0.5       # βa: 评分放大系数
DEFAULT_ETA = 0.02         # η:  复习转移系数

# 安全边界（防止自进化跑偏）
SAFE_BOUNDS = {
    'decay':   (0.005, 0.10),
    'beta_e':  (0.0005, 0.02),
    'beta_a':  (0.1, 2.0),
    'eta':     (0.005, 0.08),
}

# 每日扩散只处理近 N 天活跃用户
ACTIVE_USER_WINDOW_DAYS = 7
# 两次扩散最小间隔（小时）
MIN_DIFFUSION_INTERVAL_H = 20
# 参数缓存 TTL（秒）
PARAMS_CACHE_TTL = 300


# ═══════════════════════════════════════════
# Redis helpers
# ═══════════════════════════════════════════

def _get_redis():
    try:
        from core.redis import get_redis_connection
        return get_redis_connection("default")
    except Exception:
        return None


def _get_param(name, default):
    return float(getattr(settings, name, default))


def _u_key(user_id: int) -> str:
    return f"{FIELD_U_PREFIX}:{user_id}"


# ═══════════════════════════════════════════
# 参数解析（Redis 热缓存 → DB → settings 兜底）
# ═══════════════════════════════════════════

def get_field_params(institution_id=None) -> dict:
    """
    获取 Field 参数，按机构隔离。

    查询链：Redis 缓存 → MemorixFieldConfig DB → settings 全局默认。
    结果缓存在 Redis 5 分钟。
    """
    auto_tune = getattr(settings, 'MEMORIX_FIELD_AUTO_TUNE_ENABLED', False)

    if not auto_tune or not institution_id:
        return _global_params()

    r = _get_redis()
    cache_key = f'{FIELD_PARAMS_KEY}:{institution_id}'

    # 1. Redis 热缓存
    if r:
        raw = r.get(cache_key)
        if raw:
            try:
                return json.loads(raw.decode() if isinstance(raw, bytes) else raw)
            except (json.JSONDecodeError, TypeError):
                pass

    # 2. DB
    try:
        from quizzes.models import MemorixFieldConfig
        config = MemorixFieldConfig.objects.only(
            'decay', 'beta_e', 'beta_a', 'eta'
        ).get(institution_id=institution_id)
        params = {
            'decay': config.decay,
            'beta_e': config.beta_e,
            'beta_a': config.beta_a,
            'eta': config.eta,
        }
    except Exception:
        params = _global_params()

    # 3. 写回 Redis 缓存
    if r:
        r.setex(cache_key, PARAMS_CACHE_TTL, json.dumps(params))

    return params


def _global_params() -> dict:
    return {
        'decay': _get_param('MEMORIX_FIELD_DECAY', DEFAULT_DECAY),
        'beta_e': _get_param('MEMORIX_FIELD_BETA_E', DEFAULT_BETA_E),
        'beta_a': _get_param('MEMORIX_FIELD_BETA_A', DEFAULT_BETA_A),
        'eta': _get_param('MEMORIX_FIELD_ETA', DEFAULT_ETA),
    }


def set_field_params(institution_id: int, params: dict):
    """更新机构参数：DB 持久化 + 清除 Redis 缓存。"""
    # 安全裁剪
    updates = {key: max(lo, min(hi, params[key]))
               for key, (lo, hi) in SAFE_BOUNDS.items() if key in params}
    if not updates:
        return

    from quizzes.models import MemorixFieldConfig
    MemorixFieldConfig.objects.update_or_create(
        institution_id=institution_id,
        defaults=updates,
    )

    # 清除 Redis 缓存
    invalidate_param_cache(institution_id)


def invalidate_param_cache(institution_id=None):
    """清除参数缓存。institution_id=None 时清全部。"""
    r = _get_redis()
    if not r:
        return
    if institution_id:
        r.delete(f'{FIELD_PARAMS_KEY}:{institution_id}')
    else:
        for key in r.scan_iter(match=f'{FIELD_PARAMS_KEY}:*'):
            r.delete(key)


# ═══════════════════════════════════════════
# u 向量读写
# ═══════════════════════════════════════════

def get_u_vector(user_id: int) -> dict:
    """加载用户的 u 向量 {kp_id: u_value}，无数据返 {}。"""
    r = _get_redis()
    if not r:
        return {}
    raw = r.hgetall(_u_key(user_id))
    if not raw:
        return {}
    return {
        int(k.decode() if isinstance(k, bytes) else k): float(v.decode() if isinstance(v, bytes) else v)
        for k, v in raw.items()
    }


def set_u_vector(user_id: int, u: dict):
    """持久化 u 向量到 Redis。<= 0.001 的值不存储（节省空间）。"""
    r = _get_redis()
    if not r:
        return
    key = _u_key(user_id)
    payload = {str(kp): str(round(v, 6)) for kp, v in u.items() if v > 0.001}
    if payload:
        r.hset(key, mapping=payload)
    dead = [str(kp) for kp, v in u.items() if v <= 0.001]
    if dead:
        r.hdel(key, *dead)


# ═══════════════════════════════════════════
# 邻接表（incoming + outgoing）
# ═══════════════════════════════════════════

def _get_dynamic_edges(redis_conn, sources) -> dict:
    """Redis stores one current estimate per ordered pair."""
    dyn = {}
    cursor = 0
    while True:
        cursor, keys = redis_conn.scan(cursor, match=f"{MEMORIX_DYNAMIC_EDGE_PREFIX}:*", count=100)
        for key in keys:
            data = redis_conn.hgetall(key)
            if not data:
                continue
            try:
                src = int(data.get(b'source_id', 0))
                tgt = int(data.get(b'target_id', 0))
                w = float(data.get(b'weight', 0))
            except (ValueError, TypeError):
                continue
            if w > 0 and (sources is None or src in sources):
                dyn[src, tgt] = w
        if cursor == 0:
            break
    return dyn


def build_outgoing_adjacency(source_ids: list[int] | None = None, *, dynamic_edges=None, institution_id=None) -> dict:
    """
    构建出边邻接表 {kp_id: [(neighbor_kp_id, weight)]}。
    合并 KnowledgeEdge 固定边 + Redis 动态边。

    source_ids: 可选，仅加载指定 source 的出边。不传则加载全部。
    """
    from quizzes.models import KnowledgeEdge

    sources = None if source_ids is None else set(source_ids)
    if sources == set():
        return {}
    dynamic = {}
    redis = _get_redis()
    if dynamic_edges is not None:
        selected = dynamic_edges if sources is None else sources
        dynamic = {(src, tgt): weight for src in selected for tgt, weight in dynamic_edges.get(src, ())}
    elif redis:
        try:
            dynamic = _get_dynamic_edges(redis, sources)
        except Exception:
            logger.warning("Field: Redis unavailable, using static edges only")

    from django.db.models import Q
    edges = KnowledgeEdge.objects.filter(Q(institution_id=None) | Q(institution_id=institution_id))
    if sources is not None:
        edges = edges.filter(source_id__in=sources)
    adj = defaultdict(list)
    # Type may flip between co-occurrence and confusion. Keep one estimate per pair.
    persisted = {}
    overridden = set()
    for src, tgt, weight, kind, institution, updated, pk, enabled in edges.values_list(
            'source_id', 'target_id', 'weight', 'source_type', 'institution_id', 'updated_at', 'pk', 'is_active'):
        if kind == 'manual' or not enabled:
            overridden.add((src, tgt))
        if not enabled:
            continue
        if kind == 'data' and institution is None:
            pair = (src, tgt)
            if pair not in persisted or (updated, pk) > persisted[pair][:2]:
                persisted[pair] = (updated, pk, weight)
        else:
            adj[src].append((tgt, float(weight)))
    for pair, (_, _, weight) in persisted.items():
        dynamic.setdefault(pair, float(weight))
    for (src, tgt), weight in dynamic.items():
        if (src, tgt) not in overridden:
            adj[src].append((tgt, weight))
    return dict(adj)


# ═══════════════════════════════════════════
# 复习时传播
# ═══════════════════════════════════════════

def _serialize_vector_update(update):
    from functools import wraps

    @wraps(update)
    def locked(user_id, *args, **kwargs):
        redis = _get_redis()
        if not redis:
            return update(user_id, *args, **kwargs)
        with redis.lock(f'memorix:vector-lock:{user_id}', timeout=120, blocking_timeout=5):
            return update(user_id, *args, **kwargs)
    return locked


@_serialize_vector_update
def ensure_u_entry(user_id: int, kp_id: int, retrievability: float):
    """确保 KP 在用户 u 向量中有条目。首次出现时用 Weibull R(t) 初始化。"""
    u = get_u_vector(user_id)
    if kp_id not in u:
        u[kp_id] = max(0.0, min(1.0, retrievability))
        set_u_vector(user_id, u)


@_serialize_vector_update
def update_u_on_review(
    user_id: int,
    kp_id: int,
    is_correct: bool,
    retrievability: float,
    institution_id=None,
):
    """
    每次复习后即时更新当前 KP 的激活值 u_i，成功时向邻居传播，失败时衰减。
    修复旧实现 u_i 只初始化不更新、答错永不降分的问题。
    """
    u = get_u_vector(user_id)
    r_clamped = max(0.0, min(1.0, float(retrievability)))
    if kp_id not in u:
        u_i = max(0.15, r_clamped) if is_correct else min(0.35, r_clamped * 0.6)
    elif is_correct:
        u_i = min(1.0, u[kp_id] + 0.25 * (1.0 - u[kp_id]))
    else:
        u_i = max(0.0, u[kp_id] * 0.6)
    u[kp_id] = u_i

    if is_correct:
        params = get_field_params(institution_id)
        eta = params['eta']
        if eta > 0 and u_i > 0.01:
            adj_out = build_outgoing_adjacency(source_ids=[kp_id], institution_id=institution_id)
            for neighbor_kp, w in adj_out.get(kp_id, []):
                if w <= 0:
                    continue
                u_j = u.get(neighbor_kp, 0.0)
                delta = eta * w * u_i * max(0.0, 1.0 - u_j)
                if delta > 0.0001:
                    u[neighbor_kp] = min(1.0, u_j + delta)

    set_u_vector(user_id, u)


# ═══════════════════════════════════════════
# 每日扩散
# ═══════════════════════════════════════════

@_serialize_vector_update
def diffuse_user(user_id: int, institution_id=None, *, dynamic_edges=None) -> int:
    """
    对单个用户执行一次扩散步（按机构参数）。

    对每个 KP i：
        u_i_new = (1 - α - βe·deg_out(i)) × u_i + βe × Σ_{j→i} w_ji × u_j

    Returns: 扩散的 KP 数量，0 表示跳过。
    """
    params = get_field_params(institution_id)
    alpha = params['decay']
    beta_e = params['beta_e']

    u = get_u_vector(user_id)
    if not u:
        return 0

    # 检查上次扩散时间，避免短间隔重复
    r = _get_redis()
    if r:
        last_ts = r.hget(FIELD_LAST_DIFFUSION, str(user_id))
        if last_ts:
            try:
                last = timezone.datetime.fromisoformat(
                    last_ts.decode() if isinstance(last_ts, bytes) else last_ts
                )
                if timezone.now() - last < timedelta(hours=MIN_DIFFUSION_INTERVAL_H):
                    return 0
            except (ValueError, TypeError):
                pass

    adj_out = build_outgoing_adjacency(source_ids=list(u.keys()), dynamic_edges=dynamic_edges, institution_id=institution_id)
    # Only active sources can contribute to the incoming sum.
    incoming = defaultdict(float)
    for src, neighbors in adj_out.items():
        for target, weight in neighbors:
            incoming[target] += weight * u[src]

    u_new = {}
    for kp_id, u_i in u.items():
        deg_out = sum(w for _, w in adj_out.get(kp_id, []))
        u_new_i = (1.0 - alpha - beta_e * deg_out) * u_i + beta_e * incoming[kp_id]
        u_new[kp_id] = max(0.0, min(1.0, u_new_i))

    set_u_vector(user_id, u_new)

    if r:
        r.hset(FIELD_LAST_DIFFUSION, str(user_id), timezone.now().isoformat())

    return len(u_new)


def _resolve_user_institution(user_id: int):
    """查用户所属机构 ID，缓存 5 分钟。"""
    cache_key = f"memorix:field:user_inst:{user_id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.only('institution_id').get(id=user_id)
        inst_id = user.institution_id
    except Exception:
        inst_id = None

    cache.set(cache_key, inst_id, 300)
    return inst_id


def diffuse_all_active_users() -> dict:
    """
    对所有活跃用户的 u 向量执行每日扩散步。

    扫描 Redis 中所有 memorix:field:u:* 键，
    按用户所属机构使用对应参数。

    Returns: {"processed": N, "skipped": N}
    """
    r = _get_redis()
    if not r:
        return {"error": "Redis unavailable"}

    dynamic_edges = defaultdict(list)
    for (src, tgt), weight in _get_dynamic_edges(r, None).items():
        dynamic_edges[src].append((tgt, weight))
    processed = 0
    skipped = 0

    cursor = 0
    while True:
        cursor, keys = r.scan(cursor, match=f"{FIELD_U_PREFIX}:*", count=200)
        for key in keys:
            try:
                uid = int(key.decode().split(":")[-1] if isinstance(key, bytes) else key.split(":")[-1])
            except (ValueError, IndexError):
                continue
            inst_id = _resolve_user_institution(uid)
            count = diffuse_user(uid, institution_id=inst_id, dynamic_edges=dynamic_edges)
            if count > 0:
                processed += 1
            else:
                skipped += 1
        if cursor == 0:
            break

    logger.info("Field daily diffusion: %d users processed, %d skipped", processed, skipped)
    return {"processed": processed, "skipped": skipped}


# ═══════════════════════════════════════════
# 评分
# ═══════════════════════════════════════════

def compute_field_score(u: dict, kp_id, adj_out: dict, params: dict) -> float:
    """
    计算 Field 选题评分（按机构参数）。

    score_i = (1 - u_i) × (1 + βa × Σ_j w_ij × max(0, 1 - u_j))

    乘性形式：u_i 高 → score 低，无论邻居多弱。
    """
    beta_a = params.get('beta_a', DEFAULT_BETA_A)

    u_i = u.get(kp_id, 0.0)
    urgency = max(0.0, 1.0 - u_i)
    if urgency <= 0.001:
        return 0.0

    fb = 0.0
    for neighbor_kp, w in adj_out.get(kp_id, []):
        u_j = u.get(neighbor_kp, 0.0)
        fb += w * max(0.0, 1.0 - u_j)

    return urgency * (1.0 + beta_a * fb)
