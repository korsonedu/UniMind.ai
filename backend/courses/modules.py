from django.db.models import Count
from django.db.models.deletion import ProtectedError
from rest_framework import generics

from core.utils import apply_institution_filter
from users.permissions import IsMember, is_platform_admin
from .models import CourseModule
from .serializers import CourseModuleSerializer


class ModuleListView(generics.ListAPIView):
    serializer_class = CourseModuleSerializer
    pagination_class = None

    permission_classes = [IsMember]

    def get_queryset(self):
        if is_platform_admin(self.request.user):
            return apply_institution_filter(CourseModule.objects.annotate(course_count=Count('courses')), self.request.user, self.request)
        from .access import visible_courses
        ids = visible_courses(self.request).values_list('module_id', flat=True)
        return CourseModule.objects.filter(pk__in=ids).annotate(course_count=Count('courses'))


class ModuleDetailView(generics.RetrieveAPIView):
    serializer_class = CourseModuleSerializer

    permission_classes = [IsMember]

    def get_queryset(self):
        modules = apply_institution_filter(CourseModule.objects.annotate(course_count=Count('courses')), self.request.user, self.request)
        from users.workspaces.access import membership_for
        if membership_for(self.request.user):
            from .access import visible_courses
            modules = modules.filter(pk__in=visible_courses(self.request).values_list('module_id', flat=True))
        from .access import has_full_course_access
        if not has_full_course_access(self.request.user):
            modules = modules.filter(is_public=True)
        return modules
