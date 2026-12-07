"""Single prompt loader and fail-fast structured DeepSeek boundary."""
import json
from pathlib import Path

import jsonschema
from ai_assistant.services.ulr_structured import InvalidStructuredOutput
from ai_engine.ai_service import AIService
from .exceptions import AIResponseError, InvariantViolationError
from .schemas import SCHEMAS

PROMPT_DIR = Path(__file__).resolve().parent.parent / 'prompts' / 'knowledge_builder'

# Only build-wide fields belong to the shared cache prefix of per-block calls.
BUILD_PREFIX_KEYS = ('subject', 'requirements', 'profile', 'track')
SYSTEM_PREFIX_KEYS = {
    'plan_blocks': (*BUILD_PREFIX_KEYS, 'scale_budget'),
    'plan_source_blocks': (*BUILD_PREFIX_KEYS, 'scale_budget'),
    'interblock_review': (*BUILD_PREFIX_KEYS, 'modules', 'blocks'),
    'block_internals': BUILD_PREFIX_KEYS,
    'grounded_block_internals': BUILD_PREFIX_KEYS,
    'block_evidence_window': BUILD_PREFIX_KEYS,
    'source_tree_align': ('subject', 'source_title', 'source_kind', 'source_nodes'),
}
GROUNDED_PROMPT_BASE = {
    'plan_source_blocks': 'plan_blocks',
    'grounded_block_internals': 'block_internals',
}


def _compact_json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def render_messages(name, context):
    names = (GROUNDED_PROMPT_BASE[name], name) if name in GROUNDED_PROMPT_BASE else (name,)
    instructions = '\n\n'.join(
        (PROMPT_DIR / f'{template}.txt').read_text(encoding='utf-8').replace('{context}', '').strip()
        for template in names
    )
    prefix_keys = SYSTEM_PREFIX_KEYS.get(name, ())
    sys_context = {key: context[key] for key in prefix_keys if key in context}
    user_context = {key: value for key, value in context.items() if key not in sys_context}
    system_prompt = instructions
    if sys_context:
        system_prompt += '\n共享前置上下文：\n' + _compact_json(sys_context)
    user_prompt = '输入数据如下：\n' + _compact_json(user_context)
    return system_prompt, user_prompt


def fit_request_text(name, context, operation, collection, field, *, minimum=0):
    """Fit the transport budget without losing any source or citation identifier."""
    from ai_assistant.services.ulr_structured import _within_request_budget
    from ai_engine.service import AIEngine

    tool = AIEngine._tool_def(name, '提交本次结构化结果', SCHEMAS[name])

    def fits(candidate):
        system, user = render_messages(name, candidate)
        messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]
        return _within_request_budget(messages, [tool], operation)

    if fits(context):
        return context

    rows = context[collection]

    def shorten(limit):
        return {**context, collection: [{**row, field: row[field][:limit]} for row in rows]}

    if not fits(shorten(minimum)):
        raise InvariantViolationError(f'{name}: {collection} metadata exceeds the structured request budget')
    lower, upper = minimum, max(len(row[field]) for row in rows)
    while lower < upper:
        middle = (lower + upper + 1) // 2
        if fits(shorten(middle)):
            lower = middle
        else:
            upper = middle - 1
    return shorten(lower)


def ask(name, context, operation='knowledge_tree_decompose', *, max_attempts=2):
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError('max_attempts must be a positive integer')
    schema = SCHEMAS[name]
    payload = context
    for attempt in range(max_attempts):
        system_prompt, user_prompt = render_messages(name, payload)
        try:
            result = AIService.structured_output(
                system_prompt=system_prompt, user_prompt=user_prompt,
                schema=schema, tool_name=name, operation=operation, raise_on_error=True,
            )
        except InvalidStructuredOutput as exc:
            error = exc
        else:
            try:
                json.dumps(result, allow_nan=False)
                jsonschema.validate(result, schema)
                return result
            except (ValueError, TypeError, jsonschema.ValidationError) as exc:
                error = exc
        if attempt + 1 == max_attempts:
            raise AIResponseError(f'{name}: invalid structured response: {error}') from error
        detail = f"{list(error.path)}: {error.message}" if isinstance(error, jsonschema.ValidationError) else str(error)
        payload = {**context, 'schema_error': f'上一次返回未通过Schema校验，请严格修正：{detail}'}
