from django.contrib.auth import get_user_model
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers

from users.models import LearningGrant, UserAccessProfile, StudentCohort
from users.feature_access import FEATURE_AREAS
from users.learning import usage_info
from users.views_learning import LearningGrantSerializer
from .common import identity, paginate


def person(user):
    from users.learning import is_course_student, cohort_info
    from users.permissions import is_platform_admin
    enabled = is_course_student(user)
    status = getattr(user, 'course_student_status', None)
    return {'id': user.pk, 'username': user.username, 'email': user.email, 'nickname': user.nickname,
            'is_active': user.is_active, 'email_verified': user.email_verified,
            'is_course_student': enabled, 'is_admin': is_platform_admin(user),
            'course_student_enabled': status.is_course_student if status else enabled,
            'cohort': cohort_info(user)}


def list_students(request, data):
    query = str(data.get('search', '')).strip()[:200]
    queryset = get_user_model().objects.filter(workspace_learner__isnull=True).order_by('-date_joined', '-id')
    if query:
        queryset = queryset.filter(Q(email__icontains=query) | Q(username__icontains=query) | Q(nickname__icontains=query))
    if data.get('cohort_id'):
        queryset = queryset.filter(course_student_status__cohort_id=serializers.IntegerField(min_value=1).run_validation(data['cohort_id']))
    return paginate(queryset, data, person)


def student_detail(request, data):
    user = get_object_or_404(get_user_model(), pk=identity(data))
    return {**person(user), 'ai_usage': usage_info(user),
            'feature_options': FEATURE_AREAS,
            'enabled_features': [area['key'] for area in FEATURE_AREAS if area['key'] not in (getattr(getattr(user, 'access_profile', None), 'blocked_permissions', None) or [])],
            'grants': LearningGrantSerializer(user.learning_grants.select_related('user')[:100], many=True).data}


def save_access(request, data):
    user = get_object_or_404(get_user_model().objects.select_for_update(), pk=identity(data))
    keys = {area['key'] for area in FEATURE_AREAS}
    enabled = set(serializers.ListField(child=serializers.ChoiceField(choices=sorted(keys))).run_validation(data.get('enabled_features')))
    profile, _ = UserAccessProfile.objects.get_or_create(user=user)
    unrelated = set(profile.blocked_permissions or []) - keys
    blocked = sorted(unrelated | (keys - enabled))
    if set(blocked) == set(profile.blocked_permissions or []):
        request.backoffice_no_change = True
    else:
        profile.blocked_permissions = blocked
        profile.save(update_fields=['blocked_permissions'])
    return {'id': user.pk, 'enabled_features': sorted(enabled)}


def save_student_status(request, data):
    from users.learning import set_course_student_status, is_course_student, cohort_info
    user = get_object_or_404(get_user_model().objects.select_for_update(), pk=identity(data))
    if user.is_superuser:
        raise serializers.ValidationError('管理员身份不通过学员状态调整。')
    value = serializers.BooleanField().run_validation(data.get('is_course_student'))
    existing = getattr(user, 'course_student_status', None)
    changes = {}
    if 'cohort_id' in data:
        cohort = serializers.PrimaryKeyRelatedField(queryset=StudentCohort.objects.all(), allow_null=True).run_validation(data['cohort_id'])
        changes['cohort_id'] = cohort.pk if cohort else None
    if existing is not None and existing.is_course_student == value and (
            'cohort_id' not in changes or existing.cohort_id == changes['cohort_id']):
        request.backoffice_no_change = True
    else:
        set_course_student_status(user, value, actor=request.user, **changes)
    cohort = cohort_info(user)
    return {'id': user.pk, 'is_course_student': is_course_student(user), 'course_student_enabled': value,
            'cohort': cohort, 'cohort_id': cohort['id'] if cohort else None}


class CohortInput(serializers.ModelSerializer):
    state = serializers.CharField(read_only=True)

    class Meta:
        model = StudentCohort
        fields = ('id', 'name', 'target_year', 'exam_date', 'starts_on', 'ends_on', 'is_active', 'state', 'updated_at')
        read_only_fields = ('id', 'state', 'updated_at')

    def validate(self, data):
        start = data.get('starts_on', getattr(self.instance, 'starts_on', None))
        end = data.get('ends_on', getattr(self.instance, 'ends_on', None))
        if start and end and end < start:
            raise serializers.ValidationError({'ends_on': '结束日期不能早于开始日期。'})
        return data


def list_cohorts(request, data):
    return {'items': CohortInput(StudentCohort.objects.all(), many=True).data}


def save_cohort(request, data):
    instance = get_object_or_404(StudentCohort.objects.select_for_update(), pk=identity(data)) if data.get('id') else None
    serializer = CohortInput(instance, data=data, partial=bool(instance))
    serializer.is_valid(raise_exception=True)
    before = CohortInput(instance).data if instance else {}
    after = CohortInput(serializer.save()).data
    request.entitlement_changes = {k: [before.get(k), after[k]] for k in ('starts_on', 'ends_on', 'is_active')
                                   if before.get(k) != after[k]}
    request.backoffice_no_change = not request.entitlement_changes
    return after


def revoke_grant(request, data):
    grant = get_object_or_404(LearningGrant.objects.select_for_update().select_related('user'), pk=identity(data))
    if grant.revoked:
        request.backoffice_no_change = True
    else:
        grant.revoked = True
        grant.save(update_fields=['revoked'])
    return LearningGrantSerializer(grant).data
