from rest_framework import serializers
from .models import User, DailyCheckIn

class UserSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        from .workspaces.identity import learner_identity
        data = super().to_representation(instance)
        identity = learner_identity(instance)
        data['account_id'] = identity.account_id if identity else instance.pk
        data['workspace_id'] = identity.workspace_id if identity else None
        if identity:
            data['username'] = identity.account.username
        return data

    avatar_url = serializers.ReadOnlyField()
    is_admin = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    is_member = serializers.SerializerMethodField()
    institution_role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ('id', 'username', 'nickname', 'role', 'avatar_url', 'avatar_style', 'avatar_seed', 'bio', 'preferred_language', 'has_completed_initial_assessment', 'is_member', 'membership_tier', 'personal_plan', 'membership_expires_at', 'membership_source', 'is_admin', 'institution_role', 'tour_dismissed_at')
        read_only_fields = ('id', 'username', 'role', 'avatar_url', 'is_member', 'membership_tier', 'personal_plan', 'membership_expires_at', 'membership_source', 'is_admin', 'institution_role', 'tour_dismissed_at')

    def get_is_admin(self, obj):
        from .permissions import is_platform_admin
        return is_platform_admin(obj)

    def get_role(self, obj):
        return 'admin' if self.get_is_admin(obj) else 'student'

    def get_is_member(self, obj):
        from .learning import is_course_student
        statuses = self.context.get('is_course_student_by_id')
        if statuses is not None and obj.pk in statuses:
            return self.get_is_admin(obj) or statuses[obj.pk]
        return self.get_is_admin(obj) or is_course_student(obj)

    def get_institution_role(self, obj):
        return '' if self.get_is_admin(obj) else 'student'

class RegisterSerializer(serializers.ModelSerializer):
    username = serializers.CharField(required=False)
    email = serializers.EmailField(required=True)
    code = serializers.CharField(required=True, write_only=True)
    nickname = serializers.CharField(required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, required=True)
    agreed_to_terms = serializers.BooleanField(required=True)

    class Meta:
        model = User
        fields = ("username", "email", "code", "nickname", "password", "agreed_to_terms")

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data['username'], email=validated_data['email'],
            password=validated_data['password'], nickname=validated_data.get('nickname', ''), role='student')


class DailyCheckInSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyCheckIn
        fields = ('id', 'date', 'streak', 'created_at')
        read_only_fields = ('id', 'date', 'streak', 'created_at')
