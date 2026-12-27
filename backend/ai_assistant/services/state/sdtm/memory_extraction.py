"""Shared extraction prompt, source identity and candidate admission for ULR and DSH."""
import hashlib
import json
import math

from django.db import transaction
from django.utils import timezone

from ai_assistant.models import AgentMemory, AIChatMessage, Conversation, MemoryExtractionLog, MemoryWriteState


def _memory_message_hash(text):
    normalized = ' '.join(str(text or '').split())
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def _build_dsh_extraction_prompt(conversation_history, *, known_facts=None, observed_at=None):
    lines = []
    for msg in (conversation_history or [])[-10:]:
        role = '用户' if msg.get('role') == 'user' else 'AI'
        lines.append(f"{role}: {str(msg.get('content') or '')[:500]}")
    from .fact_evidence import active
    temporal = ("\n当前启用时间与项目记忆。明确自述的项目限制也可保留：scope=project，跨项目稳定事实用global。"
        "更新同一事实时沿用其语义键；撤回明确事实用operation=retract，其他用set。"
        "有效起止只有原话明确支持时填写带时区ISO时间 valid_from/valid_until，否则null。"
        "撤回是从valid_from（默认本条时间）开始的取消事件，valid_until填null，不把被取消旧事实的结束时间填到这里。"
        "临时限制不提升为长期偏好；不根据问题、助手建议或自述能力推断客观掌握。"
        + '\nknown_facts=' + json.dumps(known_facts or [], ensure_ascii=False)
        + '\n沿用已有事实时填写其_existing_id，服务端核验归属。只有不同语义才新建key。'
        + '\n本条用户陈述的服务器时间=' + str(observed_at) + '\n'
        if active() else '')
    return (
        "从以下对话中提取用户长期记忆。只提取用户亲口明确陈述的稳定偏好、学业背景和交互习惯。\n"
        "不要提取助手建议、假设、未确认计划或临时情绪。每条必须附用户原话 evidence；找不到原话就不输出。\n"
        "单次提问、查资料、出题、人工答疑或准备草稿的请求，不代表长期偏好或学习背景；问某个概念不等于长期学习该领域。\n"
        "本次发布前需本人确认属于当前操作要求和平台规则，不应提取为个人记忆。只有明确自述的长期习惯、偏好或学业事实才可提取，不得自行推断。\n"
        "反例：‘我想请老师答疑，请准备草稿，为什么久期随利率变化？我会核对后确认发布’没有长期事实，应提交 memories=[]。\n"
        "正例：‘我习惯先看例子再看公式’可提取讲解习惯；‘我的专业是金融学’可提取明确学业事实。\n"
        "没有合格事实也必须调用提交工具，提交 {\"memories\":[]}，不能省略工具调用。\n"
        "返回 JSON：{\"memories\":[{\"memory_type\":\"preference|academic|interaction\",\"key\":\"10字以内\",\"value\":\"具体事实\",\"confidence\":0.0-1.0,\"evidence\":\"用户原话\"}]}\n\n"
        + temporal + "\n".join(lines)
    )


@transaction.atomic
def merge_fact(user, *, memory_type, key, value, confidence, source, evidence='', conversation_id='', write_revision=None, source_turn_id=None):
    """Atomic automatic merge; user edits and disabled facts always take priority."""
    if memory_type not in dict(AgentMemory.MEMORY_TYPES) or not key or not value:
        return 0
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        return 0
    if write_revision is not None:
        state = MemoryWriteState.objects.select_for_update().get(user=user)
        if state.revision != write_revision:
            return 0
    values = {'value': value, 'confidence': confidence, 'source': source,
              'evidence': evidence, 'source_conversation_id': conversation_id or '', 'source_turn_id': source_turn_id}
    row, created = AgentMemory.objects.get_or_create(user=user, memory_type=memory_type, key=key, defaults=values)
    if created:
        return 1
    # Conditional update prevents a late extraction overwriting a concurrent user edit.
    rows = AgentMemory.objects.filter(pk=row.pk, user=user, is_active=True).exclude(source='manual')
    if source_turn_id:
        from django.db.models import Q
        rows = rows.filter(Q(source_turn_id__isnull=True) | Q(source_turn_id__lt=source_turn_id))
    else:
        rows = rows.filter(confidence__lt=confidence, source_turn_id__isnull=True)
    return rows.update(**values, updated_at=timezone.now())


def _merge_memory_candidates(user, candidates, user_message, conversation_id, *, ulr=False, write_revision=None, question=None, deleted_keys=None):
    """Only merge candidates backed by the current user message; manual or disabled entries win."""
    normalized_user = ' '.join(str(user_message or '').split())
    saved = 0
    for mem in candidates or []:
        if not isinstance(mem, dict):
            continue
        memory_type = str(mem.get('memory_type') or '').strip()
        if memory_type not in {choice[0] for choice in AgentMemory.MEMORY_TYPES}:
            continue
        key = str(mem.get('key') or '').strip()[:200]
        if mem.get('_existing_id') is not None:
            bound = AgentMemory.objects.select_for_update().filter(user=user, pk=mem['_existing_id']).first()
            if not bound:
                continue
            memory_type, key = bound.memory_type, bound.key
        if deleted_keys and question and question.pk <= deleted_keys.get(MemoryWriteState.key_id(memory_type, key), 0):
            continue
        value = str(mem.get('value') or '').strip()
        evidence = ' '.join(str(mem.get('evidence') or '').split())
        if not key or not value or not evidence or evidence not in normalized_user:
            continue
        if ulr:
            value = evidence
        try:
            confidence = float(mem.get('confidence') or 0)
        except (TypeError, ValueError):
            continue
        confidence = max(0.0, min(1.0, confidence))
        if confidence < 0.6:
            continue
        from . import fact_evidence
        if fact_evidence.active() and question is not None:
            saved += fact_evidence.append(user, {**mem, 'memory_type': memory_type, 'key': key,
                'value': value, 'confidence': confidence, 'evidence': evidence}, question)
        else:
            saved += merge_fact(user, memory_type=memory_type, key=key, value=value,
                                confidence=confidence, source='auto' if ulr else 'dsh', evidence=evidence,
                                conversation_id=conversation_id, write_revision=write_revision,
                                source_turn_id=question.pk if question else None)
    return saved


def store_extracted_facts(user, candidates, user_message, conversation_id, write_revision, *, source_message_id=None):
    with transaction.atomic():
        conversation = Conversation.objects.select_for_update().filter(user=user, conversation_id=conversation_id).first()
        questions = AIChatMessage.objects.filter(user=user, conversation_id=conversation_id,
                role='user', content=user_message)
        question = (questions.filter(pk=source_message_id) if source_message_id is not None else questions).order_by('-pk').first()
        if not conversation or not question:
            return 0
        log, created = MemoryExtractionLog.objects.get_or_create(user=user, conversation_id=conversation_id,
            message_hash=_extraction_hash(user_message, question.pk), defaults={'candidate_count': len(candidates)})
        if not created:
            return 0
        state = MemoryWriteState.objects.select_for_update().get(user=user) if write_revision is not None else None
        saved = (0 if state and state.revision != write_revision else
            _merge_memory_candidates(user, candidates, user_message, conversation_id,
                write_revision=write_revision, question=question))
        log.saved_count = saved
        log.save(update_fields=['saved_count'])
        return saved


def _extraction_hash(text, message_id):
    from .fact_evidence import active
    return _memory_message_hash(str(message_id) + ':' + text if active() else text)
