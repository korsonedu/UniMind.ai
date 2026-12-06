import base64
import hashlib
import json
import re
import secrets
import time
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse, RawPostDataException
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from rest_framework.decorators import api_view
from rest_framework.response import Response
from core.analytics import record_event
from core.rate_limit import rate_limit
from users.login_sessions import LoginSession, NATIVE_REFRESH_LIFETIME
from users.models import User
from users.permissions import is_member_or_admin
from .views import set_platform_cookie

VALUE = re.compile(r'[A-Za-z0-9_-]{43}\Z')
REQUEST_TTL = 180
CODE_TTL = 60
REFRESH_COOKIE = 'desktop_refresh'
SESSION_PATH = '/api/users/desktop-auth/session/'


def error(message='登录请求已失效，请返回 UniMind 重新登录。', status=400):
    return JsonResponse({'error': message}, status=status)


def desktop_api(view):
    @wraps(view)
    def wrapped(request):
        origin = f'{request.scheme}://{request.get_host()}'
        if (origin != settings.ACCOUNT_UNIMIND_ORIGIN
                or request.headers.get('Origin', origin) != origin
                or request.headers.get('Sec-Fetch-Site') == 'cross-site'):
            return error('账号请求来源不正确。', 403)
        if request.content_type != 'application/json':
            return error('请使用 JSON 请求。', 415)
        try:
            length = int(request.META.get('CONTENT_LENGTH') or 0)
            if length > 1024:
                return error('登录请求过大。', 413)
            body = request.read(1025)
            if len(body) > 1024:
                return error('登录请求过大。', 413)
            data = json.loads(body)
        except (ValueError, UnicodeDecodeError, RawPostDataException):
            return error('登录请求不正确。')
        if not isinstance(data, dict):
            return error('登录请求不正确。')
        return view(request, data)
    return wrapped


def valid_values(data, *keys):
    return set(data) == set(keys) and all(isinstance(data.get(k), str) and VALUE.fullmatch(data[k]) for k in keys)


@csrf_exempt
@require_POST
@desktop_api
@rate_limit('desktop_start', 10, 300)
def start(request, data):
    if not valid_values(data, 'state', 'code_challenge'):
        return error('登录校验参数不正确。')
    request_id = secrets.token_urlsafe(32)
    try:
        stored = cache.add('desktop_request:' + request_id, {**data, 'expires_at': time.time() + REQUEST_TTL}, timeout=REQUEST_TTL)
    except Exception:
        return error('登录服务暂不可用，请稍后重试。', 503)
    if not stored:
        return error('登录服务暂不可用，请稍后重试。', 503)
    return JsonResponse({'request_id': request_id, 'expires_in': REQUEST_TTL})


def legacy_confirm(request, request_id=None):
    request_id = request_id or request.POST.get('request') or request.GET.get('request', '')
    return redirect(settings.ACCOUNT_UNIMIND_ORIGIN + '/desktop-auth?' + urlencode({'request': request_id}))


@api_view(['GET', 'POST'])
@rate_limit('desktop_confirm', 20, 300, methods={'POST'})
def confirm(request):
    request_id = request.data.get('request') if request.method == 'POST' else request.query_params.get('request')
    if not isinstance(request_id, str) or not VALUE.fullmatch(request_id):
        return error()
    try:
        ticket = cache.get('desktop_request:' + request_id)
    except Exception:
        return error('登录服务暂不可用，请稍后重试。', 503)
    if not ticket or ticket['expires_at'] <= time.time():
        return error()
    if request.method == 'GET':
        return Response({'user': {'id': request.user.pk, 'nickname': request.user.nickname or request.user.username, 'email': request.user.email}})
    if str(request.data.get('account_id', '')) != str(request.user.pk):
        return error('账号已变化，请刷新页面后重新选择。')
    with transaction.atomic():
        user = User.objects.select_for_update().filter(pk=request.user.pk).first()
        if (ticket['expires_at'] <= time.time() or not is_member_or_admin(user)
                or user.account_session_version != request.user.account_session_version
                or (user.locked_until and user.locked_until > timezone.now())):
            return error()
        code = secrets.token_urlsafe(32)
        try:
            if not cache.add('desktop_confirmed:' + request_id, True, timeout=REQUEST_TTL):
                return error('此登录请求已确认，请返回 UniMind；需要重新登录时请在 App 中重新开始。')
            if not cache.add('desktop_code:' + code, {
                'request_id': request_id, 'user_id': user.pk, 'version': user.account_session_version,
                'expires_at': min(ticket['expires_at'], time.time() + CODE_TTL),
            }, timeout=CODE_TTL):
                return error('登录服务暂不可用，请重新开始。', 503)
        except Exception:
            return error('登录服务暂不可用，请重新开始。', 503)
    callback = 'unimind://auth/callback?' + urlencode({'code': code, 'state': ticket['state']})
    return Response({'callback': callback})


@csrf_exempt
@require_POST
@desktop_api
@rate_limit('desktop_exchange', 20, 300)
def exchange(request, data):
    if not valid_values(data, 'code', 'code_verifier'):
        return error('登录校验参数不正确。')
    try:
        record = cache.get('desktop_code:' + data['code'])
        ticket = cache.get('desktop_request:' + record['request_id']) if record else None
    except Exception:
        return error('登录服务暂不可用，请稍后重试。', 503)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(data['code_verifier'].encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    if (not ticket or record['expires_at'] <= time.time() or ticket['expires_at'] <= time.time()
            or not secrets.compare_digest(challenge, ticket['code_challenge'])):
        return error()
    with transaction.atomic():
        user = User.objects.select_for_update().filter(pk=record['user_id']).first()
        if (record['expires_at'] <= time.time() or ticket['expires_at'] <= time.time()
                or not is_member_or_admin(user) or user.account_session_version != record['version']
                or (user.locked_until and user.locked_until > timezone.now())):
            return error()
        try:
            if not cache.add('desktop_used:' + data['code'], True, timeout=REQUEST_TTL + CODE_TTL):
                return error()
        except Exception:
            return error('登录服务暂不可用，请稍后重试。', 503)
        token = LoginSession.issue(user)
        record_event('user_login', user=user)
        response = JsonResponse({'ok': True})
        set_platform_cookie(response, token.key)
        if request.headers.get('X-UniMind-Remember-Device') == '1':
            set_refresh_cookie(response, token.remember_native_device())
        return response


def set_refresh_cookie(response, credential):
    response.set_cookie(REFRESH_COOKIE, credential, path=SESSION_PATH,
                        max_age=int(NATIVE_REFRESH_LIFETIME.total_seconds()),
                        httponly=True, secure=settings.SESSION_COOKIE_SECURE, samesite='Strict')


@csrf_exempt
@require_http_methods(['POST', 'DELETE'])
@desktop_api
@rate_limit('desktop_session', 60, 300, methods={'POST'})
def device_session(request, data):
    if data:
        return error('登录校验参数不正确。')
    credential = request.COOKIES.get(REFRESH_COOKIE, '')
    has_credential = re.fullmatch(r'[0-9a-f]{64}', credential)
    if request.method == 'DELETE':
        if has_credential:
            LoginSession.forget_native_device(credential)
        key = request.COOKIES.get('auth_token', '')
        if re.fullmatch(r'[0-9a-f]{64}', key):
            LoginSession.objects.filter(pk=key).delete()
        response = JsonResponse({'ok': True})
        response.delete_cookie('auth_token', samesite='Lax')
        response.delete_cookie(REFRESH_COOKIE, path=SESSION_PATH, samesite='Strict')
        return response
    key = LoginSession.renew_native_device(credential) if has_credential else None
    if not key:
        return error('登录已失效，请重新登录。', 401)
    response = JsonResponse({'ok': True})
    set_platform_cookie(response, key)
    set_refresh_cookie(response, credential)
    return response
