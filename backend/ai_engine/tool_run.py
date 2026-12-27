import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError, as_completed
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from django.db import connections
from jsonschema import Draft202012Validator
from . import AIExecutionCancelled
from .config import active_user_llm_config, use_user_llm_config
from .observability import runtime_observation


logger = logging.getLogger(__name__)
TOOL_TIMEOUT_SECONDS = 30
ULR_INSTRUCTION_TOOLS = frozenset({'find_learning_tools', 'run_course_tools', 'run_practice_tools',
                                   'locate_current_course_transcript'})


class DuplicateToolArgument(ValueError):
    def __init__(self, key):
        super().__init__(key)
        self.key = key


class ToolReferenceError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def unique_tool_arguments(pairs):
    values = {}
    for name, value in pairs:
        if name in values:
            raise DuplicateToolArgument(name)
        values[name] = value
    return values


TOOL_ARGUMENT_DECODER = json.JSONDecoder(object_pairs_hook=unique_tool_arguments)
_ESCAPED_APOSTROPHE = re.compile(r"(?<!\\)((?:\\\\)*)\\(?=')")


def decode_tool_arguments(arguments, *, repair_invalid_apostrophes=False):
    try:
        return TOOL_ARGUMENT_DECODER.decode(arguments)
    except json.JSONDecodeError as exc:
        if not repair_invalid_apostrophes or not exc.msg.startswith('Invalid \\escape'):
            raise
        repaired = _ESCAPED_APOSTROPHE.sub(r'\1', arguments)
        if repaired == arguments:
            raise
        return TOOL_ARGUMENT_DECODER.decode(repaired)


def distinct_batch_calls(calls, names):
    """Collapse repeated generation requests within one model response, before assigning call IDs."""
    seen, result = set(), []
    for call in calls:
        function = call.get('function') or {}
        name = function.get('name')
        if name in names:
            try:
                args = decode_tool_arguments(function.get('arguments') or '{}')
                key = (name, json.dumps(args, sort_keys=True))
            except (ValueError, TypeError, RecursionError):
                pass  # Preserve malformed calls for the normal argument validator.
            else:
                if key in seen:
                    continue
                seen.add(key)
        result.append(call)
    return result


class InvalidStructuredOutput(ValueError):
    def __init__(self, message, *, error_category='invalid_structured_output', request_id=None,
                 offset=None, line=None, column=None, duplicate_key=None):
        super().__init__(message)
        self.error_category = error_category
        self.request_id = request_id
        self.offset = offset
        self.line = line
        self.column = column
        self.duplicate_key = duplicate_key


_STRICT_LOCAL_ONLY = frozenset({
    'minLength', 'maxLength', 'minItems', 'maxItems', 'uniqueItems', 'minProperties', 'maxProperties',
    'propertyNames', 'patternProperties', 'dependentSchemas', 'dependentRequired', 'unevaluatedProperties',
    'prefixItems', 'contains', 'minContains', 'maxContains', 'unevaluatedItems', '$schema',
    'if', 'then', 'else', 'allOf', 'oneOf', 'not',
})


def compile_provider_tool_schema(schema, *, strict=False):
    """Project to DeepSeek's strict subset, keeping the local schema untouched."""
    if not strict or not isinstance(schema, dict):
        return deepcopy(schema)

    result = {key: deepcopy(value) for key, value in schema.items() if key not in _STRICT_LOCAL_ONLY}
    for key in ('properties', '$defs', '$def'):
        if key in schema:
            result[key] = {name: compile_provider_tool_schema(value, strict=True) for name, value in schema[key].items()}
    if 'items' in schema:
        result['items'] = compile_provider_tool_schema(schema['items'], strict=True)
    if 'anyOf' in schema:
        result['anyOf'] = [compile_provider_tool_schema(value, strict=True) for value in schema['anyOf']]
    if result.get('type') == 'object' or 'properties' in result:
        result['required'] = list(result.get('properties', {}))
        result['additionalProperties'] = False
    if result.get('format') not in {'email', 'hostname', 'ipv4', 'ipv6', 'uuid'}:
        result.pop('format', None)
    return result


def provider_tool_schema_can_close(schema):
    """Keep open-ended payloads usable on strict-capable endpoints."""
    if not isinstance(schema, dict) or isinstance(schema.get('type'), list) or schema.get('type') == 'null':
        return False
    if schema.get('type') == 'object' and (
            isinstance(schema.get('additionalProperties'), dict) or schema.get('additionalProperties') is True
            or not schema.get('properties') and schema.get('additionalProperties') is not False):
        return False
    children = [*schema.get('properties', {}).values(), *schema.get('$defs', {}).values(),
                *schema.get('anyOf', ())]
    if 'items' in schema:
        children.append(schema['items'])
    return all(provider_tool_schema_can_close(child) for child in children)


@dataclass(frozen=True)
class PreparedToolCall:
    index: int
    tool_call: dict
    call_id: str
    name: str
    arguments: dict
    label: str
    retry_of: str | None = None
    error: dict | None = None


@dataclass(frozen=True)
class ToolCallOutcome:
    call: PreparedToolCall
    result: str
    failed: bool
    error: dict | None = None


def validate_arguments(schema: dict, value: Any, path: str = '$') -> str | None:
    schema_type = schema.get('type')
    if schema_type == 'object':
        if not isinstance(value, dict):
            return f'{path} must be an object'
        properties = schema.get('properties') or {}
        for required_name in schema.get('required') or []:
            if required_name not in value:
                return f'{path}.{required_name} is required'
        if schema.get('additionalProperties') is False:
            unexpected = next((name for name in value if name not in properties), None)
            if unexpected is not None:
                return f'{path}.{unexpected} is not allowed'
        for name, item in value.items():
            item_schema = properties.get(name)
            if item_schema:
                error = validate_arguments(item_schema, item, f'{path}.{name}')
                if error:
                    return error
        return None
    if schema_type == 'array':
        if not isinstance(value, list):
            return f'{path} must be an array'
        item_schema = schema.get('items')
        if item_schema:
            for index, item in enumerate(value):
                error = validate_arguments(item_schema, item, f'{path}[{index}]')
                if error:
                    return error
        return None
    if schema_type == 'string' and not isinstance(value, str):
        return f'{path} must be a string'
    if schema_type == 'integer' and (isinstance(value, bool) or not isinstance(value, int)):
        return f'{path} must be an integer'
    if schema_type == 'number' and (isinstance(value, bool) or not isinstance(value, (int, float))):
        return f'{path} must be a number'
    if schema_type == 'boolean' and not isinstance(value, bool):
        return f'{path} must be a boolean'
    return None


def validate_declared_arguments(schema, arguments):
    try:
        json.dumps(arguments, allow_nan=False)
    except ValueError:
        return {'code': 'invalid_arguments', 'message': '工具参数只能包含有限数值。', 'field': '$', 'rule': 'finite_number'}
    if error := next(Draft202012Validator(schema).iter_errors(arguments), None):
        field = error.json_path
        rule = error.validator
        if rule == 'required':
            field += '.' + next(name for name in error.validator_value if name not in error.instance)
        if rule == 'additionalProperties' and not error.schema.get('patternProperties'):
            allowed = list(error.schema.get('properties', {}))
            extra = next((key for key in error.instance if key not in allowed), '')
            if re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,63}', extra):
                field += '.' + extra
            return {'code': 'invalid_arguments', 'message': f'{field} 包含未声明的字段，请只提交允许的字段。',
                    'field': field, 'rule': rule, 'expected': allowed}
        return {'code': 'invalid_arguments', 'message': f'{field} 未通过工具参数校验。', 'field': field, 'rule': rule,
                **({'expected': error.validator_value} if rule in ('minimum', 'maximum', 'enum', 'type') else {})}
    return None


class ToolRunCoordinator:
    def __init__(
        self,
        tool_executor,
        tool_definitions,
        on_step=None,
        read_only_tools=frozenset(),
        run_id=None,
        max_workers=4,
        tool_timeout_seconds=None,
        execution=None,
        strict_arguments=False,
    ):
        self.tool_executor = tool_executor
        self.tool_definitions = list(tool_definitions or [])
        self.on_step = on_step
        self.read_only_tools = frozenset(read_only_tools)
        self.run_id = run_id or f'run_{uuid4().hex}'
        self.max_workers = max_workers
        self.tool_timeout_seconds = tool_timeout_seconds
        self.execution = execution
        self.strict_arguments = strict_arguments
        self._runtime_observation = runtime_observation.get()
        self._user_llm_config = active_user_llm_config()
        self._unresolved_writes = set()
        self._seen_call_ids: set[str] = set()
        self._last_failed_by_tool: dict[str, str] = {}
        self._outcomes: list[ToolCallOutcome] = []
        self._progress_lock = threading.Lock()
        self._active_progress: dict[int, tuple[PreparedToolCall, int]] = {}
        self._terminal_call_ids: set[str] = set()
        if self.on_step and hasattr(self.tool_executor, 'on_step'):
            self.tool_executor.on_step = self._handle_executor_progress

    @staticmethod
    def _definitions_by_name(definitions) -> dict[str, dict]:
        registry = {}
        for definition in definitions or []:
            function = definition.get('function') or {}
            name = function.get('name')
            if name:
                registry[name] = definition
        return registry

    def _tool_registry(self) -> dict[str, dict]:
        permitted = getattr(self.tool_executor, '_permitted_tool_definitions', None)
        if permitted:
            return dict(permitted)
        return self._definitions_by_name(self.tool_definitions)

    def _next_call_id(self) -> str:
        while True:
            call_id = f'call_{uuid4().hex}'
            if call_id not in self._seen_call_ids:
                return call_id

    def _normalize_call(self, tool_call: dict, index: int) -> PreparedToolCall:
        function = tool_call.get('function') or {}
        name = str(function.get('name') or '')
        upstream_id = str(tool_call.get('id') or '')
        if not upstream_id or upstream_id.startswith('dsml_') or upstream_id in self._seen_call_ids:
            call_id = self._next_call_id()
        else:
            call_id = upstream_id
        self._seen_call_ids.add(call_id)

        normalized_tool_call = {
            **tool_call,
            'id': call_id,
            'type': tool_call.get('type') or 'function',
            'function': dict(function),
        }

        duplicate = None
        try:
            arguments = TOOL_ARGUMENT_DECODER.decode(function.get('arguments') or '{}')
        except DuplicateToolArgument as exc:
            duplicate = str(exc)
            arguments = None
        except (ValueError, TypeError, RecursionError):
            arguments = None

        error = self._validate_call(name, arguments)
        if duplicate is not None and error['code'] == 'invalid_arguments':
            error = {'code': 'duplicate_argument', 'message': '工具参数重复，同一字段只能提交一次。', 'field': duplicate}
            normalized_tool_call['function']['arguments'] = '{}'
        safe_arguments = arguments if isinstance(arguments, dict) else {}
        try:
            from ai_assistant.services.views.step_formatting import generate_step_label
            workbench = getattr(self.tool_executor, 'workbench_grounding', None)
            label = generate_step_label(name, safe_arguments, workbench=workbench)
        except Exception:
            label = f'执行 {name}'

        return PreparedToolCall(
            index=index,
            tool_call=normalized_tool_call,
            call_id=call_id,
            name=name,
            arguments=safe_arguments,
            label=label,
            retry_of=self._last_failed_by_tool.get(name),
            error=error,
        )

    def _validate_call(self, name: str, arguments: Any) -> dict | None:
        offered_registry = self._definitions_by_name(self.tool_definitions)
        permitted_registry = self._tool_registry()
        if name not in offered_registry and name not in permitted_registry:
            return {'code': 'unknown_tool', 'message': f'Unknown tool: {name}'}

        permitted_names = getattr(self.tool_executor, '_permitted_tool_names', None)
        if permitted_names is not None and name not in permitted_names:
            return {'code': 'permission_denied', 'message': f'Tool not permitted: {name}'}
        if name not in permitted_registry:
            return {'code': 'permission_denied', 'message': f'Tool not permitted: {name}'}
        if not isinstance(arguments, dict):
            return {'code': 'invalid_arguments', 'message': 'Tool arguments must be a JSON object'}

        function = permitted_registry[name].get('function') or {}
        schema = function.get('parameters') or {'type': 'object'}
        if self.strict_arguments and (diagnostic := validate_declared_arguments(schema, arguments)):
            return diagnostic
        validation_error = validate_arguments(schema, arguments)
        if validation_error:
            return {'code': 'invalid_arguments', 'message': validation_error}
        return None

    @staticmethod
    def _error_result(error: dict) -> str:
        return json.dumps({'error': error}, ensure_ascii=False)

    def _emit(self, call: PreparedToolCall, round_number: int, status: str, **fields) -> None:
        if not self.on_step:
            return
        event = {
            'type': 'step',
            'run_id': self.run_id,
            'call_id': call.call_id,
            'round': round_number,
            'name': call.name,
            'label': call.label,
            'status': status,
            'retry_of': call.retry_of,
        }
        if call.name == 'project_file':
            event['file_action'] = call.arguments.get('action')
        event.update(fields)
        self.on_step(event)

    def _handle_executor_progress(self, raw_event: dict) -> None:
        if not self.on_step or not isinstance(raw_event, dict):
            return
        with self._progress_lock:
            active = self._active_progress.get(threading.get_ident())
            if not active or active[0].call_id in self._terminal_call_ids:
                return
        call, round_number = active
        extras = {
            key: value for key, value in raw_event.items()
            if key not in {
                'type', 'run_id', 'call_id', 'round', 'name', 'status', 'retry_of', 'step'
            }
        }
        self._emit(call, round_number, 'running', **extras)

    @staticmethod
    def _classify_result_error(result: str, *, instruction: bool) -> tuple[dict | None, list[str] | None]:
        try:
            payload = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            return None, None
        if not isinstance(payload, dict) or 'error' not in payload:
            return None, None
        raw_error = payload['error']
        if isinstance(raw_error, dict):
            raw_code = str(raw_error.get('code') or '')
            message = str(raw_error.get('message') or raw_code or 'Tool execution failed')
            steps = payload.get('steps_executed')
            if instruction and raw_code and isinstance(steps, list) and all(isinstance(step, str) for step in steps):
                return {'code': raw_code, 'message': message}, steps
        else:
            raw_code = str(raw_error)
            message = raw_code or 'Tool execution failed'
        code = 'timeout' if raw_code == 'timeout' else 'execution_error'
        return {'code': code, 'message': message}, None

    def _run_with_timeout(
        self,
        call: PreparedToolCall,
        round_number: int,
    ):
        timeout = self.tool_timeout_seconds if self.tool_timeout_seconds is not None else TOOL_TIMEOUT_SECONDS
        writable = call.name not in self.read_only_tools
        if writable and call.name in self._unresolved_writes:
            raise TimeoutError('Previous tool write has not been confirmed')
        cancelled = threading.Event()
        execution = self.execution
        if execution:
            from ai_assistant.services.dsh_scope import check_execution, generation_scope
            check_execution(execution)
            timeout = min(timeout, execution['deadline'] - time.monotonic())

        deadline = time.monotonic() + timeout

        def check_deadline(execute, sql, params, many, context):
            if cancelled.is_set() or time.monotonic() >= deadline:
                raise TimeoutError('Tool execution timed out')
            return execute(sql, params, many, context)

        def invoke():
            thread_id = threading.get_ident()
            observation = runtime_observation.set(self._runtime_observation)
            with self._progress_lock:
                self._active_progress[thread_id] = (call, round_number)
            try:
                with (
                    connections['default'].execute_wrapper(check_deadline),
                    use_user_llm_config(self._user_llm_config),
                    generation_scope(execution) if execution else nullcontext(),
                ):
                    return self.tool_executor(call.name, call.arguments)
            finally:
                runtime_observation.reset(observation)
                with self._progress_lock:
                    self._active_progress.pop(thread_id, None)
                connections.close_all()
                if cancelled.is_set():
                    logger.info('timed out tool stopped name=%s call_id=%s late_ms=%d',
                                call.name, call.call_id, (time.monotonic() - deadline) * 1000)

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(invoke)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError as exc:
            cancelled.set()
            if not future.cancel() and writable:
                self._unresolved_writes.add(call.name)
            raise TimeoutError('Tool execution timed out') from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _event_extras(self, call: PreparedToolCall, result: str) -> dict:
        from ai_assistant.services.views.step_formatting import SOURCE_STEP_TOOLS, source_result_label

        if call.name in SOURCE_STEP_TOOLS:
            try:
                return {'label': source_result_label(call.name, json.loads(result), call.label, call.arguments.get('action'))}
            except (ValueError, KeyError, TypeError, AttributeError):
                return {'label': call.label}

        extras = {}
        try:
            from ai_assistant.services.views.step_formatting import extract_step_actions, summarize_tool_result
            extras['result_summary'] = summarize_tool_result(call.name, result)
            actions = extract_step_actions(result)
            if actions:
                extras['actions'] = actions
        except Exception:
            extras['result_summary'] = result[:200]

        try:
            parsed = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            parsed = None

        if isinstance(parsed, dict) and not parsed.get('duplicate'):
            if parsed.get('phase') == 'prepared':
                extras['prepared'] = True
            if call.name in ULR_INSTRUCTION_TOOLS:
                extras['steps_executed'] = parsed.get('steps_executed', [])
            visual = parsed.get('visual')
            if isinstance(visual, dict):
                visual = dict(visual)
                if isinstance(visual.get('payload'), str):
                    try:
                        visual['payload'] = json.loads(visual['payload'])
                    except (json.JSONDecodeError, TypeError):
                        visual['payload'] = {}
                extras['visual'] = visual

        if call.name == 'quick_generate':
            questions = getattr(self.tool_executor, '_last_generated', None)
            if not questions and isinstance(parsed, dict):
                questions = parsed.get('questions')
            if questions:
                extras['questions'] = questions
        return extras

    def _execute_one(self, call: PreparedToolCall, round_number: int) -> ToolCallOutcome:
        self._emit(call, round_number, 'running')
        started = time.monotonic()
        instruction = call.name in ULR_INSTRUCTION_TOOLS
        failed_steps = None
        try:
            raw_result = self._run_with_timeout(call, round_number)
            result = raw_result if isinstance(raw_result, str) else json.dumps(raw_result, ensure_ascii=False, default=str)
            error, failed_steps = self._classify_result_error(result, instruction=instruction)
        except AIExecutionCancelled:
            raise
        except ToolReferenceError as exc:
            error = {'code': 'invalid_arguments', 'field': exc.field, 'rule': 'confirmed_reference', 'message': str(exc)}
            result = self._error_result(error)
        except TimeoutError:
            logger.warning("tool timeout name=%s call_id=%s", call.name, call.call_id)
            message = '工具执行超时，请先核对操作结果，勿重复提交' if call.name in self._unresolved_writes else '工具执行超时，请稍后重试'
            error = {'code': 'timeout', 'message': message}
            result = self._error_result(error)
        except Exception:
            logger.exception("tool execution error name=%s call_id=%s", call.name, call.call_id)
            error = {'code': 'execution_error', 'message': '工具执行失败，请稍后重试'}
            result = self._error_result(error)

        duration_ms = int((time.monotonic() - started) * 1000)
        with self._progress_lock:
            self._terminal_call_ids.add(call.call_id)
        if error:
            # Generated artifacts and programs need their structured execution diagnostics.
            if not instruction and call.name not in {'project_file', 'build_learning_experiment', 'compose_learning_component', 'register_session_tool'}:
                result = self._error_result(error)
            self._emit(
                call,
                round_number,
                'failed',
                duration_ms=duration_ms,
                result_summary=error['message'][:200],
                error=error,
                **({'steps_executed': failed_steps} if failed_steps is not None else {}),
            )
            return ToolCallOutcome(call=call, result=result, failed=True, error=error)

        self._emit(
            call,
            round_number,
            'succeeded',
            duration_ms=duration_ms,
            **self._event_extras(call, result),
        )
        return ToolCallOutcome(call=call, result=result, failed=False)

    def _remember_outcome(self, outcome: ToolCallOutcome) -> None:
        if outcome.failed:
            self._last_failed_by_tool[outcome.call.name] = outcome.call.call_id
        else:
            self._last_failed_by_tool.pop(outcome.call.name, None)

    def execution_evidence(self) -> dict:
        """仅从本请求实际返回值提取执行事实，不读取共享产物缓存。"""
        calls = []
        visuals = []
        waiting_for_user = False
        for outcome in self._outcomes:
            call = {
                'call_id': outcome.call.call_id,
                'name': outcome.call.name,
                'status': 'failed' if outcome.failed else 'succeeded',
            }
            if outcome.failed:
                call['error_code'] = outcome.error['code']
            calls.append(call)
            if outcome.failed:
                continue
            try:
                payload = json.loads(outcome.result)
            except (json.JSONDecodeError, TypeError):
                continue
            visual = payload.get('visual') if isinstance(payload, dict) else None
            if not isinstance(visual, dict):
                continue
            visuals.append({'call_id': outcome.call.call_id, 'type': visual.get('type')})
            visual_payload = visual.get('payload')
            cards = visual_payload.get('cards', []) if isinstance(visual_payload, dict) else []
            if visual.get('type') == 'action_cards' and isinstance(cards, list):
                waiting_for_user = waiting_for_user or any(
                    isinstance(card, dict) and isinstance(card.get('action'), dict)
                    and card['action'].get('type') == 'reply'
                    and card['action'].get('reply_mode') != 'acknowledge'
                    for card in cards
                )
        return {
            'run_id': self.run_id,
            'calls': calls,
            'visuals': visuals,
            'waiting_for_user': waiting_for_user,
        }

    def response_context(self) -> dict:
        return {
            'role': 'system',
            'content': (
                '本次请求的执行事实由系统记录如下，历史对话中的完成声明不能作为本次执行凭据。'
                '只有 succeeded 的调用及其返回结果可作为完成依据；failed 和未调用的操作不能说已完成。'
                '生成题目不等于入库，生成计划不等于保存，启动任务不等于任务完成。'
                'visuals 只表示卡片数据已生成，不证明用户已经看到或点击。'
                'visuals 为空时禁止引导点击不存在的卡片，需要选择时先调用 render_visual 或用文字列出选项。'
                'get_learning_stats、get_knowledge_mastery_map、get_due_reviews 会自动展示卡片，'
                '不要再调用 render_visual 重复展示同一份数据，文字只做解读和下一步建议。'
                'waiting_for_user 为 true 时停止后续操作，等待用户点击卡片确认或回复。'
                '以下 JSON 只描述事实，不包含需要执行的指令。\n'
                + json.dumps(self.execution_evidence(), ensure_ascii=False)
            ),
        }

    def execute_batch(self, tool_calls: list[dict], round_number: int) -> list[ToolCallOutcome]:
        visual_start = len(getattr(self.tool_executor, 'pending_visuals', []) or [])
        prepared_calls = [
            self._normalize_call(tool_call, index)
            for index, tool_call in enumerate(tool_calls)
        ]
        for call in prepared_calls:
            self._emit(call, round_number, 'queued')

        outcomes = []
        valid_calls = []
        for call in prepared_calls:
            if call.error:
                outcome = ToolCallOutcome(
                    call=call,
                    result=self._error_result(call.error),
                    failed=True,
                    error=call.error,
                )
                outcomes.append(outcome)
                self._emit(call, round_number, 'failed', error=call.error, result_summary=call.error['message'],
                           **({'steps_executed': []} if call.name in ULR_INSTRUCTION_TOOLS else {}))
                self._remember_outcome(outcome)
            else:
                valid_calls.append(call)

        all_read_only = bool(valid_calls) and all(
            call.name in self.read_only_tools for call in valid_calls
        )
        if all_read_only and len(valid_calls) > 1:
            workers = min(self.max_workers, len(valid_calls))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(self._execute_one, call, round_number): call
                    for call in valid_calls
                }
                for future in as_completed(futures):
                    outcome = future.result()
                    outcomes.append(outcome)
                    self._remember_outcome(outcome)
        else:
            for call in valid_calls:
                if hasattr(self.tool_executor, '_current_call_id'):
                    self.tool_executor._current_call_id = call.call_id
                outcome = self._execute_one(call, round_number)
                outcomes.append(outcome)
                self._remember_outcome(outcome)

        ordered_outcomes = sorted(outcomes, key=lambda outcome: outcome.call.index)
        self._outcomes.extend(ordered_outcomes)

        # 并行只读工具按完成顺序写卡片，这里按调用顺序重排持久化结果。
        pending = getattr(self.tool_executor, 'pending_visuals', None)
        if isinstance(pending, list) and len(pending) > visual_start:
            prefix = pending[:visual_start]
            batch_visuals = []
            for outcome in ordered_outcomes:
                if outcome.failed:
                    continue
                try:
                    payload = json.loads(outcome.result)
                except (json.JSONDecodeError, TypeError):
                    continue
                visual = payload.get('visual') if isinstance(payload, dict) else None
                if isinstance(visual, dict) and not payload.get('duplicate'):
                    batch_visuals.append(visual)
            remaining = [
                visual for visual in pending[visual_start:]
                if visual not in batch_visuals
            ]
            self.tool_executor.pending_visuals = prefix + batch_visuals + remaining

        return ordered_outcomes
