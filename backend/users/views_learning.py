import json
from time import monotonic

import requests
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from ai_engine.config import effective_llm_config, instance_codex_config
from ai_engine.external_provider import post_external_completion

from .learning import active_grants, usage_info, is_course_student, active_addons, cohort_info, has_referral_membership
from .models import LearningGrant


class LearningGrantSerializer(serializers.ModelSerializer):
    email = serializers.CharField(source='user.email', read_only=True)

    class Meta:
        model = LearningGrant
        fields = ('id', 'user', 'email', 'product', 'snapshot', 'source', 'starts_at', 'expires_at', 'revoked')
        read_only_fields = fields


class RetiredLearningCatalogView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({'detail': 'AI 加量已停止销售。'}, status=410)


class MyLearningAccessView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .workspaces.identity import account_user
        account = account_user(request.user)
        from django.db.models import Count, Q
        addons = active_addons(request.user).annotate(pending=Count('reservations', filter=Q(reservations__status='pending')))
        instance_source = {'instance_compute_source': 'local_codex'} if instance_codex_config() else {}
        return Response({**instance_source, 'ai_usage': usage_info(request.user),
                         'is_course_student': is_course_student(request.user),
                         'referral_membership_expires_at': account.referral_membership_expires_at if has_referral_membership(account) else None,
                         'cohort': cohort_info(request.user),
                         'addons': [{'id': grant.id, 'name': grant.snapshot.get('name', ''),
                                     'ai_calls': grant.ai_calls, 'used_calls': grant.used_calls, 'pending': grant.pending,
                                     'expires_at': grant.expires_at} for grant in addons],
                         'grants': LearningGrantSerializer(active_grants(request.user).select_related('user'), many=True).data})


class LLMTestThrottle(UserRateThrottle):
    rate = '10/min'
    scope = 'learning_llm_test'


class LLMTestView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [LLMTestThrottle]

    def post(self, request):
        config = effective_llm_config()
        if not config:
            raise ValidationError({'detail': '请填写 DeepSeek API Key 或启用本地 Codex 后再测试。'})

        local_codex = config['mode'] == 'local_codex'
        read_timeout, total_timeout = (60, 65) if local_codex else (15, 20)
        payload = {
            'model': config['model'],
            'messages': [{'role': 'user', 'content': 'Reply only with pong.' if local_codex else 'Ping'}],
            'max_tokens': 1,
            **({} if local_codex else {'thinking': {'type': 'disabled'}}),
            'stream': False,
        }
        provider_errors = {
            400: 'DeepSeek 拒绝了测试请求，请检查所选模型。',
            401: 'DeepSeek 未接受该密钥，请检查 API Key。',
            402: 'DeepSeek 账户余额不足。',
            403: 'DeepSeek 未授权该密钥访问所选模型。',
            404: 'DeepSeek 未找到所选模型。',
            429: 'DeepSeek 限制了请求，请稍后重试。',
        }
        started = monotonic()
        try:
            with post_external_completion(
                config,
                headers={'Authorization': f"Bearer {config['api_key']}", 'Content-Type': 'application/json'},
                json=payload, timeout=(5, read_timeout), stream=True,
            ) as response:
                if response.status_code != 200:
                    detail = ('本地 Codex 暂时无法完成连通性测试。' if local_codex
                              else provider_errors.get(response.status_code, 'DeepSeek 暂时无法完成连通性测试。'))
                    return Response({'detail': detail}, status=status.HTTP_502_BAD_GATEWAY)

                body = bytearray()
                for chunk in response.iter_content(chunk_size=1):
                    if monotonic() - started > total_timeout:
                        raise requests.Timeout
                    body.extend(chunk)
                    if len(body) > 64 * 1024:
                        raise ValueError('Completion probe response exceeds 64 KiB')
                result = json.loads(body)
                choices = result.get('choices') if isinstance(result, dict) else None
                choice = choices[0] if isinstance(choices, list) and choices else None
                if not isinstance(choice, dict) or not isinstance(choice.get('message'), dict):
                    raise ValueError('Invalid completion probe response')
        except requests.Timeout:
            detail = ('本地 Codex 响应超时，请检查本机网络或稍后重试。' if local_codex
                      else 'DeepSeek 响应超时，请稍后重试。')
            return Response({'detail': detail}, status=status.HTTP_502_BAD_GATEWAY)
        except requests.RequestException:
            detail = ('无法连接本地 Codex，请检查桥接是否已启动。' if local_codex
                      else '无法连接 DeepSeek，请检查网络。')
            return Response({'detail': detail}, status=status.HTTP_502_BAD_GATEWAY)
        except ValueError:
            provider_name = '本地 Codex' if local_codex else 'DeepSeek'
            return Response({'detail': f'{provider_name} 返回了无法识别的测试结果。'},
                            status=status.HTTP_502_BAD_GATEWAY)

        return Response({'ok': True, 'model': config['model'], 'latency_ms': round((monotonic() - started) * 1000)})
