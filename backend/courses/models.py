from datetime import timedelta

from django.db import models, router, transaction
from django.conf import settings
from django.utils import timezone
import uuid

from quizzes.models import KnowledgePoint


def institution_upload_path(instance, filename):
    """按机构隔离的文件上传路径"""
    institution_id = instance.institution_id or "public"
    return f"institutions/{institution_id}/{filename}"


class Album(models.Model):
    name = models.CharField(max_length=100, verbose_name="专辑名称")
    description = models.TextField(blank=True, verbose_name="专辑描述")
    cover_image = models.ImageField(upload_to='album_covers/', blank=True, null=True)
    institution = models.ForeignKey("users.Institution", on_delete=models.SET_NULL, null=True, blank=True, related_name="albums", verbose_name="所属机构")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class CourseModule(models.Model):
    institution = models.ForeignKey('users.Institution', on_delete=models.CASCADE, null=True, blank=True, related_name='course_modules')
    subject = models.CharField(max_length=100, blank=True, default='', db_index=True, verbose_name='学科')
    name = models.CharField(max_length=100, verbose_name='模块名称')
    is_public = models.BooleanField(default=False, verbose_name='免费开放')
    description = models.TextField(blank=True, verbose_name='模块简介')
    sort_order = models.PositiveIntegerField(default=0, verbose_name='显示顺序')

    class Meta:
        ordering = ['sort_order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['institution', 'subject', 'name'], name='unique_institution_subject_module'),
            models.UniqueConstraint(fields=['subject', 'name'], condition=models.Q(institution__isnull=True), name='unique_global_subject_module'),
        ]

    def __str__(self):
        return self.name


class Course(models.Model):
    title = models.CharField(max_length=200)
    is_published = models.BooleanField(default=False, db_index=True, verbose_name='已发布')
    is_workbench_companion = models.BooleanField(default=False, editable=False)
    module = models.ForeignKey(CourseModule, on_delete=models.PROTECT, null=True, blank=True, related_name='courses', verbose_name='所属模块')
    album_obj = models.ForeignKey(Album, on_delete=models.SET_NULL, null=True, blank=True, related_name='courses', verbose_name="所属专辑")
    description = models.TextField(blank=True, null=True)
    knowledge_point = models.ForeignKey(KnowledgePoint, on_delete=models.SET_NULL, null=True, blank=True, related_name='courses', verbose_name="挂载知识点")
    cover_image = models.ImageField(upload_to=institution_upload_path, blank=True, null=True)
    video_file = models.FileField(upload_to=institution_upload_path, blank=True, null=True)
    historical_elo_reward = models.IntegerField(null=True, blank=True, editable=False, verbose_name="历史观看奖励 ELO")
    courseware = models.FileField(upload_to=institution_upload_path, blank=True, null=True, verbose_name="课件")
    reference_materials = models.FileField(upload_to=institution_upload_path, blank=True, null=True, verbose_name="参考资料")
    sort_order = models.PositiveIntegerField(default=0, verbose_name="专辑内排序")
    ai_outline_enabled = models.BooleanField(default=True, verbose_name="启用AI智能大纲")
    institution = models.ForeignKey("users.Institution", on_delete=models.SET_NULL, null=True, blank=True, related_name="courses", verbose_name="所属机构")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(is_workbench_companion=False) | models.Q(is_published=False),
                name='course_workbench_companion_unpublished',
            ),
        ]

    def __str__(self):
        return self.title

    @staticmethod
    def _delete_unused_file(storage, name, using):
        from ai_assistant.models import WORKBENCH_SOURCE_PREFIX

        if name.startswith(WORKBENCH_SOURCE_PREFIX):
            return  # 工作台视频由 ProjectSource 管理文件生命周期。
        # 同一对象仍被任一课程字段引用时保留，避免重用同名对象后误删。
        references = models.Q()
        for field in ('video_file', 'cover_image', 'courseware', 'reference_materials'):
            references |= models.Q(**{field: name})
        if not Course.objects.using(using).filter(references).exists():
            storage.delete(name)

    def save(self, *args, **kwargs):
        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        update_fields = kwargs.get('update_fields')
        file_fields = ('video_file', 'cover_image', 'courseware', 'reference_materials')
        if update_fields is not None:
            file_fields = tuple(field for field in file_fields if field in update_fields)
        pending = [getattr(self, field) for field in file_fields
                   if getattr(self, field) and not getattr(self, field)._committed]
        for upload in pending:
            if upload.field.name == 'video_file':
                # Use a new object key even on storage backends that overwrite equal filenames.
                upload.name = f'{uuid.uuid4().hex}/{upload.name}'
        old_files = []
        try:
            with transaction.atomic(using=using):
                if self.pk and file_fields:
                    old = Course.objects.using(using).select_for_update().filter(pk=self.pk).first()
                    if old:
                        old_files = [getattr(old, field) for field in file_fields if getattr(old, field)]
                super().save(*args, **kwargs)
                if file_fields and any(f.field.name == 'video_file' and f.name != self.video_file.name for f in old_files):
                    self.progress_records.update(last_position=0, duration=0, is_finished=False, updated_at=timezone.now())
                current_names = {getattr(self, field).name for field in file_fields}
                for old_file in old_files:
                    if old_file.name not in current_names:
                        transaction.on_commit(
                            lambda f=old_file: self._delete_unused_file(f.storage, f.name, using),
                            using=using, robust=True,
                        )
        except BaseException:
            # 文件已经上传而数据库保存失败时，仅清理由本次上传产生的未引用对象。
            for new_file in pending:
                if new_file._committed:
                    try:
                        self._delete_unused_file(new_file.storage, new_file.name, using)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).exception("Failed to clean uploaded course file")
            raise


class CourseOutline(models.Model):
    GENERATION_LEASE = timedelta(minutes=10)
    STATUS_CHOICES = [
        ('pending', '待处理'), ('generating', '生成中'),
        ('completed', '已完成'), ('failed', '失败'),
    ]
    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name='outline')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', verbose_name="大纲状态")
    generating_with_ulr = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class OutlineItem(models.Model):
    outline = models.ForeignKey(CourseOutline, on_delete=models.CASCADE, related_name='items')
    title = models.CharField(max_length=200, verbose_name="章节标题")
    timestamp = models.FloatField(verbose_name="时间戳（秒）")
    description = models.TextField(blank=True, verbose_name="内容摘要")
    index = models.PositiveIntegerField(verbose_name="显示排序")

    class Meta:
        ordering = ['index']


class VideoTranscript(models.Model):
    @property
    def busy(self):
        return self.asr_status in {'processing', 'pending'} and self.updated_at > timezone.now() - timedelta(seconds=5400)

    ASR_STATUS_CHOICES = [
        ('pending', '待处理'), ('processing', '转录中'),
        ('completed', '已完成'), ('failed', '失败'),
    ]
    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name='transcript')
    language = models.CharField(max_length=10, default='zh', verbose_name="语言")
    full_text = models.TextField(blank=True, verbose_name="完整文本")
    asr_status = models.CharField(max_length=20, choices=ASR_STATUS_CHOICES, default='pending', verbose_name="转录状态")
    asr_provider = models.CharField(max_length=50, blank=True, verbose_name="ASR 提供者")
    error_message = models.TextField(blank=True, verbose_name="错误信息")
    is_manually_edited = models.BooleanField(default=False, db_index=True, verbose_name="是否人工修订")
    manual_edited_at = models.DateTimeField(null=True, blank=True, verbose_name="人工修订时间")
    manual_edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name='manual_edited_transcripts', verbose_name="人工修订人")
    revision = models.PositiveIntegerField(default=0, verbose_name="修订版本")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class TranscriptSegment(models.Model):
    transcript = models.ForeignKey(VideoTranscript, on_delete=models.CASCADE, related_name='segments')
    start_time = models.FloatField(verbose_name="开始时间（秒）")
    end_time = models.FloatField(verbose_name="结束时间（秒）")
    text = models.TextField(verbose_name="文本内容")
    index = models.PositiveIntegerField(verbose_name="片段序号")

    class Meta:
        ordering = ['index']


class CourseVideoQuestion(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='video_questions')
    question_data = models.JSONField(verbose_name="题目数据")
    question_id = models.ForeignKey('quizzes.Question', on_delete=models.SET_NULL, null=True, blank=True, help_text="如果已持久化到主题库则为关联 ID", verbose_name="关联题目")
    is_active = models.BooleanField(default=True, verbose_name="是否有效")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class PendingCourseQuestions(models.Model):
    transcript = models.ForeignKey(VideoTranscript, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    dispatch_after = models.DateTimeField(default=timezone.now)
    running_until = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=['dispatch_after'], condition=models.Q(completed_at__isnull=True),
                                name='course_questions_due_idx')]
        constraints = [models.UniqueConstraint(
            fields=['transcript', 'revision'], name='unique_course_questions_transcript_revision',
        )]


class StartupMaterial(models.Model):
    name = models.CharField(max_length=200, verbose_name="资料名称")
    description = models.TextField(blank=True, verbose_name="资料简介")
    file = models.FileField(upload_to='startup_materials/', verbose_name="文件")
    institution = models.ForeignKey("users.Institution", on_delete=models.SET_NULL, null=True, blank=True, related_name="startup_materials", verbose_name="所属机构")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class VideoProgress(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='progress_records')
    last_position = models.FloatField(default=0, help_text="上次观看位置（秒）")
    duration = models.FloatField(default=0, help_text="视频时长（秒）")
    is_finished = models.BooleanField(default=False, verbose_name="是否观看完成")
    elo_claimed_at = models.DateTimeField(null=True, blank=True, verbose_name="ELO 奖励领取时间")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'course')

    def __str__(self):
        return f"{self.user.username} - {self.course.title} ({'完成' if self.is_finished else '进行中'})"


class CourseTag(models.Model):
    institution = models.ForeignKey("users.Institution", on_delete=models.CASCADE, null=True, blank=True, related_name="course_tags")
    name = models.CharField(max_length=50, verbose_name="标签名")
    slug = models.SlugField(max_length=60, verbose_name="URL标识")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('institution', 'slug')
        constraints = [
            models.UniqueConstraint(fields=['slug'], condition=models.Q(institution__isnull=True), name='unique_global_course_tag_slug'),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            from django.utils.text import slugify
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class CourseTagRelation(models.Model):
    course = models.ForeignKey('Course', on_delete=models.CASCADE, related_name='tag_relations')
    tag = models.ForeignKey(CourseTag, on_delete=models.CASCADE, related_name='course_relations')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('course', 'tag')


class LearningActivity(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    event_id = models.UUIDField(default=uuid.uuid4)
    watched_seconds = models.FloatField(default=0)
    completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    received_at = models.DateTimeField(null=True, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'event_id'], name='unique_course_learning_event')]


class HistoricalCourseElo(models.Model):
    activity = models.OneToOneField(LearningActivity, on_delete=models.CASCADE)
    points = models.IntegerField()


class WatchLater(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'course'], name='unique_course_watch_later')]
        ordering = ['created_at', 'pk']


class LearningGoal(models.Model):
    """旧课程目标的归档记录。"""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField(max_length=120)
    deadline = models.DateField()
    courses = models.ManyToManyField(Course)
