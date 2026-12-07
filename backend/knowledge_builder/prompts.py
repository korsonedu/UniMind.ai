"""Single prompt loader and fail-fast structured DeepSeek boundary."""
import json
from pathlib import Path

import jsonschema
from ai_assistant.services.ulr_structured import InvalidStructuredOutput
from ai_engine.ai_service import AIService
from .exceptions import AIResponseError
from .schemas import MOTHER_TREE_SCHEMAS, SCHEMAS

PROMPT_DIR = Path(__file__).resolve().parent.parent / 'prompts' / 'knowledge_builder'

# Fields moved into an immutable stage-level system_prompt so repeated calls share KV prefix cache.
SYSTEM_PREFIX_KEYS = {
    'atom_generate': ('subject', 'requirements', 'profile', 'outline'),
    'edge_classify': ('subject', 'profile'),
    'edge_cycle_resolve': ('subject', 'profile'),
    'block_naming': ('subject', 'requirements', 'profile', 'block_outline'),
    'interblock_review': ('subject', 'requirements', 'profile', 'blocks'),
    'intrablock_steps': ('subject', 'requirements', 'profile', 'block_summaries'),
    'intrablock_repair': ('subject', 'requirements', 'profile', 'block_summaries'),
    'interface_bind': ('subject', 'requirements', 'profile', 'block_summaries'),
    'source_tree_align': ('subject', 'source_title', 'source_kind', 'source_nodes'),
}


def _compact_json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def render_prompt(name, context):
    template = (PROMPT_DIR / f'{name}.txt').read_text(encoding='utf-8')
    return template.format(context=_compact_json(context))


def render_messages(name, context):
    template = (PROMPT_DIR / f'{name}.txt').read_text(encoding='utf-8')
    instructions = template.replace('{context}', '').strip()
    prefix_keys = SYSTEM_PREFIX_KEYS.get(name, ())
    sys_context = {key: context[key] for key in prefix_keys if key in context}
    user_context = {key: value for key, value in context.items() if key not in sys_context}
    system_prompt = instructions
    if sys_context:
        system_prompt += '\n共享前置上下文：\n' + _compact_json(sys_context)
    user_prompt = '输入数据如下：\n' + _compact_json(user_context)
    return system_prompt, user_prompt


def ask(name, context, operation='knowledge_tree_decompose', *, max_attempts=2):
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError('max_attempts must be a positive integer')
    schema = SCHEMAS[name]
    if context.get('output_contract') == 'mother_tree_v1':
        schema = MOTHER_TREE_SCHEMAS.get(name, schema)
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
