"""Validated transports for DeepSeek and the desktop Codex loopback bridge."""

import logging
import time
from contextlib import ExitStack, contextmanager
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import requests
from django.conf import settings

from . import AIExecutionCancelled
from .transport import CancellableHTTPAdapter, ProviderTimeout, request_timeout_category, without_provider_attempt


_LOCAL_BRIDGE_DISABLED = '本地 Codex 需要在同一设备启动后端，并启用本地 Codex 桥接。'
_CODEX_EXECUTIONS_PATH = '/v1/executions'
_CODEX_POLL_INTERVAL_SECONDS = 0.5
logger = logging.getLogger(__name__)


def normalize_external_completion_url(url, mode, *, local_codex_allowed=None):
    if (
        not url or len(url) > 2048
        or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in url)
        or any(character in url for character in '\\?#')
    ):
        raise ValueError(_LOCAL_BRIDGE_DISABLED)
    if local_codex_allowed is None:
        local_codex_allowed = (
            settings.DEBUG and not settings.IS_PROD
            and getattr(settings, 'UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED', False)
        )
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if not (
            mode == 'local_codex' and local_codex_allowed
            and parsed.scheme == 'http' and parsed.hostname == '127.0.0.1'
            and parsed.username is None and port
            and parsed.path.rstrip('/') in {'/v1', '/v1/chat/completions'}
        ):
            raise ValueError
    except ValueError:
        raise ValueError(_LOCAL_BRIDGE_DISABLED) from None
    return f'http://127.0.0.1:{port}/v1/chat/completions'


@contextmanager
def post_external_completion(config, *, headers, json, timeout: tuple[float, float], stream=False):
    source = config.get('credential_source') or config['mode']
    if source == 'local_codex':
        target = _verified_completion_url(config)
        with _send_external_request('POST', target, headers=headers, payload=json, timeout=timeout, stream=stream) as response:
            yield response
        return

    from .config import DEFAULT_BASE_URL

    if source != 'user_api_key' or config['base_url'] != DEFAULT_BASE_URL:
        raise ValueError('Invalid DeepSeek endpoint')
    # A request-local session keeps user credentials out of proxy, netrc and shared cookie state.
    with requests.Session() as session:
        session.trust_env = False
        session.mount('https://', CancellableHTTPAdapter())
        with session.post(
            DEFAULT_BASE_URL, headers=headers, json=json, timeout=timeout, stream=stream,
            allow_redirects=False,
        ) as response:
            if 300 <= response.status_code < 400:
                raise requests.RequestException('DeepSeek returned a redirect')
            yield response


def _verified_completion_url(config):
    try:
        return normalize_external_completion_url(
            config['base_url'], config.get('credential_source') or config['mode'],
        )
    except ValueError:
        raise requests.RequestException('模型地址验证失败。') from None


def _send_external_request(method, target, *, headers, timeout, payload=None, stream=False):
    host = urlsplit(target).netloc
    adapter = CancellableHTTPAdapter()
    with ExitStack() as cleanup:
        cleanup.callback(adapter.close)
        try:
            request = requests.Request(method, target, headers={**headers, 'Host': host}, json=payload).prepare()
            # Bypass Session-level proxy configuration and redirect handling.
            response = adapter.send(request, timeout=timeout, stream=stream)
        except ProviderTimeout:
            raise
        except requests.ConnectTimeout:
            raise requests.ConnectTimeout('模型服务连接超时。') from None
        except requests.ReadTimeout:
            raise requests.ReadTimeout('模型服务响应超时。') from None
        except requests.Timeout:
            raise requests.Timeout('模型服务响应超时。') from None
        except requests.ConnectionError as exc:
            if request_timeout_category(exc) == 'read_idle_timeout':
                raise requests.ReadTimeout('模型服务响应超时。') from None
            raise requests.ConnectionError('模型服务连接失败。') from None
        except requests.RequestException:
            raise requests.RequestException('模型服务连接失败。') from None
        if 300 <= response.status_code < 400:
            response.close()
            raise requests.RequestException('模型服务返回了重定向。')
        response_cleanup = cleanup.pop_all()

    close_response = response.close

    def close():
        try:
            close_response()
        finally:
            response_cleanup.close()

    response.close = close
    return response


def local_codex_attempt_headers(headers, attempt):
    """Forward correlation and bound the local subprocess with the caller's remaining budget."""
    from .observability import normalize_trace_id, runtime_observation

    context = runtime_observation.get()
    identifiers = {
        'Build-Id': context.get('build_id'),
        'Block-Code': context.get('block_code'),
        'Attempt-Id': context.get('block_attempt_id') or context.get('attempt_id'),
    }
    if 'execution_id' not in attempt.trace:
        attempt.trace['execution_id'] = str(uuid4())
    return {
        **headers,
        'X-UniMind-Execution-Id': attempt.trace['execution_id'],
        'X-UniMind-Attempt-Timeout-Ms': str(max(1, int(attempt.remaining() * 1000))),
        **{f'X-UniMind-{key}': value for key, raw in identifiers.items() if (value := normalize_trace_id(raw))},
    }


class CodexExecutionError(Exception):
    """A failed asynchronous execution whose HTTP status query succeeded."""

    def __init__(self, error_category, *, upstream_status, retry_after=None):
        super().__init__('本地 Codex 执行未完成。')
        self.error_category = error_category
        self.upstream_status = upstream_status
        self.retry_after = retry_after
        self.retryable = error_category in {'rate_limit', 'upstream_5xx'}
        self.status_code = 503 if self.retryable else 502


def _check_codex_execution_result(envelope):
    if envelope['status'] == 'completed':
        result = envelope.get('result')
        if not isinstance(result, dict):
            raise ValueError('本地 Codex 未返回完整执行结果。')
        return result
    if envelope['status'] == 'cancelled':
        raise AIExecutionCancelled('本地 Codex 执行已取消。')
    error = envelope.get('error')
    if not isinstance(error, dict):
        raise ValueError('本地 Codex 未返回执行失败原因。')
    code = error.get('code')
    if code == 'attempt_deadline_exceeded':
        raise ProviderTimeout(code)
    status = error.get('status')
    if type(status) is not int or not 400 <= status <= 599:
        raise ValueError('本地 Codex 执行失败状态无效。')
    category = (
        'invalid_json' if code == 'invalid_json'
        else 'rate_limit' if status == 429
        else 'upstream_5xx' if status >= 500
        else 'upstream_4xx'
    )
    raise CodexExecutionError(category, upstream_status=status, retry_after=error.get('retry_after'))


def run_codex_execution(config, *, headers, json, attempt):
    """Submit and query one bridge execution. A submission 404 identifies the legacy bridge."""
    if (config.get('credential_source') or config.get('mode')) != 'local_codex':
        raise ValueError('异步执行仅对本地 Codex 桥接启用。')
    completion_url = urlsplit(_verified_completion_url(config))
    submit_url = urlunsplit(completion_url._replace(path=_CODEX_EXECUTIONS_PATH))
    headers = local_codex_attempt_headers(headers, attempt)
    execution_id = headers['X-UniMind-Execution-Id']
    execution_url = f'{submit_url}/{execution_id}'

    def request(method, target, expected_status, *, payload=None, allow_missing=False, reconcile=False):
        connect_timeout, read_timeout = attempt.request_timeout()
        if reconcile:
            connect_timeout, read_timeout = min(connect_timeout, 0.25), min(read_timeout, 0.5)
        with _send_external_request(method, target, headers=headers, payload=payload,
                                    timeout=(connect_timeout, read_timeout), stream=True) as response:
            attempt.mark('response_headers_at')
            if allow_missing and response.status_code == 404:
                return None
            response.raise_for_status()
            if response.status_code != expected_status:
                raise ValueError('本地 Codex 执行接口返回状态无效。')
            envelope = response.json()
        attempt.check_deadline()
        if (not isinstance(envelope, dict) or envelope.get('execution_id') != execution_id
                or envelope.get('status') not in {'in_progress', 'completed', 'failed', 'cancelled'}):
            raise ValueError('本地 Codex 执行接口响应无效。')
        return envelope

    def poll(*, allow_missing=False, reconcile=False):
        try:
            return request('GET', execution_url, 200, allow_missing=allow_missing, reconcile=reconcile)
        except ProviderTimeout:
            raise
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
            # The execution outlives a failed status connection. Query its original ID once more.
            return request('GET', execution_url, 200, allow_missing=allow_missing, reconcile=True)

    settled = False
    try:
        try:
            accepted = request('POST', submit_url, 202, payload=json, allow_missing=True)
        except ProviderTimeout:
            raise
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as submit_error:
            # The request may have created the job even when its reply was lost.
            envelope = poll(allow_missing=True, reconcile=True)
            if envelope is None:
                raise submit_error
        except requests.HTTPError:
            # The bridge rejects the submission before starting a CLI.
            settled = True
            raise
        else:
            if accepted is None:
                settled = True
                return None
            envelope = poll()

        while True:
            progress = envelope.get('progress')
            if isinstance(progress, dict):
                if progress.get('first_cli_event_at'):
                    attempt.mark('first_cli_event_at')
                if progress.get('first_reasoning_at') and 'first_reasoning_at' not in attempt.trace:
                    attempt.mark('first_reasoning_at')
                    attempt.emit_reasoning()
            if envelope['status'] != 'in_progress':
                settled = True
                return _check_codex_execution_result(envelope)
            time.sleep(min(_CODEX_POLL_INTERVAL_SECONDS, max(0, attempt.remaining())))
            envelope = poll()
    finally:
        if not settled:
            # A separate bounded control request can stop a detached CLI after
            # the generation deadline. The bridge also enforces its own cutoff.
            with without_provider_attempt():
                try:
                    with _send_external_request('POST', f'{execution_url}/cancel', headers=headers,
                                                timeout=(0.25, 0.5), stream=True) as response:
                        response.raise_for_status()
                    logger.info('codex.execution_cancel execution_id=%s status=%s', execution_id, response.status_code)
                except requests.RequestException:
                    logger.warning('codex.execution_cancel execution_id=%s status=unconfirmed', execution_id)
