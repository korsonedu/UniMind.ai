import re
from urllib.parse import urlsplit

from rest_framework import serializers
from .models import AIChatMessage, AgentMemory, Bot, Conversation


class QuickContextInput(serializers.Serializer):
    source = serializers.ChoiceField(choices=('browser_selection', 'desktop_selection', 'desktop_deep_link'))
    page_title = serializers.CharField(required=False, allow_blank=True)
    page_url = serializers.CharField(required=False, max_length=2048)
    selected_text = serializers.CharField(required=False, allow_blank=True)

    def to_internal_value(self, data):
        if isinstance(data, dict):
            for name in ('page_title', 'page_url', 'selected_text'):
                if name in data and not isinstance(data[name], str):
                    raise serializers.ValidationError({name: '请提供文本。'})
        return super().to_internal_value(data)

    def validate_page_title(self, value):
        return self._text(value, 240)

    def validate_selected_text(self, value):
        return self._text(value, 4000)

    def validate_page_url(self, value):
        try:
            url = urlsplit(value)
            if (url.scheme in ('http', 'https') and url.hostname and url.username is None
                    and url.password is None and not re.search(r'[\s\\\x00-\x1f\x7f]', value)):
                # Accessing the port also validates its numeric range.
                _ = url.port
                return value
        except ValueError:
            pass
        raise serializers.ValidationError('请提供有效的 HTTP 或 HTTPS 页面链接。')

    @staticmethod
    def _text(value, limit):
        value = value[:limit]
        if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', value):
            raise serializers.ValidationError('文本含有无效字符。')
        return value


class CardReplyInput(serializers.Serializer):
    message_id = serializers.IntegerField(min_value=1)
    card = serializers.IntegerField(min_value=0)
    option = serializers.IntegerField(min_value=0)


class ChatInteractionInput(serializers.Serializer):
    card_reply = CardReplyInput(required=False)
    inline_learning = serializers.BooleanField(required=False)
    practice_followup = serializers.IntegerField(min_value=1, required=False)
    interaction_mode = serializers.ChoiceField(choices=('quick_qa',), required=False)
    quick_context = QuickContextInput(required=False)

    def validate(self, attrs):
        if 'quick_context' in attrs and attrs.get('interaction_mode') != 'quick_qa':
            raise serializers.ValidationError({'quick_context': '来源上下文仅用于伴读轻量释疑。'})
        return attrs


def chat_interaction(data):
    if not any(key in data for key in ('interaction_mode', 'quick_context', 'card_reply', 'inline_learning', 'practice_followup')):
        return {}
    serializer = ChatInteractionInput(data=data)
    serializer.is_valid(raise_exception=True)
    if 'practice_followup' in serializer.validated_data and (
        not serializer.validated_data.get('inline_learning') or data.get('message') not in (
            '练习已提交，请根据这次评阅继续带我学。', 'Practice submitted. Continue teaching me based on this evaluation.')):
        raise serializers.ValidationError('请通过练习卡继续学习。')
    return serializer.validated_data


class BotSerializer(serializers.ModelSerializer):
    class Meta:
        model = Bot
        fields = ('id', 'name', 'avatar', 'bot_type', 'is_active')
        read_only_fields = fields


class ConversationSerializer(serializers.ModelSerializer):
    message_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Conversation
        fields = ('conversation_id', 'title', 'is_pinned', 'project_id', 'message_count', 'created_at', 'updated_at', 'learning_activity')


class AIChatMessageSerializer(serializers.ModelSerializer):
    conversation_title = serializers.SerializerMethodField()
    metadata = serializers.SerializerMethodField()
    conversation_subject = serializers.CharField(source='_conversation_subject', read_only=True, default='')
    conversation_project = serializers.IntegerField(source='_conversation_project', read_only=True, allow_null=True)
    conversation_archived = serializers.BooleanField(source='_conversation_archived', read_only=True, default=False)
    conversation_pinned = serializers.BooleanField(source='_conversation_pinned', read_only=True, default=False)

    class Meta:
        model = AIChatMessage
        fields = ('id', 'role', 'content', 'timestamp', 'bot', 'metadata', 'feedback', 'conversation_id', 'conversation_title', 'conversation_project', 'conversation_pinned', 'conversation_archived', 'conversation_subject')

    def get_conversation_title(self, obj):
        title = getattr(obj, '_conversation_title', None)
        return title or ''

    def get_metadata(self, obj):
        metadata = obj.metadata
        return {key: value for key, value in metadata.items()
                if key not in {'learning_snapshot', 'ulr_context_sources'}} if isinstance(metadata, dict) else metadata


class AgentMemorySerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        data = super().to_representation(instance)
        from .services.fact_evidence import active, current
        if active():
            views = self.context.setdefault('fact_control_views', {})
            if instance.user_id not in views:
                snapshot = current(instance.user, include_inactive=True)
                views[instance.user_id] = ({row['id']: row for row in snapshot['items']},
                    {row['id']: row['status'] for row in snapshot['unavailable']})
            known, unavailable = views[instance.user_id]
            row = known.get(instance.pk)
            data['memory_state'] = 'known' if row else unavailable.get(instance.pk, 'excluded')
            if row:
                data.update(value=row['value'], confidence=row['confidence'], source=row['source'],
                    updated_at=self.fields['updated_at'].to_representation(row['updated_at']))
            else:
                data.update(value='', confidence=0.0)
        return data

    def create(self, validated_data):
        from .services.memory_core import save_manual_fact
        return save_manual_fact(validated_data)

    def update(self, instance, validated_data):
        from .services.memory_core import save_manual_fact
        return save_manual_fact(validated_data, instance)

    class Meta:
        model = AgentMemory
        fields = (
            'id', 'memory_type', 'key', 'value', 'source',
            'confidence', 'last_used_at', 'use_count', 'is_active',
            'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'source', 'last_used_at', 'use_count', 'created_at', 'updated_at')
