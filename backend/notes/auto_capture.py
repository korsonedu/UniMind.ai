import hashlib
import json

from django.contrib.auth import get_user_model
from django.core.validators import URLValidator
from django.shortcuts import get_object_or_404
from django.utils.http import url_has_allowed_host_and_scheme
from rest_framework import serializers

from ai_assistant.models import ConversationProject

from .awareness import after_note_save
from .links import index_links
from .models import Note, Notebook, Tag


SYSTEM_AUTO_TAG = 'auto-captured'
CAPTURE_TAGS = dict(Note.CaptureKind.choices)
ARCHIVE_NAME = '自动防坑档案'
PROJECT_ARCHIVE_PREFIX = 'project:'
validate_http_url = URLValidator(schemes=['http', 'https'])


class AutoCaptureInputSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Note.CaptureKind.choices)
    title = serializers.CharField(max_length=300)
    content = serializers.CharField(trim_whitespace=False)
    project_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    project_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    block_code = serializers.CharField(max_length=100, required=False, allow_blank=True)
    source_url = serializers.CharField(max_length=2048, required=False, allow_blank=True)
    dedupe_key = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate_content(self, value):
        if not value.strip():
            raise serializers.ValidationError('请提供要沉淀的内容。')
        return value

    def validate_source_url(self, value):
        if value and not (value.startswith('/') and url_has_allowed_host_and_scheme(value, allowed_hosts=set())):
            validate_http_url(value)
        return value


def _archive_book(user, key, name, parent=None):
    book = Notebook.objects.filter(user=user, capture_archive_key=key).first()
    if book is not None:
        return book
    book = Notebook.objects.filter(user=user, name=name, parent=parent, capture_archive_key__isnull=True).first()
    if book is not None:
        book.capture_archive_key = key
        book.save(update_fields=['capture_archive_key'])
        return book
    return Notebook.objects.create(user=user, name=name, parent=parent, capture_archive_key=key)


def capture_note(user, *, kind, title, content, project_id=None, project_name='', block_code='', source_url='', dedupe_key=''):
    """Persist an automatic capture inside the caller's transaction."""
    project = get_object_or_404(ConversationProject, user=user, pk=project_id) if project_id is not None else None
    # Serialize captures for this user, including the first request that needs to create the archive.
    get_user_model().objects.select_for_update().only('pk').get(pk=user.pk)
    note = None
    signature = ''
    if dedupe_key:
        payload = json.dumps([kind, title, content, project_id, project_name, block_code, source_url], ensure_ascii=False)
        signature = hashlib.sha256(payload.encode()).hexdigest()
        note = Note.objects.select_for_update().filter(user=user, capture_dedupe_key=dedupe_key).first()
        if note is not None and note.capture_signature == signature:
            return note, False

    book = _archive_book(user, 'root', ARCHIVE_NAME)
    if project is not None:
        book = _archive_book(user, f'{PROJECT_ARCHIVE_PREFIX}{project.pk}', project_name or project.name, parent=book)
    elif project_name:
        book = _archive_book(user, f'name:{project_name}', project_name, parent=book)
    data = {
        'notebook': book,
        'title': title,
        'content': content,
        'capture_kind': kind,
        'capture_project': project,
        'capture_block_code': block_code,
        'capture_source_url': source_url,
        'capture_signature': signature,
    }
    created = note is None
    if created:
        note = Note.objects.create(user=user, capture_dedupe_key=dedupe_key or None, **data)
    else:
        previous_kind = note.capture_kind
        for field, value in data.items():
            setattr(note, field, value)
        note.version += 1
        note.save(update_fields=[*data, 'version', 'updated_at'])
        if previous_kind and previous_kind != kind:
            note.tags.remove(*Tag.objects.filter(user=user, name=CAPTURE_TAGS[previous_kind]))

    note.tags.add(*(Tag.objects.get_or_create(user=user, name=name)[0] for name in (SYSTEM_AUTO_TAG, CAPTURE_TAGS[kind])))
    index_links(note)
    after_note_save(note)
    return note, created
