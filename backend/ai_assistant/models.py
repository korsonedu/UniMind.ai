import uuid
from pathlib import PurePosixPath

from django.db import models, transaction
from django.conf import settings
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver
from django.utils import timezone
from django.utils.text import get_valid_filename

from core.fields import EncryptedTextField

class AIChatMessage(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.CharField(max_length=20) # 'user' or 'assistant'
    content = models.TextField()
    bot = models.ForeignKey('Bot', on_delete=models.CASCADE, null=True, blank=True)
    conversation_id = models.UUIDField(default=uuid.uuid4, db_index=True, help_text="会话 ID，用于区分不同对话")
    metadata = models.JSONField(default=dict, blank=True, help_text="工具返回的结构化数据（如生成的题目、管线 task_id）")
    feedback = models.BooleanField(null=True, blank=True, default=None, help_text="用户反馈：True=赞，False=踩，null=未评价")
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']
        indexes = [
            models.Index(fields=['user', 'bot', 'timestamp'], name='ai_chat_user_bot_ts_idx'),
        ]


class MessageShare(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    anchor = models.ForeignKey(AIChatMessage, on_delete=models.CASCADE)
    versions = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class ProjectSection(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=60)

    class Meta:
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['user', 'name'], name='unique_user_project_section')]


class ConversationProject(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    section = models.ForeignKey(ProjectSection, null=True, blank=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=60)
    instructions = models.TextField(max_length=4000, blank=True, default='')
    is_archived = models.BooleanField(default=False, db_default=False)
    workbench_overview = models.JSONField(default=dict, blank=True)
    local_folder_id = models.UUIDField(null=True, blank=True, editable=False)
    workbench_notebook = models.OneToOneField(
        'notes.Notebook', null=True, blank=True, on_delete=models.SET_NULL, related_name='workbench_project',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']


WORKBENCH_SOURCE_PREFIX = 'workbench_sources/'


def workbench_source_upload_path(instance, filename):
    filename = get_valid_filename(PurePosixPath(filename.replace('\\', '/')).name)
    prefix = f'{WORKBENCH_SOURCE_PREFIX}{instance.user_id}/{instance.pk}_'
    # Course.video_file can reference the same key. Leave room for the storage collision suffix.
    budget = 100 - len(prefix) - 8
    suffix = PurePosixPath(filename).suffix
    if suffix and len(suffix) < budget:
        filename = filename[:-len(suffix)][:budget - len(suffix)] + suffix
    else:
        filename = filename[:budget]
    return prefix + filename


class ProjectSource(models.Model):
    class Type(models.TextChoices):
        PDF = 'pdf', 'PDF'
        IMAGE = 'image', '图片'
        PPTX = 'pptx', 'PPT'
        DOCX = 'docx', 'Word'
        TEXT = 'text', '文本/Markdown'
        WEB_URL = 'web_url', '网页'
        UPLOADED_MEDIA = 'uploaded_media', '本地音视频'
        COURSE = 'course', '站内课程'
        EXTERNAL_VIDEO = 'external_video', '外部视频'
        BILIBILI_SERIES = 'bilibili_series', 'B站合集'
        COURSE_ALBUM = 'course_album', '站内课程专辑'
        WEB_REPO = 'web_repo', '网页/代码仓库目录'

    class OwnerScope(models.TextChoices):
        PROJECT = 'project', '项目'
        STANDALONE_BUILD = 'standalone_build', '独立建树'
        PLATFORM_CORPUS = 'platform_corpus', '平台语料'

    class Status(models.TextChoices):
        PENDING = 'pending', '等待处理'
        PROCESSING = 'processing', '解析中'
        READY = 'ready', '就绪'
        FAILED = 'failed', '失败'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(
        ConversationProject, null=True, blank=True, on_delete=models.CASCADE, related_name='workbench_sources',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name='workbench_sources',
    )
    owner_scope = models.CharField(max_length=24, choices=OwnerScope.choices, default=OwnerScope.PROJECT)
    source_type = models.CharField(max_length=24, choices=Type.choices)
    title = models.CharField(max_length=240)
    file = models.FileField(upload_to=workbench_source_upload_path, max_length=255, blank=True, null=True)
    mime_type = models.CharField(max_length=120, blank=True, default='')
    file_size = models.PositiveBigIntegerField(default=0)
    source_url = models.URLField(max_length=3000, blank=True, default='')
    course = models.ForeignKey('courses.Course', null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='workbench_sources')
    companion_course = models.ForeignKey('courses.Course', null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name='companion_workbench_sources')
    external_key = models.CharField(max_length=200, blank=True, default='', db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    error_message = models.TextField(blank=True, default='')
    is_selected = models.BooleanField(default=True)
    is_primary = models.BooleanField(default=False, db_default=False)
    reading_position = models.JSONField(default=dict, blank=True, db_default={})
    summary = models.TextField(blank=True, default='')
    unit_count = models.PositiveIntegerField(default=0)
    word_count = models.PositiveIntegerField(default=0)
    duration_seconds = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)
    toc_tree = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['project', 'created_at']),
            models.Index(fields=['project', 'is_selected', 'status']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'external_key'],
                condition=models.Q(project__isnull=False) & ~models.Q(external_key=''),
                name='uniq_workbench_project_ext_key',
            ),
        ]


@receiver(pre_delete, sender=ProjectSource)
def delete_project_source_file(sender, instance, using, **kwargs):
    record = sender.objects.using(using).select_for_update().filter(pk=instance.pk).values_list(
        'file', 'companion_course_id', 'user_id',
    ).first()
    if record is None:
        return
    name, companion_id, user_id = record
    if not name and not companion_id:
        return

    def cleanup():
        from courses.models import Course

        if companion_id:
            Course.objects.using(using).filter(
                pk=companion_id, is_workbench_companion=True, is_published=False, author_id=user_id,
                companion_workbench_sources__isnull=True, workbench_sources__isnull=True,
            ).delete()
        if (name and name.startswith(f'{WORKBENCH_SOURCE_PREFIX}{user_id}/')
                and not sender.objects.using(using).filter(file=name).exists()
                and not Course.objects.using(using).filter(pk=companion_id, video_file=name).exists()):
            sender._meta.get_field('file').storage.delete(name)

    transaction.on_commit(cleanup, using=using, robust=True)


class ProjectSourceChunk(models.Model):
    class Anchor(models.TextChoices):
        PAGE = 'page', '页码'
        SLIDE = 'slide', '幻灯片'
        SECTION = 'section', '章节段落'
        TIMESTAMP = 'timestamp', '时间戳'

    source = models.ForeignKey(ProjectSource, on_delete=models.CASCADE, related_name='chunks')
    chunk_index = models.PositiveIntegerField()
    anchor_type = models.CharField(max_length=16, choices=Anchor.choices)
    locator_label = models.CharField(max_length=80)
    heading = models.CharField(max_length=240, blank=True, default='')
    section_node_id = models.CharField(max_length=80, blank=True, default='', db_index=True)
    heading_path = models.CharField(max_length=500, blank=True, default='')
    content = models.TextField()
    page_number = models.PositiveIntegerField(null=True, blank=True)
    slide_number = models.PositiveIntegerField(null=True, blank=True)
    start_seconds = models.FloatField(null=True, blank=True)
    end_seconds = models.FloatField(null=True, blank=True)
    token_estimate = models.PositiveIntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['chunk_index']
        constraints = [
            models.UniqueConstraint(fields=['source', 'chunk_index'], name='uniq_project_source_chunk_index'),
        ]
        indexes = [models.Index(fields=['source', 'anchor_type'])]


class WorkbenchReceipt(models.Model):
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    result = models.JSONField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['project', 'request_id'], name='uniq_workbench_request'),
        ]


class ProjectStudioArtifact(models.Model):
    class Kind(models.TextChoices):
        STUDY_GUIDE = 'study_guide', '资料导读'
        BRIEFING = 'briefing', '精华简报'
        FLASHCARDS = 'flashcards', '记忆闪卡'
        FAQ = 'faq', '核心问答'
        QUIZ = 'quiz', '靶向自测'

    class Status(models.TextChoices):
        GENERATING = 'generating', '生成中'
        READY = 'ready', '已完成'
        FAILED = 'failed', '失败'

    class Mastery(models.TextChoices):
        UNSEEN = 'unseen', '未复习'
        LEARNING = 'learning', '复习中'
        MASTERED = 'mastered', '已掌握'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='studio_artifacts')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='studio_artifacts')
    kind = models.CharField(max_length=24, choices=Kind.choices)
    title = models.CharField(max_length=240)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.GENERATING)
    error_message = models.TextField(blank=True, default='')
    source_ids = models.JSONField(default=list, blank=True)
    content_markdown = models.TextField(blank=True, default='')
    structured_payload = models.JSONField(default=dict, blank=True)
    citations = models.JSONField(default=list, blank=True)
    linked_note = models.ForeignKey(
        'notes.Note', null=True, blank=True, on_delete=models.SET_NULL, related_name='studio_artifacts',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']


class ProjectQuestionBank(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', '等待处理'
        PROCESSING = 'processing', '识别中'
        READY = 'ready', '就绪'
        PARTIAL = 'partial', '部分完成'
        FAILED = 'failed', '失败'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='question_banks')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='project_question_banks')
    title = models.CharField(max_length=240)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    error_message = models.TextField(blank=True, default='')
    source_ids = models.JSONField(default=list, blank=True)
    answer_source_ids = models.JSONField(default=list, blank=True)
    total_units = models.PositiveIntegerField(default=0)
    processed_units = models.PositiveIntegerField(default=0)
    checkpoints = models.JSONField(default=dict, blank=True, db_default={})
    platform_calls = models.PositiveIntegerField(default=0, db_default=0)
    question_count = models.PositiveIntegerField(default=0)
    schema_version = models.CharField(max_length=16, default='1.0')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['project', 'created_at'])]


WORKBENCH_FIGURE_PREFIX = 'workbench_qbank_figures/'


def workbench_qbank_figure_upload_path(instance, filename):
    return f'{WORKBENCH_FIGURE_PREFIX}{instance.bank_id}/{instance.pk}.png'


class ProjectQuestionItem(models.Model):
    class Type(models.TextChoices):
        SINGLE_CHOICE = 'single_choice', '单选题'
        MULTIPLE_CHOICE = 'multiple_choice', '多选题'
        TRUE_FALSE = 'true_false', '判断题'
        FILL_BLANK = 'fill_blank', '填空题'
        SUBJECTIVE = 'subjective', '主观题'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank = models.ForeignKey(ProjectQuestionBank, on_delete=models.CASCADE, related_name='items')
    order_index = models.PositiveIntegerField(default=0)
    number_label = models.CharField(max_length=40, blank=True, default='')
    section_title = models.CharField(max_length=200, blank=True, default='')
    question_type = models.CharField(max_length=24, choices=Type.choices)
    material_stem = models.TextField(blank=True, default='')
    prompt = models.TextField()
    options = models.JSONField(default=list, blank=True)
    correct_answer = models.JSONField(null=True, blank=True)
    has_official_answer = models.BooleanField(default=False)
    explanation = models.TextField(blank=True, default='')
    rubric = models.JSONField(default=list, blank=True)
    has_figure = models.BooleanField(default=False)
    figure_image = models.FileField(upload_to=workbench_qbank_figure_upload_path, max_length=255,
                                    blank=True, null=True)
    figure_caption = models.CharField(max_length=240, blank=True, default='')
    source = models.ForeignKey(ProjectSource, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='question_items')
    source_chunk_id = models.PositiveIntegerField(null=True, blank=True)
    source_page = models.PositiveIntegerField(null=True, blank=True)
    source_locator = models.CharField(max_length=120, blank=True, default='')
    source_quote = models.TextField(blank=True, default='')
    confidence = models.FloatField(default=1.0)
    is_edited = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def invalidate_grades(self):
        affected = self.progress_records.update(
            is_correct=None, last_score=None, last_grading_method='', last_feedback='', last_answer=None,
            attempt_count=0, wrong_count=0, last_answered_at=None, updated_at=timezone.now(),
        )
        if affected:
            WorkbenchReceipt.objects.filter(
                project_id=self.bank.project_id, result__item_id=str(self.pk),
            ).update(result={'reset': True})

    class Meta:
        ordering = ['order_index', 'created_at']
        indexes = [models.Index(fields=['bank', 'order_index'])]


class ArchivedQuestionFigure(models.Model):
    # Only needed when a live question is removed while a paper still refers to its figure.
    id = models.UUIDField(primary_key=True)
    bank = models.ForeignKey(ProjectQuestionBank, on_delete=models.CASCADE, related_name='archived_figures')
    source = models.ForeignKey(ProjectSource, on_delete=models.CASCADE)
    figure_image = models.FileField(max_length=255)


@receiver(post_delete, sender=ArchivedQuestionFigure)
@receiver(post_delete, sender=ProjectQuestionItem)
def delete_workbench_qbank_figure(sender, instance, using, **kwargs):
    figure = instance.figure_image
    if figure and figure.name.startswith(f'{WORKBENCH_FIGURE_PREFIX}{instance.bank_id}/'):
        transaction.on_commit(lambda: figure.storage.delete(figure.name), using=using, robust=True)


@receiver(pre_delete, sender=ProjectSource)
def clear_workbench_question_provenance(sender, instance, using, **kwargs):
    papers = ProjectQuestionPaper.objects.using(using).select_for_update().filter(bank__project_id=instance.project_id)
    for paper in papers.iterator():
        affected = [row for row in paper.items if row.get('source_id') == str(instance.pk)]
        if affected:
            for row in affected:
                row.update(source_id=None, source_chunk_id=None, source_page=None, source_locator='',
                           source_quote='', has_figure=False, figure_url=None, figure_caption='')
            paper.save(update_fields=['items'])
    items = ProjectQuestionItem.objects.using(using).filter(source=instance)
    for item in items.exclude(figure_image__isnull=True).exclude(figure_image='').only('bank_id', 'figure_image'):
        delete_workbench_qbank_figure(ProjectQuestionItem, item, using)
    items.update(
        has_figure=False, figure_image=None, figure_caption='', source_chunk_id=None,
        source_page=None, source_locator='', source_quote='', updated_at=timezone.now(),
    )


class ProjectQuestionProgress(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='project_question_progress')
    bank = models.ForeignKey(ProjectQuestionBank, on_delete=models.CASCADE, related_name='progress_records')
    item = models.ForeignKey(ProjectQuestionItem, on_delete=models.CASCADE, related_name='progress_records')
    last_answer = models.JSONField(null=True, blank=True)
    is_correct = models.BooleanField(null=True, blank=True)
    last_score = models.FloatField(null=True, blank=True)
    last_feedback = models.TextField(blank=True, default='')
    last_grading_method = models.CharField(max_length=32, blank=True, default='')
    attempt_count = models.PositiveIntegerField(default=0)
    wrong_count = models.PositiveIntegerField(default=0)
    is_favorite = models.BooleanField(default=False)
    user_note = models.TextField(blank=True, default='')
    last_answered_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'item'], name='uniq_wb_qbank_user_item_progress'),
        ]


class ProjectQuestionPaper(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank = models.ForeignKey(ProjectQuestionBank, on_delete=models.CASCADE, related_name='papers')
    items = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class ProjectQuestionExamAttempt(models.Model):
    paper = models.OneToOneField(ProjectQuestionPaper, null=True, on_delete=models.CASCADE, related_name='attempt')
    platform_calls = models.PositiveIntegerField(null=True)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank = models.ForeignKey(ProjectQuestionBank, on_delete=models.CASCADE, related_name='exam_attempts')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='project_question_exam_attempts')
    duration_seconds = models.PositiveIntegerField(default=0)
    score = models.FloatField(default=0)
    max_score = models.FloatField(default=0)
    correct_count = models.PositiveIntegerField(default=0)
    answered_count = models.PositiveIntegerField(default=0)
    total_count = models.PositiveIntegerField(default=0)
    results = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class Conversation(models.Model):
    """会话元数据：LLM 生成的标题等。"""
    conversation_id = models.UUIDField(unique=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    bot = models.ForeignKey('Bot', on_delete=models.CASCADE)
    title = models.CharField(max_length=120, blank=True, default='')
    auto_title = models.BooleanField(default=False, db_default=False)
    subject = models.CharField(max_length=60, blank=True, default='', db_default='')
    reading_position = models.JSONField(default=dict, blank=True, db_default={})
    previous_titles = models.TextField(blank=True, default='', db_default='')
    is_archived = models.BooleanField(default=False, db_default=False)
    is_pinned = models.BooleanField(default=False)
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, null=True, blank=True, related_name='conversations')
    knowledge_block_id = models.PositiveBigIntegerField(null=True, blank=True)
    block_stage_id = models.CharField(max_length=60, blank=True, default='')
    block_version_id = models.PositiveBigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        unique_together = [('user', 'conversation_id')]
        constraints = [models.UniqueConstraint(fields=('project', 'knowledge_block_id'), name='unique_project_block_chat')]

    def titles_before(self, title):
        titles = self.previous_titles.splitlines()
        if self.title and self.title != title and self.title not in titles:
            titles.append(self.title)
        return '\n'.join(titles)

    @property
    def learning_activity(self):
        if self.knowledge_block_id is None:
            return None
        return {key: value for key, value in (
            ('block_id', self.knowledge_block_id), ('stage_id', self.block_stage_id),
            ('version_id', self.block_version_id),
        ) if value}


def mark_runtime_requests_deleted(messages, user_id):
    from users.models import AIUsageReservation

    reservations = AIUsageReservation.objects.using(messages.db).filter(user_id=user_id)
    answers = messages.filter(role='assistant')
    linked = reservations.alias(message_key=Cast(KeyTextTransform('message_id', 'response'), models.CharField()))
    answer_keys = answers.values(message_key=Cast('pk', models.CharField()))
    linked.filter(response__engine='ulr', message_key__in=answer_keys).update(
        response={'engine': 'ulr', 'deleted': True})
    linked.filter(response__engine='dsh', response__metadata__dsh_handoff=True,
                  message_key__in=answer_keys).update(response={'deleted': True})
    prompt_keys = messages.filter(role='user').values(message_key=Cast('pk', models.CharField()))
    legacy = linked.filter(status='succeeded', response__engine__isnull=True).alias(
        prompt_key=Cast(KeyTextTransform.from_lookup('response__metadata__learning_turn__message_id'), models.CharField()))
    legacy.filter(models.Q(response__done=True, message_key__in=answer_keys) |
                  models.Q(response__type='done', prompt_key__in=prompt_keys)).update(response={'deleted': True})
    sessions = answers.filter(metadata__engine__in=('dsh', 'dsh_import')).values_list(
        'metadata__dsh_session_id', 'metadata__dsh_imported_session_id').distinct()
    for legacy_id, imported_id in sessions:
        session_id = legacy_id or imported_id
        if session_id:
            reservations.filter(response__engine='dsh', response__session_id=session_id).update(
                response={'engine': 'dsh', 'session_id': session_id, 'deleted': True})


def chat_receipt_deleted(reservation):
    response = reservation.response
    if response.get('deleted'):
        return True
    if reservation.status != 'succeeded':
        return False
    answers = AIChatMessage.objects.filter(user_id=reservation.user_id, role='assistant')
    if response.get('done') is True:
        message_id = response.get('message_id')
        return type(message_id) is not int or not answers.filter(pk=message_id).exists()
    if response.get('type') == 'done' and not response.get('engine'):
        metadata = response.get('metadata')
        turn = metadata.get('learning_turn') if isinstance(metadata, dict) else None
        prompt_id = turn.get('message_id') if isinstance(turn, dict) else None
        return type(prompt_id) is not int or not answers.filter(metadata__learning_turn__message_id=prompt_id).exists()
    return False


def cancel_conversation_requests(user_id, conversation_id, using):
    from users.models import AIUsageReservation

    AIUsageReservation.objects.using(using).filter(user_id=user_id,
        conversation_id=conversation_id, status__in=('pending', 'released')).update(
        status='released', response={'deleted': True}, updated_at=timezone.now())


@receiver(pre_delete, sender=Conversation)
def delete_conversation_messages(sender, instance, using, **kwargs):
    # Share the row lock with the runtime's final commit.
    Conversation.objects.using(using).select_for_update().filter(pk=instance.pk).exists()
    cancel_conversation_requests(instance.user_id, instance.conversation_id, using)
    messages = AIChatMessage.objects.using(using).filter(
        user_id=instance.user_id, conversation_id=instance.conversation_id,
    )
    mark_runtime_requests_deleted(messages, instance.user_id)
    messages.delete()


class Bot(models.Model):
    BOT_TYPE_CHOICES = (
        ('planner', '学习教练'),
        ('exam_generator', '工作台'),
    )
    name = models.CharField(max_length=100)
    avatar = models.ImageField(upload_to='bot_avatars/', blank=True, null=True)
    system_prompt = models.TextField()
    bot_type = models.CharField(max_length=20, choices=BOT_TYPE_CHOICES, default='planner', verbose_name="机器人类型")
    is_xiaoyu = models.BooleanField(default=False, editable=False)
    is_active = models.BooleanField(default=True)
    institution = models.ForeignKey(
        'users.Institution', on_delete=models.CASCADE,
        null=True, blank=True, related_name='bots',
        verbose_name="所属机构",
    )
    institution_personality = models.JSONField(
        default=dict, blank=True,
        verbose_name="机构人格配置",
        help_text="机构自定义人格配置：教学风格、知识范围、语气等",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['is_xiaoyu'], condition=models.Q(is_xiaoyu=True), name='one_xiaoyu_bot'),
            models.CheckConstraint(
                condition=models.Q(is_active=False) | models.Q(bot_type__in=('planner', 'exam_generator')),
                name='only_current_bot_types_active',
            ),
        ]

    def __str__(self):
        return self.name


class HistoricalBotVisibility(models.Model):
    """旧机构助教可见性配置，保留历史记录。"""
    institution = models.ForeignKey(
        'users.Institution', on_delete=models.CASCADE,
        related_name='hidden_bots',
    )
    bot = models.ForeignKey(
        Bot, on_delete=models.CASCADE,
        related_name='hidden_for',
    )
    is_visible = models.BooleanField(default=True, verbose_name="是否对学员可见")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('institution', 'bot')]
        verbose_name = '历史助教可见性'
        verbose_name_plural = '历史助教可见性'

    def __str__(self):
        return f"{self.institution.name} - {self.bot.name}: {'可见' if self.is_visible else '隐藏'}"


class AgentMemory(models.Model):
    """Agent 持久记忆：跨会话记住用户偏好、学业背景、教师上下文。"""
    MEMORY_TYPES = (
        ('preference', '偏好'),
        ('academic', '学业'),
        ('interaction', '交互'),
        ('teacher_context', '教师上下文'),
    )
    SOURCE_CHOICES = (
        ('auto', 'AI提取'),
        ('dsh', '服务端提取'),
        ('manual', '用户设置'),
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='agent_memories')
    memory_type = models.CharField(max_length=20, choices=MEMORY_TYPES, default='preference', db_index=True)
    key = models.CharField(max_length=200, verbose_name="记忆键", help_text="如: 偏好数学推导风格")
    value = models.TextField(verbose_name="记忆值", help_text="如: 喜欢用具体例子先引入，再给出严格证明")
    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='auto')
    evidence = models.TextField(blank=True, default='', help_text="触发该记忆的用户原话")
    source_conversation_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    source_turn_id = models.PositiveBigIntegerField(null=True)
    confidence = models.FloatField(default=0.5, help_text="置信度 0-1")
    last_used_at = models.DateTimeField(null=True, blank=True)
    use_count = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'memory_type', 'key'],
                name='uniq_user_memory_type_key',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'memory_type', 'is_active']),
            models.Index(fields=['user', 'is_active', 'confidence']),
        ]

    def __str__(self):
        return f"[{self.memory_type}] {self.key}: {self.value[:30]}"


class MemoryWriteState(models.Model):
    deleted_keys = models.JSONField(default=dict, blank=True, db_default={})

    @staticmethod
    def key_id(memory_type, key):
        from hashlib import sha256
        return sha256(f'{memory_type}:{key}'.encode()).hexdigest()

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    revision = models.PositiveBigIntegerField(default=0)


@receiver(pre_delete, sender=AgentMemory)
def invalidate_pending_fact_writes(sender, instance, origin, **kwargs):
    if isinstance(origin, AgentMemory) or getattr(origin, 'model', None) is AgentMemory:
        from .services.memory_core import invalidate_fact_writes
        invalidate_fact_writes(instance.user_id)
        state = MemoryWriteState.objects.select_for_update().get(user_id=instance.user_id)
        last = AIChatMessage.objects.filter(user_id=instance.user_id, role='user').order_by('-pk').values_list('pk', flat=True).first()
        if last:
            state.deleted_keys[state.key_id(instance.memory_type, instance.key)] = last
            state.save(update_fields=['deleted_keys'])


class TaskMemoryProgram(models.Model):
    request_key = models.CharField(max_length=160, unique=True)
    definition = models.JSONField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)


class TaskMemoryState(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    project = models.OneToOneField('ConversationProject', on_delete=models.CASCADE)
    revision = models.PositiveIntegerField(default=0)


class TaskMemoryObject(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    project = models.ForeignKey('ConversationProject', null=True, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64)
    kind = models.CharField(max_length=20)
    value = models.JSONField()
    fact = models.ForeignKey('AgentMemory', null=True, on_delete=models.CASCADE)
    question = models.ForeignKey('AIChatMessage', null=True, on_delete=models.CASCADE, related_name='+')
    answer = models.ForeignKey('AIChatMessage', null=True, on_delete=models.CASCADE, related_name='+')
    task = models.ForeignKey('ProjectLearningTask', null=True, on_delete=models.CASCADE)
    assessment = models.ForeignKey('quizzes.ExamQuestionResult', null=True, on_delete=models.CASCADE)
    event = models.ForeignKey('ProjectLearningEvent', null=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'digest'], name='task_memory_object_identity')]


class TaskMemoryFrame(models.Model):
    memory = models.ForeignKey(TaskMemoryState, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    program = models.ForeignKey(TaskMemoryProgram, on_delete=models.PROTECT)
    source = models.JSONField()
    occurred_at = models.DateTimeField()
    packet_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['memory', 'revision'], name='task_memory_frame_revision')]


class PrismMemory(models.Model):
    """One scoped representation/operator state; private evidence is never promoted."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                              on_delete=models.CASCADE, related_name='prism_memories')
    scope = models.CharField(max_length=12, choices=[('student', 'Student'), ('system', 'System')])
    key = models.CharField(max_length=160, unique=True)
    fields = models.JSONField(default=list)
    definitions = models.JSONField(default=dict)
    cases = models.JSONField(default=list)
    operators = models.JSONField(default=list)
    provenance = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(
            models.Q(scope='system', owner__isnull=True) | models.Q(scope='student', owner__isnull=False)
        ), name='prism_memory_scope_owner')]


class PrismEpisode(models.Model):
    """Grounded model observations; source deletion removes the observation."""
    question = models.OneToOneField(AIChatMessage, on_delete=models.CASCADE, related_name='prism_episode')
    answer = models.ForeignKey(AIChatMessage, on_delete=models.CASCADE, related_name='+')
    observation = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class PrismApplication(models.Model):
    question = models.OneToOneField(AIChatMessage, on_delete=models.CASCADE, related_name='prism_application')
    packet = models.JSONField(default=dict)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class PrismRevision(models.Model):
    memory = models.ForeignKey(PrismMemory, on_delete=models.CASCADE, related_name='revisions')
    before = models.JSONField()
    report = models.JSONField()
    accepted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class PrismProposal(models.Model):
    """Unverified relation or shared abstraction, separate from active memory."""
    memory = models.ForeignKey(PrismMemory, on_delete=models.CASCADE, related_name='proposals')
    question = models.ForeignKey(AIChatMessage, null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    source_episode = models.ForeignKey(PrismEpisode, null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    kind = models.CharField(max_length=12, choices=[('relation', 'Relation'), ('shared', 'Shared'), ('migration', 'Migration'), ('mapping', 'Mapping')])
    key = models.CharField(max_length=160)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, default='pending', choices=[
        ('pending', 'Pending'), ('accepted', 'Accepted'), ('rejected', 'Rejected')])
    review = models.JSONField(default=dict)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['memory', 'question', 'kind', 'key'], name='prism_proposal_question'),
            models.UniqueConstraint(fields=['memory', 'kind', 'key'], condition=models.Q(question__isnull=True),
                                    name='prism_proposal_shared'),
        ]


class MemoryExtractionLog(models.Model):
    """同一轮用户发言只提取一次，防止重试或旧来源重建已删除的记忆。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='memory_extraction_logs')
    conversation_id = models.CharField(max_length=64, db_index=True)
    message_hash = models.CharField(max_length=64)
    source_message_id = models.PositiveBigIntegerField(null=True, blank=True)
    answer_message_id = models.PositiveBigIntegerField(null=True, blank=True)
    candidate_count = models.IntegerField(default=0)
    saved_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'conversation_id', 'message_hash'],
                name='uniq_memory_extraction_turn',
            ),
        ]
        indexes = [models.Index(fields=['user', 'created_at'])]


class PendingMemoryExtraction(models.Model):
    attempts = models.PositiveSmallIntegerField(default=0, db_default=0)
    last_error = models.CharField(max_length=200, default='', blank=True, db_default='')
    source_message = models.ForeignKey(AIChatMessage, on_delete=models.CASCADE, related_name='+')
    answer_message = models.OneToOneField(AIChatMessage, on_delete=models.CASCADE, related_name='+')
    dispatch_after = models.DateTimeField(default=timezone.now, db_index=True)
    running_until = models.DateTimeField(null=True)
    provider_retry_used = models.BooleanField(default=False, db_default=False)


class PendingConversationTitle(models.Model):
    attempts = models.PositiveSmallIntegerField(default=0, db_default=0)
    last_error = models.CharField(max_length=200, default='', blank=True, db_default='')
    conversation = models.OneToOneField(Conversation, on_delete=models.CASCADE, related_name='+')
    answer_message = models.OneToOneField(AIChatMessage, on_delete=models.CASCADE, related_name='+')
    expected_title = models.CharField(max_length=120)
    dispatch_after = models.DateTimeField(default=timezone.now, db_index=True)
    running_until = models.DateTimeField(null=True)


class DshSubmission(models.Model):
    """学生明确确认的诊断或答疑结果，独立于模型调用额度。"""
    request_id = models.UUIDField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=16, choices=[('diagnostic', '诊断'), ('faq', '答疑')])
    fingerprint = models.CharField(max_length=64)
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class ActionCardInteraction(models.Model):
    """追踪学生通过 Action Card 的交互行为（点击、完成）。

    面向 VC 的数据基础：哪些卡片被学生实际使用了、转化率如何。
    """
    ACTION_TYPES = (
        ('video', '视频'), ('quiz', '做题'), ('review', '复习'),
        ('course', '课程'), ('chart', '图表'), ('plan', '计划'), ('exam', '考试'),
        ('reply', '回复'),
    )

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='card_interactions')
    card_title = models.CharField(max_length=200, verbose_name="卡片标题")
    card_action_type = models.CharField(max_length=20, choices=ACTION_TYPES, verbose_name="动作类型")
    card_action_url = models.CharField(max_length=500, verbose_name="跳转 URL")
    card_icon = models.CharField(max_length=20, blank=True, default='', verbose_name="图标类型")
    card_description = models.TextField(blank=True, default='', verbose_name="卡片描述")

    clicked = models.BooleanField(default=True, verbose_name="已点击")
    completed = models.BooleanField(default=False, verbose_name="已完成")
    clicked_at = models.DateTimeField(auto_now_add=True, verbose_name="点击时间")
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="完成时间")

    metadata = models.JSONField(default=dict, blank=True, help_text="额外数据：题目 ID、课程 ID 等")

    class Meta:
        ordering = ['-clicked_at']
        indexes = [
            models.Index(fields=['user', 'card_action_type']),
            models.Index(fields=['user', 'completed']),
        ]
        verbose_name = '行动卡片交互'
        verbose_name_plural = '行动卡片交互'

    def __str__(self):
        status = '✅' if self.completed else '⬜'
        return f"{status} {self.user} - {self.card_title}"


class AITrajectory(models.Model):
    """Agent 对话轨迹，用于后续 MUTAR 自进化优化。"""
    
    OUTCOME_CHOICES = (
        ('success', '成功'),
        ('partial', '部分成功'),
        ('failure', '失败'),
        ('unknown', '未知'),
    )
    
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='trajectories')
    bot = models.ForeignKey('Bot', on_delete=models.CASCADE, related_name='trajectories')
    conversation_id = models.UUIDField(db_index=True)
    
    # Trajectory 数据
    messages = models.JSONField(help_text="完整对话记录")
    tool_calls = models.JSONField(default=list, help_text="工具调用序列")
    tool_outputs = models.JSONField(default=list, help_text="工具返回结果")
    
    # 结果评估
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES, default='unknown')
    outcome_metrics = models.JSONField(default=dict, help_text="结果指标：掌握率变化、任务完成度等")
    
    # Prompt 变体（用于 A/B 测试）
    prompt_variant = models.CharField(max_length=50, default='baseline', help_text="使用的 prompt 变体标识")
    
    # 元数据
    created_at = models.DateTimeField(auto_now_add=True)
    evaluated_at = models.DateTimeField(null=True, blank=True, help_text="结果评估时间")
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'bot', 'created_at']),
            models.Index(fields=['conversation_id']),
            models.Index(fields=['outcome', 'created_at']),
        ]
        verbose_name = '对话轨迹'
        verbose_name_plural = '对话轨迹'
    
    def __str__(self):
        return f"{self.user} - {self.bot.name} - {self.conversation_id}"


class Experience(models.Model):
    """经验路由器：从 Agent 对话轨迹中提取的可复用规律。

    一条经验 = 从成功/失败轨迹中提取的规律 + 路由目标维度 + 触发条件 + 验证状态。
    """

    DIMENSION_CHOICES = (
        ('prompt', 'Prompt 策略'),
        ('memory', '个体记忆'),
        ('tool', '工具配置'),
        ('workflow', '工作流模式'),
    )

    SCOPE_CHOICES = (
        ('global', '全局生效'),
        ('student', '指定学生'),
        ('kp_chain', '知识依赖链'),
        ('institution', '指定机构'),
    )

    CONFIDENCE_CHOICES = (
        ('low', '建议（临时注入，不持久化）'),
        ('medium', '验证中（小流量 A/B）'),
        ('high', '持久化（已通过反事实验证）'),
    )

    STATUS_CHOICES = (
        ('active', '活跃'),
        ('dormant', '休眠（60天未触发）'),
        ('archived', '归档（90天未触发）'),
        ('retired', '淘汰（验证失败）'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        null=True, blank=True, related_name='experiences',
        help_text='规律发现者（全局规律可为 null）',
    )
    trajectory = models.ForeignKey(
        'AITrajectory', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='experiences',
        help_text='来源轨迹',
    )

    # 路由
    dimension = models.CharField(max_length=20, choices=DIMENSION_CHOICES)
    scope_type = models.CharField(max_length=20, choices=SCOPE_CHOICES, default='global')
    scope_value = models.JSONField(default=dict, help_text='作用范围实体，如 {"student_id": 123, "kp_id": 45}')

    # 内容
    title = models.CharField(max_length=200, help_text='规律一句话摘要')
    trigger = models.JSONField(default=dict, help_text='触发条件表达式')
    effect = models.JSONField(default=dict, help_text='规律内容与参数')

    # 生命周期
    confidence = models.CharField(max_length=10, choices=CONFIDENCE_CHOICES, default='low')
    weight = models.FloatField(default=1.0, help_text='权重 = 验证次数 × 最近 Δmastery')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    verify_count = models.PositiveIntegerField(default=0, help_text='验证通过次数')
    verify_fail_count = models.PositiveIntegerField(default=0, help_text='验证失败次数')
    last_triggered_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-weight', '-created_at']
        indexes = [
            models.Index(fields=['dimension', 'status', 'confidence']),
            models.Index(fields=['scope_type', 'scope_value']),
            models.Index(fields=['status', 'last_triggered_at']),
        ]
        verbose_name = '经验规律'
        verbose_name_plural = '经验规律'

    def __str__(self):
        return f"[{self.get_dimension_display()}] {self.title} ({self.get_confidence_display()})"


class ExperienceVerification(models.Model):
    """经验验证记录：学生做题后触发，记录与经验相关的成绩数据。

    积累足够数据后用于反事实对比：实验组（经验触发过）vs 对照组。
    """

    experience = models.ForeignKey(
        'Experience', on_delete=models.CASCADE,
        related_name='verifications',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='experience_verifications',
    )
    kp_id = models.PositiveIntegerField(help_text='触发验证的知识点 ID')
    score = models.FloatField(help_text='得分')
    max_score = models.FloatField(help_text='满分')
    score_ratio = models.FloatField(help_text='得分率 score/max_score')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['experience', 'user']),
            models.Index(fields=['experience', 'created_at']),
        ]
        verbose_name = '经验验证记录'
        verbose_name_plural = '经验验证记录'

    def __str__(self):
        return f"Verification({self.experience_id}, user={self.user_id}, kp={self.kp_id}, {self.score_ratio:.0%})"


class UserProfile(models.Model):
    """用户 6 维画像持久化存储，替代纯 Redis 缓存。

    memory_analyzer.py 异步分析对话后写入此模型。
    """

    class LearningStyle(models.TextChoices):
        FORMULA_ORIENTED = 'formula_oriented', '公式导向'
        VISUAL_LEARNER = 'visual_learner', '视觉型'
        EXAMPLE_DRIVEN = 'example_driven', '示例驱动'
        MEMORIZATION_ORIENTED = 'memorization_oriented', '记忆导向'
        BALANCED = 'balanced', '均衡'

    class ResponseLength(models.TextChoices):
        PREFERS_BRIEF = 'prefers_brief', '偏好简洁'
        PREFERS_DETAILED = 'prefers_detailed', '偏好详细'
        BALANCED = 'balanced', '均衡'

    class InteractionStyle(models.TextChoices):
        DEEP_QUESTIONER = 'deep_questioner', '深度提问者'
        CRITICAL_THINKER = 'critical_thinker', '批判性思维者'
        PASSIVE_LEARNER = 'passive_learner', '被动学习者'

    class CognitiveState(models.TextChoices):
        FOCUSED = 'focused', '专注'
        ANXIOUS = 'anxious', '焦虑'
        OVERWHELMED = 'overwhelmed', '不堪重负'
        MOTIVATED = 'motivated', '积极进取'

    class DomainExpertise(models.TextChoices):
        BEGINNER = 'beginner', '初学者'
        INTERMEDIATE = 'intermediate', '中级'
        ADVANCED = 'advanced', '高级'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name='user_profile',
    )
    learning_style = models.CharField(
        max_length=32,
        choices=LearningStyle.choices,
        default=LearningStyle.BALANCED,
        blank=True,
    )
    response_length = models.CharField(
        max_length=32,
        choices=ResponseLength.choices,
        default=ResponseLength.BALANCED,
        blank=True,
    )
    interaction_style = models.CharField(
        max_length=32,
        choices=InteractionStyle.choices,
        default=InteractionStyle.PASSIVE_LEARNER,
        blank=True,
    )
    cognitive_state = models.CharField(
        max_length=32,
        choices=CognitiveState.choices,
        default=CognitiveState.FOCUSED,
        blank=True,
    )
    domain_expertise = models.CharField(
        max_length=32,
        choices=DomainExpertise.choices,
        default=DomainExpertise.INTERMEDIATE,
        blank=True,
    )
    confidence = models.FloatField(default=0.0)
    raw_analysis = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '用户画像'
        verbose_name_plural = '用户画像'

    def __str__(self):
        return f"UserProfile({self.user_id})"


class ProjectLearning(models.Model):
    planning_enabled = models.BooleanField(default=False)
    reminders_enabled = models.BooleanField(default=False)
    project = models.OneToOneField(ConversationProject, on_delete=models.CASCADE, related_name='learning')
    status = models.CharField(max_length=16, default='preparing')
    plan = models.JSONField(default=dict, blank=True)
    resources = models.JSONField(default=list, blank=True)
    current_stage = models.CharField(max_length=60, blank=True)
    feedback = models.TextField(blank=True)
    next_action = models.TextField(blank=True)
    pending_plan = models.JSONField(default=dict, blank=True)
    revision = models.PositiveIntegerField(default=0)
    last_conversation = models.ForeignKey(Conversation, null=True, blank=True, on_delete=models.SET_NULL)
    followup_at = models.DateTimeField(null=True, blank=True, db_index=True)
    followup_text = models.TextField(blank=True)
    resume_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class ProjectLearningEvent(models.Model):
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='learning_events')
    message = models.ForeignKey(AIChatMessage, null=True, blank=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=20)
    content = models.JSONField(default=dict)
    request_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class LearningResource(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    url = models.URLField(max_length=3000)
    url_hash = models.CharField(max_length=64)
    title = models.CharField(max_length=200)
    excerpt = models.TextField()
    read_at = models.DateTimeField()
    domain = models.CharField(max_length=100, blank=True)
    topic = models.CharField(max_length=200, blank=True)
    level = models.CharField(max_length=80, blank=True)
    edition = models.CharField(max_length=80, blank=True)
    is_archived = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'url_hash'], name='learning_resource_user_url')]


class LearningComponentTemplate(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField(max_length=100)
    digest = models.CharField(max_length=64)
    specification = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['owner', 'digest'], name='unique_learning_component_template')]


class LearningStrategy(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    source_event = models.OneToOneField(ProjectLearningEvent, on_delete=models.CASCADE)
    domain = models.CharField(max_length=100, blank=True)
    topic = models.CharField(max_length=200, blank=True)
    is_retired = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)


class LearningStrategyUse(models.Model):
    strategy = models.ForeignKey(LearningStrategy, on_delete=models.CASCADE, related_name='uses')
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE)
    message = models.ForeignKey(AIChatMessage, on_delete=models.CASCADE)
    reason = models.TextField()
    method_version = models.ForeignKey('LearningStrategyVersion', null=True, blank=True, on_delete=models.SET_NULL)
    decision = models.JSONField(default=dict, blank=True)
    exposure = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['strategy', 'message'], name='learning_strategy_use_message')]


class LearningStrategyReview(models.Model):
    use = models.ForeignKey(LearningStrategyUse, on_delete=models.CASCADE, related_name='reviews')
    evidence_event = models.ForeignKey(ProjectLearningEvent, on_delete=models.CASCADE)
    judgement = models.CharField(max_length=16, choices=[('support', '支持观察'), ('against', '相反观察'), ('uncertain', '尚不确定')])
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['use', 'evidence_event'], name='learning_strategy_review_evidence')]


class LearningResourceVersion(models.Model):
    resource = models.ForeignKey(LearningResource, on_delete=models.CASCADE, related_name='versions')
    revision = models.PositiveIntegerField()
    snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['resource', 'revision'], name='learning_resource_version')]


class LearningKnowledgeMap(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    revision = models.PositiveIntegerField(default=1)


class LearningKnowledgeVersion(models.Model):
    knowledge_map = models.ForeignKey(LearningKnowledgeMap, on_delete=models.CASCADE, related_name='versions')
    revision = models.PositiveIntegerField()
    snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['knowledge_map', 'revision'], name='learning_knowledge_version')]


class ProjectLearningTask(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='learning_tasks')
    knowledge_version = models.ForeignKey(LearningKnowledgeVersion, null=True, blank=True, on_delete=models.CASCADE)
    node_id = models.CharField(max_length=60, blank=True)
    stage_id = models.CharField(max_length=60)
    title = models.CharField(max_length=200)
    instructions = models.TextField()
    question_ids = models.JSONField()
    question_snapshot = models.JSONField()
    definition = models.JSONField(default=dict, blank=True)
    purpose = models.CharField(max_length=16, default='practice', choices=[('diagnostic', '起点检查'), ('practice', '练习'), ('recheck', '再次检验')])
    source_task = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='followup_tasks')
    strategy_use = models.ForeignKey(LearningStrategyUse, null=True, blank=True, on_delete=models.SET_NULL, related_name='outcome_tasks')
    mode = models.CharField(max_length=16, choices=[('apply', '应用'), ('transfer', '迁移')])
    assistance = models.CharField(max_length=16, default='unknown')
    exam = models.OneToOneField('quizzes.QuizExam', null=True, blank=True, on_delete=models.CASCADE, related_name='learning_task')
    created_at = models.DateTimeField(auto_now_add=True)


class TeachingMechanismVersion(models.Model):
    kind = models.CharField(max_length=1, choices=[('G', '生成'), ('S', '选择'), ('E', '评价'), ('M', '改进')])
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL)
    digest = models.CharField(max_length=64, unique=True)
    content = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class TeachingDecisionLog(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='teaching_decisions')
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='teaching_decisions')
    message = models.ForeignKey(AIChatMessage, on_delete=models.CASCADE, related_name='teaching_decisions')
    answer = models.ForeignKey(AIChatMessage, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='committed_teaching_decisions')
    task = models.ForeignKey(ProjectLearningTask, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='teaching_decisions')
    decision_point = models.CharField(max_length=40, choices=[
        ('recheck_timing', '复测时机'), ('method_ranking', '方法候选排序')])
    mechanism = models.ForeignKey(TeachingMechanismVersion, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='decisions')
    policy_version = models.CharField(max_length=80)
    selection_mode = models.CharField(max_length=32, choices=[
        ('deterministic', '确定性'), ('stratified_random', '受控随机'),
        ('bounded_exploration', '受限探索'), ('shadow_only', '影子评估')])
    selected_action = models.CharField(max_length=120)
    propensity = models.FloatField(null=True, blank=True)
    candidates = models.JSONField(default=list)
    sdtm_frame_id = models.BigIntegerField(null=True, blank=True)
    sdtm_program_digest = models.CharField(max_length=64, blank=True, default='')
    trace_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    context_snapshot = models.JSONField(default=dict)
    exposure = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['message', 'decision_point'], name='teaching_decision_message_point')]
        indexes = [models.Index(fields=['project', 'decision_point', 'created_at'])]


class LearningStrategyVersion(models.Model):
    strategy = models.ForeignKey(LearningStrategy, on_delete=models.CASCADE, related_name='versions')
    generator = models.ForeignKey(TeachingMechanismVersion, null=True, blank=True, on_delete=models.SET_NULL)
    digest = models.CharField(max_length=64)
    snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['strategy', 'digest'], name='learning_strategy_version_hash')]


class LearningStrategyOutcome(models.Model):
    use = models.ForeignKey(LearningStrategyUse, on_delete=models.CASCADE, related_name='task_outcomes')
    task = models.ForeignKey(ProjectLearningTask, on_delete=models.CASCADE)
    result = models.ForeignKey('quizzes.ExamQuestionResult', on_delete=models.CASCADE)
    event = models.ForeignKey(ProjectLearningEvent, on_delete=models.CASCADE)
    snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['use', 'result'], name='learning_strategy_outcome_result')]


class TeachingResearchRun(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE)
    kind = models.CharField(max_length=1, choices=[('G', '生成'), ('E', '评价'), ('S', '选择')])
    baseline = models.ForeignKey(TeachingMechanismVersion, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    candidate = models.ForeignKey(TeachingMechanismVersion, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    packet_hash = models.CharField(max_length=64)
    protocol = models.JSONField()
    report = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class TeachingMechanismActivation(models.Model):
    kind = models.CharField(max_length=1, choices=[('G', '生成'), ('S', '选择'), ('E', '评价')])
    scope = models.CharField(max_length=24, choices=[('project_canary', '项目灰度'), ('global', '全局')])
    project = models.ForeignKey(ConversationProject, null=True, blank=True, on_delete=models.CASCADE,
                                related_name='mechanism_activations')
    decision_point = models.CharField(max_length=40, blank=True, default='')
    research_run = models.ForeignKey(TeachingResearchRun, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='activations')
    mechanism = models.ForeignKey(TeachingMechanismVersion, on_delete=models.PROTECT, related_name='activations')
    previous = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='successors')
    published_program = models.ForeignKey(TaskMemoryProgram, null=True, blank=True, on_delete=models.SET_NULL,
                                          related_name='rsi_activations')
    status = models.CharField(max_length=24, choices=[('gate_passed', '通过门禁'), ('canary_active', '灰度生效'),
                                                     ('active', '正式生效'), ('rolled_back', '已回滚'), ('rejected', '已拒绝')])
    gate_report = models.JSONField(default=dict)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='approved_mechanism_activations')
    approved_at = models.DateTimeField(null=True, blank=True)
    rolled_back_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='rolled_back_mechanism_activations')
    rolled_back_at = models.DateTimeField(null=True, blank=True)
    rollback_reason = models.CharField(max_length=500, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['kind', 'scope', 'project', 'decision_point', 'status', 'created_at'])]
        constraints = [
            models.UniqueConstraint(fields=['kind', 'scope', 'project', 'decision_point'],
                condition=models.Q(project__isnull=False, status__in=('canary_active', 'active')),
                name='rsi_active_project_slot'),
            models.UniqueConstraint(fields=['kind', 'scope', 'decision_point'],
                condition=models.Q(project__isnull=True, status__in=('canary_active', 'active')),
                name='rsi_active_global_slot'),
        ]


class LearningMemoryGrant(models.Model):
    """A revocable workspace credential or a legacy project credential."""

    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='memory_grants', null=True)
    learner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True)
    name = models.CharField(max_length=80)
    digest = models.CharField(max_length=64, unique=True)
    can_write = models.BooleanField(default=False)
    share_notes = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    oauth_resource = models.URLField(blank=True, default='')
    oauth_client_id = models.CharField(max_length=100, blank=True, default='')
    oauth_account_session_version = models.PositiveIntegerField(null=True)
    oauth_authorized_until = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(project__isnull=True, learner__isnull=False) |
                                               models.Q(project__isnull=False, learner__isnull=True), name='memory_grant_one_scope')]

    @property
    def owner(self):
        return self.learner if self.learner_id else self.project.user

    @staticmethod
    def unexpired(at):
        return models.Q(expires_at__isnull=True) | models.Q(expires_at__gt=at)


class LearningMemoryCheckpoint(models.Model):
    learner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    request_key = models.CharField(max_length=64, unique=True)
    content = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class LearningMemoryRefreshToken(models.Model):
    grant = models.ForeignKey(LearningMemoryGrant, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    scope = models.CharField(max_length=150)
    used = models.BooleanField(default=False)


class LearningMemorySource(models.Model):
    """An explicit link to a live learning source within a single project."""

    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, related_name='memory_sources')
    note = models.ForeignKey('notes.Note', on_delete=models.CASCADE, null=True)
    course = models.ForeignKey('courses.Course', on_delete=models.CASCADE, null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(note__isnull=True, course__isnull=False) |
                                   models.Q(note__isnull=False, course__isnull=True), name='memory_source_one_target'),
            models.UniqueConstraint(fields=['project', 'note'], condition=models.Q(note__isnull=False),
                                    name='memory_source_unique_note'),
            models.UniqueConstraint(fields=['project', 'course'], condition=models.Q(course__isnull=False),
                                    name='memory_source_unique_course'),
        ]

class LearningMemoryAuthorizationCode(models.Model):
    digest = models.CharField(max_length=64, unique=True)
    project = models.ForeignKey(ConversationProject, on_delete=models.CASCADE, null=True)
    learner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, related_name='+')
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    account_session_version = models.PositiveIntegerField()
    client_id = models.CharField(max_length=100)
    redirect_uri = models.URLField(max_length=2000)
    resource = models.URLField()
    challenge = models.CharField(max_length=43)
    scope = models.CharField(max_length=150)
    expires_at = models.DateTimeField(db_index=True)


class LearningMemoryDynamicClient(models.Model):
    """RFC 7591 dynamically registered public OAuth 2.1 client for Learning Memory MCP."""

    client_id = models.CharField(max_length=100, unique=True)
    client_name = models.CharField(max_length=120)
    client_uri = models.URLField(max_length=500, blank=True, default='')
    redirect_uris = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class ExternalMcpServer(models.Model):
    """User-configured external Streamable HTTP MCP server for XiaoYu (MCP Client)."""

    AUTH_NONE = 'none'
    AUTH_BEARER = 'bearer'
    AUTH_HEADER = 'header'
    AUTH_CHOICES = [
        (AUTH_NONE, '无认证'),
        (AUTH_BEARER, 'Bearer Token'),
        (AUTH_HEADER, '自定义请求头'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='external_mcp_servers',
    )
    name = models.CharField(max_length=80)
    slug = models.CharField(max_length=40)
    url = models.URLField(max_length=500)
    auth_type = models.CharField(max_length=16, choices=AUTH_CHOICES, default=AUTH_NONE)
    auth_header_name = models.CharField(max_length=80, blank=True, default='Authorization')
    auth_secret = EncryptedTextField(blank=True, default='')
    enabled = models.BooleanField(default=True)
    allow_write_tools = models.BooleanField(default=False)
    cached_tools = models.JSONField(default=list, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'slug'], name='external_mcp_server_user_slug'),
        ]
