"""Verify knowledge probes against the actual question, reply and confirmed learner evidence."""
from datetime import datetime
import hashlib

from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from ai_assistant.models import AIChatMessage, Conversation, ProjectLearningEvent
from ai_assistant.services.facts.learning_receipts import unconfirmed_progress_ids
from ai_assistant.services.state.bep.bayesian_evidence import ALGORITHM_VERSION


class CheckInput(serializers.Serializer):
    probe_id = serializers.IntegerField(min_value=1)
    outcome = serializers.ChoiceField(choices=['success', 'failure', 'unclear'])
    quote = serializers.CharField(min_length=2, max_length=2000)
    reason = serializers.CharField(min_length=8, max_length=1500)


def _fingerprint(text):
    return hashlib.sha256(''.join(text.split()).casefold().encode()).hexdigest()


def probe_question_in_reply(question, text):
    return ''.join(question.split()) in ''.join(text.split())


def presented(probe, answer):
    """Only a completed, matching assistant turn that actually contains this task."""
    replies = AIChatMessage.objects.filter(user=answer.user, bot=answer.bot, conversation_id=answer.conversation_id,
        role='assistant', timestamp__gt=probe.message.timestamp, timestamp__lt=answer.timestamp,
        metadata__learning_turn__message_id=probe.message_id, metadata__learning_turn__completed=True)
    if probe.content.get('reply_bound'):
        replies = replies.filter(metadata__ulr_probe__probe_id=probe.pk)
    for reply in replies:
        completed_at = reply.metadata.get('learning_turn', {}).get('completed_at')
        if (completed_at and datetime.fromisoformat(completed_at) < answer.timestamp
                and probe_question_in_reply(probe.content['question'], reply.content)):
            return True
    return False


def validate_check(project, state, message, raw, stage, assistance):
    serializer = CheckInput(data=raw)
    serializer.is_valid(raise_exception=True)
    check = serializer.validated_data
    path = state.plan.get('knowledge_path', {})
    probe = get_object_or_404(ProjectLearningEvent, pk=check['probe_id'], project=project, kind='probe', message__isnull=False)
    if (probe.message_id == message.pk or probe.created_at >= message.timestamp or
            probe.content['version_id'] != path.get('version_id') or
            probe.content['node_id'] not in stage.get('knowledge_nodes', []) or
            probe.message.conversation_id != message.conversation_id or not presented(probe, message)):
        raise ValidationError('检查须在本项目实际呈现任务后，由同一对话后续另一轮回答提供依据。')
    if check['quote'] not in message.content:
        raise ValidationError('表现摘录必须来自当前用户的真实回答。')
    # One answer/probe and exact repeated answers cannot inflate accumulated evidence.
    prior = ProjectLearningEvent.objects.filter(project=project, kind='progress', content__knowledge_check__isnull=False).exclude(
        pk__in=unconfirmed_progress_ids(project.user_id, project.pk))
    if prior.filter(content__knowledge_check__probe_id=probe.pk).exists() or prior.filter(message=message).exists():
        raise ValidationError('这个任务或这条回答已有检查记录，请安排新的独立任务。')
    answer_hash = _fingerprint(message.content)
    if prior.filter(content__knowledge_check__version_id=path['version_id'],
                    content__knowledge_check__node_id=probe.content['node_id'], content__knowledge_check__answer_hash=answer_hash).exists():
        raise ValidationError('重复的原回答不能作为新的独立证据。')
    return {**check, 'version_id': path['version_id'], 'node_id': probe.content['node_id'],
            'mode': probe.content['mode'], 'assistance': assistance, 'answer_hash': answer_hash,
            'algorithm': ALGORITHM_VERSION, 'question': probe.content['question'], 'rubric': probe.content['rubric']}


def verified_knowledge_events(project, version_id, *, cutoff=None):
    """Share the current provenance rules between the page and read-only evaluation."""
    checks = ProjectLearningEvent.objects.filter(project=project, kind='progress',
        content__knowledge_check__version_id=version_id)
    if cutoff:
        checks = checks.filter(created_at__lte=cutoff)
    checks = list(checks.select_related('message').order_by('created_at', 'pk'))
    foreign = set(Conversation.objects.filter(conversation_id__in=[
        event.message.conversation_id for event in checks if event.message_id
    ]).exclude(project=project, user_id=project.user_id).values_list('conversation_id', flat=True))
    probes_by_id = {probe.pk: probe for probe in ProjectLearningEvent.objects.filter(project=project, kind='probe',
        pk__in=[event.content['knowledge_check']['probe_id'] for event in checks], message__isnull=False).select_related('message')}
    unconfirmed = unconfirmed_progress_ids(project.user_id, project.pk)
    excluded_count, other_algorithm = 0, 0
    valid = []
    for event in checks:
        check = event.content['knowledge_check']
        if check.get('algorithm') != ALGORITHM_VERSION:
            other_algorithm += 1
            continue
        probe = probes_by_id.get(check['probe_id'])
        answer = event.message
        if (event.pk in unconfirmed or not answer or not probe or answer.conversation_id in foreign
                or not (probe.message.user_id == answer.user_id == project.user_id)
                or not (probe.message.role == answer.role == 'user')
                or probe.message.conversation_id != answer.conversation_id or probe.message.bot_id != answer.bot_id
                or not probe.created_at < answer.timestamp <= event.created_at
                or any(check.get(key) != probe.content.get(key) for key in ('version_id', 'node_id', 'mode'))
                or any(key in check and check[key] != probe.content.get(key) for key in ('question', 'rubric'))
                or ('answer_hash' in check and check['answer_hash'] != _fingerprint(answer.content))
                or not check.get('quote') or check['quote'] not in answer.content or not presented(probe, answer)):
            excluded_count += 1
            continue
        valid.append((event, probe))
    return {'events': valid, 'total': len(checks), 'excluded_provenance': excluded_count, 'other_algorithm': other_algorithm}
