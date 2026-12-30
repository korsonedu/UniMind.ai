from django.conf import settings
from django.db import models
from django.db.models import Q


class Notebook(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    name = models.CharField(max_length=200)
    position = models.IntegerField(default=0)
    capture_archive_key = models.CharField(max_length=205, null=True, blank=True, editable=False)

    class Meta:
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(fields=['user', 'capture_archive_key'], name='notes_capture_archive_unique'),
        ]


class Tag(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ['name', 'id']
        constraints = [models.UniqueConstraint(fields=['user', 'name'], name='notes_tag_user_name_unique')]


class Note(models.Model):
    class CaptureKind(models.TextChoices):
        PITFALL = 'pitfall_rule', '防坑口诀'
        ANALOGY = 'aha_analogy', '顿悟比喻'
        RESCUE = 'video_rescue', '视频救场'
        TAKEAWAY = 'block_takeaway', '认知卡片'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    notebook = models.ForeignKey(Notebook, null=True, blank=True, on_delete=models.SET_NULL, related_name='notes')
    title = models.CharField(max_length=300, blank=True, default='')
    content = models.TextField(blank=True, default='')
    tags = models.ManyToManyField(Tag, blank=True, related_name='notes')
    is_favorite = models.BooleanField(default=False)
    exclude_from_ai = models.BooleanField(default=False, db_default=False)
    version = models.PositiveIntegerField(default=1)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    capture_kind = models.CharField(max_length=20, choices=CaptureKind, blank=True, default='', editable=False)
    capture_project = models.ForeignKey(
        'ai_assistant.ConversationProject', null=True, blank=True, editable=False, on_delete=models.SET_NULL,
        related_name='+',
    )
    capture_block_code = models.CharField(max_length=100, blank=True, default='', editable=False)
    capture_source_url = models.CharField(max_length=2048, blank=True, default='', editable=False)
    capture_dedupe_key = models.CharField(max_length=255, null=True, blank=True, editable=False)
    capture_signature = models.CharField(max_length=64, blank=True, default='', editable=False)

    class Meta:
        ordering = ['-updated_at', '-id']
        indexes = [models.Index(fields=['user', 'deleted_at'], name='notes_user_deleted_idx')]
        constraints = [
            models.UniqueConstraint(fields=['user', 'capture_dedupe_key'], name='notes_capture_dedupe_unique'),
        ]


class NoteRevision(models.Model):
    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name='revisions')
    version = models.PositiveIntegerField()
    title = models.CharField(max_length=300)
    content = models.TextField()
    updated_at = models.DateTimeField()

    @classmethod
    def snapshot(cls, note):
        cls.objects.create(note=note, version=note.version, title=note.title, content=note.content,
                           updated_at=note.updated_at)

    class Meta:
        ordering = ['-version']
        constraints = [models.UniqueConstraint(fields=['note', 'version'], name='notes_revision_unique')]


class NoteLink(models.Model):
    source = models.ForeignKey(Note, on_delete=models.CASCADE, related_name='outgoing_links')
    target = models.ForeignKey(Note, on_delete=models.CASCADE, related_name='incoming_links')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'target'], name='notes_link_unique')]


class HistoricalAgentNoteBinding(models.Model):
    """旧 Agent 笔记绑定的归档记录。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    bot = models.ForeignKey('ai_assistant.Bot', on_delete=models.CASCADE)
    note = models.ForeignKey(Note, null=True, blank=True, on_delete=models.CASCADE, related_name='agent_bindings')
    notebook = models.ForeignKey(Notebook, null=True, blank=True, on_delete=models.CASCADE, related_name='agent_bindings')

    class Meta:
        db_table = 'notes_agentnotebinding'
        ordering = ['id']
        constraints = [
            models.CheckConstraint(condition=(Q(note__isnull=False, notebook__isnull=True) | Q(note__isnull=True, notebook__isnull=False)), name='notes_binding_one_target'),
            models.UniqueConstraint(fields=['user', 'bot', 'note'], condition=Q(note__isnull=False), name='notes_binding_note_unique'),
            models.UniqueConstraint(fields=['user', 'bot', 'notebook'], condition=Q(notebook__isnull=False), name='notes_binding_book_unique'),
        ]


class ConversationNoteReference(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    bot = models.ForeignKey('ai_assistant.Bot', on_delete=models.CASCADE)
    conversation = models.ForeignKey('ai_assistant.Conversation', on_delete=models.CASCADE, related_name='note_references')
    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name='conversation_references')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'bot', 'conversation', 'note'], name='notes_conversation_reference_unique')]


class NoteAISettings(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    enabled = models.BooleanField(default=False)
    acknowledged = models.BooleanField(default=False)
    epoch = models.PositiveIntegerField(default=0)


class NoteUnderstanding(models.Model):
    note = models.OneToOneField(Note, on_delete=models.CASCADE, related_name='understanding')
    version = models.PositiveIntegerField()
    epoch = models.PositiveIntegerField()
    signature = models.CharField(max_length=64)
    status = models.CharField(max_length=16, default='pending')
    result = models.JSONField(default=dict)
    attempts = models.PositiveSmallIntegerField(default=0)
    run_id = models.CharField(max_length=36, blank=True, default='')
    started_at = models.DateTimeField(null=True, blank=True)
