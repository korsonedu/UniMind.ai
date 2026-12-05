from django.conf import settings
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny

from .permissions import is_platform_admin


class RetiredInstitutionView(APIView):
    """已退出的机构/激活/API 销售入口，不读取或修改历史数据。"""
    authentication_classes = []
    permission_classes = [AllowAny]

    def _retired(self, request, *args, **kwargs):
        return Response({'detail': '该入口已停用，请在 UniMind.ai 使用个人账号。'}, status=410)

    get = post = put = patch = delete = _retired


class InstitutionFeatureView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from users.feature_access import learning_features
        from courses.access import has_full_course_access
        user = request.user
        features = learning_features(user)
        if settings.UNIMIND_LEARNING_MEMORY_CONNECTORS and 'ai.assistant' in features:
            features.append('learning.memory.connectors')
        from users.workspaces.access import membership_for
        member = membership_for(user)
        return Response({'is_platform_admin': is_platform_admin(user),
                         'has_course_catalog': bool(member) and has_full_course_access(user),
                         'features': features})
