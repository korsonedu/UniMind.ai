from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from users.models_workspace import WorkspaceMembership


def membership_for(user):
    if not user or not user.is_authenticated:
        return None
    if not isinstance(user, get_user_model()) or not user.pk:
        return None
    from .identity import learner_identity
    identity = learner_identity(user)
    if not identity:
        return None
    member = WorkspaceMembership.objects.select_related('workspace__institution').filter(
        user=identity.account, workspace=identity.workspace).first()
    if (not user.is_active or not identity.account.is_active or not workspace_active(member)
            or (member.role != 'admin' and not member.enrollments.filter(service_ends_on__gte=timezone.localdate()).exists())):
        raise PermissionDenied({'detail': '机构空间已暂停或不可访问。', 'code': 'workspace_unavailable'})
    return member


def workspace_active(member):
    return bool(member and member.is_active and member.workspace.is_active
                and member.workspace.institution.is_active
                and member.workspace.service_ends_on >= timezone.localdate())


def occupied_seats(workspace):
    return workspace.memberships.filter(role='student', user__is_active=True,
        enrollments__service_ends_on__gte=timezone.localdate()).distinct()


def check_reactivation(user):
    from django.core.exceptions import ValidationError
    from users.models_workspace import Workspace
    ids = user.workspace_memberships.filter(role='student',
        enrollments__service_ends_on__gte=timezone.localdate()).values('workspace_id')
    for workspace in Workspace.objects.select_for_update().filter(pk__in=ids).order_by('pk'):
        if occupied_seats(workspace).count() >= workspace.max_students:
            raise ValidationError(f'{workspace} 的学生名额已满，请先调整名额。')


def active_course_ids(member):
    from courses.models import Course
    if not workspace_active(member):
        return Course.objects.none().values_list('pk', flat=True)
    courses = Course.objects.filter(workspace_content__workspace=member.workspace)
    if member.role != 'admin':
        courses = courses.filter(workspace_enrollments__membership=member,
                                 workspace_enrollments__service_ends_on__gte=timezone.localdate())
    return courses.values_list('pk', flat=True).distinct()


def require_admin(user):
    from .identity import account_membership_for
    member = account_membership_for(user)
    if not workspace_active(member) or member.role != 'admin':
        raise PermissionDenied('仅机构 workspace 管理员可以执行此操作。')
    return member
