from rest_framework import generics, status, permissions
from rest_framework.response import Response
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.views import APIView
from django.db import transaction, IntegrityError
from django.utils.decorators import method_decorator
from django.contrib.auth import authenticate
from django.http import HttpResponse
from .serializers import (
    UserSerializer,
    RegisterSerializer,
)
from .models import User
from .login_sessions import LoginSession
from .permissions import IsPlatformAdmin, HasStudentFeature
from django.utils import timezone
from django.conf import settings
from django.utils.dateparse import parse_datetime
from core.rate_limit import rate_limit, _get_client_ip
from core.analytics import record_event
from quizzes.utils import safe_int as _safe_int
import datetime
import logging
import re


logger = logging.getLogger(__name__)
security_logger = logging.getLogger('core.security')

from users.permissions import IsMember, HasStudentFeature  # noqa: F401 — 向后兼容 re-export

class RegisterView(generics.CreateAPIView):
    queryset = User.objects.all()
    permission_classes = (AllowAny,)
    serializer_class = RegisterSerializer

    @method_decorator(rate_limit(key_prefix="register", max_requests=5, window_seconds=3600))
    def create(self, request, *args, **kwargs):
        try:
            with transaction.atomic():
                return super().create(request, *args, **kwargs)
        except IntegrityError as exc:
            from .accounts.services import is_verified_email_conflict
            if not is_verified_email_conflict(exc):
                raise
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '该邮箱已有账号，请直接登录'}) from exc

    def perform_create(self, serializer):
        email = str(self.request.data.get('email', '')).strip().lower()
        code = str(self.request.data.get('code', '')).strip()
        nickname = str(self.request.data.get('nickname', '')).strip()
        password = self.request.data.get('password', '')

        agreed_to_terms = self.request.data.get('agreed_to_terms', False)
        if agreed_to_terms is not True:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '请先阅读并同意用户协议和隐私政策'})

        if not email or not code or not password:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '邮箱、验证码、密码为必填项'})
        if len(password) < 8:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '密码至少需要 8 位'})
        if not re.search(r'[A-Z]', password) or not re.search(r'[0-9]', password):
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '密码需包含大写字母和数字'})

        if User.objects.filter(email__iexact=email, email_verified=True).exists() or User.objects.filter(
                email__iexact=email, email_verified=False, is_active=True, password__startswith='!').exists():
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '该邮箱已被注册'})

        from django.contrib.auth.hashers import check_password
        from django.core.cache import cache
        from datetime import timedelta

        cached = cache.get(f"verification_code:{email}")
        if not cached or not check_password(code, cached.get("code_hash", "")):
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '验证码错误或已过期'})

        sent_at = parse_datetime(cached["sent_at"]) if cached.get("sent_at") else None
        if sent_at and timezone.now() > sent_at + timedelta(minutes=10):
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'error': '验证码已过期，请重新发送'})

        cache.delete(f"verification_code:{email}")

        username_base = email.split('@')[0]
        username = username_base
        counter = 1
        while User.objects.filter(username=username).exists():
            username = f"{username_base}{counter}"
            counter += 1
        user = User.objects.create_user(username=username, email=email, password=password)
        if nickname:
            user.nickname = nickname
        user.email_verified = True
        user.agreed_to_terms = True
        user.agreed_to_terms_at = timezone.now()
        user.save()

        # Process referral code
        referral_code = str(self.request.data.get('referral_code', '')).strip()
        if 0 < len(referral_code) <= 20:
            from payments.services.referral import record_referral_signup
            record_referral_signup(user, referral_code.upper())

class UpdateProfileView(generics.UpdateAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]
    def get_object(self):
        return self.request.user


def is_native_login_request(request):
    return (request.headers.get('Origin') in settings.CAPACITOR_ALLOWED_ORIGINS
            and (request.is_secure() or not settings.IS_PROD))


def login_credentials(request, session):
    credentials = {'token': session.key}
    if request.data.get('remember_device') is True and is_native_login_request(request):
        credentials['refresh_token'] = session.remember_native_device()
    return credentials


class NativeSessionView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @staticmethod
    def credential(request):
        credential = request.data.get('refresh_token')
        if is_native_login_request(request) and isinstance(credential, str) and re.fullmatch(r'[0-9a-f]{64}', credential):
            return credential
        return None

    def post(self, request):
        credential = self.credential(request)
        token = LoginSession.renew_native_device(credential) if credential else None
        if not token:
            return Response({'detail': '登录已失效，请重新登录。'}, status=401, headers={'Cache-Control': 'no-store'})
        return Response({'token': token}, headers={'Cache-Control': 'no-store'})

    def delete(self, request):
        credential = self.credential(request)
        if credential:
            LoginSession.forget_native_device(credential)
        return Response(status=204)


class LoginView(APIView):
    permission_classes = (AllowAny,)

    @method_decorator(rate_limit(key_prefix="login", max_requests=10, window_seconds=300))
    def post(self, request, *args, **kwargs):
        login_id = request.data.get('email') or request.data.get('username') or ''
        password = request.data.get('password')
        logger.debug("Login attempt id=%s", login_id)

        if not login_id or not password:
            return Response({'error': '请提供邮箱和密码'}, status=status.HTTP_400_BAD_REQUEST)

        from django.core.exceptions import ValidationError
        from users.accounts.services import authenticate_account
        try:
            user = authenticate_account(request, str(login_id), password)
        except ValidationError as exc:
            target_user = User.objects.filter(username=login_id).first()
            if not target_user:
                target_user = User.objects.filter(email__iexact=login_id).first()
            locked = bool(target_user and target_user.locked_until and target_user.locked_until > timezone.now())
            return Response({'error': '；'.join(exc.messages), 'code': 'account_locked' if locked else 'invalid_credentials'},
                            status=423 if locked else 401)

        with transaction.atomic():
            User.objects.select_for_update().get(pk=user.pk)
            token = LoginSession.issue(user)
            credentials = login_credentials(request, token)
        record_event('user_login', user=user)

        # 异步预计算用户画像（用于自适应指令）
        try:
            from ai_assistant.tasks import precompute_user_profile
            precompute_user_profile.delay(user_id=user.id)
        except Exception:
            pass  # 异步任务失败不影响登录

        response = Response({
            **credentials,
            'user': UserSerializer(user).data
        }, headers={'Cache-Control': 'no-store'})
        is_secure = getattr(settings, 'IS_PROD', False)
        response.set_cookie(
            'auth_token', token.key,
            httponly=True,
            secure=is_secure,
            samesite='Lax',
            max_age=30 * 24 * 3600,
        )
        return response


class LoginByCodeView(APIView):
    """邮箱验证码登录（未注册则自动创建账号）。"""
    permission_classes = (AllowAny,)

    @method_decorator(rate_limit(key_prefix="login_by_code", max_requests=10, window_seconds=300))
    def post(self, request, *args, **kwargs):
        from core.models import SecurityAuditLog
        from django.contrib.auth.hashers import check_password
        from django.core.cache import cache

        email = str(request.data.get('email', '')).strip().lower()
        code = str(request.data.get('code', '')).strip()
        if not email or not code:
            return Response({'error': '请提供邮箱和验证码'}, status=status.HTTP_400_BAD_REQUEST)

        # 验证码校验
        cached = cache.get(f"verification_code:{email}")
        if not cached or not check_password(code, cached.get("code_hash", "")):
            return Response({'error': '验证码错误或已过期'}, status=status.HTTP_400_BAD_REQUEST)

        sent_at = parse_datetime(cached["sent_at"]) if cached.get("sent_at") else None
        if sent_at and timezone.now() > sent_at + datetime.timedelta(minutes=10):
            return Response({'error': '验证码已过期，请重新发送'}, status=status.HTTP_400_BAD_REQUEST)

        user = User.objects.filter(email__iexact=email, email_verified=True).first()
        if not user and User.objects.filter(email__iexact=email, email_verified=False, is_active=True,
                                            password__startswith='!').exists():
            return Response({'error': '该邮箱关联待验证的旧账号，请在已登录设备的设置中验证原邮箱，或联系管理员。'}, status=409)
        if not user and request.data.get('agreed_to_terms') is not True:
            return Response({'registration_required': True, 'error': '首次注册需同意用户协议和隐私政策，请使用新版注册页。'}, status=400)
        cache.delete(f"verification_code:{email}")

        client_ip = _get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')[:255]

        is_new = False

        if not user:
            # 自动注册
            is_new = True
            username_base = email.split('@')[0]
            username = username_base
            counter = 1
            while User.objects.filter(username=username).exists():
                username = f"{username_base}{counter}"
                counter += 1
            try:
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=username,
                        email=email,
                        password=None,
                    )
                    user.set_unusable_password()
                    user.nickname = username_base
                    user.email_verified = True
                    user.agreed_to_terms = True
                    user.agreed_to_terms_at = timezone.now()
                    user.save()
                    referral = str(request.data.get('referral_code') or '').strip().upper()
                    if 0 < len(referral) <= 20:
                        from payments.services.referral import record_referral_signup
                        record_referral_signup(user, referral)
            except IntegrityError as exc:
                from .accounts.services import is_verified_email_conflict
                if not is_verified_email_conflict(exc):
                    raise
                return Response({'error': '该邮箱已有账号，请直接登录'}, status=400)

        # 账号锁定检查
        if user.locked_until and user.locked_until > timezone.now():
            remaining = int((user.locked_until - timezone.now()).total_seconds() / 60) + 1
            return Response(
                {'error': f'账号已锁定，请 {remaining} 分钟后重试', 'code': 'account_locked'},
                status=status.HTTP_423_LOCKED,
            )

        # 登录成功
        if user.failed_login_count > 0 or user.locked_until:
            user.failed_login_count = 0
            user.locked_until = None
            user.save(update_fields=['failed_login_count', 'locked_until'])

        with transaction.atomic():
            User.objects.select_for_update().get(pk=user.pk)
            token = LoginSession.issue(user)
            credentials = login_credentials(request, token)

        user.last_login = timezone.now()
        user.save(update_fields=['last_login'])

        SecurityAuditLog.objects.create(
            event_type='login_success',
            user=user,
            ip_address=client_ip,
            user_agent=user_agent,
            detail='via verification code' + (' (new account)' if is_new else ''),
        )
        security_logger.info("login_by_code user=%s ip=%s new=%s", user.username, client_ip, is_new)
        record_event('user_login', user=user)

        try:
            from ai_assistant.tasks import precompute_user_profile
            precompute_user_profile.delay(user_id=user.id)
        except Exception:
            pass

        response = Response({
            **credentials,
            'user': UserSerializer(user).data,
            'is_new': is_new,
        }, headers={'Cache-Control': 'no-store'})
        is_secure = getattr(settings, 'IS_PROD', False)
        response.set_cookie(
            'auth_token', token.key,
            httponly=True,
            secure=is_secure,
            samesite='Lax',
            max_age=30 * 24 * 3600,
        )
        return response


class LogoutView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        endpoint = request.data.get('push_endpoint')
        if request.user.is_authenticated and isinstance(endpoint, str) and endpoint:
            from .models import PushSubscription
            from .workspaces.identity import account_learner_ids
            PushSubscription.objects.filter(user_id__in=account_learner_ids(request.user), endpoint=endpoint).delete()
        if request.auth:
            request.auth.delete()
        response = Response({'status': 'ok'})
        response.delete_cookie('auth_token', samesite='Lax')
        return response


class UserDetailView(generics.RetrieveAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        from users.workspaces.identity import account_user
        account = account_user(request.user)
        response.data['email'] = account.email
        response.data['has_password'] = account.has_usable_password()
        response.data['email_verified'] = account.email_verified
        return response

    def get_object(self):
        return self.request.user

class TourDismissView(generics.UpdateAPIView):
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user

    def patch(self, request, *args, **kwargs):
        user = self.get_object()
        if user.tour_dismissed_at is None:
            user.tour_dismissed_at = timezone.now()
            user.save(update_fields=['tour_dismissed_at'])
        return Response({'tour_dismissed_at': user.tour_dismissed_at})

def account_code_key(user, purpose, email):
    from django.utils.crypto import salted_hmac
    return 'account-code:' + salted_hmac('account-verify', f'{user.pk}:{purpose}:{user.email}:{email}').hexdigest()


def consume_account_code(user, purpose, email, code):
    from django.contrib.auth.hashers import check_password
    from django.core.cache import cache
    key = account_code_key(user, purpose, email)
    challenge = cache.get(key)
    if not code or not challenge or not check_password(str(code), challenge['code_hash']):
        return False
    return cache.delete(key)


class UpdateEmailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    @method_decorator(rate_limit(key_prefix="verify_email_change", max_requests=6, window_seconds=600))
    def patch(self, request):
        from rest_framework import serializers
        user = request.user
        email = serializers.EmailField(max_length=254).run_validation(request.data.get('email')).lower()
        if user.email_verified and email == user.email.lower():
            return Response({**UserSerializer(user).data, 'email': user.email})
        if not consume_account_code(user, 'change_email', email, request.data.get('code')):
            return Response({'error': '验证码错误或已过期'}, status=400)
        from .accounts.services import is_verified_email_conflict
        try:
            with transaction.atomic():
                if not User.objects.filter(pk=user.pk, email=user.email, is_active=True).update(email=email, email_verified=True):
                    return Response({'error': '邮箱已变更，请刷新后重试'}, status=409)
        except IntegrityError as exc:
            if not is_verified_email_conflict(exc):
                raise
            return Response({'error': '该邮箱已被注册'}, status=409)
        user.email = email
        user.email_verified = True
        return Response({**UserSerializer(user).data, 'email': email})


class UpdatePasswordView(generics.UpdateAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.request.user

    @method_decorator(rate_limit(key_prefix="verify_password_change", max_requests=6, window_seconds=600))
    @transaction.atomic
    def patch(self, request, *args, **kwargs):
        user = User.objects.select_for_update().get(pk=request.user.pk)
        old_p = request.data.get('old_password', '')
        new_p = request.data.get('new_password', '')
        from django.core.exceptions import ValidationError
        from users.accounts.forms import clean_account_password
        from core.security_audit import record_security_event
        try:
            clean_account_password(str(new_p))
        except ValidationError as exc:
            return Response({'error': '；'.join(exc.messages)}, status=400)
        if old_p and old_p == new_p:
            return Response({'error': '新密码不能与旧密码相同'}, status=400)
        first = not user.has_usable_password()
        if first and not (user.email_verified and consume_account_code(user, 'first_password', user.email, request.data.get('code'))):
            return Response({'error': '验证码错误或已过期'}, status=400)
        if first or user.check_password(old_p):
            user.set_password(new_p)
            user.save(update_fields=['password'])
            record_security_event('password_change', request=request, user=user, detail='authenticated_change')
            # 删除所有旧 token，使泄露的 token 失效，创建新 token 保持登录
            new_token = LoginSession.issue(user)
            resp = Response({'status': 'ok', **login_credentials(request, new_token)}, headers={'Cache-Control': 'no-store'})
            is_secure = getattr(settings, 'IS_PROD', False)
            resp.set_cookie(
                'auth_token', new_token.key,
                max_age=30 * 24 * 3600, httponly=True, secure=is_secure, samesite='Lax',
            )
            return resp
        return Response({'error': '旧密码错误'}, status=400)


class SendVerificationCodeView(APIView):
    """发送邮箱验证码。存入 Redis 缓存（10 分钟有效），不建用户。"""
    permission_classes = [AllowAny]

    @method_decorator(rate_limit(key_prefix="send_code", max_requests=3, window_seconds=600))
    def post(self, request):
        from rest_framework import serializers
        purpose = str(request.data.get('purpose', 'register')).strip()
        account_action = purpose in ('change_email', 'first_password', 'delete_account')
        email = str(request.data.get('email', '')).strip().lower()
        if account_action:
            from .workspaces.identity import account_user
            if not request.user.is_authenticated:
                return Response(status=401)
            account = account_user(request.user)
            if purpose != 'change_email':
                if not account.email or not account.email_verified or account.has_usable_password():
                    return Response({'error': '请使用当前密码验证身份'}, status=400)
                email = account.email
        email = serializers.EmailField(max_length=254).run_validation(email)
        existing_verified = User.objects.filter(email__iexact=email, email_verified=True).exists()
        if purpose == 'change_email' and existing_verified:
            return Response({'error': '该邮箱已被注册'}, status=409)

        if purpose == 'register' and existing_verified:
            if request.user.is_authenticated:
                return Response({'error': '该邮箱已被注册'}, status=400)

        from core.email_service import generate_verification_code, send_verification_email
        from django.contrib.auth.hashers import make_password
        from django.core.cache import cache

        code = generate_verification_code()
        cache.set(
            account_code_key(account, purpose, email) if account_action else f"verification_code:{email}",
            {
                "code_hash": make_password(code),
                "sent_at": timezone.now().isoformat(),
                "purpose": purpose,
                "is_existing": existing_verified,
            },
            timeout=600,
        )

        ok = send_verification_email(email, code)
        if not ok:
            return Response({'error': '验证码发送失败，请稍后重试'}, status=500)

        return Response({'status': 'ok', 'message': f'验证码已发送至 {email}，10 分钟内有效'})


class DiagnosticGenerateView(APIView):
    """生成诊断测试题目。"""
    permission_classes = [IsMember]

    def post(self, request):
        user = request.user
        if user.has_completed_initial_assessment:
            return Response({'error': '诊断已完成', 'status': 'already_completed'}, status=400)

        from core.utils import get_content_institution_id
        from quizzes.services.diagnostic_service import (
            generate_diagnostic_questions, DIAGNOSTIC_TIME_LIMIT_SECONDS,
        )
        questions = generate_diagnostic_questions(get_content_institution_id(request.user))

        if not questions:
            return Response({'error': '暂无可用知识点，请联系管理员'}, status=400)

        record_event('diagnostic_start', user=user)

        return Response({
            'questions': questions,
            'time_limit_seconds': DIAGNOSTIC_TIME_LIMIT_SECONDS,
        })


class DiagnosticSubmitView(APIView):
    """提交诊断答案，获取结果和学习计划。"""
    permission_classes = [IsMember]

    def post(self, request):
        from django.db import transaction

        answers = request.data.get('answers', [])
        if not answers:
            return Response({'error': '请提交答案'}, status=400)

        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if user.has_completed_initial_assessment and not request.data.get('is_reassessment'):
                return Response({'error': '诊断已完成'}, status=400)

            from quizzes.services.diagnostic_service import (
                grade_diagnostic_answers, initialize_memorix_from_diagnostic,
            )

            results, kp_scores = grade_diagnostic_answers(answers, user=request.user)
            initialize_memorix_from_diagnostic(user, kp_scores, results)

            # 标记诊断完成
            user.has_completed_initial_assessment = True
            user.save(update_fields=['has_completed_initial_assessment'])
        total_correct = sum(1 for r in results if r['is_correct'])
        return Response({
            'total_score': total_correct,
            'total_questions': len(results),
            'results': results,
        })


class DiagnosticReassessView(APIView):
    """POST /api/users/me/diagnostic/reassess/ — 生成重新评估题目，聚焦薄弱知识点。"""
    permission_classes = [IsMember]

    def post(self, request):
        user = request.user

        from quizzes.services.diagnostic_service import (
            generate_reassessment, DIAGNOSTIC_QUESTION_COUNT, DIAGNOSTIC_TIME_LIMIT_SECONDS,
        )
        questions = generate_reassessment(user)

        if not questions:
            return Response({'error': '复测已排除已掌握的知识点，当前题库暂无可用题目。'}, status=400)

        return Response({
            'questions': questions,
            'time_limit_seconds': DIAGNOSTIC_TIME_LIMIT_SECONDS,
            'is_reassessment': True,
            'notice': ('复测已排除已掌握的知识点，剩余题量不足，已按可用题目生成。'
                       if len(questions) < DIAGNOSTIC_QUESTION_COUNT else ''),
        })


# ──────────────────────────────────────────────
# 平台数据导出（仅超管）
# ──────────────────────────────────────────────

class AnalyticsExportView(APIView):
    """导出平台分析数据为 CSV，仅超管可见。

    GET /api/users/admin/analytics/export/?type=trends|events&days=30
    """
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        from datetime import date, timedelta
        from django.utils import timezone
        from django.http import StreamingHttpResponse
        from core.models import AnalyticsEvent, DailyPlatformStats

        kind = request.query_params.get('type', 'trends')
        if kind not in ('events', 'trends'):
            return Response({'error': '支持 trends 或 events。'}, status=400)
        last = timezone.localdate() - timedelta(days=int(kind == 'trends'))
        try:
            end = min(last, date.fromisoformat(request.query_params.get('end', str(last))))
            start = date.fromisoformat(request.query_params['start']) if 'start' in request.query_params else (
                end - timedelta(days=max(1, _safe_int(request.query_params.get('days'), 90)) - 1))
        except (ValueError, OverflowError):
            return Response({'error': '日期格式应为 YYYY-MM-DD。'}, status=400)
        if start > end:
            return Response({'error': '起始日期晚于可导出的截止日。'}, status=400)

        if kind == 'events':
            rows = AnalyticsEvent.objects.filter(created_at__date__range=(start, end)).select_related(
                'user', 'institution').order_by('-created_at', '-pk')
            dates = rows.dates('created_at', 'day')
        else:
            rows = DailyPlatformStats.objects.filter(date__range=(start, end)).order_by('-date')
            dates = rows.values_list('date', flat=True)
        dates = set(dates)
        missing = [start + timedelta(days=i) for i in range((end - start).days + 1)
                   if start + timedelta(days=i) not in dates]

        def stream():
            import csv
            import io
            buffer = io.StringIO()
            writer = csv.writer(buffer)

            def line(values):
                buffer.seek(0)
                buffer.truncate()
                writer.writerow(values)
                return buffer.getvalue()

            yield '\ufeff' + line(['实际首日', min(dates, default=None), '实际末日', max(dates, default=None),
                '数据行数', rows.count(), '所选起止', start, end, '无记录日期', ' '.join(map(str, missing))])
            if kind == 'events':
                yield line(['时间', '事件类型', '用户ID', '用户名', '机构ID', '机构名', '属性'])
                for event in rows.iterator(chunk_size=1000):
                    yield line([timezone.localtime(event.created_at), event.get_event_type_display(), event.user_id,
                        getattr(event.user, 'username', ''), event.institution_id, getattr(event.institution, 'name', ''),
                        str(event.properties)])
            else:
                for row in self._trends(rows, start, end):
                    yield line(row)

        response = StreamingHttpResponse(stream(), content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="{kind}_{start}_{end}.csv"'
        return response

    def _trends(self, rows, start, end):
        from core.business_metrics import learning_metrics, quiz_metrics
        columns = {'papers': '交卷数', 'answered': '已答题', 'graded': '已评题', 'passed': '达标题（60%）',
                   'pending': '待批题', 'failed': '失败题'}
        yield ['日期', '总用户', '新增用户', 'DAU', 'WAU', 'MAU', '总机构', '新增机构', '活跃机构',
               '诊断完成', 'AI对话', '成功对话请求数', '课程首次建档', '首次完课', 'PDF导出（未采集）',
               '次日登录留存', '7日登录留存', '30日登录留存',
               *[space + label for space in ('个人', '机构') for label in columns.values()],
               '有效播放人数', '同课跨日回访人数', '当日注册', '截至末日有学习结果', '跨日再次学习',
               '注册次日再次学习', '注册第7天再次学习', '注册第30天再次学习（观察期未满留空）']
        quizzes = quiz_metrics(start, end)
        learning = dict(learning_metrics(start, end))
        for s in rows.iterator():
            yield [s.date, s.total_users, s.new_users, s.dau, s.wau, s.mau, s.total_institutions,
                   s.new_institutions, s.active_institutions, s.diagnostic_completions, s.ai_chat_sessions,
                   s.ai_calls_total, s.course_views, s.course_completions, None,
                   s.day1_retention, s.day7_retention, s.day30_retention,
                   *[quizzes[s.date, org][key] for org in (False, True) for key in columns], *learning[s.date]]


# ──────────────────────────────────────────────
# 账户注销（个保法第47条）
# ──────────────────────────────────────────────

class AccountDeleteView(APIView):
    """注销当前用户账户。

    流程：
    1. 验证密码（或邮箱验证码）
    2. 匿名化个人数据（保留统计聚合）
    3. 删除关联的学习数据
    4. 停用账户
    5. 记录安全审计日志

    POST /api/users/me/delete/
    Body: { "password": "xxx" }  或  { "verification_code": "123456" }
    """
    permission_classes = [IsAuthenticated]

    @method_decorator(rate_limit(key_prefix="account_delete", max_requests=3, window_seconds=3600))
    def post(self, request):
        from django.core.cache import cache

        user = request.user
        password = request.data.get('password', '')
        verification_code = request.data.get('verification_code', '')

        # 验证身份
        if not password and not verification_code:
            return Response({'error': '请提供密码或验证码以确认操作'}, status=400)

        if password:
            if not user.has_usable_password() or not user.check_password(password):
                return Response({'error': '密码错误'}, status=400)
        elif user.has_usable_password() or not user.email_verified or not consume_account_code(
                user, 'delete_account', user.email, verification_code):
            return Response({'error': '验证码错误或已过期'}, status=400)

        from ai_assistant.services.dsh_runtime import quota_write_lock

        with quota_write_lock(), transaction.atomic():
            from .models import HistoricalFocusSettings, HistoricalUserProfile, PushSubscription

            from users.models_workspace import Workspace, WorkspaceDeparture
            from users.workspaces.views import audit
            account = user
            WorkspaceDeparture.objects.filter(user=account).delete()
            for space in Workspace.objects.select_for_update().filter(
                    memberships__user=account, memberships__role='admin', memberships__is_active=True).order_by('pk'):
                if not space.memberships.filter(role='admin', is_active=True, user__is_active=True).exclude(user=account).exists():
                    audit(account, space, 'workspace.handover.pending', str(space.pk))
                space.memberships.filter(user=account).update(is_active=False, is_current=False)
            identities = [account, *User.objects.filter(workspace_learner__account=account)]
            for user in identities:
                # 1. 匿名化个人数据
                user.username = f'deleted_{user.id}'
                user.email = ''
                user.nickname = ''
                user.bio = ''
                user.avatar_seed = ''
                user.avatar_photo = ''
                user.historical_verification_code = ''
                user.historical_verification_code_sent_at = None
                user.set_unusable_password()
                user.is_active = False
                user.email_verified = False
                user.is_member = False
                user.membership_tier = 'free'
                user.membership_expires_at = None
                user.is_superuser = False
                user.is_staff = False
                user.role = 'student'

                # 清空敏感字段
                user.historical_dashboard_config = {}

                user.save()

                # 2. 删除 Token（使所有登录态失效）
                Token.objects.filter(user=user).delete()
                PushSubscription.objects.filter(user=user).delete()

                # 3. 匿名化关联数据
                # 项目、笔记与 AI 对话历史
                from ai_assistant.models import (
                    AIChatMessage, AgentMemory, ActionCardInteraction, Conversation, ConversationProject, DshSubmission,
                    PrismMemory, TaskMemoryState, TaskMemoryObject,
                    UserProfile as AIUserProfile,
                )
                from notes.models import HistoricalAgentNoteBinding, Note, Notebook, NoteAISettings, Tag
                from .models import LearningSession
                ConversationProject.objects.filter(user=user).delete()
                from ai_assistant.models import AITrajectory
                AITrajectory.objects.filter(user=user).delete()
                Conversation.objects.filter(user=user).delete()
                DshSubmission.objects.filter(user=user).delete()
                user.ai_reservations.filter(status='pending').update(status='released')
                user.ai_reservations.update(response={'deleted': True})
                LearningSession.objects.filter(user=user).update(question_ids=[], course=None)
                HistoricalAgentNoteBinding.objects.filter(user=user).delete()
                Note.objects.filter(user=user).delete()
                Notebook.objects.filter(user=user).delete()
                NoteAISettings.objects.filter(user=user).delete()
                Tag.objects.filter(user=user).delete()
                TaskMemoryState.objects.filter(owner=user).delete()
                TaskMemoryObject.objects.filter(owner=user).delete()
                PrismMemory.objects.filter(owner=user).delete()
                AIChatMessage.objects.filter(user=user).delete()
                AgentMemory.objects.filter(user=user).delete()
                ActionCardInteraction.objects.filter(user=user).delete()
                HistoricalUserProfile.objects.filter(user=user).delete()
                AIUserProfile.objects.filter(user=user).delete()

                # 学习数据
                from quizzes.models import (
                    UserQuestionStatus, QuizExam, ReviewLog,
                    UserKnowledgeState, MemorixProfile, KnowledgePointAnnotation, PracticeSubmission,
                    StudentHealthSnapshot,
                )
                UserQuestionStatus.objects.filter(user=user).delete()
                QuizExam.objects.filter(user=user).delete()
                ReviewLog.objects.filter(user=user).delete()
                UserKnowledgeState.objects.filter(user=user).delete()
                MemorixProfile.objects.filter(user=user).delete()
                KnowledgePointAnnotation.objects.filter(user=user).delete()
                PracticeSubmission.objects.filter(user=user).delete()
                StudentHealthSnapshot.objects.filter(user=user).delete()

                from courses.models import LearningGoal
                from interviews.models import InterviewSession, ResumeRecord
                LearningGoal.objects.filter(user=user).delete()
                InterviewSession.objects.filter(user=user).delete()
                ResumeRecord.objects.filter(user=user).delete()

                # 其他关联
                from notifications.models import Notification
                Notification.objects.filter(recipient=user).delete()

                from study_room.models import StudySession, ChatMessage
                from .models import DailyPlan
                StudySession.objects.filter(user=user).delete()
                ChatMessage.objects.filter(user=user).delete()
                ChatMessage.objects.filter(related_plan__user=user).update(related_plan=None)
                DailyPlan.objects.filter(user=user).delete()
                HistoricalFocusSettings.objects.filter(user=user).delete()

                from faq_system.models import Answer, Question
                Answer.objects.filter(user=user).delete()
                Question.objects.filter(user=user).delete()

                # 4. 脱离机构
                user.institution = None
                user.institution_role = 'student'
                user.save(update_fields=['institution', 'institution_role'])

            profile_cache_keys = [f'user_profile:{identity.pk}' for identity in identities]
            transaction.on_commit(lambda: cache.delete_many(profile_cache_keys), robust=True)
            user = account

            # 5. 安全审计日志
            from core.models import SecurityAuditLog
            SecurityAuditLog.objects.create(
                user=None,  # user 已匿名化
                event_type='admin_action',
                ip_address=_get_client_ip(request),
                user_agent=request.META.get('HTTP_USER_AGENT', '')[:500],
                detail=f'Account {user.id} deleted and anonymized',
            )
            from ai_assistant.services.state.legacy_memory_cleanup import delete_legacy_mem0_data
            delete_legacy_mem0_data(identity.pk for identity in identities)

        security_logger.info(f'Account deleted: user_id={user.id}')

        return Response({'status': 'ok', 'message': '账户已注销'})


# ──────────────────────────────────────────────
# 数据导出（个保法第45条 - 数据可携带权）
# ──────────────────────────────────────────────

class DataExportView(APIView):
    """导出当前用户的账户资料、答题与考试记录、AI 对话、笔记、项目、学习任务和通知。

    GET /api/users/me/data-export/
    """
    permission_classes = [IsAuthenticated]

    @method_decorator(rate_limit(key_prefix="data_export", max_requests=5, window_seconds=3600))
    def get(self, request):
        import json
        from django.db.models import F
        from ai_assistant.models import AIChatMessage, ConversationProject, ProjectLearningTask
        from notes.models import Note, Notebook
        from notifications.models import Notification
        from quizzes.models import UserQuestionStatus, QuizExam
        from .models_workspace import WorkspaceLearner
        from .workspaces.identity import account_user

        user = account_user(request.user)
        spaces = dict(WorkspaceLearner.objects.filter(account=user).values_list('user_id', 'workspace_id'))
        user_ids = [user.pk, *spaces]
        workspace_id = F('user__workspace_learner__workspace_id')
        projects = ConversationProject.objects.filter(user_id__in=user_ids)
        data = {
            'export_info': {
                'user_id': user.id,
                'username': user.username,
                'exported_at': timezone.now().isoformat(),
                'version': '1.2',
            },
            'profile': {
                'username': user.username,
                'nickname': user.nickname,
                'email': user.email,
                'bio': user.bio,
                'role': user.role,
                'is_member': user.is_member,
                'membership_tier': user.membership_tier,
                'membership_expires_at': str(user.membership_expires_at) if user.membership_expires_at else None,
                'has_completed_initial_assessment': user.has_completed_initial_assessment,
                'date_joined': user.date_joined.isoformat(),
                'last_login': str(user.last_login) if user.last_login else None,
            },
            'notebooks': list(Notebook.objects.filter(user_id__in=user_ids).values(
                'id', 'name', 'parent_id', 'position', workspace_id=workspace_id,
            )),
            'notes': list(Note.objects.filter(user_id__in=user_ids).values(
                'id', 'notebook_id', 'title', 'content', 'is_favorite', 'deleted_at', 'created_at', 'updated_at',
                workspace_id=workspace_id,
            )),
            'projects': list(projects.values(
                'id', 'name', 'instructions', 'workbench_notebook_id', 'created_at', workspace_id=workspace_id,
            )),
            'learning_tasks': list(ProjectLearningTask.objects.filter(project__in=projects).values(
                'id', 'project_id', 'title', 'instructions', 'purpose', 'mode', 'exam_id', 'created_at',
                workspace_id=F('project__user__workspace_learner__workspace_id'),
            )),
        }

        # 答题记录
        uqs = UserQuestionStatus.objects.filter(user_id__in=user_ids)
        data['quiz_history'] = [
            {
                'question_id': s.question_id,
                'workspace_id': spaces.get(s.user_id),
                'is_favorite': s.is_favorite,
                'is_mastered': s.is_mastered,
                'reps': s.reps,
                'last_correct': s.last_correct if s.reps else None,
                'wrong_count': s.wrong_count,
                'last_review': str(s.last_review) if s.last_review else None,
                'stability': s.stability,
            }
            for s in uqs.iterator()
        ]

        # 考试记录
        exams = QuizExam.objects.filter(user_id__in=user_ids)
        data['exam_history'] = [
            {
                'exam_id': e.id,
                'workspace_id': spaces.get(e.user_id),
                'total_score': e.total_score,
                'max_score': e.max_score,
                'created_at': e.created_at.isoformat(),
            }
            for e in exams.iterator()
        ]

        # AI 对话
        messages = AIChatMessage.objects.filter(user_id__in=user_ids).select_related('bot').order_by('-timestamp', '-id')
        data['ai_conversations'] = [
            {
                'role': m.role,
                'content': m.content,
                'bot_type': m.bot.bot_type if m.bot_id else None,
                'conversation_id': m.conversation_id,
                'workspace_id': spaces.get(m.user_id),
                'created_at': m.timestamp.isoformat(),
            }
            for m in messages.iterator()
        ]

        # 通知
        notifs = Notification.objects.filter(recipient_id__in=user_ids).order_by('-created_at', '-id')
        data['notifications'] = [
            {
                'title': n.title,
                'message': n.content,
                'workspace_id': spaces.get(n.recipient_id),
                'is_read': n.is_read,
                'created_at': n.created_at.isoformat(),
            }
            for n in notifs.iterator()
        ]

        response = HttpResponse(
            json.dumps(data, ensure_ascii=False, indent=2, default=str),
            content_type='application/json; charset=utf-8',
        )
        response['Content-Disposition'] = f'attachment; filename="unimind_data_export_{user.id}.json"'
        return response


# ──────────────────────────────────────────────
# 头像代理（DiceBear API）
# ──────────────────────────────────────────────

class AvatarProxyView(APIView):
    """代理 DiceBear 头像请求，解决客户端网络不通问题。

    GET /api/users/avatar/<style>/<seed>/
    """
    permission_classes = [AllowAny]

    def get(self, request, style, seed):
        import httpx
        from django.http import HttpResponse

        allowed_styles = [
            'avataaars', 'big-ears', 'big-smile', 'bottts', 'fun-emoji',
            'icons', 'identicon', 'initials', 'lorelei', 'micah', 'adventurer', 'notionists',
            'miniavs', 'personas', 'pixel-art', 'thumbs',
        ]
        if style not in allowed_styles:
            return Response({'error': 'Invalid style'}, status=400)

        from hashlib import sha256
        url = f"https://api.dicebear.com/7.x/{style}/svg?seed={sha256(seed.encode()).hexdigest()}"
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.get(url)
                return HttpResponse(
                    resp.content,
                    content_type='image/svg+xml',
                    headers={'Cache-Control': 'public, max-age=86400'},
                )
        except Exception:
            return Response({'error': 'Avatar service unavailable'}, status=502)


# ── 签到 ──────────────────────────────────────────────

class UserCheckInView(APIView):
    """POST /api/users/me/checkin/ — 每日签到；GET 返回签到历史+当前 streak。"""
    permission_classes = [permissions.IsAuthenticated, HasStudentFeature]

    def get(self, request):
        from .models import DailyCheckIn
        from .serializers import DailyCheckInSerializer
        records = DailyCheckIn.objects.filter(user=request.user).order_by('-date')[:90]
        today = timezone.now().date()
        today_record = DailyCheckIn.objects.filter(user=request.user, date=today).first()
        return Response({
            'today_checked_in': today_record is not None,
            'current_streak': today_record.streak if today_record else 0,
            'history': DailyCheckInSerializer(records, many=True).data,
        })

    def post(self, request):
        from .models import DailyCheckIn
        from .serializers import DailyCheckInSerializer

        today = timezone.now().date()
        existing = DailyCheckIn.objects.filter(user=request.user, date=today).first()
        if existing:
            return Response({
                'message': '今日已签到',
                'created': False,
                'record': DailyCheckInSerializer(existing).data,
            })

        yesterday = today - datetime.timedelta(days=1)
        prev = DailyCheckIn.objects.filter(user=request.user, date=yesterday).first()
        streak = (prev.streak + 1) if prev else 1

        record = DailyCheckIn.objects.create(user=request.user, date=today, streak=streak)
        record_event('checkin', user=request.user, properties={'streak': streak})

        return Response({
            'message': f'签到成功！连续 {streak} 天',
            'created': True,
            'record': DailyCheckInSerializer(record).data,
        })


# ── PWA Push 订阅 ──────────────────────────────────────────

class PushSubscribeView(APIView):
    """POST /api/users/me/push-subscribe/ — 保存浏览器推送订阅。"""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from notifications.push import is_supported_push_endpoint
        from .models import PushSubscription
        from .workspaces.identity import account_user
        payload = request.data if isinstance(request.data, dict) else {}
        endpoint = payload.get('endpoint')
        keys = payload.get('keys')
        keys = keys if isinstance(keys, dict) else {}
        p256dh, auth = keys.get('p256dh'), keys.get('auth')
        if not all(isinstance(value, str) and value.strip() for value in (endpoint, p256dh, auth)):
            return Response({'error': '缺少 subscription 信息'}, status=400)
        endpoint = endpoint.strip()
        if not is_supported_push_endpoint(endpoint):
            return Response({'error': '不支持的浏览器推送地址。'}, status=400)

        with transaction.atomic():
            account = account_user(request.user)
            if not User.objects.select_for_update().filter(pk=account.pk, is_active=True).first():
                return Response({'error': '账号已停用。'}, status=403)
            PushSubscription.objects.update_or_create(
                endpoint=endpoint,
                defaults={'user': account, 'p256dh': p256dh.strip(), 'auth': auth.strip()},
            )
        return Response({'status': 'ok'})

    def delete(self, request):
        from .models import PushSubscription
        from .workspaces.identity import account_learner_ids
        endpoint = (request.data.get('endpoint') or '').strip()
        subscriptions = PushSubscription.objects.filter(user_id__in=account_learner_ids(request.user))
        if endpoint:
            subscriptions = subscriptions.filter(endpoint=endpoint)
        subscriptions.delete()
        return Response({'status': 'unsubscribed'})


# ── 成绩报告卡 ──────────────────────────────────────────────

def _build_report_data(user, date_from=None, date_to=None):
    """聚合学生报告卡全部数据。供小宇与教师学情报告复用。

    date_from / date_to: 可选日期范围过滤（用于教师查看指定时间段学生报告）。
    """
    from django.db.models import Count, Avg
    from quizzes.models import UserKnowledgeState, ReviewLog, QuizExam
    from quizzes.services.learning_stats import build_learning_stats
    from .models import DailyCheckIn

    now = timezone.now()
    # 确保 aware datetime（兼容 naive 输入）
    if date_from and timezone.is_naive(date_from):
        date_from = timezone.make_aware(date_from)
    if date_to and timezone.is_naive(date_to):
        date_to = timezone.make_aware(date_to)

    anchor = timezone.localdate(date_to or now)
    review_logs_qs = ReviewLog.objects.filter(user=user)
    if date_from and date_to:
        from django.db.models import Q
        review_logs_qs = review_logs_qs.filter(review_time__range=(date_from, date_to))
        counts = review_logs_qs.aggregate(
            total=Count('pk'), correct=Count('pk', filter=Q(grade__gte=2)),
            known=Count('question_ref'), distinct=Count('question_ref', distinct=True),
            unclassified=Count('question_ref', distinct=True, filter=Q(knowledge_point__isnull=True)),
        )
        total, correct = counts['total'], counts['correct']
        complete = counts['known'] == total
        # Historical mastery snapshots and question ids for legacy events are unavailable.
        stats = dict(total_attempts=total, last_correct_count=correct, wrong_question_count=total - correct,
                     last_accuracy=round(100 * correct / total, 1) if total else None,
                     attempted_questions=counts['distinct'] if complete else None, has_attempts=bool(total),
                     unclassified_questions=counts['unclassified'] if complete else None,
                     accuracy_basis='review_events', mastered_question_count=None, lifetime_accuracy=None,
                     mastery={'kp_count': None, 'mastered_kp_count': None}, study_streak_days=0)
        mastery_qs = UserKnowledgeState.objects.none()
    else:
        stats = build_learning_stats(user)
        mastery_qs = UserKnowledgeState.objects.filter(user=user)

    # 知识点雷达 — 按 subject 聚合 mastery 平均分
    mastery_qs = (
        mastery_qs.select_related('knowledge_point')
        .values('knowledge_point__subject')
        .annotate(avg_score=Avg('mastery_score'), kp_count=Count('id'))
        .order_by('knowledge_point__subject')
    )
    radar = [
        {
            'subject': m['knowledge_point__subject'] or '未分类',
            'avg_mastery': round(m['avg_score'], 1),
            'kp_count': m['kp_count'],
        }
        for m in mastery_qs
    ]

    # 近 7 天每日活动（有日期范围时基于 range 终点往前推 7 天）
    days = dict(review_logs_qs.filter(review_time__date__gte=anchor - datetime.timedelta(days=6))
                .values('review_time__date').annotate(n=Count('pk')).values_list('review_time__date', 'n'))
    daily = []
    for i in range(6, -1, -1):
        d = anchor - datetime.timedelta(days=i)
        daily.append({'date': d.isoformat(), 'count': days.get(d, 0)})
    if date_from and date_to:
        for day in review_logs_qs.values_list('review_time__date', flat=True).order_by('-review_time__date').distinct():
            if day != anchor - datetime.timedelta(days=stats['study_streak_days']):
                break
            stats['study_streak_days'] += 1

    # 签到 streak
    today_checkin = DailyCheckIn.objects.filter(user=user, date=anchor).first()
    checkin_streak = today_checkin.streak if today_checkin else 0

    # 最近 10 次考试
    exams_qs = QuizExam.objects.filter(user=user)
    if date_from and date_to:
        exams_qs = exams_qs.filter(created_at__range=(date_from, date_to))
    exams = exams_qs.order_by('-created_at')[:10]
    from quizzes.services.practice_results import exam_history_summary
    exam_list = [exam_history_summary(exam) for exam in exams]

    return {
        'student': {
            'id': user.id, 'nickname': user.nickname,
            'date_joined': user.date_joined.isoformat() if user.date_joined else None,
        },
        'stats': {
            'total_attempted': stats['total_attempts'],
            'total_distinct': stats['attempted_questions'],
            'correct_count': stats['last_correct_count'],
            'wrong_count': stats['wrong_question_count'],
            'mastered_count': stats['mastered_question_count'],
            'accuracy': stats['last_accuracy'] if date_from and date_to else (stats['last_accuracy'] or 0),
            'accuracy_basis': stats['accuracy_basis'],
            'last_accuracy': stats['last_accuracy'],
            'lifetime_accuracy': stats['lifetime_accuracy'],
            'attempted_questions': stats['attempted_questions'],
            'has_attempts': stats['has_attempts'],
            'unclassified_questions': stats['unclassified_questions'],
            'diagnostic_mastered_count': stats['mastery']['mastered_kp_count'],
            'diagnostic_kp_count': stats['mastery']['kp_count'],
            'study_streak': stats['study_streak_days'],
            'checkin_streak': checkin_streak,
        },
        'radar': radar,
        'daily_activity': daily,
        'exams': exam_list,
    }
