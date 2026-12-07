from rest_framework import generics
from django.db.models import Count, Q

from .models import CourseTag
from .serializers import CourseTagSerializer
from users.permissions import IsMember
from core.utils import apply_institution_filter


class TagListView(generics.ListAPIView):
    serializer_class = CourseTagSerializer

    permission_classes = [IsMember]

    def get_queryset(self):
        from .access import visible_courses, has_full_course_access
        visible = visible_courses(self.request)
        tags = apply_institution_filter(CourseTag.objects.all(), self.request.user, self.request)
        if not has_full_course_access(self.request.user):
            tags = tags.filter(course_relations__course__in=visible).distinct()
        return tags.annotate(course_count=Count('course_relations', filter=Q(course_relations__course__in=visible)))
