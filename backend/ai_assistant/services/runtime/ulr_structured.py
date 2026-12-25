"""Collect one typed result through the native provider transport."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from itertools import chain
import json
import re
from time import monotonic

from jsonschema import Draft202012Validator, ValidationError as SchemaError

from ai_engine.observability import record_schema_event, resolve_request_id
from ai_engine.service import AICallError, AIEngine
from ai_engine.tool_run import DuplicateToolArgument, InvalidStructuredOutput, decode_tool_arguments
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


def _schema_issue(error):
    path, rule = error.json_path, error.validator
    issue = {'path': path, 'rule': rule}
    message = f'{path} 未通过 {rule} 校验'
    if isinstance(error.instance, dict) and isinstance(error.schema, dict):
        if rule == 'additionalProperties':
            allowed = error.schema.get('properties', {})
            patterns = error.schema.get('patternProperties', {})
            unexpected = sorted(key for key in error.instance.keys() - allowed.keys()
                                if not any(re.search(pattern, key) for pattern in patterns))
            issue.update(unexpected_keys=unexpected, allowed_keys=sorted(allowed))
            message += f'，出现未声明字段 {unexpected}'
        if rule == 'required':
            missing = sorted(set(error.validator_value) - error.instance.keys())
            issue['missing_keys'] = missing
            message += f'，缺少必填字段 {missing}'
    if not isinstance(error.schema, dict):
        message += f'，{error.message}'
    elif rule in {'type', 'enum', 'const', 'minimum', 'maximum', 'minItems', 'maxItems', 'minLength', 'maxLength', 'pattern'}:
        message += f'，要求 {error.validator_value!r}'
    issue['message'] = message
    return issue


class StructuredOutputSchemaError(InvalidStructuredOutput):
    def __init__(self, errors, *, parsed_payload=None, request_id=None):
        self.issues = []
        self.parsed_payload = parsed_payload
        self.pattern = None
        for error in (errors,) if isinstance(errors, SchemaError) else errors:
            issue = _schema_issue(error)
            if issue not in self.issues:
                self.issues.append(issue)
                if len(self.issues) == 8:
                    break
            if self.pattern is None and error.validator == 'pattern':
                self.pattern = error.validator_value
        message = '；'.join(issue['message'] for issue in self.issues)
        super().__init__(message, error_category='schema_validation', request_id=request_id)


class StructuredProviderFailure(ValueError):
    retryable = False

    def __init__(self, message, *, error_category='unknown', upstream_status=0, retry_after=None, request_id=None):
        super().__init__(message)
        self.error_category = error_category
        self.upstream_status = upstream_status
        self.retry_after = retry_after
        self.request_id = request_id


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
                  repair=False, research_tools=(), executor=None, max_requests=1, deadline=None,
                  normalize_result=None, request_id=None, model_override=None, check_active=None,
                  description='提交本次结构化结果'):
    prompt_limit = (KNOWLEDGE_TREE_REQUEST_BUDGET_BYTES if operation in KNOWLEDGE_TREE_COLLECTORS
                    else DEFAULT_PROMPT_BUDGET_BYTES)
    if len(prompt.encode()) > prompt_limit:
        raise ValueError('任务材料超过结构化执行预算。')
    return collect_messages([{'role': 'system', 'content': instruction}, {'role': 'user', 'content': prompt}],
        operation=operation, name=name, schema=schema, max_tokens=max_tokens, temperature=temperature,
        repair=repair, research_tools=research_tools, executor=executor, max_requests=max_requests, array_key='questions',
        deadline=deadline, normalize_result=normalize_result, request_id=request_id, model_override=model_override,
        check_active=check_active, description=description)


def _within_request_budget(messages, tools, operation, max_tokens=0):
    if operation == 'assistant.chat.planner.ulp':
        from ai_engine.config import chat_input_budget, chat_tokens
        return chat_tokens([messages, tools]) <= chat_input_budget(operation, max_tokens)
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


def _decode_arguments(arguments, request_id, *, repair_invalid_apostrophes=False):
    try:
        result = decode_tool_arguments(arguments, repair_invalid_apostrophes=repair_invalid_apostrophes)
    except DuplicateToolArgument as exc:
        raise InvalidStructuredOutput(f'结构化结果重复提交了字段 {exc.key!r}。', error_category='duplicate_key',
                                      request_id=request_id, duplicate_key=exc.key) from None
    except json.JSONDecodeError as exc:
        raise InvalidStructuredOutput(
            f'结构化结果的 JSON 有语法错误（第 {exc.lineno} 行，第 {exc.colno} 列，字符 {exc.pos}）。',
            error_category='json_syntax_error', request_id=request_id, offset=exc.pos, line=exc.lineno,
            column=exc.colno,
        ) from None
    except (TypeError, ValueError, RecursionError):
        raise InvalidStructuredOutput('模型未返回可解析的结构化结果。', error_category='json_syntax_error',
                                      request_id=request_id) from None
    try:
        json.dumps(result, allow_nan=False)
    except ValueError:
        raise InvalidStructuredOutput('结构化结果含有非有限数值。', error_category='non_finite_number',
                                      request_id=request_id) from None
    return result


def _tool_reply(response, offered, request_id, *, allow_text=False):
    choices = response.get('choices') if isinstance(response, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, dict):
        raise InvalidStructuredOutput('未收到完整结构化结果。', error_category='incomplete', request_id=request_id)
    finish_reason = choice.get('finish_reason')
    if finish_reason == 'length':
        raise InvalidStructuredOutput('模型输出达到长度上限。', error_category='truncated_length',
                                      request_id=request_id)
    message = choice.get('message') or {}
    if not isinstance(message, dict):
        raise InvalidStructuredOutput('模型返回了格式无效的结构化消息。', error_category='incomplete',
                                      request_id=request_id)
    content = message.get('content') or ''
    calls = message.get('tool_calls')
    if calls is None or calls == []:
        calls = AIEngine._extract_tool_calls(response)
    if (allow_text and calls == [] and finish_reason == 'stop' and isinstance(content, str)
            and content.strip() and not content.lstrip().startswith(('{', '[', '```', '<'))
            and AIEngine._strip_dsml(content) == content and not AIEngine._has_open_dsml(content)):
        return message, content, []
    if (not isinstance(calls, list) or not isinstance(content, str) or not isinstance(finish_reason, str)
            or not AIEngine._complete_tool_round(finish_reason, calls, offered)
            or AIEngine._has_open_dsml(content) or not 1 <= len(calls) <= 8):
        raise InvalidStructuredOutput('未收到完整结构化结果，可重试。', error_category='incomplete',
                                      request_id=request_id)
    for call in calls:
        function = call.get('function') if isinstance(call, dict) else None
        if (not isinstance(function, dict) or not isinstance(function.get('name'), str)
                or not function['name'] or not isinstance(function.get('arguments'), str)):
            raise InvalidStructuredOutput('模型返回了格式无效的工具调用。', error_category='incomplete',
                                          request_id=request_id)
    return message, content, calls


def _validate_result(result, validator, normalize_result, array_key, request_id):
    parsed_payload = result
    if normalize_result is not None:
        try:
            if array_key is None:
                result = normalize_result(deepcopy(result))
            elif isinstance(result, dict) and array_key in result:
                result = {**result, array_key: normalize_result(deepcopy(result[array_key]))}
        except SchemaError as exc:
            raise StructuredOutputSchemaError(exc, parsed_payload=parsed_payload, request_id=request_id) from None
    errors = validator.iter_errors(result)
    first = next(errors, None)
    if first is not None:
        raise StructuredOutputSchemaError(chain((first,), errors), parsed_payload=parsed_payload,
                                          request_id=request_id)
    return result[array_key] if array_key is not None else result


def _transport_error(exc, deadline_expired, request_id):
    if exc.error_category == 'invalid_json':
        location = '' if exc.line is None else f'（第 {exc.line} 行，第 {exc.column} 列，字符 {exc.offset}）'
        return InvalidStructuredOutput(f'模型未返回可解析的 JSON{location}。', error_category='json_syntax_error',
                                       offset=exc.offset, line=exc.line, column=exc.column, request_id=request_id)
    if exc.error_category == 'incomplete':
        return InvalidStructuredOutput('未收到完整结构化结果。', error_category='incomplete', request_id=request_id)
    retryable = exc.retryable and not deadline_expired
    failure = RetryableProviderFailure if retryable else StructuredProviderFailure
    message = '结构化任务未完成，可重试。' if retryable else '结构化任务未完成。'
    return failure(message, error_category=exc.error_category, upstream_status=exc.upstream_status,
                   retry_after=exc.retry_after, request_id=request_id)


def collect_messages(messages, *, operation, name, schema, max_tokens, temperature,
                     repair=False, research_tools=(), executor=None, max_requests=1, array_key='items',
                     description='提交本次结构化结果', deadline=None, normalize_result=None, request_id=None,
                     model_override=None, check_active=None, text_result=None):
    output_array_key = array_key if schema.get('type') == 'array' else None
    if output_array_key is not None:
        schema = {'type': 'object', 'properties': {array_key: schema},
                  'required': [array_key], 'additionalProperties': False}
    tool = AIEngine._tool_def(name, description, schema)
    validator = Draft202012Validator(schema)
    research = {item['function']['name']: Draft202012Validator(item['function']['parameters']) for item in research_tools}
    if research.keys() - {'lookup_knowledge_point_definition', 'search_similar_questions'}:
        raise ValueError('审题只允许查询知识点和同类题。')
    messages = list(messages)
    execution = current_execution()
    if execution is not None:
        deadline = min(deadline, execution['deadline']) if deadline is not None else execution['deadline']
    task_id = execution['task_id'] if execution is not None else None
    request_id = resolve_request_id(request_id)

    def check_live():
        if execution is not None and execution['cancelled'].is_set():
            raise DshUnavailable('DSH 任务已结束。')
        check_teaching_task(task_id)
        if check_active is not None:
            check_active()

    def scope_expired():
        return deadline is not None and monotonic() >= deadline

    def check_scope():
        check_live()
        if scope_expired():
            raise StructuredProviderFailure('结构化任务超出执行时限。', error_category='attempt_deadline_exceeded',
                                            request_id=request_id)

    budget = 2 if repair else min(max_requests, 5)
    seen_ids = set()
    for attempt in range(budget):
        offered = [*research_tools, tool] if attempt < budget - 1 else [tool]
        if not _within_request_budget(messages, offered, operation, max_tokens):
            raise ValueError('结构化任务超出执行预算。')
        check_scope()
        with ExitStack() as breaker:
            accepted = False

            def defer_breaker(complete):
                breaker.callback(lambda: complete(accepted))

            try:
                try:
                    response = AIEngine.call_provider(messages, operation=operation, temperature=temperature,
                        tools=offered, tool_choice='auto' if research else 'required', max_tokens=max_tokens,
                        stream=True, deadline=deadline, check_active=check_live, max_retries=0, raise_on_error=True,
                        request_id=request_id, model_override=model_override, strict_schema=True,
                        on_provider_response=defer_breaker)
                except AICallError as exc:
                    raise _transport_error(exc, scope_expired(), request_id) from exc
                check_scope()
                message, content, calls = _tool_reply(response, offered, request_id,
                    allow_text=text_result is not None and not research)
                names = [call['function']['name'] for call in calls]
                if not calls or names == [name]:
                    parsed = text_result(content) if not calls else _decode_arguments(
                        calls[0]['function']['arguments'], request_id,
                        repair_invalid_apostrophes=operation == 'knowledge_builder_micro_lesson',
                    )
                    result = _validate_result(parsed, validator, normalize_result, output_array_key, request_id)
                    check_scope()
                    accepted = True
                    record_schema_event(operation, 'structured_output', True, metadata={'request_id': request_id})
                    return result
                if attempt == budget - 1 or not set(names) <= research.keys():
                    raise InvalidStructuredOutput(f'模型调用了 {names!r}，本轮需要 {name!r}。',
                                                  error_category='wrong_tool', request_id=request_id)
                inputs = []
                for call, tool_name in zip(calls, names):
                    call_id = call.get('id')
                    if not isinstance(call_id, str) or not call_id or call_id in seen_ids:
                        raise InvalidStructuredOutput('审题工具调用标识无效。', request_id=request_id)
                    seen_ids.add(call_id)
                    arguments = _decode_arguments(call['function']['arguments'], request_id)
                    inputs.append((call_id, tool_name, _validate_result(
                        arguments, research[tool_name], None, None, request_id,
                    )))
                accepted = True
                messages.append({**message, 'role': 'assistant', 'content': AIEngine._strip_dsml(content) or None,
                                 'tool_calls': calls})
                for call_id, tool_name, arguments in inputs:
                    check_scope()
                    content = executor(tool_name, arguments)
                    check_scope()
                    messages.append({'role': 'tool', 'tool_call_id': call_id, 'content': content})
            except InvalidStructuredOutput as exc:
                record_schema_event(operation, 'structured_output', False, exc.error_category,
                                    {'request_id': request_id, 'reason': str(exc)[:1024]})
                if repair and attempt == 0 and exc.error_category in {'json_syntax_error', 'duplicate_key'}:
                    continue
                raise
    raise InvalidStructuredOutput('未收到完整结构化结果，可重试。', error_category='incomplete', request_id=request_id)
