from django.conf import settings
from rest_framework import serializers
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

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
        addons = active_addons(request.user)
        return Response({'ai_usage': usage_info(request.user),
                         'is_course_student': is_course_student(request.user),
                         'referral_membership_expires_at': account.referral_membership_expires_at if has_referral_membership(account) else None,
                         'cohort': cohort_info(request.user),
                         'addons': [{'id': grant.id, 'name': grant.snapshot.get('name', ''),
                                     'ai_calls': grant.ai_calls, 'used_calls': grant.used_calls,
                                     'expires_at': grant.expires_at} for grant in addons],
                         'grants': LearningGrantSerializer(active_grants(request.user).select_related('user'), many=True).data})
