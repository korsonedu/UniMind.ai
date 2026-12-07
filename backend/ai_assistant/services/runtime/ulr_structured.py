"""Collect one typed result through the native provider transport."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
from time import monotonic

from jsonschema import ValidationError as SchemaError, validate

from ai_engine.observability import record_schema_event
from ai_engine.service import AICallError, AIEngine
from ai_engine.tool_run import TOOL_ARGUMENT_DECODER
from ai_assistant.services.dsh_runtime import DshUnavailable
from ai_assistant.services.dsh_scope import check_teaching_task, current_execution
from ai_assistant.services.runtime.ulr_config import ulr_enabled


KNOWLEDGE_TREE_COLLECTORS = frozenset({
    'knowledge_tree_dispatch', 'knowledge_tree_decompose', 'knowledge_tree_edges',
    'knowledge_tree_repair', 'knowledge_tree_block',
    'knowledge_builder_source_align', 'knowledge_builder_micro_lesson',
})
KNOWLEDGE_TREE_REQUEST_BUDGET_BYTES = 256 * 1024
DEFAULT_PROMPT_BUDGET_BYTES = 48_000
DEFAULT_REQUEST_BUDGET_BYTES = 64 * 1024

TEACHING_COLLECTORS = KNOWLEDGE_TREE_COLLECTORS | {
    'pipeline.author', 'pipeline.author_revise', 'pipeline.reviewer', 'pipeline.classifier',
    'quizzes.bulk_generate', 'quizzes.single_pipeline.reviewer',
}
_ulr_question_pipeline = ContextVar('ulr_question_pipeline', default=False)


class InvalidStructuredOutput(ValueError):
    def __init__(self, message, *, error_category='invalid_structured_output'):
        super().__init__(message)
        self.error_category = error_category


class StructuredOutputSchemaError(InvalidStructuredOutput):
    def __init__(self, error):
        path = '.'.join(map(str, error.absolute_path))[:180] or '$'
        super().__init__(f'字段 {path} 未通过 {error.validator} 校验。', error_category='schema_validation')
        self.pattern = error.validator_value if error.validator == 'pattern' else None


class StructuredProviderFailure(ValueError):
    retryable = False

    def __init__(self, message, *, error_category='unknown', upstream_status=0):
        super().__init__(message)
        self.error_category = error_category
        self.upstream_status = upstream_status


class RetryableProviderFailure(StructuredProviderFailure):
    retryable = True


@contextmanager
def question_pipeline_runtime(requires_ulr):
    token = _ulr_question_pipeline.set(requires_ulr)
    try:
        yield
    finally:
        _ulr_question_pipeline.reset(token)


def teaching_enabled(operation):
    return operation in TEACHING_COLLECTORS and (
        ulr_enabled() or (_ulr_question_pipeline.get() and operation.startswith('pipeline.')))


def run_collector(prompt, *, instruction, operation, name, schema, max_tokens, temperature,
                  repair=False, research_tools=(), executor=None, max_requests=1, deadline=None):
    prompt_limit = (KNOWLEDGE_TREE_REQUEST_BUDGET_BYTES if operation in KNOWLEDGE_TREE_COLLECTORS
                    else DEFAULT_PROMPT_BUDGET_BYTES)
    if len(prompt.encode()) > prompt_limit:
        raise ValueError('任务材料超过结构化执行预算。')
    return collect_messages([{'role': 'system', 'content': instruction}, {'role': 'user', 'content': prompt}],
        operation=operation, name=name, schema=schema, max_tokens=max_tokens, temperature=temperature,
        repair=repair, research_tools=research_tools, executor=executor, max_requests=max_requests, array_key='questions',
        deadline=deadline)


def _within_request_budget(messages, tools, operation):
    # Count inline images separately from text and tool schemas. Preserve the original
    # messages sent to the provider, including the full image payload.
    text_messages, image_bytes = [], 0
    for message in messages:
        content = message.get('content')
        if not isinstance(content, list):
            text_messages.append(message)
            continue
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get('type') == 'image_url':
                image = part.get('image_url')
                url = image.get('url') if isinstance(image, dict) else None
                if isinstance(url, str) and url.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,')):
                    image_bytes += len(url)
                    part = {**part, 'image_url': {**image, 'url': ''}}
            parts.append(part)
        text_messages.append({**message, 'content': parts})
    text_limit = (KNOWLEDGE_TREE_REQUEST_BUDGET_BYTES if operation in KNOWLEDGE_TREE_COLLECTORS
                  else DEFAULT_REQUEST_BUDGET_BYTES)
    text_bytes = len(json.dumps([text_messages, tools], ensure_ascii=False).encode())
    return image_bytes <= 16 * 1024 * 1024 and text_bytes <= text_limit


def collect_messages(messages, *, operation, name, schema, max_tokens, temperature,
                     repair=False, research_tools=(), executor=None, max_requests=1, array_key='items',
                     description='提交本次结构化结果', deadline=None):
    array_result = schema.get('type') == 'array'
    if array_result:
        schema = {'type': 'object', 'properties': {array_key: schema},
                  'required': [array_key], 'additionalProperties': False}
    tool = AIEngine._tool_def(name, description, schema)
    research = {item['function']['name']: item['function']['parameters'] for item in research_tools}
    if research.keys() - {'lookup_knowledge_point_definition', 'search_similar_questions'}:
        raise ValueError('审题只允许查询知识点和同类题。')
    messages = list(messages)
    execution = current_execution()
    if execution is not None:
        deadline = min(deadline, execution['deadline']) if deadline is not None else execution['deadline']
    task_id = execution['task_id'] if execution is not None else None

    def check_active():
        if execution is not None and execution['cancelled'].is_set():
            raise DshUnavailable('DSH 任务已结束。')
        check_teaching_task(task_id)

    def scope_expired():
        return deadline is not None and monotonic() >= deadline

    def check_scope():
        check_active()
        if scope_expired():
            raise StructuredProviderFailure('结构化任务超出执行时限。', error_category='attempt_deadline_exceeded')

    budget = 2 if repair else min(max_requests, 5)
    seen_ids = set()
    for attempt in range(budget):
        offered = [*research_tools, tool] if attempt < budget - 1 else [tool]
        if not _within_request_budget(messages, offered, operation):
            raise ValueError('结构化任务超出执行预算。')
        check_scope()
        try:
            response = AIEngine.call_provider(messages, operation=operation, temperature=temperature,
                tools=offered, tool_choice='auto' if research else 'required', max_tokens=max_tokens,
                stream=True, deadline=deadline, check_active=check_active, max_retries=0, raise_on_error=True)
        except AICallError as exc:
            if exc.error_category == 'invalid_json':
                if repair and attempt == 0:
                    continue
                raise InvalidStructuredOutput('模型未返回可解析的结构化结果。', error_category='invalid_json') from exc
            if exc.error_category == 'incomplete':
                raise InvalidStructuredOutput('未收到完整结构化结果。', error_category='incomplete') from exc
            retryable = exc.retryable and not scope_expired()
            failure = RetryableProviderFailure if retryable else StructuredProviderFailure
            message = '结构化任务未完成，可重试。' if retryable else '结构化任务未完成。'
            raise failure(message, error_category=exc.error_category, upstream_status=exc.upstream_status) from exc
        check_scope()
        choices = response.get('choices') or []
        calls = AIEngine._extract_tool_calls(response)
        choice = choices[0] if choices else {}
        message = choice.get('message') or {}
        content = message.get('content') or ''
        if (not AIEngine._complete_tool_round(choice.get('finish_reason'), calls, offered)
                or AIEngine._has_open_dsml(content)
                or not 1 <= len(calls) <= 8):
            break
        names = [call.get('function', {}).get('name') for call in calls]
        if names == [name]:
            try:
                result = TOOL_ARGUMENT_DECODER.decode(calls[0]['function']['arguments'])
            except (ValueError, KeyError, TypeError, RecursionError):
                record_schema_event(operation, 'structured_output', False, 'invalid_json')
                if repair and attempt == 0:
                    continue
                raise InvalidStructuredOutput('模型未返回可解析的结构化结果。', error_category='invalid_json') from None
            try:
                json.dumps(result, allow_nan=False)
                validate(result, schema)
            except SchemaError as exc:
                record_schema_event(operation, 'structured_output', False, 'schema_validation')
                raise StructuredOutputSchemaError(exc) from None
            except ValueError:
                record_schema_event(operation, 'structured_output', False, 'non_finite_number')
                raise InvalidStructuredOutput('结构化结果含有非有限数值。', error_category='non_finite_number') from None
            check_scope()
            record_schema_event(operation, 'structured_output', True)
            return result[array_key] if array_result else result
        if attempt == budget - 1 or not set(names) <= research.keys():
            break
        messages.append({**message, 'role': 'assistant', 'content': AIEngine._strip_dsml(content) or None,
                         'tool_calls': calls})
        for call, tool_name in zip(calls, names):
            call_id = call.get('id')
            if not isinstance(call_id, str) or not call_id or call_id in seen_ids:
                raise InvalidStructuredOutput('审题工具调用标识无效。')
            seen_ids.add(call_id)
            try:
                arguments = TOOL_ARGUMENT_DECODER.decode(call['function']['arguments'])
                validate(arguments, research[tool_name])
            except (KeyError, TypeError, ValueError, SchemaError):
                raise InvalidStructuredOutput('审题工具参数不符合要求。') from None
            check_scope()
            content = executor(tool_name, arguments)
            check_scope()
            messages.append({'role': 'tool', 'tool_call_id': call_id, 'content': content})
    record_schema_event(operation, 'structured_output', False, 'incomplete')
    raise InvalidStructuredOutput('未收到完整结构化结果，可重试。', error_category='incomplete')
