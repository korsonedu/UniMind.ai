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

    avatar_file = serializers.FileField(write_only=True, required=False, source='avatar_photo')
    remove_avatar = serializers.BooleanField(write_only=True, required=False)

    def validate_avatar_file(self, upload):
        import base64
        from io import BytesIO
        from PIL import Image, ImageOps

        if upload.size > 10 * 1024 * 1024:
            raise serializers.ValidationError('头像不能超过 10 MB。')
        try:
            with Image.open(upload, formats=['JPEG', 'PNG', 'WEBP']) as image:
                if image.width * image.height > 25_000_000:
                    raise serializers.ValidationError('图片尺寸过大，请换一张。')
                photo = ImageOps.fit(ImageOps.exif_transpose(image), (192, 192)).convert('RGBA')
                background = Image.new('RGB', photo.size, 'white')
                background.paste(photo, mask=photo.getchannel('A'))
                result = BytesIO()
                background.save(result, format='JPEG', quality=86)
        except (OSError, ValueError, Image.DecompressionBombError):
            raise serializers.ValidationError('请选择有效的 JPG、PNG 或 WebP 图片。')
        return 'data:image/jpeg;base64,' + base64.b64encode(result.getvalue()).decode('ascii')

    def update(self, instance, validated_data):
        if validated_data.pop('remove_avatar', False):
            validated_data['avatar_photo'] = ''
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if validated_data:
            instance.save(update_fields=list(validated_data))
        return instance

    avatar_url = serializers.ReadOnlyField()
    is_admin = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    is_member = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ('id', 'username', 'nickname', 'role', 'avatar_url', 'avatar_file', 'remove_avatar', 'avatar_style', 'avatar_seed', 'bio', 'preferred_language', 'has_completed_initial_assessment', 'is_member', 'membership_expires_at', 'membership_source', 'is_admin', 'tour_dismissed_at')
        read_only_fields = ('id', 'username', 'role', 'avatar_url', 'is_member', 'membership_expires_at', 'membership_source', 'is_admin', 'tour_dismissed_at')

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
