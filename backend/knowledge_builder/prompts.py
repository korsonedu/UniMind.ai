"""Single prompt loader and fail-fast structured DeepSeek boundary."""
from contextvars import ContextVar
import json
import logging
from pathlib import Path
import re
from uuid import uuid4

import jsonschema
from ai_assistant.services.ulr_structured import InvalidStructuredOutput
from ai_engine.ai_service import AIService
from ai_engine.observability import record_projected_fields
from .draft_compiler import NORMALIZED_DRAFTS, normalize_draft
from .exceptions import AIResponseError, InvariantViolationError
from .schemas import schema_for

PROMPT_DIR = Path(__file__).resolve().parent.parent / 'prompts' / 'knowledge_builder'
logger = logging.getLogger(__name__)
draft_request_observation = ContextVar('knowledge_builder_draft_request_observation', default=None)

# Keep only shared context in the system message so variable task details follow the cache prefix.
BUILD_PREFIX_KEYS = ('subject', 'requirements', 'profile', 'track')
SYSTEM_PREFIX_KEYS = {
    'block_internals': BUILD_PREFIX_KEYS,
    'grounded_block_internals': BUILD_PREFIX_KEYS,
    'block_atoms_and_edges': BUILD_PREFIX_KEYS,
    'block_plan_and_interfaces': BUILD_PREFIX_KEYS,
    'repair_block_interfaces': BUILD_PREFIX_KEYS,
    'repair_block_edges': BUILD_PREFIX_KEYS,
    'block_evidence_window': BUILD_PREFIX_KEYS,
    'source_tree_align': ('subject', 'source_title', 'source_kind', 'source_nodes'),
}
_MICRO_LESSON_BLOCK_KEYS = (
    'subject', 'archetype', 'block_title', 'block_topic', 'block_outline', 'block_source_excerpts',
)
_MICRO_LESSON_ATOM_KEYS = (
    'atom', 'intent_mode', 'learner_level', 'difficulty_tier', 'difficulty_label',
    'style', 'prerequisite_atoms', 'grounding_mode', 'source_excerpts',
)
_EXPERIMENT_MARKUP_OR_TOOL = re.compile(
    r'```|</?[a-z][^>]*>|https?://|www\.|compose_learning_component|(?:build|read)_learning_experiment',
    re.I,
)
GROUNDED_PROMPT_BASE = {
    'grounded_block_internals': 'block_internals',
}


def _compact_json(value, *, sort_keys=False):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'), sort_keys=sort_keys)


def _read_prompt(name):
    return (PROMPT_DIR / f'{name}.txt').read_text(encoding='utf-8').replace('{context}', '').strip()


def _micro_lesson_block_prefix(name, context):
    block = {key: context[key] for key in _MICRO_LESSON_BLOCK_KEYS if key in context}
    return _read_prompt(name) + '\n\nBlock 共享上下文：\n' + _compact_json(block, sort_keys=True)


def micro_lesson_prompt_prefix(context):
    """Build the three stable prompt sections once before generating an atom's stages."""
    atom = {key: context[key] for key in _MICRO_LESSON_ATOM_KEYS if key in context}
    return (
        _micro_lesson_block_prefix('atom_micro_lesson', context)
        + '\n\nAtom 上下文：\n' + _compact_json(atom, sort_keys=True)
    )


def render_messages(name, context, *, prompt_prefix=None):
    if name == 'atom_micro_lesson_plan':
        atom = {key: value for key, value in context.items() if key not in _MICRO_LESSON_BLOCK_KEYS}
        return _micro_lesson_block_prefix(name, context), '输入数据如下：\n' + _compact_json(atom, sort_keys=True)

    if name == 'atom_micro_lesson':
        stable_keys = (*_MICRO_LESSON_BLOCK_KEYS, *_MICRO_LESSON_ATOM_KEYS, 'draft_grounded')
        stage = {key: value for key, value in context.items() if key not in stable_keys}
        prefix = micro_lesson_prompt_prefix(context) if prompt_prefix is None else prompt_prefix
        return prefix, '输入数据如下：\n' + _compact_json(stage)

    if name == 'streaming_entry' and context.get('requirements', {}).get('teaching_protocol') == 'ulp-v7':
        return _read_prompt('ulp_entry'), _compact_json(context)
    names = (GROUNDED_PROMPT_BASE[name], name) if name in GROUNDED_PROMPT_BASE else (name,)
    instructions = '\n\n'.join(_read_prompt(template) for template in names)
    prefix_keys = SYSTEM_PREFIX_KEYS.get(name, ())
    sys_context = {key: context[key] for key in prefix_keys if key in context}
    user_context = {key: value for key, value in context.items() if key not in sys_context and key != 'draft_grounded'}
    system_prompt = instructions
    if sys_context:
        system_prompt += '\n共享前置上下文：\n' + _compact_json(sys_context)
    user_prompt = '输入数据如下：\n' + _compact_json(user_context)
    return system_prompt, user_prompt


def validate_micro_lesson_plan(plan):
    """Apply the same plan contract to fresh responses and saved lessons."""
    from .stage_registry import validate_generated_copy

    try:
        jsonschema.Draft202012Validator(schema_for('atom_micro_lesson_plan', {})).validate(plan)
        validate_generated_copy(plan['knowledge_logic'])
        for stage in plan['stage_plan']:
            validate_generated_copy([stage['action'], stage['goal']])
            if experiment := stage['experiment']:
                validate_generated_copy(experiment)
                if _EXPERIMENT_MARKUP_OR_TOOL.search(experiment):
                    raise ValueError('实验只写给学生的操作任务。')
    except (jsonschema.ValidationError, ValueError) as exc:
        raise AIResponseError('微课教学计划未通过校验。') from exc


def plan_micro_lesson(context, *, operation, deadline):
    plan = ask('atom_micro_lesson_plan', context, operation=operation, deadline=deadline,
               max_attempts=1, max_tokens=1024)
    validate_micro_lesson_plan(plan)
    return plan


def request_fits(name, context, operation):
    from ai_assistant.services.ulr_structured import _within_request_budget
    from ai_engine.service import AIEngine

    tool = AIEngine._tool_def(name, '提交本次结构化结果', schema_for(name, context))
    system, user = render_messages(name, context)
    messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]
    return _within_request_budget(messages, [tool], operation)


def fit_request_text(name, context, operation, collection, field, *, minimum=0):
    """Fit the transport budget without losing any source or citation identifier."""
    if request_fits(name, context, operation):
        return context

    rows = context[collection]

    def shorten(limit):
        return {**context, collection: [{**row, field: row[field][:limit]} for row in rows]}

    if not request_fits(name, shorten(minimum), operation):
        raise InvariantViolationError(f'{name}: {collection} metadata exceeds the structured request budget')
    lower, upper = minimum, max(len(row[field]) for row in rows)
    while lower < upper:
        middle = (lower + upper + 1) // 2
        if request_fits(name, shorten(middle), operation):
            lower = middle
        else:
            upper = middle - 1
    return shorten(lower)


def ask(name, context, operation='knowledge_tree_decompose', *, max_attempts=2, model_override=None,
        deadline=None, check_active=None, request_id=None, max_tokens=None, temperature=None, normalize_result=None,
        prompt_prefix=None):
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError('max_attempts must be a positive integer')
    schema = schema_for(name, context)
    request_id = request_id or str(uuid4())
    if (observation := draft_request_observation.get()) is not None:
        observation['request_id'] = request_id
    options = {'request_id': request_id}
    if model_override is not None:
        options['model_override'] = model_override
    if deadline is not None:
        options['deadline'] = deadline
    if check_active is not None:
        options['check_active'] = check_active
    if max_tokens is not None:
        options['max_tokens'] = max_tokens
    if temperature is not None:
        options['temperature'] = temperature
    uses_draft_compiler = name in NORMALIZED_DRAFTS
    needs_normalization = uses_draft_compiler or normalize_result is not None
    payload = context
    for attempt in range(max_attempts):
        parsed = []

        def normalize(result):
            parsed.append(result)
            if normalize_result is not None:
                return normalize_result(result)
            return normalize_draft(
                name, result, context, validate=False,
                on_projection=lambda count: record_projected_fields(operation, count, request_id=request_id),
            )

        system_prompt, user_prompt = render_messages(
            name, payload, **({'prompt_prefix': prompt_prefix} if prompt_prefix is not None else {}),
        )
        try:
            result = AIService.structured_output(
                system_prompt=system_prompt, user_prompt=user_prompt,
                schema=schema, tool_name=name, operation=operation, raise_on_error=True,
                **options,
                **({'normalize_result': normalize} if needs_normalization else {}),
            )
        except InvalidStructuredOutput as exc:
            error = exc
        else:
            try:
                if needs_normalization and not parsed:
                    result = normalize(result)
                json.dumps(result, allow_nan=False)
                jsonschema.validate(result, schema)
                # Keep legacy direct callers' shape. Compilation and repair
                # consume the same raw draft for both old and slim responses.
                return parsed[0] if uses_draft_compiler and parsed else result
            except (ValueError, TypeError, jsonschema.ValidationError) as exc:
                error = exc
        if attempt + 1 == max_attempts:
            wrapped = AIResponseError(f'{name}: invalid structured response: {error}')
            wrapped.error_category = getattr(error, 'error_category', 'schema_validation')
            wrapped.parsed_payload = getattr(error, 'parsed_payload', parsed[0] if parsed else None)
            wrapped.issues = getattr(error, 'issues', ())
            wrapped.request_id = getattr(error, 'request_id', None) or request_id
            logger.info("knowledge_builder.schema name=%s request_id=%s category=%s",
                        name, wrapped.request_id, wrapped.error_category)
            raise wrapped from error
        detail = f"{list(error.path)}: {error.message}" if isinstance(error, jsonschema.ValidationError) else str(error)
        payload = {**context, 'schema_error': f'上一次返回未通过Schema校验，请严格修正：{detail}'}
