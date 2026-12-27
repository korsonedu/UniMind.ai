from django.contrib.auth.models import AbstractUser
from django.db import models
from django.conf import settings
from django.db.models.functions import Lower

class User(AbstractUser):
    ROLE_CHOICES = (
        ('student', '学生'),
        ('admin', '管理员'),
    )
    MEMBERSHIP_TIER_CHOICES = (
        ('free', 'Free'), ('starter', 'Starter'), ('growth', 'Growth'), ('enterprise', 'Enterprise'),
    )
    INSTITUTION_ROLE_CHOICES = (
        ('owner', '机构所有者'),
        ('teacher', '教师'),
        ('student', '学员'),
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default='student')
    nickname = models.CharField(max_length=100, blank=True, verbose_name="昵称")
    historical_elo_score = models.IntegerField(null=True, blank=True, editable=False, verbose_name="历史 ELO 分数")
    has_completed_initial_assessment = models.BooleanField(default=False)
    avatar_style = models.CharField(max_length=50, default='avataaars')
    avatar_photo = models.TextField(blank=True, editable=False)
    avatar_seed = models.CharField(max_length=100, blank=True)
    historical_last_active = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="历史活跃时间")
    bio = models.TextField(blank=True, null=True)
    preferred_language = models.CharField(max_length=5, choices=(('zh-CN', '简体中文'), ('en', 'English')), blank=True, default='')
    is_member = models.BooleanField(default=False, verbose_name="是否会员")
    email_verified = models.BooleanField(default=False, verbose_name="邮箱已验证")
    account_session_version = models.PositiveIntegerField(default=0, editable=False)
    email_notifications = models.BooleanField(default=True, verbose_name="接收邮件通知")
    membership_expires_at = models.DateTimeField(null=True, blank=True, verbose_name="会员到期时间")
    referral_membership_expires_at = models.DateTimeField(null=True, blank=True, verbose_name="邀请会员到期时间")
    membership_tier = models.CharField(max_length=20, choices=MEMBERSHIP_TIER_CHOICES, default='free', verbose_name="会员等级（已弃用，迁移至 personal_plan）")
    personal_plan = models.CharField(max_length=20, choices=MEMBERSHIP_TIER_CHOICES, default='free', verbose_name="个人方案（无机构用户）")
    MEMBERSHIP_SOURCE_CHOICES = (
        ('trial', '试用'), ('code', '激活码'), ('payment', '付费'), ('admin', '管理员'),
    )
    membership_source = models.CharField(max_length=20, choices=MEMBERSHIP_SOURCE_CHOICES, null=True, blank=True, verbose_name="会员来源")
    historical_verification_code = models.CharField(max_length=128, blank=True, editable=False, verbose_name="历史验证码哈希")
    historical_verification_code_sent_at = models.DateTimeField(null=True, blank=True, editable=False, verbose_name="历史验证码发送时间")
    institution_role = models.CharField(max_length=20, choices=INSTITUTION_ROLE_CHOICES, default='student', verbose_name="机构内角色")
    institution = models.ForeignKey('Institution', on_delete=models.SET_NULL, null=True, blank=True, related_name='students', verbose_name="所属机构")
    failed_login_count = models.IntegerField(default=0, verbose_name="连续登录失败次数")
    locked_until = models.DateTimeField(null=True, blank=True, verbose_name="锁定截止时间")
    historical_dashboard_config = models.JSONField(default=dict, blank=True, editable=False, verbose_name="历史看板配置")
    agreed_to_terms = models.BooleanField(default=False, verbose_name="已同意用户协议")
    agreed_to_terms_at = models.DateTimeField(null=True, blank=True, verbose_name="同意协议时间")
    tour_dismissed_at = models.DateTimeField(null=True, blank=True, verbose_name="引导已关闭时间")
    tour_panel_dismissed_at = models.DateTimeField(null=True, blank=True, verbose_name="面板引导已关闭时间")

    @property
    def avatar_url(self):
        from urllib.parse import quote
        if self.avatar_photo:
            return self.avatar_photo
        seed = quote(self.avatar_seed or f'user-{self.pk}', safe='')
        return f"/api/users/avatar/{self.avatar_style}/{seed}/"

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.role = 'admin'
            self.institution = None
            self.institution_role = ''
        if self.role == 'admin':
            self.is_staff = True
            self.is_member = True
        fields = kwargs.get('update_fields')
        if (not self._state.adding
                and (fields is None or {'password', 'is_active'}.intersection(fields))):
            from django.db import transaction
            from .accounts.services import revoke_account_sessions
            with transaction.atomic():
                previous = type(self).objects.select_for_update().only('password', 'is_active', 'account_session_version').get(pk=self.pk)
                changed = ((fields is None or 'password' in fields) and previous.password != self.password
                           or (fields is None or 'is_active' in fields) and previous.is_active and not self.is_active)
                if (fields is None or 'is_active' in fields) and self.is_active and not previous.is_active:
                    from .workspaces.access import check_reactivation
                    check_reactivation(self)
                self.account_session_version = previous.account_session_version
                super().save(*args, **kwargs)
                if changed:
                    revoke_account_sessions(self.pk)
                    self.account_session_version += 1
        else:
            super().save(*args, **kwargs)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                Lower('email'),
                condition=models.Q(email_verified=True) & ~models.Q(email=''),
                name='users_verified_email_ci_unique',
            ),
        ]


class HistoricalFocusSettings(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    current_task = models.CharField(max_length=200, blank=True, null=True)
    current_timer_end = models.DateTimeField(blank=True, null=True)
    today_focused_minutes = models.IntegerField(default=0)
    today_completed_tasks = models.JSONField(default=list, blank=True)
    allow_broadcast = models.BooleanField(default=True, editable=False, verbose_name="退役前允许广播")
    show_others_broadcast = models.BooleanField(default=True, editable=False, verbose_name="退役前显示他人广播")

    class Meta:
        verbose_name = '历史专注设置'
        verbose_name_plural = '历史专注设置'


class ActivationCode(models.Model):
    """旧会员激活码及其兑换记录。"""

    CODE_TYPE_CHOICES = (('trial', '试用'), ('formal', '正式'))
    code = models.CharField(max_length=50, unique=True, verbose_name="激活码")
    code_type = models.CharField(max_length=10, choices=CODE_TYPE_CHOICES, default='formal', verbose_name="码类型")
    membership_tier = models.CharField(max_length=20, choices=User.MEMBERSHIP_TIER_CHOICES, default='growth', verbose_name="会员等级")
    duration_days = models.IntegerField(default=30, verbose_name="有效天数")
    is_used = models.BooleanField(default=False, verbose_name="是否已使用")
    used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="used_codes")
    used_at = models.DateTimeField(null=True, blank=True, verbose_name="使用时间")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = '历史会员激活码'
        verbose_name_plural = '历史会员激活码'

    def __str__(self):
        return f"{self.code} ({'已使用' if self.is_used else '未使用'})"


class DailyPlan(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    content = models.CharField(max_length=200)
    is_completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class SystemConfig(models.Model):
    school_name = models.CharField(max_length=100, default='宇艺（UniMind.ai）')
    school_short_name = models.CharField(max_length=20, default='宇艺', verbose_name="网校缩写")
    school_description = models.TextField(default='UNIMIND.AI')
    school_logo = models.ImageField(upload_to="school_logos/", blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '历史网校设置'
        verbose_name_plural = '历史网校设置'

    def __str__(self):
        return self.school_name


# ── 0015 PermissionGroup / UserTag / UserAccessProfile ──
class PermissionGroup(models.Model):
    key = models.CharField(max_length=50, unique=True, verbose_name="权限组键")
    name = models.CharField(max_length=80, verbose_name="权限组名称")
    description = models.CharField(max_length=200, blank=True, verbose_name="权限组说明")
    permissions = models.JSONField(blank=True, default=list, verbose_name="权限点列表")
    is_active = models.BooleanField(default=True, verbose_name="是否启用")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']


class UserTag(models.Model):
    name = models.CharField(max_length=50, unique=True, verbose_name="标签名")
    color = models.CharField(max_length=20, default='slate', verbose_name="颜色标识")
    description = models.CharField(max_length=200, blank=True, verbose_name="标签说明")
    is_active = models.BooleanField(default=True, verbose_name="是否启用")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']


class UserAccessProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='access_profile')
    permission_groups = models.ManyToManyField(PermissionGroup, blank=True, related_name='users')
    tags = models.ManyToManyField(UserTag, blank=True, related_name='users')
    extra_permissions = models.JSONField(blank=True, default=list, verbose_name="附加权限点")
    blocked_permissions = models.JSONField(blank=True, default=list, verbose_name="屏蔽权限点")
    note = models.CharField(max_length=200, blank=True, verbose_name="管理备注")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']


# ── 0016 UserProfile ──
class HistoricalUserProfile(models.Model):
    """旧入学资料，供历史数据迁移和账号注销使用。"""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    student_type = models.CharField(max_length=20, choices=[('cross_major', '跨考'), ('same_major', '本专业')], default='same_major', verbose_name="考生类型")
    target_university = models.CharField(max_length=100, blank=True, verbose_name="目标院校")
    tags = models.ManyToManyField(UserTag, blank=True, related_name='user_profiles', verbose_name="用户标签")

    class Meta:
        db_table = 'users_userprofile'
        ordering = ['-id']
        verbose_name = '历史入学资料'
        verbose_name_plural = '历史入学资料'


# ── 0018 Institution ──
class Institution(models.Model):
    PLAN_CHOICES = [
        ('free', 'Free'), ('starter', 'Starter'), ('growth', 'Growth'), ('enterprise', 'Enterprise'),
    ]
    name = models.CharField(max_length=200, verbose_name="机构名称")
    slug = models.SlugField(max_length=100, unique=True, verbose_name="机构标识")
    contact_name = models.CharField(max_length=100, verbose_name="联系人")
    contact_email = models.EmailField(verbose_name="联系邮箱")
    contact_phone = models.CharField(max_length=20, blank=True, verbose_name="联系电话")
    plan = models.CharField(max_length=20, choices=PLAN_CHOICES, default='free', verbose_name="当前版本")
    plan_expires_at = models.DateTimeField(null=True, blank=True, verbose_name="版本到期时间")
    max_students_override = models.IntegerField(null=True, blank=True, verbose_name="学员上限覆写")
    is_active = models.BooleanField(default=True, verbose_name="是否启用")
    historical_custom_domain = models.CharField(max_length=200, blank=True, editable=False, verbose_name="历史自定义域名")
    invite_slug = models.CharField(max_length=40, null=True, blank=True, unique=True, editable=False, verbose_name="历史机构邀请标识")
    logo = models.ImageField(upload_to='institution_logos/', blank=True, verbose_name="机构 Logo")
    business_type = models.CharField(max_length=200, blank=True, verbose_name="主营业务", help_text="机构的主要教学领域，如金融431、CPA、法考或教资。用于限定机构学习场景中的学科范围。")
    historical_student_scale = models.CharField(
        max_length=20,
        choices=[
            ('1-50', '1-50 人'),
            ('50-200', '50-200 人'),
            ('200-500', '200-500 人'),
            ('500+', '500+ 人'),
        ],
        blank=True,
        default='',
        editable=False,
        verbose_name="历史学员规模",
    )
    description = models.TextField(blank=True, verbose_name="机构简介")
    notes = models.TextField(blank=True, verbose_name="管理员备注")
    storage_used_bytes = models.BigIntegerField(default=0, verbose_name="已用存储(字节)")
    historical_bulk_init = models.BooleanField(default=False, editable=False, verbose_name="历史批量初始化状态")
    parent = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children', verbose_name='上级机构')
    inherit_plan = models.BooleanField(default=True, verbose_name='继承上级方案', help_text='为真时 plan/plan_expires_at 从 parent 实时派生')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_institutions', verbose_name="创建人")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    _PLAN_STUDENT_LIMITS = {'free': 30, 'starter': 50, 'growth': 200, 'enterprise': 999999}

    # ── Plan 继承 ──

    def get_effective_plan(self) -> str:
        """返回生效的 plan：若继承且有父机构则向上查找，否则返回自身 plan。"""
        if self.inherit_plan and self.parent_id:
            return self.parent.get_effective_plan()
        return self.plan

    @property
    def max_students(self):
        if self.max_students_override is not None:
            return self.max_students_override
        return self._PLAN_STUDENT_LIMITS.get(self.get_effective_plan(), 30)

    class Meta:
        verbose_name = '机构'
        verbose_name_plural = '机构'
        ordering = ['-created_at']

    def __str__(self):
        return self.name

class InstitutionInvite(models.Model):
    """历史机构邀请链接。现行课程空间使用 WorkspaceInvite。"""
    institution = models.ForeignKey(Institution, on_delete=models.CASCADE, related_name='invites', verbose_name="所属机构")
    slug = models.CharField(max_length=40, unique=True, verbose_name="邀请标识")
    assigned_role = models.CharField(max_length=20, choices=User.INSTITUTION_ROLE_CHOICES, default='student', verbose_name="分配角色")
    max_uses = models.PositiveIntegerField(null=True, blank=True, verbose_name="最大使用次数")
    used_count = models.PositiveIntegerField(default=0, verbose_name="已使用次数")
    expires_at = models.DateTimeField(null=True, blank=True, verbose_name="过期时间")
    requires_approval = models.BooleanField(default=True, verbose_name="需要审批")
    was_active = models.BooleanField(default=False, editable=False, verbose_name="退役前启用")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_invites', verbose_name="创建者")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")

    class Meta:
        verbose_name = '历史机构邀请链接'
        verbose_name_plural = '历史机构邀请链接'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.institution.name} → {self.assigned_role} ({self.slug[:8]}…)"


class JoinRequest(models.Model):
    """机构加入申请 — 需要审批的加入流程。"""
    STATUS_CHOICES = (
        ('pending', '待审批'),
        ('approved', '已通过'),
        ('rejected', '已拒绝'),
    )
    institution = models.ForeignKey(Institution, on_delete=models.CASCADE, related_name='join_requests', verbose_name="目标机构")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='join_request', verbose_name="申请人")
    invite = models.ForeignKey(InstitutionInvite, on_delete=models.SET_NULL, null=True, related_name='join_requests', verbose_name="通过邀请链接")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', verbose_name="状态")
    message = models.TextField(blank=True, verbose_name="申请留言")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='reviewed_join_requests', verbose_name="审批人")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="申请时间")
    reviewed_at = models.DateTimeField(null=True, blank=True, verbose_name="审批时间")

    class Meta:
        verbose_name = '加入申请'
        verbose_name_plural = '加入申请'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} → {self.institution.name} ({self.get_status_display()})"


class PushSubscription(models.Model):
    """PWA 推送订阅 — 浏览器 push subscription endpoint + keys。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='push_subscriptions', verbose_name="用户")
    endpoint = models.TextField(unique=True, verbose_name="Push Endpoint")
    p256dh = models.TextField(verbose_name="p256dh Key")
    auth = models.TextField(verbose_name="Auth Secret")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="订阅时间")

    class Meta:
        verbose_name = '推送订阅'
        verbose_name_plural = '推送订阅'

    def __str__(self):
        return f"{self.user.username} push subscription"


class DailyCheckIn(models.Model):
    """每日签到，记录连续打卡天数。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='check_ins', verbose_name="用户")
    date = models.DateField(verbose_name="签到日期")
    streak = models.PositiveIntegerField(default=1, verbose_name="连续天数")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="签到时间")

    class Meta:
        verbose_name = '每日签到'
        verbose_name_plural = '每日签到'
        ordering = ['-date']
        constraints = [
            models.UniqueConstraint(fields=['user', 'date'], name='unique_daily_check_in'),
        ]

    def __str__(self):
        return f"{self.user.username} {self.date} (连续{self.streak}天)"


class Achievement(models.Model):
    """已下线的成就定义，供历史解锁记录引用。"""
    ACHIEVEMENT_TYPES = [
        ('streak', '连续打卡'),
        ('diagnostic', '首次诊断'),
        ('question', '刷题里程碑'),
        ('mastery', '掌握知识点'),
        ('exam', '考试成绩'),
        ('social', '社交互动'),
    ]
    key = models.CharField(max_length=64, unique=True, verbose_name="成就标识")
    name = models.CharField(max_length=100, verbose_name="成就名称")
    description = models.CharField(max_length=200, verbose_name="成就描述")
    icon = models.CharField(max_length=20, default='🏆', verbose_name="图标")
    category = models.CharField(max_length=20, choices=ACHIEVEMENT_TYPES, default='streak', verbose_name="分类")
    threshold = models.PositiveIntegerField(default=1, verbose_name="触发阈值")
    was_active = models.BooleanField(default=False, editable=False, verbose_name="退役前启用")

    class Meta:
        verbose_name = '历史成就定义'
        verbose_name_plural = '历史成就定义'
        ordering = ['category', 'threshold']

    def __str__(self):
        return self.name


class UserAchievement(models.Model):
    """用户解锁的成就记录。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='achievements', verbose_name="用户")
    achievement = models.ForeignKey(Achievement, on_delete=models.CASCADE, verbose_name="成就")
    unlocked_at = models.DateTimeField(auto_now_add=True, verbose_name="解锁时间")
    progress = models.PositiveIntegerField(default=0, verbose_name="当前进度")

    class Meta:
        verbose_name = '历史用户成就'
        verbose_name_plural = '历史用户成就'
        ordering = ['-unlocked_at']
        constraints = [
            models.UniqueConstraint(fields=['user', 'achievement'], name='unique_user_achievement'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.achievement.name}"


class APICredential(models.Model):
    """已停用的开放平台凭证，作为历史记录保留。"""
    institution = models.ForeignKey(Institution, on_delete=models.CASCADE, related_name='api_credentials')
    name = models.CharField(max_length=100, verbose_name='凭证名称')
    key_id = models.CharField(max_length=40, unique=True, verbose_name='API Key ID', help_text='ak- 前缀，公开标识')
    key_secret_hash = models.CharField(max_length=128, verbose_name='API Secret 哈希')
    scopes = models.JSONField(default=list, verbose_name='权限范围', help_text='["read:questions","read:analytics"]')
    rate_limit = models.IntegerField(default=60, verbose_name='速率限制(次/分钟)')
    was_active = models.BooleanField(default=False, editable=False, verbose_name='退役前启用')
    last_used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_api_credentials')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '历史 API 凭证'
        verbose_name_plural = '历史 API 凭证'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.key_id})'


class HistoricalSSOConfig(models.Model):
    """旧机构单点登录配置的归档记录。"""
    PROVIDER_CHOICES = [
        ('feishu', '飞书 (Feishu)'),
        ('dingtalk', '钉钉 (DingTalk)'),
        ('wecom', '企业微信 (WeCom)'),
        ('generic_oidc', '通用 OIDC'),
    ]
    institution = models.OneToOneField(Institution, on_delete=models.CASCADE, related_name='sso_config', verbose_name='所属机构')
    provider = models.CharField(max_length=20, choices=PROVIDER_CHOICES, verbose_name='SSO 提供商')
    enabled = models.BooleanField(default=False, verbose_name='是否启用')
    client_id = models.CharField(max_length=200, verbose_name='Client ID / App ID')
    client_secret = models.CharField(max_length=500, verbose_name='Client Secret')
    redirect_uri = models.CharField(max_length=300, blank=True, verbose_name='回调地址')
    domain_whitelist = models.JSONField(default=list, blank=True, verbose_name='域名白名单', help_text='用户邮箱/域名匹配后才自动加入机构')
    auto_join = models.BooleanField(default=True, verbose_name='首次 SSO 登录自动加入机构')
    default_role = models.CharField(max_length=20, choices=[('student', '学生'), ('teacher', '老师')], default='student', verbose_name='默认机构角色')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'users_ssoconfig'
        verbose_name = '历史机构 SSO 配置'
        verbose_name_plural = '历史机构 SSO 配置'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.institution.name} — {self.get_provider_display()}'


# ── 0022-0023 PlanInviteCode ──
class PlanInviteCode(models.Model):
    PLAN_CHOICES = [
        ('free', 'Free'), ('starter', 'Starter'), ('growth', 'Growth'), ('enterprise', 'Enterprise'),
    ]
    CODE_TYPE_CHOICES = (('trial', '试用'), ('formal', '正式'))
    code = models.CharField(max_length=16, unique=True, verbose_name="邀请码")
    code_type = models.CharField(max_length=10, choices=CODE_TYPE_CHOICES, default='formal', verbose_name="码类型")
    plan = models.CharField(max_length=20, choices=PLAN_CHOICES, verbose_name="对应方案")
    max_uses = models.IntegerField(default=1, verbose_name="可使用次数")
    used_count = models.IntegerField(default=0, verbose_name="已使用次数")
    is_active = models.BooleanField(default=True, verbose_name="是否有效")
    duration_days = models.IntegerField(default=30, verbose_name="有效天数（0=永久）")
    note = models.CharField(max_length=200, blank=True, verbose_name="备注")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='created_invite_codes')
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = '方案邀请码'
        verbose_name_plural = '方案邀请码'
        ordering = ['-created_at']

    def __str__(self):
        return self.code


# Commercial models defined in models_commercial.py
from .models_commercial import (
    InstitutionUsageLog,
    InstitutionAuditLog,
)
from .models_learning import (
    LearningSession, LearningProduct, LearningGrant, LearningUsage, StudentCohort, CourseStudentStatus, WeeklyAIQuotaConfig,
    AIAddonProduct, AIAddonGrant, WeeklyAIUsage, AIUsageReservation,
)
from .login_sessions import LoginSession
from .models_workspace import EnterpriseAccount, Workspace, WorkspaceMembership, WorkspaceLearner, WorkspaceCourse, WorkspaceInvite, WorkspaceEnrollment
