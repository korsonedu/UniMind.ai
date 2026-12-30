import uuid
import logging
import re
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.http import JsonResponse
from django.http.request import split_domain_port
from django.views.debug import SafeExceptionReporterFilter
from rest_framework.exceptions import ValidationError


logger = logging.getLogger(__name__)

_LLM_POST_PATHS = {
    '/api/ai/chat/', '/api/ai/chat/stream/',
    '/api/ai/dsh/chat/', '/api/ai/dsh/chat/stream/',
    '/api/users/learning/llm-test/',
}
_LLM_PROJECT_PATH = re.compile(
    r'/api/ai/projects/[0-9]+/(?:'
    r'studio/(?:[0-9a-f-]+/submit-quiz/)?|'
    r'question-banks/[0-9a-f-]+/(?:items/[0-9a-f-]+/answer/|exam-submit/))'
)
_LLM_HEADERS = ('mode', 'api-key', 'base-url', 'model')
_LLM_META = {f'HTTP_X_UNIMIND_LLM_{suffix.upper().replace("-", "_")}' for suffix in _LLM_HEADERS}
_LLM_ASGI_HEADERS = {f'x-unimind-llm-{suffix}'.encode() for suffix in _LLM_HEADERS}
_LOCAL_HOSTS = {'127.0.0.1', 'localhost', '::1'}


class LLMExceptionReporterFilter(SafeExceptionReporterFilter):
    """Omit frame locals for requests that supplied a provider credential."""

    def get_traceback_frame_variables(self, request, frame):
        if (getattr(request, 'has_user_llm_credentials', False)
                or getattr(settings, 'UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN', '')):
            return []
        return super().get_traceback_frame_variables(request, frame)


class UserLLMConfigMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from ai_engine.config import instance_codex_config, parse_and_validate_user_llm_headers, use_user_llm_config

        custom_headers = _LLM_META.intersection(request.META)
        if not custom_headers:
            return self.get_response(request)

        headers = request.headers
        if 'HTTP_X_UNIMIND_LLM_API_KEY' in custom_headers:
            request.has_user_llm_credentials = True
        for name in custom_headers:
            request.META.pop(name)
        request.__dict__.pop('headers', None)
        if hasattr(request, 'scope'):
            request.scope['headers'] = [
                (name, value) for name, value in request.scope['headers']
                if name.lower().replace(b'_', b'-') not in _LLM_ASGI_HEADERS
            ]

        # Instance-wide compute is selected at startup by the local process owner.
        if instance_codex_config():
            return self.get_response(request)

        path = request.path_info
        if request.method != 'POST' or not (path in _LLM_POST_PATHS or _LLM_PROJECT_PATH.fullmatch(path)):
            return self.get_response(request)

        try:
            config = parse_and_validate_user_llm_headers(headers)
            if config and urlsplit(config['base_url']).hostname in _LOCAL_HOSTS:
                host, _ = split_domain_port(request.get_host())
                if host.strip('[]') not in _LOCAL_HOSTS or request.META.get('REMOTE_ADDR') not in ('127.0.0.1', '::1'):
                    raise ValidationError('本机模型服务需要连接同一台设备上的 UniMind 后端。')
        except ValidationError as exc:
            return JsonResponse({'detail': exc.detail}, status=400)

        with use_user_llm_config(config):
            return self.get_response(request)


class RequestIDMiddleware:
    """
    为每个请求生成/透传 request id，并回写到响应头 X-Request-ID。
    """

    header_name = "HTTP_X_REQUEST_ID"
    response_header = "X-Request-ID"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from ai_engine.config import instance_codex_config

        local_instance = bool(instance_codex_config())
        incoming_request_id = request.META.get(self.header_name)
        request_id = str(incoming_request_id).strip() if incoming_request_id else ""
        if not request_id:
            request_id = uuid.uuid4().hex

        request.request_id = request_id
        response = self.get_response(request)
        if (hasattr(request, 'scope') and getattr(response, 'streaming', False) and not response.is_async):
            from asgiref.sync import sync_to_async
            chunks = iter(response.streaming_content)
            read_chunk = sync_to_async(next, thread_sensitive=True)

            async def stream():
                while (chunk := await read_chunk(chunks, None)) is not None:
                    yield chunk

            response.streaming_content = stream()
        response[self.response_header] = request_id
        if local_instance:
            response['X-UniMind-Compute-Source'] = 'local_codex'
        return response


class APIExceptionMiddleware:
    """
    统一兜底 API 未捕获异常，确保返回 request_id 便于排查。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            return self.get_response(request)
        except Exception as exc:  # noqa: BLE001
            is_api_path = str(getattr(request, "path", "")).startswith("/api/")
            if not is_api_path:
                raise

            request_id = getattr(request, "request_id", None)
            logger.exception("Unhandled API exception path=%s request_id=%s", request.path, request_id)

            from django.conf import settings
            resp_data = {
                "error": "服务器内部错误",
                "code": "internal_server_error",
                "request_id": request_id,
            }
            if not getattr(settings, "IS_PROD", False):
                resp_data["details"] = {"exception": exc.__class__.__name__}

            resp = JsonResponse(resp_data, status=500)
            if request_id:
                resp["X-Request-ID"] = request_id
            return resp


class SecurityHeadersMiddleware:
    """添加安全响应头（等保二级）。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        frame_src = "frame-src 'self' blob:; " if getattr(response, "allow_blob_frames", False) else ""
        response["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: https:; "
            "media-src 'self' blob:; "
            "font-src 'self' data:; "
            "connect-src 'self' https: wss:; "
            f"{frame_src}"
            "frame-ancestors 'none'"
        )
        response["X-Content-Type-Options"] = "nosniff"
        response.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
        return response


class APIAccessLogMiddleware:
    """
    记录 API 访问日志（状态码、耗时、request_id）。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)

        is_api_path = str(getattr(request, "path", "")).startswith(("/api/", "/accounts/", "/account-api/", "/admin/"))
        if is_api_path:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            request_id = getattr(request, "request_id", "-")
            user = getattr(request, "user", None)
            username = "-"
            try:
                if user and getattr(user, "is_authenticated", False):
                    username = getattr(user, "username", "-") or "-"
            except Exception:  # noqa: BLE001
                username = "-"

            logger.info(
                "api_access method=%s path=%s status=%s duration_ms=%s request_id=%s user=%s content_length=%s",
                request.method,
                request.path,
                getattr(response, "status_code", "-"),
                duration_ms,
                request_id,
                username,
                request.META.get("CONTENT_LENGTH", "0"),
            )

        return response
