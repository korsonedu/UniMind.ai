from rest_framework import generics

from core.utils import apply_institution_filter
from courses.access import HasFullCourseAccess
from users.permissions import IsAdminWriteMemberRead
from .models import Article
from .serializers import ArticleSerializer


class ArticleDetailView(generics.RetrieveAPIView):
    queryset = Article.objects.all()
    serializer_class = ArticleSerializer
    permission_classes = [IsAdminWriteMemberRead, HasFullCourseAccess]

    def get_queryset(self):
        return apply_institution_filter(super().get_queryset(), self.request.user, self.request)
