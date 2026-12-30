from rest_framework import serializers
from .models import Note, Notebook, Tag


class OwnedRelationsMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self.context['request'].user
        for field, model in (('parent', Notebook), ('notebook', Notebook), ('note', Note)):
            if field in self.fields:
                self.fields[field].queryset = model.objects.filter(user=user)


class NotebookSerializer(OwnedRelationsMixin, serializers.ModelSerializer):
    class Meta:
        model = Notebook
        fields = ['id', 'name', 'parent', 'position']

    def validate_parent(self, parent):
        current = parent
        while current:
            if self.instance and current.pk == self.instance.pk:
                raise serializers.ValidationError('不能将笔记本移入自身或子笔记本。')
            current = current.parent
        return parent


class TagNamesField(serializers.ListField):
    def get_attribute(self, instance):
        return [tag.name for tag in instance.tags.all()]


class NoteSerializer(OwnedRelationsMixin, serializers.ModelSerializer):
    content = serializers.CharField(trim_whitespace=False, allow_blank=True, required=False)
    tags = TagNamesField(child=serializers.CharField(max_length=100), required=False)
    backlinks = serializers.SerializerMethodField()
    version = serializers.IntegerField(min_value=1, required=False)
    capture_project_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Note
        fields = [
            'id', 'title', 'content', 'notebook', 'tags', 'is_favorite', 'exclude_from_ai', 'version', 'deleted_at', 'updated_at',
            'backlinks', 'capture_kind', 'capture_project_id', 'capture_block_code', 'capture_source_url',
        ]
        read_only_fields = ['deleted_at', 'updated_at']

    def get_backlinks(self, note):
        if hasattr(note, 'visible_backlinks'):
            return [{'id': link.source_id, 'title': link.source.title} for link in note.visible_backlinks]
        return list(Note.objects.filter(user_id=note.user_id, deleted_at__isnull=True, outgoing_links__target=note).values('id', 'title'))

    def validate_tags(self, tags):
        return list(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))

    def create(self, validated_data):
        tags = validated_data.pop('tags', [])
        validated_data.pop('version', None)
        note = Note.objects.create(user=self.context['request'].user, **validated_data)
        self.save_tags(note, tags)
        return note

    @staticmethod
    def save_tags(note, names):
        note.tags.set([Tag.objects.get_or_create(user=note.user, name=name)[0] for name in names])
