import json
import os
import re
import threading
import time
from collections.abc import Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields
from hashlib import sha256
from math import isfinite
from urllib.parse import urlsplit

from django.conf import ENVIRONMENT_VARIABLE, settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from redis.exceptions import RedisError

from .external_provider import normalize_external_completion_url

# ── Model provider defaults ──
FALLBACK_FAST = 'deepseek-flash'  # DeepSeek V4.1 Flash，原生支持图文输入。
FALLBACK_VISION = FALLBACK_FAST
DEFAULT_MODEL = FALLBACK_FAST
DEFAULT_BASE_URL = 'https://api.deepseek.com/v1/chat/completions'
XIAOYU_ARTIFACT_GENERATE = 'assistant.artifact.generate'

user_llm_override: ContextVar[dict | None] = ContextVar('user_llm_override', default=None)
_DEEPSEEK_MODELS = frozenset({'deepseek-flash', 'deepseek-v4-pro'})
_EXTERNAL_CREDENTIAL_SOURCES = frozenset({'user_api_key', 'local_codex'})
_INSTANCE_TOKEN = re.compile(r'[A-Za-z0-9_-]{32,128}')
_KEY_SPLIT_RE = re.compile(r'[\s,;]+')
API_KEY_COOLDOWNS = {401: 1800, 402: 1800, 429: 60}
_KEY_POOL_LOCK = threading.Lock()
_KEY_COOLDOWN_UNTIL: dict[str, float] = {}
_KEY_POOL_CURSORS: dict[tuple[str, ...], int] = {}


@contextmanager
def use_user_llm_config(config: dict | None):
    token = user_llm_override.set(config)
    try:
        yield
    finally:
        user_llm_override.reset(token)


def active_user_llm_config() -> dict | None:
    """Return the external credential currently bound to this request."""
    override = user_llm_override.get()
    if override and override.get('mode') in _EXTERNAL_CREDENTIAL_SOURCES and override.get('api_key'):
        return override
    return None


def validate_instance_codex_settings(*, url, token, debug, is_prod, enabled, runtime) -> dict | None:
    """Validate launcher configuration without accessing Django's lazy settings."""
    if not url and not token:
        return None
    if not (debug and not is_prod and enabled and runtime == 'ulr'):
        raise ImproperlyConfigured('本地 Codex 实例需要启用桥接的 ULR 开发环境。')
    if not token or not _INSTANCE_TOKEN.fullmatch(token):
        raise ImproperlyConfigured('本地 Codex 实例缺少有效的桥接令牌。')
    try:
        base_url = normalize_external_completion_url(url, 'local_codex', local_codex_allowed=True)
    except ValueError:
        raise ImproperlyConfigured('本地 Codex 实例需要有效的同机桥接地址。') from None
    return {'mode': 'local_codex', 'api_key': token, 'base_url': base_url, 'model': 'codex'}


def instance_codex_config() -> dict | None:
    """Return the server launcher's compute source, including in background jobs."""
    if not settings.configured and not os.getenv(ENVIRONMENT_VARIABLE):
        return None
    url = getattr(settings, 'UNIMIND_LOCAL_CODEX_INSTANCE_URL', '')
    token = getattr(settings, 'UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN', '')
    if not url and not token:
        return None
    return validate_instance_codex_settings(
        url=url,
        token=token,
        debug=settings.DEBUG,
        is_prod=getattr(settings, 'IS_PROD', True),
        enabled=getattr(settings, 'UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED', False),
        runtime=getattr(settings, 'UNIMIND_LEARNING_RUNTIME', ''),
    )


def effective_llm_config() -> dict | None:
    return instance_codex_config() or active_user_llm_config()


def parse_and_validate_user_llm_headers(headers) -> dict | None:
    from rest_framework.exceptions import ValidationError

    def header(name):
        # Plain dicts and Django's case-insensitive request.headers both work.
        return header_values.get(f'x-unimind-llm-{name}', '').strip()

    header_values = {
        name.lower(): value for name, value in headers.items()
        if name.lower().startswith('x-unimind-llm-')
    }
    mode = header('mode') or 'platform'
    if mode == 'platform':
        return None
    if mode not in _EXTERNAL_CREDENTIAL_SOURCES:
        raise ValidationError('无效的算力来源。')

    if mode == 'user_api_key':
        api_key = header('api-key')
        if not 8 <= len(api_key) <= 256 or any(not 33 <= ord(char) <= 126 for char in api_key):
            raise ValidationError('请填写有效的 DeepSeek API Key。')
        if header('base-url'):
            raise ValidationError('自有 DeepSeek 算力使用固定的官方服务地址。')
        model = header('model') or DEFAULT_MODEL
        if model not in _DEEPSEEK_MODELS:
            raise ValidationError('请选择受支持的 DeepSeek 模型。')

        return {'mode': mode, 'api_key': api_key, 'base_url': DEFAULT_BASE_URL, 'model': model}

    api_key = header('api-key')
    if not api_key or len(api_key) > 4096 or any(not 33 <= ord(char) <= 126 for char in api_key):
        raise ValidationError('请填写有效的本地 Codex 桥接令牌。')
    raw_url = header('base-url')
    try:
        base_url = normalize_external_completion_url(raw_url, mode)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None

    if api_key in base_url or api_key == 'codex':
        raise ValidationError('请将桥接令牌仅填写在密钥字段。')
    return {
        'mode': mode,
        'api_key': api_key,
        'base_url': base_url,
        'model': 'codex',
    }


@dataclass(frozen=True)
class TimeoutPolicy:
    connect_timeout: float
    read_idle_timeout: float
    first_delta_timeout: float
    stream_stall_timeout: float
    attempt_hard_timeout: float


_TIMEOUT_POLICIES = {
    'short_rpc': TimeoutPolicy(5, 20, 30, 25, 60),
    'streaming_chat': TimeoutPolicy(5, 25, 90, 30, 120),
    'structured_light': TimeoutPolicy(5, 25, 60, 25, 120),
    'structured_heavy': TimeoutPolicy(5, 30, 180, 30, 240),
}
_HEAVY_OPERATION_PREFIXES = (
    'knowledge_tree_', 'generate_knowledge_tree', 'knowledge_edge_analyze',
    'quizzes.bulk_generate', 'quizzes.grade', XIAOYU_ARTIFACT_GENERATE,
)


def timeout_tier(operation: str, *, streaming: bool = False, structured: bool = False) -> str:
    if (operation or '').lower().startswith(_HEAVY_OPERATION_PREFIXES):
        return 'structured_heavy'
    if structured:
        return 'structured_light'
    if streaming:
        return 'streaming_chat'
    return 'short_rpc'


def get_timeout_policy(operation: str, *, streaming: bool = False, structured: bool = False, rolling=False) -> TimeoutPolicy:
    tier = timeout_tier(operation, streaming=streaming, structured=structured)
    defaults = _TIMEOUT_POLICIES[tier]
    if tier == 'streaming_chat' and rolling:
        # Reasoning alone must still reach an answer/tool delta within the initial window.
        defaults = TimeoutPolicy(15, 45, 90, 45, 600)
    values = {}
    for field in fields(TimeoutPolicy):
        name = f'AI_TIMEOUT_{tier.upper()}_{field.name.upper()}'
        default = getattr(defaults, field.name)
        if field.name == 'attempt_hard_timeout':
            from django.conf import settings

            legacy = getattr(settings, 'LLM_REQUEST_TIMEOUT_SECONDS', 120)
            legacy_env = os.getenv('LLM_REQUEST_TIMEOUT_SECONDS', '').strip()
            if legacy_env or legacy != 120:
                default = legacy_env or legacy
        value = float(os.getenv(name, default))
        if not isfinite(value) or value <= 0:
            raise ValueError(f'{name} must be a finite, positive number of seconds')
        values[field.name] = value
    return TimeoutPolicy(**values)


def xiaoyu_artifact_glm_key():
    return os.getenv('UNIMIND_XIAOYU_ARTIFACT_GLM_API_KEY', '').strip()

# Per-task model routing table.
# Each task → (per_task_env_key, circuit-breaker policy tier).
_TASK_MODEL_MAP = {
    'knowledge_tree_dispatch': ('AI_MODEL_KNOWLEDGE_TREE_DISPATCH', 'fast'),
    'knowledge_tree_decompose': ('AI_MODEL_GENERATE_KNOWLEDGE_TREE', 'fast'),
    'knowledge_tree_edges': ('AI_MODEL_GENERATE_KNOWLEDGE_TREE', 'fast'),
    'knowledge_tree_repair': ('AI_MODEL_SCHEMA_REPAIR', 'fast'),
    'knowledge_tree_block': ('AI_MODEL_GENERATE_KNOWLEDGE_TREE', 'fast'),
    'knowledge_builder_source_align': ('AI_MODEL_PARSE_TEXT', 'fast'),
    'knowledge_builder_micro_lesson': ('AI_MODEL_CHAT', 'fast'),
    'knowledge_builder_block_recharge': ('AI_MODEL_FAST', 'fast'),
    # ── Chat ──
    'assistant.chat.planner': ('AI_MODEL_CHAT', 'fast'),
    'assistant.chat.planner.learning': ('AI_MODEL_CHAT_LEARNING', 'fast'),
    'assistant.chat.planner.prototype': ('AI_MODEL_CHAT_PROTOTYPE', 'fast'),
    'assistant.chat.planner.rsi_shadow': ('AI_MODEL_FAST', 'fast'),
    'assistant.learning.probe_assessment': ('AI_MODEL_FAST', 'fast'),
    'assistant.title': ('AI_MODEL_FAST', 'fast'),
    'assistant.memory_extract': ('AI_MODEL_FAST', 'fast'),
    'assistant.prism_observe': ('AI_MODEL_FAST', 'fast'),
    'assistant.prism_complete': ('AI_MODEL_FAST', 'fast'),
    'memory.analyze_profile': ('AI_MODEL_FAST', 'fast'),
    # ── Question generation pipeline ──
    'pipeline.author':    ('AI_MODEL_GENERATE_AUTHOR',    'fast'),
    'quizzes.bulk_generate': ('AI_MODEL_GENERATE_AUTHOR', 'fast'),
    'pipeline.reviewer':  ('AI_MODEL_GENERATE_REVIEWER',  'pro'),
    'pipeline.author_revise': ('AI_MODEL_GENERATE_AUTHOR', 'fast'),
    'pipeline.classifier':('AI_MODEL_GENERATE_CLASSIFIER', 'fast'),
    # ── Knowledge tree generation ──
    'generate_knowledge_tree': ('AI_MODEL_GENERATE_KNOWLEDGE_TREE', 'pro'),
    # ── Knowledge edge analysis ──
    'knowledge_edge_analyze': ('AI_MODEL_GENERATE_KNOWLEDGE_TREE', 'pro'),
    # ── Grading ──
    'quizzes.grade':  ('AI_MODEL_GRADE_SUBJECTIVE',   'pro'),
    'quizzes.misconception_diagnosis': ('AI_MODEL_MISCONCEPTION_DIAGNOSIS', 'fast'),
    'ulr.quizzes.objective_analysis': ('AI_MODEL_OBJECTIVE_ANALYSIS', 'fast'),
    'ulr.quizzes.preview_parse': ('AI_MODEL_FAST', 'fast'),
    # ── Single pipeline reviewer ──
    'quizzes.single_pipeline.reviewer': ('AI_MODEL_GENERATE_REVIEWER', 'pro'),
    # ── Light tasks ──
    'answer':   ('AI_MODEL_GENERATE_ANSWER',    'fast'),
    'parse':    ('AI_MODEL_PARSE_TEXT',         'fast'),
    'text_parse': ('AI_MODEL_PARSE_TEXT',       'fast'),
    'schema':   ('AI_MODEL_SCHEMA_REPAIR',       'fast'),
    'repair':   ('AI_MODEL_SCHEMA_REPAIR',       'fast'),
}

# ── Embedding model config (for mem0 semantic memory) ──
EMBEDDING_MODEL = os.getenv('AI_EMBEDDING_MODEL', 'Qwen/Qwen3-Embedding-0.6B')
EMBEDDING_BASE_URL = os.getenv('AI_EMBEDDING_BASE_URL', 'http://127.0.0.1:8012/v1').rstrip('/')
EMBEDDING_API_KEY = os.getenv('AI_EMBEDDING_API_KEY', 'local')
EMBEDDING_DIMENSIONS = int(os.getenv('AI_EMBEDDING_DIMENSIONS') or '1024')

# Thinking effort per task prefix.
# When thinking is enabled with tool calls, reasoning_content MUST be
# passed back in subsequent requests (see service.py / ulr_runtime.py).
# Set AI_THINKING_ENABLED=0 to disable thinking globally as an emergency kill switch.
_TASK_THINKING = {
    'assistant.chat.planner': 'medium',
    'assistant.chat.planner.learning': 'high',
    'assistant.chat.planner.prototype': 'high',
    'assistant.learning.probe_assessment': 'low',
    'assistant.memory_extract': 'low',
    'assistant.prism_observe': 'low',
    'assistant.prism_complete': 'low',
    'memory.analyze_profile': 'low',
    'pipeline.author': 'medium',
    'pipeline.author_revise': 'medium',
    'quizzes.bulk_generate': 'medium',
    'pipeline.reviewer': 'high',
    'quizzes.single_pipeline.reviewer': 'high',
    'quizzes.grade': 'high',
    'quizzes.misconception_diagnosis': 'high',
    'generate_knowledge_tree': 'high',
    'knowledge_edge_analyze': 'medium',
}
_REASONING_EFFORTS = frozenset({'low', 'medium', 'high', 'max'})

# Sort by prefix length descending so specific operations (e.g.
# 'assistant.chat.planner.learning') match before shorter prefixes.
_SORTED_TASK_MODEL_ENTRIES = tuple(
    sorted(_TASK_MODEL_MAP.items(), key=lambda item: len(item[0]), reverse=True)
)


def normalize_reasoning_effort(value: object) -> str | None:
    if isinstance(value, str):
        effort = value.strip().lower()
        if effort in _REASONING_EFFORTS:
            return effort
    return None


def _thinking_enabled_globally() -> bool:
    raw = os.getenv('AI_THINKING_ENABLED', '1').strip().lower()
    return raw not in ('0', 'false', 'off', 'no')


def _match_task_entry(operation: str):
    if not operation:
        return None
    op_lower = operation.lower()
    for prefix, entry in _SORTED_TASK_MODEL_ENTRIES:
        if op_lower.startswith(prefix):
            return prefix, entry
    return None


def get_model_tier_for_operation(operation: str = 'general') -> str | None:
    """根据 operation 返回熔断策略档位（'fast' / 'pro' / None）。"""
    matched = _match_task_entry(operation)
    if not matched:
        return None
    _, (_, tier) = matched
    return tier


def get_model_for_task(operation: str = 'general'):
    """Select model + optional thinking effort based on operation tag.

    Resolution order (per task):
      1. per-task env var (e.g. AI_MODEL_CHAT)
      2. LLM_MODEL when no task prefix matches
      3. shared AI_MODEL_FAST override or DeepSeek V4.1 Flash
    """
    personal = effective_llm_config()
    if operation == XIAOYU_ARTIFACT_GENERATE:
        if not personal and (api_key := xiaoyu_artifact_glm_key()):
            return {
                'api_key': api_key,
                'api_keys': (api_key,),
                'base_url': 'https://open.bigmodel.cn/api/paas/v4/chat/completions',
                'model': 'glm-5.4',
                'thinking': 'high',
                'output_token_field': 'max_tokens',
            }
        operation = 'assistant.chat.planner'
    model = _get_global_model()
    thinking = None

    matched = _match_task_entry(operation)
    if matched:
        prefix, (env_key, _) = matched
        model = os.getenv(env_key) or os.getenv('AI_MODEL_FAST') or FALLBACK_FAST
        if _thinking_enabled_globally():
            thinking = _TASK_THINKING.get(prefix)
            if prefix == 'quizzes.misconception_diagnosis':
                thinking = normalize_reasoning_effort(os.getenv('AI_MISCONCEPTION_REASONING_EFFORT')) or thinking

    if personal:
        return {
            'api_key': personal['api_key'],
            'api_keys': (personal['api_key'],),
            'base_url': personal['base_url'],
            'model': personal['model'],
            'thinking': thinking,
            'output_token_field': 'max_tokens',
            'credential_source': personal['mode'],
        }

    api_keys = platform_api_keys()
    return {
        "api_key": api_keys[0] if api_keys else '',
        "api_keys": api_keys,
        "base_url": _get_base_url(),
        "model": model,
        "thinking": thinking,
    }


def knowledge_tree_fallback_model(operation='knowledge_tree_block'):
    config = get_model_for_task(operation)
    override = getattr(settings, 'AI_MODEL_KNOWLEDGE_TREE_FALLBACK',
                       os.getenv('AI_MODEL_KNOWLEDGE_TREE_FALLBACK', ''))
    fallback = (override or '').strip()
    if not fallback and config.get('credential_source', 'platform') == 'platform':
        if urlsplit(config['base_url']).hostname == 'api.deepseek.com' and config['model'] in _DEEPSEEK_MODELS:
            fallback = 'deepseek-v4-pro'
    return fallback if fallback and fallback != config['model'] else None


def strict_tool_schema_enabled(*, default=False):
    enabled = getattr(settings, 'AI_STRICT_TOOL_SCHEMA_ENABLED', None)
    if enabled is not None:
        return enabled
    value = os.getenv('AI_STRICT_TOOL_SCHEMA_ENABLED')
    return default if value is None else value.strip().lower() in {'1', 'true', 'yes', 'on'}


def messages_contain_images(messages) -> bool:
    """Return True if any OpenAI-format chat message carries an image_url content block."""
    for msg in messages or ():
        content = msg.get('content') if isinstance(msg, dict) else None
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'image_url':
                    return True
    return False


def get_vision_model_for_task(operation: str = 'general'):
    """Select the vision model, with optional dedicated model, endpoint and key overrides."""
    base_cfg = get_model_for_task(operation)
    if base_cfg.get('credential_source', 'platform') != 'platform' or (
            operation == XIAOYU_ARTIFACT_GENERATE and 'output_token_field' in base_cfg):
        return base_cfg
    vision_model = os.getenv('AI_MODEL_VISION') or FALLBACK_VISION
    vision_base_url = os.getenv('AI_VISION_BASE_URL') or base_cfg['base_url']
    api_keys = _configured_api_keys('AI_VISION_API_KEYS', os.getenv('AI_VISION_API_KEY', '')) or base_cfg['api_keys']
    return {
        "api_key": api_keys[0] if api_keys else '',
        "api_keys": api_keys,
        "base_url": vision_base_url,
        "model": vision_model,
        "thinking": base_cfg['thinking'],
    }


# Native XiaoYu chat. Estimate above typical Chinese / English usage and retain a safety margin
# for tokenizer variation, provider formatting and unreported reasoning.
DEEPSEEK_CONTEXT_TOKENS = 1_000_000
_CHAT_TEXT = re.compile(r'[\u4e00-\u9fff]+|[a-zA-Z]{3,}')


def chat_tokens(value):
    text = json.dumps(value, ensure_ascii=False)
    # Mixed code, punctuation, escaped text and unfamiliar scripts keep their full byte cost.
    return len(text.encode()) - sum(
        len(run) * 2 if not run.isascii() else len(run) // 2 for run in _CHAT_TEXT.findall(text)
    )


def chat_input_budget(operation, max_output, images=0):
    config = (get_vision_model_for_task if images else get_model_for_task)(operation)
    # https://api-docs.deepseek.com/quick_start/pricing/ . Custom gateways can have smaller windows.
    official = (config['model'] in _DEEPSEEK_MODELS and urlsplit(config['base_url']).hostname == 'api.deepseek.com')
    window = DEEPSEEK_CONTEXT_TOKENS if official else 65_536
    return max(0, window - window // 10 - max_output - 2048 - images * (1024 if official else 4096))


def _configured_api_keys(env_name: str, single_key: str) -> tuple[str, ...]:
    keys = tuple(dict.fromkeys(key for key in _KEY_SPLIT_RE.split(os.getenv(env_name, '')) if key))
    single_key = single_key.strip()
    return keys or ((single_key,) if single_key else ())


def platform_api_keys() -> tuple[str, ...]:
    return _configured_api_keys('LLM_API_KEYS', _get_api_key())


def _get_api_key():
    return os.getenv('LLM_API_KEY', '')


def _billing_cooldown_key(key):
    return 'ai:billing:' + sha256(key.encode()).hexdigest()


def ordered_api_keys(keys: Iterable[str]) -> list[str]:
    """Rotate healthy keys first, then try cooling keys in expiration order."""
    pool = tuple(dict.fromkeys(keys))
    if len(pool) <= 1:
        return list(pool)
    # A 402 applies across workers. Keep local failover available if Redis is down.
    shared = {}
    if settings.configured and getattr(settings, 'IS_PROD', False):
        try:
            shared = cache.get_many([_billing_cooldown_key(key) for key in pool])
        except (RedisError, OSError):
            pass
    with _KEY_POOL_LOCK:
        now = time.monotonic()
        healthy, cooling = [], []
        for key in pool:
            if _KEY_COOLDOWN_UNTIL.get(key, 0) > now:
                cooling.append(key)
            else:
                _KEY_COOLDOWN_UNTIL.pop(key, None)
                healthy.append(key)
        if len(healthy) > 1:
            cursor = _KEY_POOL_CURSORS.get(pool, 0)
            offset = cursor % len(healthy)
            healthy = healthy[offset:] + healthy[:offset]
            _KEY_POOL_CURSORS[pool] = cursor + 1
        ordered = healthy + sorted(cooling, key=_KEY_COOLDOWN_UNTIL.__getitem__)
        if shared:
            ordered.sort(key=lambda key: _billing_cooldown_key(key) in shared)
        return ordered


def mark_api_key_unavailable(api_key: str, *, status_code: int) -> None:
    cooldown = API_KEY_COOLDOWNS.get(status_code)
    if not api_key or cooldown is None:
        return
    if status_code == 402 and settings.configured and getattr(settings, 'IS_PROD', False):
        try:
            cache.set(_billing_cooldown_key(api_key), 1, timeout=cooldown)
        except (RedisError, OSError):
            pass
    with _KEY_POOL_LOCK:
        _KEY_COOLDOWN_UNTIL[api_key] = max(_KEY_COOLDOWN_UNTIL.get(api_key, 0), time.monotonic() + cooldown)


def reset_api_key_pool_state() -> None:
    with _KEY_POOL_LOCK:
        _KEY_COOLDOWN_UNTIL.clear()
        _KEY_POOL_CURSORS.clear()


def model_provider_configured(operation: str = 'general') -> bool:
    """Report whether the selected generation provider has a credential."""
    return bool(get_model_for_task(operation)['api_key'])


def _get_base_url():
    return os.getenv('LLM_BASE_URL', DEFAULT_BASE_URL)


def _get_global_model():
    return os.getenv('LLM_MODEL') or os.getenv('AI_MODEL_FAST') or DEFAULT_MODEL
