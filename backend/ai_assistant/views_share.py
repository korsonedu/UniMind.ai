import re
from datetime import timedelta
from hashlib import sha256

from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from users.views import IsMember
from .models import AIChatMessage, MessageShare
from .services.facts.asset_citations import INLINE_MARKER
from .services.learning_experiments import LESSON_EXPERIMENT_PREFIXES


def _text(message):
    content = message.content
    if message.role == 'assistant':
        import re
        return re.sub(r'\[(?:[SNAVW]\d+#(?:[CLT]\d+[LT]?\d*)?\s*[,，]\s*)*[SNAVW]\d*(?:#[CLT]?\d*[LT]?\d*)?\Z',
                      '', INLINE_MARKER.sub('', content))
    # Match lessonMessageForDisplay so lesson materials stay private.
    if content.startswith(('【讲给小宇听】\n知识块：', '【Explain it to XiaoYu】\nBlock: ')):
        marker = '\n\n【我的解释】\n' if content.startswith('【讲给小宇听】') else '\n\n【My explanation】\n'
        return content.partition(marker)[2]
    if content.startswith(LESSON_EXPERIMENT_PREFIXES):
        activity = re.search(r'\n(?:动手任务「|Activity “)(.+)[」”]$', content, re.S)
        return content.split('\n')[0] + '\n' + activity[1] if activity else ''
    return content


def _version(message):
    return sha256(f'{message.timestamp}:{message.role}:{message.content}'.encode()).hexdigest()


def _active():
    return MessageShare.objects.filter(created_at__gt=timezone.now() - timedelta(days=7))


def _messages(share):
    rows = AIChatMessage.objects.filter(
        user_id=share.anchor.user_id, conversation_id=share.anchor.conversation_id,
        id__in=share.versions.keys(),
    ).order_by('timestamp', 'id')
    messages = list(rows)
    if {str(row.pk): _version(row) for row in messages} != share.versions:
        raise Http404
    return [{'role': row.role, 'text': _text(row)} for row in messages]


class SharedItem(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    text = serializers.CharField(trim_whitespace=False)


class MessageLinkView(APIView):
    permission_classes = [IsMember]

    def get(self, request, pk):
        links = _active().filter(versions__has_key=str(pk), anchor__user=request.user).order_by('-created_at')
        ids = {key for link in links for key in link.versions}
        rows = AIChatMessage.objects.filter(user=request.user, pk__in=ids)
        current = {str(row.pk): _version(row) for row in rows}
        return Response([
            {'id': link.pk, 'count': len(link.versions), 'created_at': link.created_at}
            for link in links if link.versions.items() <= current.items()
        ])

    def post(self, request, pk):
        items = SharedItem(data=request.data.get('messages'), many=True, allow_empty=False)
        items.is_valid(raise_exception=True)
        selected = {item['id']: item['text'] for item in items.validated_data}
        anchor = get_object_or_404(AIChatMessage, user=request.user, pk=pk)
        rows = list(AIChatMessage.objects.filter(
            user=request.user, conversation_id=anchor.conversation_id, role__in=['user', 'assistant'],
            pk__in=selected.keys(),
        ).exclude(content='[Thinking...]').order_by('timestamp', 'id'))
        if pk not in selected or len(rows) != len(selected):
            raise Http404
        if any(not row.content.strip() or _text(row) != selected[row.pk] for row in rows):
            return Response({'detail': '消息内容不一致，请重新打开对话。'}, status=409)
        versions = {str(row.pk): _version(row) for row in rows}
        share = MessageShare.objects.create(anchor=anchor, versions=versions)
        return Response({'path': f'/share/{share.pk}'})

    def delete(self, request, pk):
        token = serializers.UUIDField().run_validation(request.query_params.get('id'))
        link = get_object_or_404(MessageShare, pk=token, versions__has_key=str(pk), anchor__user=request.user)
        link.delete()
        return Response(status=204)


@never_cache
@require_GET
def shared_message(request, token):
    share = get_object_or_404(_active().select_related('anchor'), pk=token)
    return JsonResponse({'messages': _messages(share)}, headers={
        'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer',
    })
