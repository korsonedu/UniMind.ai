import json
import re
import ssl
import logging
import time
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from email.utils import parsedate_to_datetime
from functools import wraps
from hashlib import sha256
from math import isfinite
from urllib.parse import urlsplit, urlunsplit

import requests
from billiard.exceptions import SoftTimeLimitExceeded
from urllib3.exceptions import ProtocolError, ReadTimeoutError
from urllib3.response import HTTPResponse
from django.conf import settings
from . import AIExecutionCancelled
from .config import (
    API_KEY_COOLDOWNS, XIAOYU_ARTIFACT_GENERATE, active_user_llm_config, effective_llm_config,
    get_model_for_task, get_timeout_policy, get_vision_model_for_task, mark_api_key_unavailable,
    messages_contain_images, normalize_reasoning_effort, ordered_api_keys, strict_tool_schema_enabled,
    timeout_tier, use_user_llm_config,
)
from .external_provider import (
    CodexExecutionError, local_codex_attempt_headers, post_external_completion, run_codex_execution,
)
from .observability import (
    MODEL_TIMEOUT_CATEGORIES, capturing_provider_attempts, log_ai_operation, model_token_counts, record_ai_operation,
    resolve_request_id, runtime_observation,
)
from .transport import (
    MAX_PROVIDER_RETRY_WAIT_SECONDS, CancellableHTTPAdapter, ProviderAttempt, ProviderInactive,
    ProviderTimeout, current_provider_scope, request_timeout_category,
)
from .tool_policy import READ_ONLY_TOOLS
from .tool_run import (
    InvalidStructuredOutput, TOOL_ARGUMENT_DECODER, compile_provider_tool_schema, provider_tool_schema_can_close,
)


logger = logging.getLogger(__name__)
_JSON_ESCAPE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|(["\\/]))')


def _reject_credential_echo(value, credential):
    if isinstance(value, str):
        # OpenAI-compatible tool arguments can embed a second JSON document.
        decoded = _JSON_ESCAPE.sub(
            lambda match: chr(int(match[1], 16)) if match[1] else match[2], value,
        ) if '\\' in value else value
        if credential in value or credential in decoded:
            raise ValueError('External model returned its request credential')
    elif isinstance(value, dict):
        for key, item in value.items():
            _reject_credential_echo(key, credential)
            _reject_credential_echo(item, credential)
    elif isinstance(value, list):
        for item in value:
            _reject_credential_echo(item, credential)


def _mark_codex_result_progress(payload, attempt):
    message = (payload.get('choices') or [{}])[0].get('message') or {}
    if (message.get('content') or '').strip():
        attempt.mark('first_content_at')
        attempt.mark('last_valid_delta_at')
    if any(_tool_function(call).get('arguments', '').strip() for call in message.get('tool_calls') or ()):
        attempt.mark('first_tool_delta_at')
        attempt.mark('last_valid_delta_at')


def _create_deepseek_session() -> requests.Session:
    """创建强制 TLS 1.2 的 session。"""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    adapter = CancellableHTTPAdapter(pool_connections=30, pool_maxsize=100)
    session = requests.Session()
    session.mount('http://', CancellableHTTPAdapter(pool_connections=30, pool_maxsize=100))
    session.mount('https://', adapter)
    # 覆盖 adapter 的 SSL context
    adapter.poolmanager.connection_pool_kw['ssl_context'] = ctx
    return session


_session = _create_deepseek_session()


def _scope_tool_agent(method):
    @wraps(method)
    def run(*args, **kwargs):
        from ai_assistant.services.ulr_config import standalone_ulr
        if standalone_ulr():
            from ai_assistant.services.dsh_scope import generation_scope
            with generation_scope():
                return method(*args, **kwargs)
        return method(*args, **kwargs)

    return run


class AICallError(Exception):
    """AI 调用失败时的显式异常，供视图层返回更准确状态码。"""

    def __init__(
        self,
        message: str,
        status_code: int = 502,
        retryable: bool = False,
        error_category: str = "unknown",
        upstream_status: int = 0,
        retry_after: float | None = None,
        request_id: str | None = None,
        offset: int | None = None,
        line: int | None = None,
        column: int | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.error_category = str(error_category or "unknown")
        self.upstream_status = int(upstream_status or 0)
        self.retry_after = retry_after
        self.request_id = request_id
        self.offset = offset
        self.line = line
        self.column = column


def _retry_after(value):
    if value is None:
        return None
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            seconds = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0, seconds) if isfinite(seconds) else None


def _retryable_status(status):
    return status in {408, 409, 425, 429} or status >= 500


def _stream_error(error):
    code = error.get('code') if isinstance(error, dict) else None
    if isinstance(code, str) and code in MODEL_TIMEOUT_CATEGORIES:
        return ProviderTimeout(code)
    if code in {'invalid_json', 'incomplete'}:
        return AICallError('生成结果未完整返回。', error_category=code)
    status = error.get('status') if isinstance(error, dict) else None
    if type(status) is int and 400 <= status <= 599:
        category = 'rate_limit' if status == 429 else 'upstream_5xx' if status >= 500 else 'upstream_4xx'
        return AICallError('AI 服务暂时不可用，请稍后重试。', status_code=503,
            retryable=_retryable_status(status), error_category=category, upstream_status=status,
            retry_after=_retry_after(error.get('retry_after')))
    return AICallError('AI 服务中断了响应。', error_category='upstream_stream_error')


def _tool_function(call, *, delta=False):
    function = call.get('function') if isinstance(call, dict) else None
    if not isinstance(function, dict) or any(
            field in function and not isinstance(function[field], str) and not (delta and function[field] is None)
            for field in ('name', 'arguments')):
        raise InvalidStructuredOutput('模型返回了格式无效的工具调用。', error_category='incomplete')
    return function


class _StrictToolSchemaRejected(Exception):
    pass


def _strict_rejection(response):
    if isinstance(response, requests.Response):
        detail = next(response.iter_content(chunk_size=8192), b'').decode(errors='replace')
    else:
        detail = str(getattr(response, 'text', ''))
    return any(marker in detail.lower() for marker in ('strict', 'schema', 'beta'))


def _strict_tool_request(config, body):
    tools = body.get('tools') or []
    if (not tools or config.get('credential_source') == 'local_codex' or not all(
            tool.get('type') == 'function' and provider_tool_schema_can_close(tool['function']['parameters'])
            for tool in tools)):
        return None
    url = urlsplit(config['base_url'])
    if url.hostname == 'api.deepseek.com' and url.path in {'/chat/completions', '/v1/chat/completions'}:
        config = {**config, 'base_url': urlunsplit(url._replace(path='/beta/chat/completions'))}
    return config, {**body, 'tools': [
        {**tool, 'function': {**tool['function'], 'strict': True,
         'parameters': compile_provider_tool_schema(tool['function']['parameters'], strict=True)}}
        for tool in tools
    ]}


_LINE_END = re.compile(rb'\r\n|\r|\n')


def _response_lines(response):
    raw = getattr(response, 'raw', None)
    if not isinstance(raw, HTTPResponse):
        yield from response.iter_lines(chunk_size=1)
        return
    # read1 returns available bytes without waiting for an entire buffer to fill.
    pending = b''
    while chunk := raw.read1(8192, decode_content=True):
        pending += chunk
        last = 0
        end = len(pending) - int(pending.endswith(b'\r'))
        for match in _LINE_END.finditer(pending, 0, end):
            yield pending[last:match.start()]
            last = match.end()
        pending = pending[last:]
    if pending:
        yield pending.removesuffix(b'\r')


def _provider_events(response, check, mark):
    event = ''
    pending = []
    for line in _response_lines(response):
        check()
        if isinstance(line, str):
            line = line.encode()
        if not line:
            if pending:
                yield event, json.loads(b'\n'.join(pending))
            event, pending = '', []
            continue
        if line.startswith(b':') or line.strip().lower() == b'ping':
            mark('first_keepalive_at')
            continue
        field, _, data = line.partition(b':')
        data = data.removeprefix(b' ')
        if field == b'event':
            event = data.decode().strip()
            if event == 'ping':
                mark('first_keepalive_at')
            continue
        if field != b'data' or event == 'ping':
            continue
        if data.strip().lower() == b'ping':
            mark('first_keepalive_at')
            continue
        if data.strip() == b'[DONE]':
            if pending:
                yield event, json.loads(b'\n'.join(pending))
            yield event, '[DONE]'
            return
        pending.append(data)
        try:
            # OpenAI-compatible providers can also send a frame on a single data line.
            packet = json.loads(b'\n'.join(pending))
        except json.JSONDecodeError:
            continue
        pending.clear()
        yield event, packet
    if pending:
        yield event, json.loads(b'\n'.join(pending))


class AIEngine:
    """底层的 AI 引擎服务类，负责通用的 AI 模型调用逻辑"""

    # DeepSeek DSML 工具调用标记正则
    # 匹配完整块 <龘xxx>...</龘xxx> 或自闭合 <龘xxx/>
    _DSML_RE_1 = re.compile(r'<龘.*?(?:</龘\w+>|/>)', re.DOTALL)
    # 匹配 <｜｜DSML｜｜xxx>...</｜｜DSML｜｜xxx>
    _DSML_RE_2 = re.compile(r'<｜｜DSML｜｜\w+.*?(?:</｜｜DSML｜｜\w+>)', re.DOTALL)
    # 兼容模型将工具调用输出为通用 XML，以及 Markdown 转义后的 \<tag> 形式。
    _FUNCTION_CALLS_RE = re.compile(
        r'\\?<(function_calls|invoke)\b[^>]*>.*?\\?</\1\s*>',
        re.DOTALL | re.IGNORECASE,
    )

    _READ_ONLY_TOOLS = READ_ONLY_TOOLS

    @staticmethod
    def _strip_dsml(text: str, withhold_partial_marker: bool = False) -> str:
        """剥离 DeepSeek DSML 工具调用标记，返回干净的用户可见文本。"""
        if not text:
            return text
        # 循环剥离直到无变化
        prev = None
        while prev != text:
            prev = text
            text = AIEngine._DSML_RE_1.sub('', text)
            text = AIEngine._DSML_RE_2.sub('', text)
            text = AIEngine._FUNCTION_CALLS_RE.sub('', text)
        # 剥离残留的孤立闭合标签
        text = re.sub(r'</龘\w+>', '', text)
        text = re.sub(r'</｜｜DSML｜｜\w+>', '', text)
        text = re.sub(r'\\?</?function_calls\b[^>]*>', '', text, flags=re.IGNORECASE)
        # 流式截断场景：丢弃未闭合标签之后的全部内容
        markers = ['<龘', '<｜｜DSML｜｜', '<function_calls', '\\<function_calls', '<invoke', '\\<invoke']
        for marker in markers:
            idx = text.find(marker)
            if idx >= 0:
                text = text[:idx]
        if withhold_partial_marker:
            # SSE 可能在标记名中间分片；暂留与工具标记前缀匹配的末尾。
            for idx in range(len(text) - 1, -1, -1):
                suffix = text[idx:]
                if any(marker.startswith(suffix) for marker in markers):
                    text = text[:idx]
                    break
        return text.strip()

    @staticmethod
    def _has_open_dsml(text: str) -> bool:
        """检查文本中是否存在未闭合的 DSML 标记块。"""
        import re as _re
        _, marker, tail = text.rpartition('<')
        tail = tail.strip().lower()
        if marker and '>' not in tail and (tail.startswith(('龘', '｜｜dsml', 'function_calls', 'invoke'))
                or tail.startswith('function_') and 'function_calls'.startswith(tail)):
            return True
        # 格式1: <龘>
        if '<龘' in text:
            opens = len(_re.findall(r'<龘\w+\b[^<>]*(?<!/)>', text))
            closes = len(_re.findall(r'</龘\w+>', text))
            if opens > closes:
                return True
        # 格式2: <｜｜DSML｜｜>
        if '<｜｜DSML｜｜' in text:
            opens = len(_re.findall(r'<｜｜DSML｜｜\w+', text))
            closes = len(_re.findall(r'</｜｜DSML｜｜\w+>', text))
            if opens > closes:
                return True
        # Match the nesting too. A closed wrapper can still contain an unfinished invocation.
        if _re.search(r'<(?:function_calls|invoke)\b', text, flags=_re.IGNORECASE):
            pending = []
            for closing, name, attributes in _re.findall(
                    r'<(/?)(function_calls|invoke|parameter)\b([^<>]*)>', text, flags=_re.IGNORECASE):
                name = name.lower()
                if closing:
                    if not pending or pending.pop() != name:
                        return True
                elif not attributes.endswith('/'):
                    pending.append(name)
            return bool(pending)
        return False

    @staticmethod
    def _parse_dsml_tool_calls(text: str):
        """从含有 DSML 标记的文本中提取工具调用列表（OpenAI 兼容格式）。

        支持三种文本工具调用格式：
        1. <龘invoke name="..."> <龘parameter name="..." string="true|false">VALUE</龘parameter> </龘invoke>
        2. <｜｜DSML｜｜invoke name="..."> <｜｜DSML｜｜parameter name="...">VALUE</｜｜DSML｜｜parameter> </｜｜DSML｜｜invoke>
        3. <function_calls> <invoke name="..."> <parameter name="...">VALUE</parameter> </invoke> </function_calls>
        """
        import re as _re
        tool_calls = []

        patterns = [
            # 格式1: <龘invoke> 带 string="true|false" 属性
            (
                _re.compile(r'<龘invoke\s+name="([^"]+)">(.*?)</龘invoke>', _re.DOTALL),
                _re.compile(r'<龘parameter\s+name="([^"]+)"\s+string="([^"]+)">(.*?)</龘parameter>', _re.DOTALL),
                True,  # has_string_attr
            ),
            # 格式2: <｜｜DSML｜｜invoke> 无 string 属性
            (
                _re.compile(r'<｜｜DSML｜｜invoke\s+name="([^"]+)">(.*?)</｜｜DSML｜｜invoke>', _re.DOTALL),
                _re.compile(r'<｜｜DSML｜｜parameter\s+name="([^"]+)"[^>]*>(.*?)</｜｜DSML｜｜parameter>', _re.DOTALL),
                False,
            ),
            # 格式3: 通用 XML，标记前可带 Markdown 转义反斜杠
            (
                _re.compile(r'\\?<invoke\s+name="([^"]+)"[^>]*>(.*?)\\?</invoke\s*>', _re.DOTALL | _re.IGNORECASE),
                _re.compile(r'\\?<parameter\s+name="([^"]+)"[^>]*>(.*?)\\?</parameter\s*>', _re.DOTALL | _re.IGNORECASE),
                False,
            ),
        ]

        for invoke_pattern, param_pattern, has_string_attr in patterns:
            for invoke_match in invoke_pattern.finditer(text):
                func_name = invoke_match.group(1)
                invoke_body = invoke_match.group(2)
                args = []
                for p in param_pattern.finditer(invoke_body):
                    pname, value = p.group(1), p.groups()[-1].strip()
                    if has_string_attr and p.group(2) == 'true':
                        value = json.dumps(value, ensure_ascii=False)
                    else:
                        try:
                            json.loads(value)
                        except ValueError:
                            value = json.dumps(value, ensure_ascii=False)
                    # Preserve repeated fields until the shared argument decoder can reject them.
                    args.append(f'{json.dumps(pname, ensure_ascii=False)}:{value}')

                tool_calls.append({
                    "id": f"dsml_{len(tool_calls)}_{func_name}",
                    "type": "function",
                    "function": {
                        "name": func_name,
                        "arguments": '{' + ','.join(args) + '}',
                    },
                })

        return tool_calls

    @staticmethod
    def _enable_thinking(body, thinking):
        body["thinking"] = {"type": "enabled"}
        effort = normalize_reasoning_effort(thinking)
        if effort is not None:
            body["reasoning_effort"] = effort

    @staticmethod
    def _build_body(config, messages, temperature, max_tokens, tools, tool_choice, stream=False, _preserve_tool_choice=False, _response_format=None):
        """构建 LLM 请求体。处理 DeepSeek thinking mode 对 tool_choice 的限制。"""
        local_codex = config.get('credential_source') == 'local_codex'
        body = {
            "model": config['model'],
            "messages": messages,
            "temperature": temperature,
            config.get('output_token_field', 'max_completion_tokens'): max_tokens,
        }
        if _response_format:
            body["response_format"] = _response_format
        if stream:
            body["stream"] = True
        if tools is not None:
            body["tools"] = tools
        thinking = None if local_codex else config.get('thinking')
        if thinking:
            AIEngine._enable_thinking(body, thinking)
            # DeepSeek thinking mode 不支持 tool_choice="required"（只接受 auto/none），
            # 开启 thinking 时自动降级为 auto，避免结构化调用报 400。
            if tool_choice == "required":
                tool_choice = "auto"
        elif not local_codex:
            # 显式设 disabled，防止 DeepSeek 默认启用 thinking，
            # 导致 reasoning_content 进入消息历史后与后续请求不一致
            body["thinking"] = {"type": "disabled"}
        # DeepSeek API 完整支持 tool_choice="required"（2025.06 文档确认）。
        # 思考模式下 reasoning_content 必须完整回传，我们的代码已在
        # call_ai_with_tools / call_ai_with_streaming_tools 中正确处理。
        # _preserve_tool_choice 保留用于 structured_output 的特殊场景。
        #
        # 防御：thinking=disabled 时，剥离消息历史中残留的 reasoning_content，
        # 防止 DeepSeek API 因 thinking 状态与消息内容不一致而报 400
        if not thinking:
            body["messages"] = [
                {k: v for k, v in m.items() if k != "reasoning_content"}
                for m in messages
            ]
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
        return body

    @classmethod
    def call_ai(
        cls,
        messages,
        temperature=0.7,
        max_tokens=8192,
        raise_on_error=False,
        operation='general',
        tools=None,
        tool_choice=None,
        _preserve_tool_choice=False,
        _response_format=None,
    ):
        """
        通用的 AI 模型调用接口。

        tools / tool_choice: OpenAI 兼容的 function calling 参数。
        不传则行为与之前完全一致。
        """
        from ai_assistant.services.ulr_config import standalone_ulr, ulr_enabled
        if standalone_ulr() or (operation == 'assistant.chat.planner.rsi_shadow' and ulr_enabled()):
            from ai_assistant.services.dsh_scope import generation_scope, current_execution, check_execution
            with generation_scope():
                execution = current_execution()
                response = cls.call_provider(
                    messages, temperature, max_tokens, raise_on_error, operation, tools,
                    tool_choice, _preserve_tool_choice, _response_format,
                    deadline=execution['deadline'], check_active=lambda: check_execution(execution), max_retries=0,
                )
                check_execution(execution)
                if not tools:
                    choice = ((response or {}).get('choices') or [{}])[0]
                    content = (choice.get('message') or {}).get('content')
                    if (not isinstance(content, str) or not content.strip()
                            or not cls._complete_tool_round(choice.get('finish_reason'), cls._extract_tool_calls(response), tools)
                            or cls._has_open_dsml(content)):
                        if raise_on_error:
                            raise AICallError('生成结果未完整返回。', error_category='incomplete')
                        return None
                return response
        from ai_assistant.services.dsh_generation import enabled, generate, chat_result
        if enabled(operation):
            if tools:
                from ai_assistant.services.dsh_runtime import DshUnavailable
                raise DshUnavailable('工具调用须使用受控的 DSH 执行器。')
            return chat_result(generate(messages, operation, max_tokens=max_tokens, temperature=temperature))
        return cls.call_provider(
            messages, temperature, max_tokens, raise_on_error, operation, tools,
            tool_choice, _preserve_tool_choice, _response_format,
        )

    @classmethod
    def _read_provider_stream(cls, response, on_text=None, deadline=None, *, on_reasoning=None, trace=None,
                              started_at=None, credential=None, attempt=None):
        text, reasoning, sent = '', '', 0
        reasoning_notified = False
        calls, indexed, identified, explicit_index = [], {}, {}, {}
        usage, finish, model = {}, None, None
        last_slot = None
        trace = attempt.trace if attempt is not None else trace
        started_at = attempt.started_at if attempt is not None else started_at
        measure_tool_ttft = trace is not None and started_at is not None and capturing_provider_attempts()

        def check():
            if attempt is not None:
                attempt.check_deadline()
            elif deadline is not None and time.monotonic() >= deadline:
                raise ProviderTimeout('attempt_deadline_exceeded')

        def mark(phase):
            if attempt is not None:
                attempt.mark(phase)

        def mark_reasoning():
            nonlocal reasoning_notified
            mark('first_reasoning_at')
            if trace is not None and started_at is not None:
                trace.setdefault('first_reasoning_ms', int((time.monotonic() - started_at) * 1000))
            if on_reasoning is not None and not reasoning_notified:
                reasoning_notified = True
                on_reasoning()

        def mark_delta(phase):
            mark(phase)
            mark('last_valid_delta_at')

        def emit_content():
            nonlocal sent
            if on_text is None:
                return
            clean = cls._strip_dsml(text, withhold_partial_marker=True)
            if credential:
                _reject_credential_echo(text, credential)
                _reject_credential_echo(clean, credential)
                # Keep a possible credential prefix until the next SSE packet arrives.
                for length in range(min(len(credential) - 1, len(clean)), 0, -1):
                    if clean.endswith(credential[:length]):
                        clean = clean[:-length]
                        break
            if not cls._has_open_dsml(text) and len(clean) > sent:
                on_text(clean[sent:])
                sent = len(clean)

        for event, packet in _provider_events(response, check, mark):
            if packet == '[DONE]':
                break
            if not isinstance(packet, dict):
                raise ValueError('Model event is not an object')
            if credential:
                _reject_credential_echo(packet, credential)
            if err := packet.get('error'):
                raise _stream_error(err)
            if event == 'error':
                raise _stream_error(packet)
            if event == 'unimind.progress' or packet.get('type') == 'unimind.progress':
                mark('first_cli_event_at')
                if packet.get('stage') == 'reasoning':
                    mark_reasoning()
                continue
            if packet.get('type') == 'ping':
                mark('first_keepalive_at')
                continue
            model = packet.get('model') or model
            if trace is not None and isinstance(request_id := packet.get('id'), str):
                trace.setdefault('provider_request_id', request_id[:128])
            choices = packet.get('choices') or []
            if not isinstance(choices, list) or choices and not isinstance(choices[0], dict):
                raise InvalidStructuredOutput('模型返回了格式无效的流式结果。', error_category='incomplete')
            if (finish or (choices and choices[0].get('finish_reason'))) and isinstance(counts := packet.get('usage'), dict):
                usage = counts
            if not choices:
                continue
            choice = choices[0]
            if finish != 'length':
                finish = choice.get('finish_reason') or finish
            delta = choice.get('delta') or {}
            if not isinstance(delta, dict):
                raise InvalidStructuredOutput('模型返回了格式无效的流式分片。', error_category='incomplete')
            if reasoning_chunk := delta.get('reasoning_content'):
                reasoning += reasoning_chunk
                mark_reasoning()
            if fragment := delta.get('content'):
                if fragment.strip():
                    mark_delta('first_content_at')
                    if trace is not None and started_at is not None:
                        trace.setdefault('first_content_ms', int((time.monotonic() - started_at) * 1000))
                text += fragment
                if trace is not None:
                    trace['content_chars'] = len(text)
                emit_content()
            chunks = delta.get('tool_calls')
            if chunks is not None and not isinstance(chunks, list):
                raise InvalidStructuredOutput('模型返回了格式无效的工具调用列表。', error_category='incomplete')
            for chunk in chunks or ():
                function = _tool_function(chunk, delta=True)
                index, call_id = chunk.get('index'), chunk.get('id')
                if (index is not None and (type(index) is not int or index < 0)
                        or any(chunk.get(field) is not None and not isinstance(chunk[field], str)
                               for field in ('id', 'type'))):
                    raise InvalidStructuredOutput('模型返回了无效的工具调用标识。', error_category='incomplete')
                slot = indexed.get(index) if index is not None else None
                id_slot = identified.get(call_id) if call_id else None
                if slot is not None and id_slot is not None and slot != id_slot:
                    raise InvalidStructuredOutput('工具调用索引和标识不一致。', error_category='incomplete')
                if slot is None:
                    slot = id_slot if index is not None or call_id else last_slot
                if slot is None:
                    slot = len(calls)
                    calls.append({'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                call = calls[slot]
                if index is not None:
                    indexed[index] = slot
                    explicit_index[slot] = index
                if call_id:
                    if call['id'] and call_id != call['id']:
                        raise InvalidStructuredOutput('工具调用标识在流中发生变化。', error_category='incomplete')
                    identified[call_id] = slot
                    call['id'] = call_id
                last_slot = slot
                if (function.get('arguments') or '').strip():
                    mark_delta('first_tool_delta_at')
                    if measure_tool_ttft and 'first_tool_delta_ms' not in trace:
                        trace['first_tool_delta_ms'] = int((time.monotonic() - started_at) * 1000)
                for field in ('name', 'arguments'):
                    call['function'][field] += function.get(field) or ''
        check()
        if not finish:
            raise AICallError('生成结果未完整返回。', error_category='incomplete')
        payload = {'choices': [{'finish_reason': finish, 'message': {
            'content': text, 'reasoning_content': reasoning,
            'tool_calls': [calls[slot] for slot in sorted(range(len(calls)), key=lambda i: (explicit_index.get(i, i), i))],
        }}], 'usage': usage, **({'model': model} if model else {})}
        if credential:
            _reject_credential_echo(payload, credential)
            clean = cls._strip_dsml(text, withhold_partial_marker=True)
            if on_text is not None and not cls._has_open_dsml(text) and len(clean) > sent:
                on_text(clean[sent:])
        return payload

    @classmethod
    def _read_provider_response(cls, response, attempt, *, stream, credential=None, strict=False):
        attempt.mark('response_headers_at')
        if strict and response.status_code == 400 and _strict_rejection(response):
            raise _StrictToolSchemaRejected
        response.raise_for_status()
        if stream:
            content_type = str(response.headers.get('Content-Type', '')).partition(';')[0].strip().lower()
            if content_type != 'application/json':
                on_text = attempt.emit_text if attempt.wants_text else None
                return cls._read_provider_stream(response, on_text, credential=credential,
                    on_reasoning=attempt.emit_reasoning, attempt=attempt)
            # An OpenAI-compatible endpoint may return one complete JSON message.
            attempt.mark_buffered_response()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError('Model response is not an object')
        if credential:
            _reject_credential_echo(payload, credential)
        if error := payload.get('error'):
            raise _stream_error(error)
        if stream and attempt.wants_text:
            choice = (payload.get('choices') or [{}])[0]
            content = (choice.get('message') or {}).get('content')
            if isinstance(content, str) and (clean := cls._strip_dsml(content)):
                attempt.emit_text(clean)
        return payload

    @classmethod
    def _perform_provider_request(cls, config, headers, body, attempt, *, stream, strict=False):
        source = config.get('credential_source', 'platform')
        if source == 'local_codex':
            headers = local_codex_attempt_headers(headers, attempt)
            if (not attempt.wants_text and attempt.trace['timeout_tier'] == 'structured_heavy'
                    and (body.get('tools') or body.get('response_format'))):
                try:
                    payload = run_codex_execution(config, headers=headers, json=body, attempt=attempt)
                except CodexExecutionError as error:
                    retryable = error.retryable or (error.error_category == 'upstream_4xx'
                                                    and _retryable_status(error.upstream_status))
                    raise AICallError(str(error), status_code=503 if retryable else error.status_code,
                                      retryable=retryable, error_category=error.error_category,
                                      upstream_status=error.upstream_status,
                                      retry_after=_retry_after(error.retry_after)) from None
                if payload is not None:
                    _reject_credential_echo(payload, config['api_key'])
                    _mark_codex_result_progress(payload, attempt)
                    return 200, payload
        if source != 'platform':
            with post_external_completion(config, headers=headers, json=body,
                                          timeout=attempt.request_timeout(), stream=True) as response:
                return response.status_code, cls._read_provider_response(
                    response, attempt, stream=stream, credential=config['api_key'], strict=strict,
                )

        response = _session.post(config['base_url'], headers=headers, json=body,
            timeout=attempt.request_timeout(), stream=True)
        with closing(response):
            return response.status_code, cls._read_provider_response(response, attempt, stream=stream, strict=strict)

    @classmethod
    def call_provider(
        cls, messages, temperature=0.7, max_tokens=8192, raise_on_error=False,
        operation='general', tools=None, tool_choice=None, _preserve_tool_choice=False,
        _response_format=None, *, timeout_seconds=None, max_retries=None, on_text=None,
        on_reasoning=None, tool_aliases=(), stream=None, deadline=None, check_active=None,
        request_id=None, model_override=None, strict_schema=False, on_provider_response=None,
        reasoning_effort=None, progress_deadline=None,
    ):
        """Use the configured model transport after the caller has selected an executor."""
        from .circuit_breaker import AICircuitBreaker, CircuitBreakerError
        from .config import get_model_tier_for_operation

        started_at = time.monotonic()
        request_id = resolve_request_id(request_id)
        model_tier = get_model_tier_for_operation(operation)
        config = (get_vision_model_for_task(operation) if messages_contain_images(messages)
                  else get_model_for_task(operation))
        if model_override is not None:
            config = {**config, 'model': model_override}
        if model_override is not None or config['model'] == 'deepseek-v4-pro':
            model_tier = 'pro'
        credential_source = config.get('credential_source', 'platform')
        platform = credential_source == 'platform'
        if platform and config.get('thinking') and reasoning_effort and config['model'].startswith('deepseek'):
            if reasoning_effort == 'none':
                if (operation == 'assistant.chat.planner.learning' and config['model'] == 'deepseek-flash'
                        and urlsplit(config['base_url']).hostname == 'api.deepseek.com'):
                    config = {**config, 'thinking': None}
            else:
                config = {**config, 'thinking': reasoning_effort}

        if not config['api_key']:
            msg = "LLM_API_KEY 未设置，AI 调用被跳过。"
            logger.error(msg)
            record_ai_operation(operation=operation, success=False, duration_ms=int((time.monotonic() - started_at) * 1000),
                error_category='config', metadata={'reason': 'missing_api_key', 'credential_source': credential_source,
                                                   'request_id': request_id})
            if raise_on_error:
                raise AICallError(msg, status_code=500, error_category='config', request_id=request_id)
            return None

        scope_deadline, scope_check = current_provider_scope()
        if scope_deadline is not None:
            deadline = min(deadline, scope_deadline) if deadline is not None else scope_deadline

        def check_scope():
            if scope_check is not None:
                scope_check()
            if check_active is not None:
                check_active()

        if not platform or scope_deadline is not None or scope_check is not None or on_text is not None or on_reasoning is not None:
            max_retries = 0
        elif max_retries is None:
            max_retries = max(0, int(getattr(settings, 'LLM_REQUEST_MAX_RETRIES', 1)))
        if stream is None:
            stream = on_text is not None or on_reasoning is not None or (
                bool(tools) and timeout_tier(operation) == 'structured_heavy'
            )
        tier_options = {'streaming': stream, 'structured': bool(tools) and on_text is None}
        policy = get_timeout_policy(operation, rolling=progress_deadline is not None, **tier_options)
        route = sha256(repr((credential_source, config['base_url'], config['model'],
                             None if platform else config['api_key'])).encode()).hexdigest()
        breaker_scope = (operation, model_tier, route)
        active_key = config['api_key']
        body = cls._build_body(config, messages, temperature, max_tokens, tools, tool_choice, stream=stream,
            _preserve_tool_choice=_preserve_tool_choice, _response_format=_response_format)
        strict_request = None
        if strict_schema and strict_tool_schema_enabled():
            strict_request = _strict_tool_request(config, body)

        def notify_reasoning():
            try:
                on_reasoning()
            except (AIExecutionCancelled, SoftTimeLimitExceeded):
                raise
            except Exception:
                logger.debug("on_reasoning callback failed", exc_info=True)

        for index in range(max_retries + 1):
            metadata = {'model': config['model'], 'credential_source': credential_source,
                        'request_id': request_id,
                        'attempts': index + 1, 'max_retries': max_retries,
                        'timeout_tier': timeout_tier(operation, **tier_options)}
            try:
                probe = AICircuitBreaker.check(*breaker_scope, probe_timeout=int(policy.attempt_hard_timeout) + 1)
            except CircuitBreakerError as exc:
                record_ai_operation(operation=operation, success=False,
                                    duration_ms=int((time.monotonic() - started_at) * 1000),
                                    error_category='circuit_open', metadata=metadata)
                if raise_on_error:
                    raise AICallError(str(exc), status_code=503, retryable=True, error_category='circuit_open',
                                      request_id=request_id) from exc
                return None
            if index == 0 and platform:
                candidates = iter(ordered_api_keys(config.get('api_keys') or (active_key,)))
                active_key = next(candidates)
            if runtime_observation.get():
                metadata['offered_tools'] = ','.join(tool['function']['name'] for tool in body.get('tools', ()))
                if tool_aliases:
                    metadata['tool_aliases'] = ','.join(tool_aliases)
                metadata['max_output_tokens'] = max_tokens
            attempt = ProviderAttempt(policy, streaming=stream, deadline=deadline, progress_deadline=progress_deadline,
                                      timeout_seconds=timeout_seconds, trace=metadata)
            failure = None
            provider_failed = False
            keys_exhausted = False

            def track_outbound():
                from django.utils import timezone
                metadata['outbound_requests'] = metadata.get('outbound_requests', 0) + 1
                day = timezone.localdate().isoformat()
                metadata['outbound_days'] = (metadata.get('outbound_days', '') + ',' + day).lstrip(',')

            def request():
                nonlocal active_key, strict_request
                while True:
                    headers = {'Authorization': f'Bearer {active_key.strip()}', 'Content-Type': 'application/json'}
                    try:
                        if strict_request is not None:
                            try:
                                strict_config, strict_body = strict_request
                                track_outbound()
                                return cls._perform_provider_request(strict_config, headers, strict_body, attempt,
                                                                     stream=stream, strict=True)
                            except _StrictToolSchemaRejected:
                                strict_request = None
                                metadata['strict_schema_fallback'] = True
                        track_outbound()
                        return cls._perform_provider_request(config, headers, body, attempt, stream=stream)
                    except requests.HTTPError as exc:
                        upstream = exc.response.status_code if exc.response is not None else None
                        if not platform or upstream not in API_KEY_COOLDOWNS:
                            raise
                        mark_api_key_unavailable(active_key, status_code=upstream)
                        backup_key = next(candidates, None)
                        if backup_key is None:
                            raise
                        logger.warning('AI API key failover: operation=%s request_id=%s status=%s',
                                       operation, request_id, upstream)
                        metadata.pop('response_headers_at', None)
                        active_key = backup_key

            try:
                status, payload = attempt.run(
                    request,
                    on_text=on_text, on_reasoning=notify_reasoning if on_reasoning is not None else None,
                    check_active=check_scope if scope_check or check_active else None,
                )
            except AIExecutionCancelled as exc:
                AICircuitBreaker.record_neutral(*breaker_scope, probe=probe)
                metadata['cancelled_at'] = time.time()
                record_ai_operation(operation=operation, success=False, duration_ms=int((time.monotonic() - started_at) * 1000),
                                    error_category='cancelled', metadata=metadata)
                if isinstance(exc, ProviderInactive):
                    raise exc.error from None
                raise
            except SoftTimeLimitExceeded:
                AICircuitBreaker.record_neutral(*breaker_scope, probe=probe)
                raise
            except InvalidStructuredOutput as exc:
                failure = exc
            except AICallError as exc:
                failure = exc
                provider_failed = exc.retryable and (not exc.upstream_status or _retryable_status(exc.upstream_status))
            except requests.HTTPError as exc:
                upstream = exc.response.status_code if exc.response is not None else 502
                keys_exhausted = platform and upstream in API_KEY_COOLDOWNS
                retryable = _retryable_status(upstream)
                category = ('rate_limit' if upstream == 429 else 'upstream_5xx' if upstream >= 500
                            else 'upstream_4xx' if upstream >= 400 else 'upstream_http')
                message = 'AI 服务暂时不可用，请稍后重试。' if retryable else 'AI 服务请求失败，请检查模型配置。'
                failure = AICallError(message, status_code=503 if retryable else 502, retryable=retryable,
                                      error_category=category, upstream_status=upstream,
                                      retry_after=_retry_after(exc.response.headers.get('Retry-After'))
                                      if exc.response is not None else None)
                provider_failed = keys_exhausted or retryable
            except (ValueError, TypeError, KeyError) as exc:
                position = {'offset': exc.pos, 'line': exc.lineno, 'column': exc.colno} if isinstance(exc, json.JSONDecodeError) else {}
                failure = AICallError('AI 服务返回格式异常，请稍后重试。', retryable=True,
                                      error_category='invalid_json', **position)
            except (requests.RequestException, ReadTimeoutError, ProtocolError) as exc:
                category = request_timeout_category(exc)
                if category:
                    retryable = category in {'connect_timeout', 'read_idle_timeout', 'stream_stall'} or (
                        category == 'attempt_deadline_exceeded' and deadline is not None and time.monotonic() < deadline)
                    failure = AICallError('AI 服务响应超时，请稍后重试。', status_code=504, retryable=retryable,
                                          error_category=category)
                elif isinstance(exc, ProtocolError) and stream and 'response_headers_at' in metadata:
                    failure = AICallError('生成结果未完整返回。', error_category='incomplete')
                else:
                    failure = AICallError('AI 网络连接异常，请稍后重试。', status_code=503, retryable=True,
                                          error_category='network')
                provider_failed = failure.retryable and not (
                    failure.error_category == 'attempt_deadline_exceeded' and deadline is not None
                    and time.monotonic() >= deadline)
            except Exception as exc:
                if platform:
                    logger.error('AI 调用异常: operation=%s error=%s', operation, type(exc).__name__)
                failure = AICallError('AI 服务内部异常，请稍后重试。', status_code=500, error_category='unexpected')

            duration_ms = int((time.monotonic() - started_at) * 1000)
            if failure is not None:
                failure.request_id = request_id
                metadata['failed_at'] = time.time()
                if provider_failed:
                    AICircuitBreaker.record_failure(*breaker_scope, probe=probe)
                else:
                    AICircuitBreaker.record_neutral(*breaker_scope, probe=probe)
                if getattr(failure, 'upstream_status', 0):
                    metadata['status'] = failure.upstream_status
                delay = getattr(failure, 'retry_after', None)
                if delay is None:
                    delay = min(2 ** index, MAX_PROVIDER_RETRY_WAIT_SECONDS)
                # Propagate a long Retry-After to the caller without occupying this thread.
                retry = (provider_failed and not keys_exhausted and failure.retryable and index < max_retries
                         and delay <= MAX_PROVIDER_RETRY_WAIT_SECONDS
                         and (deadline is None or time.monotonic() + delay < deadline))
                if retry:
                    log_ai_operation(operation, False, duration_ms, failure.error_category, {**metadata, 'retrying': True})
                    time.sleep(delay)
                    continue
                record_ai_operation(operation=operation, success=False, duration_ms=duration_ms,
                                    error_category=failure.error_category, metadata=metadata)
                if raise_on_error:
                    raise failure from None
                return None

            usage = payload.get('usage', {}) if isinstance(payload, dict) else {}
            reported_model = payload.get('model') if isinstance(payload, dict) else None
            metadata.update(status=status, **model_token_counts(usage))
            choices = payload.get('choices') if isinstance(payload, dict) else None
            first_choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
            finish_reason = first_choice.get('finish_reason')
            if capturing_provider_attempts(operation):
                metadata['empty'] = cls._empty_provider_reply(payload, first_choice)
            if on_provider_response is not None:
                def complete(accepted, scope=breaker_scope, lease=probe):
                    if accepted and finish_reason != 'length':
                        AICircuitBreaker.record_success(*scope, probe=lease)
                    else:
                        AICircuitBreaker.record_neutral(*scope, probe=lease)

                on_provider_response(complete)
            elif finish_reason == 'length' or not cls._tool_arguments_decodable(payload):
                AICircuitBreaker.record_neutral(*breaker_scope, probe=probe)
            else:
                AICircuitBreaker.record_success(*breaker_scope, probe=probe)
            if isinstance(finish_reason, str) and finish_reason:
                metadata['finish_reason'] = finish_reason
                if finish_reason == 'length':
                    metadata['truncated'] = True
                    logger.warning(
                        'AI 输出因 max_tokens 被截断: operation=%s model=%s max_tokens=%s',
                        operation, config['model'], max_tokens,
                    )
            if isinstance(reported_model, str) and len(reported_model) <= 160:
                metadata['reported_model'] = reported_model
            if operation == XIAOYU_ARTIFACT_GENERATE:
                metadata['provider_request_id'] = metadata.get('provider_request_id') or payload.get('id')
            if 'offered_tools' in metadata:
                offered = set(metadata['offered_tools'].split(',')) - {''}
                offered.update(tool_aliases)
                names = []
                for call in cls._extract_tool_calls(payload):
                    function = call.get('function') if isinstance(call, dict) else None
                    name = function.get('name') if isinstance(function, dict) else None
                    names.append(name if isinstance(name, str) and name in offered else '<unoffered>')
                metadata['submitted_tools'] = ','.join(names)
            record_ai_operation(operation=operation, success=True, duration_ms=duration_ms, metadata=metadata)
            return payload

    @classmethod
    def extract_json(cls, text):
        """通用的 JSON 提取工具，支持 Markdown 包裹、混合文本和常见 JSON 瑕疵"""
        if not text:
            return None
        s = text.strip()

        # 1) 直接解析
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            pass

        # 2) 提取 markdown ```json ... ``` 代码块（可在文本任意位置）
        fence_m = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', s, flags=re.I)
        if fence_m:
            try:
                return json.loads(fence_m.group(1).strip())
            except json.JSONDecodeError:
                pass

        # 3) 用括号匹配定位最外层 JSON 对象或数组
        for left, right in [('{', '}'), ('[', ']')]:
            start = s.find(left)
            if start < 0:
                continue
            depth = 0
            end = -1
            for i in range(start, len(s)):
                ch = s[i]
                if ch == left:
                    depth += 1
                elif ch == right:
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            if end > start:
                try:
                    return json.loads(s[start:end + 1])
                except json.JSONDecodeError:
                    pass

        logger.warning("JSON 提取失败: %s", text[:200])
        return None

    # ── Tool Calling / Agent ───────────────────────────────────────

    @classmethod
    def _tool_def(cls, name, description, parameters):
        return {
            "type": "function",
            "function": {"name": name, "description": description, "parameters": parameters},
        }

    @classmethod
    def _extract_tool_calls(cls, response):
        if not response:
            return []
        try:
            tool_calls = response.get('choices', [{}])[0].get('message', {}).get('tool_calls', [])
            if tool_calls:
                return tool_calls
        except Exception:
            logger.warning("_extract_tool_calls failed for response")
            return []

        # DeepSeek 有时把 tool call 以 DSML 原生格式放在 content 里
        try:
            content = response.get('choices', [{}])[0].get('message', {}).get('content', '')
            if content:
                parsed = cls._parse_dsml_tool_calls(content)
                if parsed:
                    return parsed
        except Exception:
            pass
        return []

    @classmethod
    def _tool_arguments_decodable(cls, payload):
        try:
            for call in cls._extract_tool_calls(payload):
                function = _tool_function(call)
                arguments = TOOL_ARGUMENT_DECODER.decode(function['arguments'])
                if not isinstance(arguments, dict):
                    return False
                json.dumps(arguments, allow_nan=False)
        except (ValueError, TypeError, KeyError, RecursionError):
            return False
        return True

    @classmethod
    def _empty_provider_reply(cls, payload, choice):
        message = choice.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if isinstance(content, str) and (cls._has_open_dsml(content) or cls._strip_dsml(content).strip()):
            return False
        calls = cls._extract_tool_calls(payload)
        if not isinstance(calls, list):
            return False
        return not any(
            isinstance(call, dict)
            and isinstance(function := call.get('function'), dict)
            and isinstance(arguments := function.get('arguments'), str)
            and arguments.strip()
            for call in calls
        )

    @classmethod
    def _extract_content(cls, response):
        if not response:
            return None
        try:
            choices = response.get('choices') or []
            if not choices:
                return None
            content = choices[0].get('message', {}).get('content')
            if not content:
                content = choices[0].get('message', {}).get('reasoning_content')
            return (content or '').strip() or None
        except Exception:
            logger.warning("_extract_content failed for response")
            return None

    @staticmethod
    def _native_structured_output(messages, *, raise_on_error, **options):
        from ai_assistant.services.ulr_structured import InvalidStructuredOutput, collect_messages
        try:
            return collect_messages(messages, **options)
        except InvalidStructuredOutput:
            if raise_on_error:
                raise
            logger.warning('ULR rejected invalid structured data: operation=%s', options['operation'])
            return None

    @classmethod
    def structured_output(cls, messages, schema, tool_name="output",
                          tool_description="Submit the structured output",
                          temperature=0.7, max_tokens=8192, operation='general',
                          raise_on_error=False, *, normalize_result=None, request_id=None,
                          model_override=None, deadline=None, check_active=None, text_result=None):
        """
        强制模型输出符合 JSON Schema 的结构化数据。
        替代 regex-based extract_json()，消除 JSON 解析失败风险。

        DeepSeek thinking mode 不支持 tool_choice="required"，只支持默认的
        "auto"（即不传 tool_choice）。当 thinking 开启时自动降级为 "auto"，
        并通过 prompt 引导模型调用工具，同时保留 content fallback。
        """
        from ai_assistant.services.ulr_config import standalone_ulr
        from ai_assistant.services.dsh_generation import enabled, generate
        legacy_enabled = enabled(operation)
        collector_options = {
            key: value for key, value in dict(normalize_result=normalize_result, text_result=text_result, request_id=request_id,
                model_override=model_override, deadline=deadline, check_active=check_active).items()
            if value is not None
        }
        # The legacy DSH generation collector serializes user messages as text.
        if (standalone_ulr() or (messages_contain_images(messages) and legacy_enabled)
                or not legacy_enabled and (collector_options or strict_tool_schema_enabled())):
            return cls._native_structured_output(messages, operation=operation, name=tool_name, schema=schema,
                description=tool_description, max_tokens=max_tokens, temperature=temperature,
                raise_on_error=raise_on_error, **collector_options)
        if legacy_enabled:
            return generate(messages, operation, schema=schema, tool_name=tool_name, max_tokens=max_tokens,
                            temperature=temperature, **collector_options)
        # DeepSeek/OpenAI function calling 要求 parameters schema 顶层 type 必须为 object，
        # 对于 array schema，自动包裹一层 object 并在提取后解包。
        _is_array_schema = schema.get('type') == 'array'
        if _is_array_schema:
            schema = {
                'type': 'object',
                'properties': {'items': schema},
                'required': ['items'],
            }

        # DeepSeek thinking mode rejects explicit tool_choice — handled in call_ai.
        # When thinking is on, tool_choice is stripped from the request body.
        # Use "required" for non-thinking tasks to enforce structured output.
        _tool_choice = "required"

        tools = [cls._tool_def(tool_name, tool_description, schema)]
        response = cls.call_ai(
            messages=messages,
            tools=tools,
            tool_choice=_tool_choice,
            temperature=temperature,
            max_tokens=max_tokens,
            operation=operation,
            raise_on_error=raise_on_error,
            _preserve_tool_choice=True,
        )
        if not response:
            return None

        tool_calls = cls._extract_tool_calls(response)
        if tool_calls:
            try:
                result = json.loads(tool_calls[0]['function']['arguments'])
                return result.get('items', result) if _is_array_schema else result
            except (json.JSONDecodeError, TypeError, KeyError):
                pass

        # fallback: 模型有时把 JSON 放在 content 而非 tool_calls 里
        content = cls._extract_content(response)
        if content:
            logger.info("structured_output fallback: content_len=%d preview=%r", len(content), content[:200])
            try:
                result = json.loads(content)
                logger.info("structured_output fallback: direct JSON parse succeeded")
                return result.get('items', result) if _is_array_schema else result
            except (json.JSONDecodeError, TypeError, KeyError):
                import re
                json_match = re.search(r'\[[\s\S]*\]|\{[\s\S]*\}', content)
                if json_match:
                    try:
                        result = json.loads(json_match.group())
                        logger.info("structured_output fallback: regex JSON parse succeeded")
                        return result.get('items', result) if _is_array_schema else result
                    except (json.JSONDecodeError, TypeError, KeyError) as e:
                        logger.warning("structured_output fallback: regex JSON parse failed: %s", e)
                else:
                    logger.warning("structured_output fallback: no JSON pattern found in content")
        else:
            logger.warning("structured_output fallback: content is empty/None")

        logger.warning(
            "structured_output: model did not call tool '%s' operation=%s",
            tool_name, operation,
        )
        return None

    @staticmethod
    def _run_tool_with_timeout(tool_executor, name, args, timeout=120):
        """Execute a single tool call with a timeout. Returns the tool result
        as a JSON string, or a timeout error JSON string — never raises."""
        import json as _json

        user_config = active_user_llm_config()

        def invoke():
            with use_user_llm_config(user_config):
                return tool_executor(name, args)

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(invoke)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            future.cancel()
            return _json.dumps(
                {"error": "timeout", "message": f"工具 {name} 执行超时 ({timeout}s)"},
                ensure_ascii=False,
            )
        finally:
            # 不使用上下文管理器，避免 __exit__ 在超时后继续等待运行中的工具。
            executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _complete_tool_round(finish_reason, tool_calls, tools, tool_choice=None):
        if tool_calls:
            return bool(tools) and tool_choice != 'none' and finish_reason in {'stop', 'tool_calls'}
        return finish_reason == 'stop'

    @classmethod
    @_scope_tool_agent
    def call_ai_with_tools(cls, messages, tools, tool_executor,
                           tool_choice="auto", temperature=0.7, max_tokens=8192,
                           operation='general', max_tool_rounds=5,
                           raise_on_error=False):
        """
        多轮 Agent 循环：模型可多次调用工具，结果返回后继续推理。

        tool_executor: callable(tool_name, arguments_dict) -> str
        """
        from ai_assistant.services.dsh_generation import enabled, generate, chat_result
        if enabled(operation):
            return chat_result(generate(messages, operation, tools=tools, executor=tool_executor,
                                        max_tokens=max_tokens, max_requests=max_tool_rounds, temperature=temperature))
        from .tool_run import ToolRunCoordinator
        from ai_assistant.services.dsh_scope import current_execution, check_execution
        from ai_assistant.services.ulr_config import standalone_ulr

        execution = current_execution() if standalone_ulr() else None
        all_messages = list(messages)
        coordinator = ToolRunCoordinator(
            tool_executor, tools or [], read_only_tools=cls._READ_ONLY_TOOLS,
            tool_timeout_seconds=120, execution=execution,
        )

        for round_i in range(max_tool_rounds):
            response = cls.call_ai(
                messages=[*all_messages, coordinator.response_context()],
                tools=tools,
                tool_choice=tool_choice,
                temperature=temperature,
                max_tokens=max_tokens,
                operation=operation,
                raise_on_error=raise_on_error,
            )
            if not response:
                return None

            tool_calls = cls._extract_tool_calls(response)
            choice = (response.get('choices') or [{}])[0]
            if execution and not cls._complete_tool_round(
                choice.get('finish_reason'), tool_calls, tools, tool_choice,
            ):
                if raise_on_error:
                    raise AICallError('生成结果未完整返回。', error_category='incomplete')
                return None
            if not tool_calls:
                # 剥离可能混入 content 的 DSML 工具调用标记
                raw_content = response['choices'][0]['message'].get('content') or ''
                if raw_content:
                    response['choices'][0]['message']['content'] = cls._strip_dsml(raw_content)
                response['run_id'] = coordinator.run_id
                return response

            # 将 assistant 消息（含 tool_calls + reasoning_content）追加到历史
            # DeepSeek thinking mode 要求后续轮次完整回传 reasoning_content
            raw_msg = response['choices'][0]['message']
            outcomes = coordinator.execute_batch(tool_calls, round_i + 1)
            check_execution(execution)
            assistant_msg = {
                "role": "assistant",
                "content": raw_msg.get('content'),
                "tool_calls": [outcome.call.tool_call for outcome in outcomes],
            }
            if raw_msg.get('reasoning_content'):
                assistant_msg["reasoning_content"] = raw_msg['reasoning_content']
            all_messages.append(assistant_msg)

            for outcome in outcomes:
                all_messages.append({
                    "role": "tool",
                    "tool_call_id": outcome.call.call_id,
                    "content": outcome.result,
                })

            # 首轮后改为 auto，让模型决定是否继续调用工具
            tool_choice = "auto"
            if coordinator.execution_evidence()['waiting_for_user']:
                tools = None
                tool_choice = "none"

        logger.warning(
            "call_ai_with_tools: exhausted max_tool_rounds=%s, "
            "forcing final text reply after %s tool_calls",
            max_tool_rounds, len(cls._extract_tool_calls(response)) if max_tool_rounds else 0,
        )
        all_messages.append({
            "role": "system",
            "content": "工具调用轮次已用完。请根据已有执行结果直接回复，不要再调用工具。",
        })
        response = cls.call_ai(
            messages=[*all_messages, coordinator.response_context()],
            tools=None, tool_choice="none", temperature=temperature,
            max_tokens=max_tokens, operation=operation, raise_on_error=raise_on_error,
        )
        if response:
            if execution and not cls._complete_tool_round(
                (response.get('choices') or [{}])[0].get('finish_reason'), cls._extract_tool_calls(response), None,
            ):
                if raise_on_error:
                    raise AICallError('生成结果未完整返回。', error_category='incomplete')
                return None
            response['run_id'] = coordinator.run_id
        return response

    @classmethod
    @_scope_tool_agent
    def call_ai_with_streaming_tools(cls, messages, tools, tool_executor,
                                      on_step=None, on_message=None, tool_choice="auto",
                                      temperature=0.7, max_tokens=8192,
                                      operation='general', max_tool_rounds=5,
                                      raise_on_error=False):
        """
        多轮 Agent 循环 + 流式输出 + 步骤回调。

        与 call_ai_with_tools 相同逻辑，但：
        1. LLM 调用使用 stream=True，逐 token 推送 text_delta
        2. 每步 tool call/result 通过 on_step 回调推送

        on_step: callable(event_dict) — 接收 step/text_delta/done/error 事件
        on_message: callable(text) — 有 tool_calls 的轮次，通过此回调发送中间消息
        返回: {"content": str, "run_id": str} 最后一轮文本和请求级 Tool Run ID
        """
        from ai_assistant.services.dsh_generation import enabled
        if enabled(operation):
            from ai_assistant.services.dsh_runtime import DshUnavailable
            raise DshUnavailable('旧流式 Agent 已停用，请使用小宇 DSH 会话入口或教研任务。')
        from .tool_run import ToolRunCoordinator
        from ai_assistant.services.dsh_scope import current_execution, check_execution
        from ai_assistant.services.ulr_config import standalone_ulr

        execution = current_execution() if standalone_ulr() else None
        external = bool(effective_llm_config())

        all_messages = list(messages)
        accumulated_text = ""
        all_rounds_text = []  # 收集所有轮次的中间文本，避免耗尽 rounds 时丢失
        orig_tc = tool_choice  # 保存初始 tool_choice，thinking 模式下可能为 auto
        _prev_tool_names: tuple = ()  # 上一轮的 tool name 序列
        _same_pattern_count = 0       # 连续重复次数
        coordinator = ToolRunCoordinator(
            tool_executor=tool_executor,
            tool_definitions=tools or [],
            on_step=on_step,
            read_only_tools=cls._READ_ONLY_TOOLS,
            execution=execution,
        )

        for round_i in range(max_tool_rounds):
            llm_started = time.monotonic()
            round_ttft_ms = None
            text_emitted_this_round = 0

            def emit_text(delta):
                nonlocal round_ttft_ms, text_emitted_this_round
                if round_ttft_ms is None:
                    round_ttft_ms = int((time.monotonic() - llm_started) * 1000)
                text_emitted_this_round += len(delta)
                if on_step:
                    on_step({"type": "text_delta", "delta": delta})

            try:
                response = cls.call_provider(
                    [*all_messages, coordinator.response_context()],
                    temperature, max_tokens, True, operation, tools, tool_choice,
                    deadline=execution['deadline'] if execution else None,
                    check_active=(lambda: check_execution(execution)) if execution else None,
                    max_retries=0, on_text=emit_text,
                )
            except AICallError as exc:
                if raise_on_error:
                    raise
                if on_step:
                    on_step({"type": "error", "message": exc.message})
                return {"content": accumulated_text, "run_id": coordinator.run_id, "finish_reason": "incomplete"}

            check_execution(execution)
            choice = ((response or {}).get('choices') or [{}])[0]
            message = choice.get('message') or {}
            accumulated_text = message.get('content') or ''
            reasoning_content = message.get('reasoning_content') or ''
            tool_calls = message.get('tool_calls') or []
            finish_reason = choice.get('finish_reason')

            # DSML fallback: 如果 DeepSeek 把工具调用作为 DSML 文本输出而没有标准 tool_calls，
            # 从 accumulated_text 中解析 DSML 并转为 tool_calls
            if not tool_calls and any(
                marker in accumulated_text
                for marker in ('<龘', '<｜｜DSML｜｜', '<function_calls', '\\<function_calls')
            ):
                dsml_tool_calls = cls._parse_dsml_tool_calls(accumulated_text)
                if dsml_tool_calls:
                    tool_calls = dsml_tool_calls
                    logger.info(
                        "call_ai_with_streaming_tools: parsed %d tool calls from DSML",
                        len(tool_calls)
                    )

            logger.info(
                "call_ai_with_streaming_tools round=%s done: text_len=%s tool_calls=%s "
                "finish_reason=%s llm_ms=%s ttft_ms=%s",
                round_i, len(accumulated_text), len(tool_calls), finish_reason,
                int((time.monotonic() - llm_started) * 1000), round_ttft_ms,
            )

            # 预先剥离 DSML，避免后续多处重复计算
            clean_accumulated = cls._strip_dsml(accumulated_text)

            if (execution or external) and not cls._complete_tool_round(finish_reason, tool_calls, tools, tool_choice):
                if raise_on_error:
                    raise AICallError('生成结果未完整返回。', error_category='incomplete')
                return {'content': '', 'run_id': coordinator.run_id, 'finish_reason': 'incomplete'}

            if not tool_calls:
                return {"content": clean_accumulated, "run_id": coordinator.run_id, "finish_reason": finish_reason or "incomplete"}

            # Emit any remaining clean text that wasn't streamed during this round
            remaining = clean_accumulated[text_emitted_this_round:]
            if remaining and on_step:
                on_step({"type": "text_delta", "delta": remaining})

            # 有 tool_calls 的轮次：该轮文本通过 on_message 发出（因为不会 return）
            if clean_accumulated:
                all_rounds_text.append(clean_accumulated)
                if on_message:
                    on_message(clean_accumulated)

            outcomes = coordinator.execute_batch(tool_calls, round_i + 1)
            check_execution(execution)
            normalized_tool_calls = [outcome.call.tool_call for outcome in outcomes]

            assistant_msg = {
                "role": "assistant",
                "content": clean_accumulated or None,
                "tool_calls": normalized_tool_calls,
            }
            if reasoning_content:
                assistant_msg["reasoning_content"] = reasoning_content
            all_messages.append(assistant_msg)

            for outcome in outcomes:
                name = outcome.call.name
                tool_content = outcome.result
                practice_card = False

                if not outcome.failed and name == 'get_practice_questions':
                    try:
                        data = json.loads(tool_content)
                    except (json.JSONDecodeError, TypeError):
                        data = None
                    if isinstance(data, dict) and isinstance(data.get('visual'), dict):
                        practice_card = True
                        # 卡片已带题干和选项；模型侧副本只留元信息，从源头避免复述。
                        questions = data.pop('questions', None)
                        visual_payload = data['visual'].get('payload')
                        if isinstance(visual_payload, dict):
                            visual_payload.pop('questions', None)
                        if isinstance(questions, list):
                            data['question_count'] = len(questions)
                            data['questions'] = [
                                {
                                    "id": q.get("id"),
                                    "kp_name": q.get("kp_name"),
                                    "difficulty_level": q.get("difficulty_level"),
                                    "is_review": q.get("is_review"),
                                }
                                for q in questions if isinstance(q, dict)
                            ]
                            if isinstance(visual_payload, dict):
                                visual_payload['question_count'] = len(questions)
                        tool_content = json.dumps(data, ensure_ascii=False, default=str)

                all_messages.append({
                    "role": "tool",
                    "content": tool_content,
                    "tool_call_id": outcome.call.call_id,
                })

                if practice_card:
                    all_messages.append({
                        "role": "system",
                        "content": (
                            "练习题卡片已在当前对话中展示，学生可直接在卡片内作答和提交。"
                            "你的回复只需一句话简短引导，不要复述题干、选项或答案，"
                            "也不要再调用 render_visual 为同一组题生成跳转卡片。"
                        ),
                    })
                elif not outcome.failed and name in ('quick_generate', 'bulk_generate_questions'):
                    all_messages.append({
                        "role": "system",
                        "content": "题目已在左侧面板展示。你的回复只需简短告知结果，无需复述题目内容。",
                    })

            if (any(outcome.call.name in {'build_learning_experiment', 'compose_learning_component'} and not outcome.failed
                    for outcome in outcomes)
                    and any(visual['type'] == 'learning_experiment' for visual in coordinator.execution_evidence()['visuals'])):
                return {'content': '', 'run_id': coordinator.run_id, 'finish_reason': 'stop'}

            tool_names_this_round = [outcome.call.name for outcome in outcomes]
            accumulated_text = ""

            # ── Loop detection：同一工具模式连续重复 → 注入停止指令 ──
            _this_names = tuple(tool_names_this_round)
            if _this_names and _this_names == _prev_tool_names:
                _same_pattern_count += 1
                if _same_pattern_count >= 2:
                    logger.warning(
                        "Tool loop detected: %s repeated %d times, injecting stop instruction",
                        _this_names, _same_pattern_count + 1,
                    )
                    all_messages.append({
                        "role": "system",
                        "content": (
                            "你已连续多轮调用相同的工具组合。停止工具调用，"
                            "用自然语言告知当前结果。不要再次调用工具。"
                        ),
                    })
                    tool_choice = "none"
            else:
                _same_pattern_count = 0
            _prev_tool_names = _this_names

            # quick_generate 连续失败 2 次 → 降级为 auto，让模型能用文字回复
            # 而不是在 required 模式下被迫继续调工具死循环
            qg_errors = sum(1 for outcome in outcomes if outcome.failed)
            if not hasattr(tool_executor, '_qg_fail_count'):
                tool_executor._qg_fail_count = 0
            if qg_errors > 0:
                tool_executor._qg_fail_count += 1
            else:
                tool_executor._qg_fail_count = 0
            if reasoning_content or tool_executor._qg_fail_count >= 2:
                tool_choice = "auto"
                if tool_executor._qg_fail_count >= 2:
                    tool_executor._qg_fail_count = 0
            elif round_i < max_tool_rounds - 2 and orig_tc == "required":
                tool_choice = "required"
            else:
                tool_choice = "auto"

            # render_visual 产出 reply 卡片后强制停止：关 tool_choice + 移除 tools
            if coordinator.execution_evidence()['waiting_for_user']:
                tool_choice = "none"
                tools = None

        logger.warning(
            "call_ai_with_streaming_tools: exhausted max_tool_rounds=%s, forcing final text reply",
            max_tool_rounds,
        )
        # 工具轮次用完后，强制追加一轮纯文本生成
        all_messages.append({
            "role": "system",
            "content": "工具调用轮次已用完。请根据已有信息直接给出最终回复，不要再调用任何工具。",
        })
        try:
            config = (
            get_vision_model_for_task(operation)
            if messages_contain_images(messages)
            else get_model_for_task(operation)
        )
            final_resp = cls.call_ai(
                messages=[*all_messages, coordinator.response_context()],
                tools=None,
                tool_choice="none",
                temperature=temperature,
                max_tokens=max_tokens,
                operation=operation,
            )
            if execution:
                choice = ((final_resp or {}).get('choices') or [{}])[0]
                if not cls._complete_tool_round(choice.get('finish_reason'), cls._extract_tool_calls(final_resp), None):
                    return {'content': '', 'run_id': coordinator.run_id, 'finish_reason': 'incomplete'}
            final_text = ""
            if final_resp and isinstance(final_resp, dict):
                # 优先读 content，fallback 到 reasoning_content（V4 默认 thinking ON 时回复可能在这里）
                msg = (final_resp.get('choices', [{}])[0].get('message', {}) 
                       if 'choices' in final_resp else final_resp)
                final_text = msg.get('content') or ('' if execution else msg.get('reasoning_content')) or ""
            if final_text:
                final_text = cls._strip_dsml(final_text)
                if on_step:
                    on_step({"type": "text_delta", "delta": final_text})
                return {"content": final_text, "run_id": coordinator.run_id,
                        "finish_reason": (final_resp.get("choices") or [{}])[0].get("finish_reason") or "incomplete"}
        except Exception as e:
            logger.exception("Final text reply failed: %s", e)

        # 合并所有轮次的中间文本，避免丢失
        # 注意：all_rounds_text 中的内容已通过 on_message 逐轮发送给前端，
        # 不应再作为 final_content 重复发送。仅保留最后一轮的 accumulated_text。
        combined = accumulated_text or ""
        if not combined and all_rounds_text:
            # 中间文本已全部在前端可见，返回空让前端依靠已展示的中间消息
            combined = ""
        return {"content": cls._strip_dsml(combined), "run_id": coordinator.run_id, "finish_reason": "tool_limit"}

    @classmethod
    def agentic_structured_output(cls, messages, schema, tool_name, tool_description,
                                  research_tools, tool_executor,
                                  temperature=0.7, max_tokens=8192, operation='general',
                                  max_tool_rounds=5, raise_on_error=False):
        """
        多轮 Agent + 结构化输出：模型可先调用研究工具获取信息，再提交结构化结果。

        流程：
        1. 将 research_tools + submit tool 一起传给模型（不传 tool_choice）
        2. 模型自主决定是否/何时调用研究工具
        3. 模型调用 submit tool → 提取 arguments 作为结构化结果返回
        4. 模型未调用 submit tool → 返回 None（无 fallback）

        research_tools: [{"type":"function","function":{...}}, ...]  研究用工具
        tool_executor:  callable(tool_name, arguments_dict) -> str   研究工具执行器
        schema/tool_name/tool_description: 最终提交工具的 JSON Schema
        """
        from ai_assistant.services.ulr_config import standalone_ulr
        if standalone_ulr():
            return cls._native_structured_output(messages, operation=operation, name=tool_name, schema=schema,
                description=tool_description, max_tokens=max_tokens, temperature=temperature, raise_on_error=raise_on_error,
                research_tools=research_tools, executor=tool_executor, max_requests=max_tool_rounds)
        from ai_assistant.services.dsh_generation import enabled, generate
        if enabled(operation):
            return generate(messages, operation, schema=schema, tool_name=tool_name,
                            tools=research_tools, executor=tool_executor, max_tokens=max_tokens,
                            max_requests=max_tool_rounds, temperature=temperature)
        submit_tool = cls._tool_def(tool_name, tool_description, schema)
        all_tools = list(research_tools) + [submit_tool]
        all_messages = list(messages)

        for _ in range(max_tool_rounds):
            response = cls.call_ai(
                messages=all_messages,
                tools=all_tools,
                tool_choice="auto",
                temperature=temperature,
                max_tokens=max_tokens,
                operation=operation,
                raise_on_error=raise_on_error,
            )
            if not response:
                return None

            tool_calls = cls._extract_tool_calls(response)
            if not tool_calls:
                # model stopped calling tools without submitting — no fallback
                logger.warning(
                    "agentic_structured_output: model did not call submit tool '%s' operation=%s",
                    tool_name, operation,
                )
                return None

            all_messages.append(response['choices'][0]['message'])

            final_result = None
            for tc in tool_calls:
                func = tc.get('function', {})
                name = func.get('name', '')
                try:
                    args = json.loads(func.get('arguments', '{}'))
                    if not isinstance(args, dict):
                        args = {}
                except (json.JSONDecodeError, TypeError):
                    args = {}

                if name == tool_name:
                    final_result = args
                    # 给模型一个确认，让它知道提交成功
                    all_messages.append({
                        "role": "tool",
                        "type": "tool",
                        "tool_call_id": tc.get('id', ''),
                        "content": "ok",
                    })
                else:
                    result = tool_executor(name, args)
                    all_messages.append({
                        "role": "tool",
                        "type": "tool",
                        "tool_call_id": tc.get('id', ''),
                        "content": str(result),
                    })

            if final_result is not None:
                return final_result

        logger.warning(
            "agentic_structured_output: exhausted max_tool_rounds=%s", max_tool_rounds,
        )
        return None
