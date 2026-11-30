import json
import re
import ssl
import logging
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from contextlib import contextmanager, nullcontext
from functools import wraps
from threading import Timer

import requests
from requests.adapters import HTTPAdapter, TimeoutSauce
from django.conf import settings
from urllib3.response import HTTPResponse
from . import AIExecutionCancelled
from .config import (
    get_model_for_task,
    get_vision_model_for_task,
    mark_api_key_unavailable,
    messages_contain_images,
    ordered_api_keys,
)
from .observability import model_token_counts, record_ai_operation, runtime_observation
from .tool_policy import READ_ONLY_TOOLS


logger = logging.getLogger(__name__)


class _IncompleteProviderStream(ValueError):
    """The provider ended the stream without a terminal finish reason."""


class _ProviderAdapter(HTTPAdapter):
    def send(self, request, *, timeout=None, **kwargs):
        if isinstance(timeout, (int, float)):
            # Charge connection setup against the wait for response headers.
            timeout = TimeoutSauce(total=timeout)
        return super().send(request, timeout=timeout, **kwargs)


def _create_deepseek_session() -> requests.Session:
    """创建强制 TLS 1.2 的 session。"""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    adapter = _ProviderAdapter(pool_connections=30, pool_maxsize=100)
    session = requests.Session()
    session.mount('https://', adapter)
    session.mount('http://', _ProviderAdapter())
    # 覆盖 adapter 的 SSL context
    adapter.poolmanager.connection_pool_kw['ssl_context'] = ctx
    return session


_session = _create_deepseek_session()


def _remaining_provider_time(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise requests.Timeout('Model call exceeded its deadline')
    return remaining


def _wait_to_retry(deadline, delay):
    if deadline - time.monotonic() <= delay:
        return False
    time.sleep(delay)
    return True


@contextmanager
def _provider_response_budget(response, deadline):
    raw = getattr(response, 'raw', None)

    def abort_read():
        try:
            raw.shutdown()
        except (OSError, RuntimeError, ValueError):
            pass  # The connection has already closed or returned to the pool.

    with response if isinstance(response, requests.Response) else nullcontext():
        if not isinstance(raw, HTTPResponse):
            yield
            return
        # An inactivity timeout alone allows partial SSE lines to keep a read open.
        timer = Timer(_remaining_provider_time(deadline), abort_read)
        timer.daemon = True
        timer.start()
        try:
            yield
        except requests.RequestException:
            _remaining_provider_time(deadline)
            raise
        finally:
            timer.cancel()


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
    ):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.error_category = str(error_category or "unknown")
        self.upstream_status = int(upstream_status or 0)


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
    def _build_body(config, messages, temperature, max_tokens, tools, tool_choice, stream=False, _preserve_tool_choice=False, _response_format=None):
        """构建 LLM 请求体。处理 DeepSeek thinking mode 对 tool_choice 的限制。"""
        body = {
            "model": config['model'],
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if _response_format:
            body["response_format"] = _response_format
        if stream:
            body["stream"] = True
        if tools is not None:
            body["tools"] = tools
        thinking = config.get('thinking') if tool_choice != 'required' else None
        body["thinking"] = {"type": "enabled" if thinking else "disabled"}
        if thinking == 'low' and config['model'].lower().startswith(('deepseek-v4-', 'deepseek-flash')):
            body["reasoning_effort"] = "low"
            body["max_tokens"] = body.pop("max_completion_tokens")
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
                    timeout_seconds=max(0.001, execution['deadline'] - time.monotonic()), max_retries=0,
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

    @staticmethod
    def _read_provider_stream(response, deadline):
        _remaining_provider_time(deadline)
        for line in response.iter_lines(chunk_size=128):
            _remaining_provider_time(deadline)
            if isinstance(line, str):
                line = line.encode()
            if line.startswith(b'data: '):
                data = line[6:]
                if data.strip() == b'[DONE]':
                    break
                yield data
        _remaining_provider_time(deadline)

    @classmethod
    def _collect_provider_stream(cls, response, on_text, deadline):
        text, reasoning, sent = '', '', 0
        calls, usage, finish, model = {}, {}, None, None
        for data in cls._read_provider_stream(response, deadline):
            packet = json.loads(data)
            model = packet.get('model') or model
            choices = packet.get('choices') or []
            if (finish or (choices and choices[0].get('finish_reason'))) and isinstance(counts := packet.get('usage'), dict):
                usage = counts
            if not choices:
                continue
            choice = choices[0]
            finish = choice.get('finish_reason') or finish
            delta = choice.get('delta') or {}
            reasoning += delta.get('reasoning_content') or ''
            if fragment := delta.get('content'):
                text += fragment
                clean = cls._strip_dsml(text, withhold_partial_marker=True)
                if not cls._has_open_dsml(text) and len(clean) > sent:
                    on_text(clean[sent:])
                    sent = len(clean)
            for chunk in delta.get('tool_calls') or ():
                call = calls.setdefault(chunk['index'], {'id': '', 'type': 'function',
                    'function': {'name': '', 'arguments': ''}})
                if chunk.get('id'):
                    call['id'] = chunk['id']
                function = chunk.get('function') or {}
                for field in ('name', 'arguments'):
                    call['function'][field] += function.get(field) or ''
        if not finish:
            raise _IncompleteProviderStream('Incomplete model stream')
        return {'choices': [{'finish_reason': finish, 'message': {
            'content': text, 'reasoning_content': reasoning, 'tool_calls': [calls[key] for key in sorted(calls)],
        }}], 'usage': usage, **({'model': model} if model else {})}

    @classmethod
    def call_provider(
        cls, messages, temperature=0.7, max_tokens=8192, raise_on_error=False,
        operation='general', tools=None, tool_choice=None, _preserve_tool_choice=False,
        _response_format=None, *, timeout_seconds=None, max_retries=None, on_text=None, tool_aliases=(),
        disable_thinking=False,
    ):
        """Use the configured model transport after the caller has selected an executor."""
        from .circuit_breaker import AICircuitBreaker, CircuitBreakerError
        from .config import get_model_tier_for_operation
        started_at = time.monotonic()

        try:
            AICircuitBreaker.check(operation, model_tier=get_model_tier_for_operation(operation))
        except CircuitBreakerError as e:
            logger.warning("AI 熔断器已打开: operation=%s", operation)
            if raise_on_error:
                raise AICallError(
                    str(e), status_code=503, retryable=True, error_category='circuit_open',
                )
            return None

        config = (
            get_vision_model_for_task(operation)
            if messages_contain_images(messages)
            else get_model_for_task(operation)
        )
        if disable_thinking:
            config = {**config, 'thinking': None}
        candidate_keys = ordered_api_keys(
            config.get('api_keys') or ([config['api_key']] if config.get('api_key') else ())
        )
        if not candidate_keys:
            msg = "LLM_API_KEY 未设置，AI 调用被跳过。"
            logger.error(msg)
            duration_ms = int((time.monotonic() - started_at) * 1000)
            record_ai_operation(
                operation=operation,
                success=False,
                duration_ms=duration_ms,
                error_category='config',
                metadata={'reason': 'missing_api_key'},
            )
            if raise_on_error:
                raise AICallError(msg, status_code=500, retryable=False, error_category='config')
            return None

        if timeout_seconds is None:
            timeout_seconds = max(10, int(getattr(settings, "LLM_REQUEST_TIMEOUT_SECONDS", 120) or 120))
        call_deadline = started_at + timeout_seconds
        if max_retries is None:
            max_retries = max(0, int(getattr(settings, "LLM_REQUEST_MAX_RETRIES", 1) or 1))

        attempt = 0
        key_index = 0
        while True:
            active_key = candidate_keys[key_index]
            request_metadata = {'model': config['model']}
            detail = ''
            try:
                body = cls._build_body(config, messages, temperature, max_tokens, tools, tool_choice,
                    stream=on_text is not None, _preserve_tool_choice=_preserve_tool_choice, _response_format=_response_format)
                if runtime_observation.get():
                    request_metadata['offered_tools'] = ','.join(tool['function']['name'] for tool in body.get('tools', ()))
                    if tool_aliases:
                        request_metadata['tool_aliases'] = ','.join(tool_aliases)
                    request_metadata['max_output_tokens'] = max_tokens

                logger.info(
                    "ai.call_ai request: model=%s operation=%s tool_choice=%s thinking=%s",
                    config['model'], operation, tool_choice, body['thinking']['type'],
                )

                remaining_timeout = _remaining_provider_time(call_deadline)
                r = _session.post(
                    config['base_url'],
                    headers={
                        "Authorization": f"Bearer {active_key.strip()}",
                        "Content-Type": "application/json"
                    },
                    json=body,
                    timeout=min(remaining_timeout, timeout_seconds), stream=True,
                )
                with _provider_response_budget(r, call_deadline):
                    _remaining_provider_time(call_deadline)
                    try:
                        r.raise_for_status()
                    except requests.HTTPError:
                        detail = (r.text or "")[:500]
                        raise
                    payload = (r.json() if on_text is None
                               else cls._collect_provider_stream(r, on_text, call_deadline))
                    _remaining_provider_time(call_deadline)
                AICircuitBreaker.record_success(operation, model_tier=get_model_tier_for_operation(operation))
                duration_ms = int((time.monotonic() - started_at) * 1000)
                usage = payload.get('usage', {}) if isinstance(payload, dict) else {}
                reported_model = payload.get('model') if isinstance(payload, dict) else None
                metadata = {
                    'attempts': attempt + 1,
                    'max_retries': max_retries,
                    'status': r.status_code,
                    **request_metadata,
                    **model_token_counts(usage),
                }
                if isinstance(reported_model, str) and len(reported_model) <= 160:
                    metadata['reported_model'] = reported_model
                if 'offered_tools' in request_metadata:
                    offered = set(request_metadata['offered_tools'].split(',')) - {''}
                    offered.update(tool_aliases)
                    submitted = cls._extract_tool_calls(payload)
                    if isinstance(submitted, list):
                        names = []
                        for call in submitted:
                            function = call.get('function') if isinstance(call, dict) else None
                            name = function.get('name') if isinstance(function, dict) else None
                            names.append(name if isinstance(name, str) and name in offered else '<unoffered>')
                        metadata['submitted_tools'] = ','.join(names)
                record_ai_operation(
                    operation=operation,
                    success=True,
                    duration_ms=duration_ms,
                    metadata=metadata,
                )
                return payload
            except requests.Timeout as e:
                AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                logger.warning(
                    "AI 调用超时: attempt=%s/%s timeout=%ss err=%s",
                    attempt + 1,
                    max_retries + 1,
                    timeout_seconds,
                    e,
                )
                if attempt < max_retries and _wait_to_retry(call_deadline, min(2 ** attempt, 4)):
                    attempt += 1
                    continue
                msg = f"AI 服务响应超时（>{timeout_seconds}s），请稍后重试。"
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(
                    operation=operation,
                    success=False,
                    duration_ms=duration_ms,
                    error_category='timeout',
                    metadata={**request_metadata, 'attempts': attempt + 1, 'max_retries': max_retries},
                )
                if raise_on_error:
                    raise AICallError(
                        msg,
                        status_code=504,
                        retryable=True,
                        error_category='timeout',
                    ) from e
                return None
            except requests.HTTPError as e:
                response = getattr(e, "response", None)
                status = response.status_code if response is not None else 502
                if status in {401, 402, 429}:
                    mark_api_key_unavailable(active_key, status_code=status)
                    if key_index + 1 < len(candidate_keys):
                        key_index += 1
                        logger.warning(
                            "AI API key failover: status=%s operation=%s switching to backup key (%s/%s)",
                            status, operation, key_index + 1, len(candidate_keys),
                        )
                        continue
                AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                retryable = status in {408, 409, 425, 429} or status >= 500
                logger.error("AI HTTP异常: status=%s retryable=%s detail=%s", status, retryable, detail)
                if retryable and attempt < max_retries and _wait_to_retry(call_deadline, min(2 ** attempt, 4)):
                    attempt += 1
                    continue
                if status == 429:
                    error_category = 'rate_limit'
                elif status >= 500:
                    error_category = 'upstream_5xx'
                elif status >= 400:
                    error_category = 'upstream_4xx'
                else:
                    error_category = 'upstream_http'
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(
                    operation=operation,
                    success=False,
                    duration_ms=duration_ms,
                    error_category=error_category,
                    metadata={**request_metadata, 'attempts': attempt + 1, 'status': status},
                )
                msg = "AI 服务暂时不可用，请稍后重试。" if retryable else "AI 服务请求失败，请检查模型配置。"
                if raise_on_error:
                    raise AICallError(
                        msg,
                        status_code=503 if retryable else 502,
                        retryable=retryable,
                        error_category=error_category,
                        upstream_status=status,
                    ) from e
                return None
            except requests.RequestException as e:
                AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                logger.warning("AI 网络异常: attempt=%s/%s err=%s", attempt + 1, max_retries + 1, e)
                if attempt < max_retries and _wait_to_retry(call_deadline, min(2 ** attempt, 4)):
                    attempt += 1
                    continue
                msg = "AI 网络连接异常，请稍后重试。"
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(
                    operation=operation,
                    success=False,
                    duration_ms=duration_ms,
                    error_category='network',
                    metadata={**request_metadata, 'attempts': attempt + 1, 'max_retries': max_retries},
                )
                if raise_on_error:
                    raise AICallError(
                        msg,
                        status_code=503,
                        retryable=True,
                        error_category='network',
                    ) from e
                return None
            except ValueError as e:
                category = 'incomplete' if isinstance(e, _IncompleteProviderStream) else 'invalid_json'
                logger.exception("AI 返回异常: category=%s error=%s", category, e)
                msg = "AI 服务返回格式异常，请稍后重试。"
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(
                    operation=operation,
                    success=False,
                    duration_ms=duration_ms,
                    error_category=category,
                    metadata={**request_metadata, 'attempts': attempt + 1},
                )
                if raise_on_error:
                    raise AICallError(
                        msg,
                        status_code=502,
                        retryable=True,
                        error_category=category,
                    ) from e
                return None
            except AIExecutionCancelled:
                raise
            except Exception as e:
                logger.exception("AI 调用异常: %s", e)
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(
                    operation=operation,
                    success=False,
                    duration_ms=duration_ms,
                    error_category='unexpected',
                    metadata={**request_metadata, 'attempts': attempt + 1},
                )
                if raise_on_error:
                    raise AICallError(
                        "AI 服务内部异常，请稍后重试。",
                        status_code=500,
                        retryable=False,
                        error_category='unexpected',
                    ) from e
                return None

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
                          raise_on_error=False):
        """
        强制模型输出符合 JSON Schema 的结构化数据。
        替代 regex-based extract_json()，消除 JSON 解析失败风险。

        强制工具调用时保留 tool_choice="required"，并对该请求关闭思考模式。
        """
        from ai_assistant.services.ulr_config import standalone_ulr
        from ai_assistant.services.dsh_generation import enabled, generate
        # The legacy DSH generation collector serializes user messages as text.
        if standalone_ulr() or (messages_contain_images(messages) and enabled(operation)):
            return cls._native_structured_output(messages, operation=operation, name=tool_name, schema=schema,
                description=tool_description, max_tokens=max_tokens, temperature=temperature, raise_on_error=raise_on_error)
        if enabled(operation):
            return generate(messages, operation, schema=schema, tool_name=tool_name, max_tokens=max_tokens, temperature=temperature)
        # DeepSeek/OpenAI function calling 要求 parameters schema 顶层 type 必须为 object，
        # 对于 array schema，自动包裹一层 object 并在提取后解包。
        _is_array_schema = schema.get('type') == 'array'
        if _is_array_schema:
            schema = {
                'type': 'object',
                'properties': {'items': schema},
                'required': ['items'],
            }

        tools = [cls._tool_def(tool_name, tool_description, schema)]
        response = cls.call_ai(
            messages=messages,
            tools=tools,
            tool_choice="required",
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
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(tool_executor, name, args)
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
        from .circuit_breaker import AICircuitBreaker, CircuitBreakerError
        from .config import get_model_tier_for_operation
        from .tool_run import ToolRunCoordinator
        from django.conf import settings as _settings
        from ai_assistant.services.dsh_scope import current_execution, check_execution
        from ai_assistant.services.ulr_config import standalone_ulr

        execution = current_execution() if standalone_ulr() else None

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
            if execution:
                llm_started = time.monotonic()
                round_ttft_ms = None
                text_emitted_this_round = 0

                def emit_text(delta):
                    nonlocal round_ttft_ms, text_emitted_this_round
                    check_execution(execution)
                    if round_ttft_ms is None:
                        round_ttft_ms = int((time.monotonic() - llm_started) * 1000)
                    text_emitted_this_round += len(delta)
                    if on_step:
                        on_step({"type": "text_delta", "delta": delta})

                check_execution(execution)
                response = cls.call_provider(
                    [*all_messages, coordinator.response_context()],
                    temperature, max_tokens, raise_on_error, operation, tools, tool_choice,
                    timeout_seconds=max(0.001, execution['deadline'] - time.monotonic()),
                    max_retries=0, on_text=emit_text,
                )
                check_execution(execution)
                choice = ((response or {}).get('choices') or [{}])[0]
                message = choice.get('message') or {}
                accumulated_text = message.get('content') or ''
                reasoning_content = message.get('reasoning_content') or ''
                tool_calls = message.get('tool_calls') or []
                finish_reason = choice.get('finish_reason')
            else:
                config = (
            get_vision_model_for_task(operation)
            if messages_contain_images(messages)
            else get_model_for_task(operation)
        )
                if not config['api_key']:
                    if on_step:
                        on_step({"type": "error", "message": "LLM_API_KEY 未设置"})
                    return {"content": "", "run_id": coordinator.run_id}

                try:
                    AICircuitBreaker.check(operation, model_tier=get_model_tier_for_operation(operation))
                except CircuitBreakerError:
                    if on_step:
                        on_step({"type": "error", "message": "AI 服务熔断中，请稍后重试"})
                    return {"content": "", "run_id": coordinator.run_id}

                body = cls._build_body(
                    config, [*all_messages, coordinator.response_context()],
                    temperature, max_tokens, tools, tool_choice, stream=True,
                )

                timeout_seconds = max(30, int(getattr(_settings, "LLM_REQUEST_TIMEOUT_SECONDS", 120) or 120))

                # Log request body (without full messages/tools for readability)
                _body_log = {k: v for k, v in body.items() if k not in ('messages', 'tools')}
                _body_log['tools_count'] = len(body.get('tools', []))
                logger.info(
                    "ai.call_ai_stream request: model=%s operation=%s round=%s msgs=%s body=%s",
                    config['model'], operation, round_i, len(all_messages), json.dumps(_body_log, ensure_ascii=False),
                )
                if round_i > 0:
                    for i, m in enumerate(all_messages):
                        role = m.get('role', '?')
                        tc = len(m.get('tool_calls', [])) if m.get('tool_calls') else 0
                        tcid = m.get('tool_call_id', '')
                        content_len = len(str(m.get('content', '')))
                        logger.info("  msg[%s] role=%s content_len=%s tool_calls=%s tool_call_id=%s", i, role, content_len, tc, tcid)

                # Debug: dump message format on follow-up rounds
                if round_i > 0:
                    for mi, m in enumerate(all_messages):
                        if m.get('role') == 'assistant' and m.get('tool_calls'):
                            logger.info("  follow-up assistant msg[%s] keys=%s has_reasoning=%s tc_count=%s",
                                        mi, list(m.keys()), 'reasoning_content' in m, len(m.get('tool_calls', [])))
                            # Log first tool_call structure
                            tc0 = m['tool_calls'][0] if m['tool_calls'] else {}
                            logger.info("  tc[0] keys=%s", list(tc0.keys()))

                llm_started = time.monotonic()
                round_ttft_ms = None
                try:
                    r = _session.post(
                        config['base_url'],
                        headers={
                            "Authorization": f"Bearer {config['api_key'].strip()}",
                            "Content-Type": "application/json",
                        },
                        json=body,
                        timeout=timeout_seconds,
                        stream=True,
                    )
                    r.raise_for_status()
                except Exception as e:
                    # Log full request body for 4xx errors
                    error_body = ""
                    try:
                        if hasattr(e, 'response') and e.response is not None:
                            error_body = e.response.text[:800]
                    except Exception:
                        pass
                    # Also dump the messages that caused the error
                    if round_i > 0:
                        for mi, m in enumerate(all_messages):
                            role = m.get('role', '?')
                            keys = list(m.keys())
                            tc = len(m.get('tool_calls', [])) if m.get('tool_calls') else 0
                            logger.error("  FAIL msg[%s] role=%s keys=%s tc=%s content_preview=%s",
                                         mi, role, keys, tc, str(m.get('content', ''))[:100])
                    logger.error("call_ai_with_streaming_tools HTTP error: operation=%s round=%s err=%s body=%s", operation, round_i, e, error_body)
                    AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                    if on_step:
                        on_step({"type": "error", "message": "AI 服务暂时不可用，请稍后重试"})
                    return {
                        "content": accumulated_text or "AI 服务暂时不可用，请稍后重试。",
                        "run_id": coordinator.run_id,
                    }

                # Consume SSE stream
                tool_calls_map = {}
                finish_reason = None
                reasoning_content = ""
                text_emitted_this_round = 0  # Track how much clean text was already emitted

                for line in r.iter_lines(decode_unicode=True):
                    if not line or not line.startswith('data: '):
                        continue
                    data_str = line[6:]
                    if data_str.strip() == '[DONE]':
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    choice = data.get('choices', [{}])[0]
                    delta = choice.get('delta', {})
                    finish_reason = choice.get('finish_reason') or finish_reason

                    # Capture reasoning_content for thinking mode (DeepSeek requires it in follow-up)
                    rc = delta.get('reasoning_content') or ''
                    if rc:
                        reasoning_content += rc

                    content = delta.get('content', '')
                    if content:
                        if round_ttft_ms is None:
                            round_ttft_ms = int((time.monotonic() - llm_started) * 1000)
                        accumulated_text += content
                        # 流式 DSML 过滤：如果在 DSML 块中（有 <龘 且未闭合），
                        # 暂不 emit，等完整后再一次性剥离+发送，防止 DSML 泄露到前端
                        in_dsml = cls._has_open_dsml(accumulated_text)
                        if not in_dsml:
                            clean_text = cls._strip_dsml(accumulated_text, withhold_partial_marker=True)
                            new_clean = clean_text[text_emitted_this_round:]
                            if new_clean and on_step:
                                on_step({"type": "text_delta", "delta": new_clean})
                            text_emitted_this_round = len(clean_text)

                    for tc_chunk in delta.get('tool_calls', []):
                        idx = tc_chunk.get('index', 0)
                        if idx not in tool_calls_map:
                            tool_calls_map[idx] = {
                                "id": tc_chunk.get('id', ''),
                                "type": "function",
                                "function": {"name": '', "arguments": ''},
                            }
                        tc = tool_calls_map[idx]
                        if tc_chunk.get('id'):
                            tc['id'] = tc_chunk['id']
                        func_chunk = tc_chunk.get('function', {})
                        if func_chunk.get('name'):
                            tc['function']['name'] = func_chunk['name']
                        if func_chunk.get('arguments'):
                            tc['function']['arguments'] += func_chunk['arguments']

                AICircuitBreaker.record_success(operation, model_tier=get_model_tier_for_operation(operation))

                tool_calls = [tool_calls_map[k] for k in sorted(tool_calls_map.keys())] if tool_calls_map else []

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

            if execution and not cls._complete_tool_round(finish_reason, tool_calls, tools, tool_choice):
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
                msg = (final_resp.get('choices', [{}])[0].get('message', {}) 
                       if 'choices' in final_resp else final_resp)
                final_text = msg.get('content') or ""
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

    @classmethod
    def call_ai_stream(cls, messages, temperature=0.7, max_tokens=8192, operation='general', max_retries=None):
        """流式返回 delta.content。只在输出首个片段前重试。"""
        started_at = time.monotonic()
        from ai_assistant.services.dsh_generation import enabled, generate
        if enabled(operation):
            yield generate(messages, operation, max_tokens=max_tokens, temperature=temperature)['text']
            return
        from .circuit_breaker import AICircuitBreaker, CircuitBreakerError
        from .config import get_model_tier_for_operation

        if max_retries is None:
            max_retries = getattr(settings, "LLM_REQUEST_MAX_RETRIES", 1)
        config = (
            get_vision_model_for_task(operation)
            if messages_contain_images(messages)
            else get_model_for_task(operation)
        )
        candidate_keys = ordered_api_keys(
            config.get('api_keys') or ([config['api_key']] if config.get('api_key') else ())
        )
        if not candidate_keys:
            record_ai_operation(operation=operation, success=False, duration_ms=0, error_category='config',
                                metadata={'reason': 'missing_api_key'})
            yield None
            return

        timeout_seconds = max(30, int(getattr(settings, "LLM_REQUEST_TIMEOUT_SECONDS", 120) or 120))
        call_deadline = started_at + timeout_seconds

        attempt = 0
        key_index = 0
        yielded_content = False
        while True:
            active_key = candidate_keys[key_index]

            try:
                AICircuitBreaker.check(operation, model_tier=get_model_tier_for_operation(operation))
            except CircuitBreakerError:
                record_ai_operation(operation=operation, success=False, duration_ms=0, error_category='circuit_open')
                yield None
                return

            body = cls._build_body(config, messages, temperature, max_tokens, None, None, stream=True)

            try:
                remaining_timeout = _remaining_provider_time(call_deadline)
                r = _session.post(
                    config['base_url'],
                    headers={
                        "Authorization": f"Bearer {active_key.strip()}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                    timeout=min(remaining_timeout, timeout_seconds),
                    stream=True,
                )
                with _provider_response_budget(r, call_deadline):
                    _remaining_provider_time(call_deadline)
                    r.raise_for_status()
                    for packet in cls._read_provider_stream(r, call_deadline):
                        try:
                            data = json.loads(packet)
                        except json.JSONDecodeError:
                            continue
                        choices = data.get('choices') or [{}]
                        content = (choices[0].get('delta') or {}).get('content')
                        if content:
                            yielded_content = True
                            yield content

                AICircuitBreaker.record_success(operation, model_tier=get_model_tier_for_operation(operation))
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(operation=operation, success=True, duration_ms=duration_ms, metadata={'stream': True})
                return
            except requests.Timeout as exc:
                AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                if not yielded_content and attempt < max_retries and _wait_to_retry(call_deadline, 2.0 ** attempt):
                    attempt += 1
                    continue
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(operation=operation, success=False, duration_ms=duration_ms, error_category='timeout', metadata={'stream': True})
                raise AICallError('AI 服务响应超时，请稍后重试。', status_code=504,
                                  retryable=not yielded_content, error_category='timeout') from exc
            except requests.HTTPError as e:
                response = getattr(e, "response", None)
                status = response.status_code if response is not None else 502
                if status in {401, 402, 429}:
                    mark_api_key_unavailable(active_key, status_code=status)
                    if not yielded_content and key_index + 1 < len(candidate_keys):
                        key_index += 1
                        logger.warning(
                            "call_ai_stream API key failover: status=%s operation=%s switching to backup key (%s/%s)",
                            status, operation, key_index + 1, len(candidate_keys),
                        )
                        continue
                AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                if not yielded_content and attempt < max_retries and _wait_to_retry(call_deadline, 2.0 ** attempt):
                    attempt += 1
                    continue
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(operation=operation, success=False, duration_ms=duration_ms, error_category='upstream_http', metadata={'stream': True})
                yield None
                return
            except requests.RequestException:
                AICircuitBreaker.record_failure(operation, model_tier=get_model_tier_for_operation(operation))
                if not yielded_content and attempt < max_retries and _wait_to_retry(call_deadline, 2.0 ** attempt):
                    attempt += 1
                    continue
                duration_ms = int((time.monotonic() - started_at) * 1000)
                record_ai_operation(operation=operation, success=False, duration_ms=duration_ms, error_category='network', metadata={'stream': True})
                yield None
                return

    @classmethod
    def simple_chat(cls, system_prompt, user_prompt, temperature=0.7, max_tokens=3000):
        """便捷的对话接口"""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]
        res = cls.call_ai(messages, temperature=temperature, max_tokens=max_tokens)
        if res and 'choices' in res:
            content = res['choices'][0]['message']['content']
            return content.strip() if content else None
        return None
