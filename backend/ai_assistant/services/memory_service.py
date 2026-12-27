import json
import logging
import os
import threading
from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from django.db.models import F
from ai_engine.observability import observe_background
from ..models import AgentMemory, MemoryExtractionLog
from .state.sdtm.memory_extraction import _build_dsh_extraction_prompt, _extraction_hash, _merge_memory_candidates
from .ulr_config import standalone_ulr
from .memory_core import fact_prompt as get_memories_for_injection, fact_write_revision, merge_fact, prism_active, semantic_writes_allowed

USE_MEM0 = os.getenv('USE_MEM0', 'false').lower() == 'true'

logger = logging.getLogger(__name__)


def extract_memories_async(user, conversation_history, conversation_id=None, *, ulr=False,
                           source_message_id=None, answer_message_id=None):
    """Schedule background extraction for the completed turn."""
    from ai_assistant.utils import _THREAD_POOL
    if conversation_id:
        from notes.context import conversation_uses_notes
        if conversation_uses_notes(user, conversation_id):
            return
    if prism_active() and conversation_id:
        from ..models import AIChatMessage, PrismEpisode
        question = AIChatMessage.objects.filter(user=user, conversation_id=conversation_id, role='user',
            content=_latest_user_message(conversation_history)).order_by('-id').first()
        if question and question.metadata.get('prism_clarification'):
            return
        episode = PrismEpisode.objects.filter(question=question).first() if question else None
        from .fact_evidence import active
        if episode and episode.observation.get('collect_facts') and not active():
            return  # The bound completion owns both observations and personal facts.
    if ulr or standalone_ulr():
        from .runtime.ulr_continuation import continuation_intent
        if continuation_intent(_latest_user_message(conversation_history)):
            return
        if source_message_id and answer_message_id:
            from .ulr_memory import schedule_memory_extraction
            schedule_memory_extraction(source_message_id, answer_message_id)
        return
    write_revision = fact_write_revision(user)
    if not semantic_writes_allowed():
        from .fact_evidence import active
        if active():
            from ..models import AIChatMessage
            question = AIChatMessage.objects.filter(user=user, conversation_id=conversation_id, role='user',
                content=_latest_user_message(conversation_history)).order_by('-pk').first()
            if question:
                _THREAD_POOL.submit(_extract_memories_via_dsh, user.id, conversation_history,
                    conversation_id, write_revision, source_message_id=question.pk)
        else:
            _THREAD_POOL.submit(_extract_memories_via_dsh, user.id, conversation_history, conversation_id, write_revision,
                                source_message_id=source_message_id, answer_message_id=answer_message_id)
    else:
        _THREAD_POOL.submit(_extract_memories_worker, user.id, conversation_history, write_revision)


def _extract_memories_worker(user_id, conversation_history, write_revision=None):
    """提取记忆的实际工作函数。"""
    from django.db import connections
    try:
        from users.models import User

        user = User.objects.filter(id=user_id).first()
        if not user:
            return

        if write_revision is None:
            write_revision = fact_write_revision(user)
        prompt = _build_extraction_prompt(conversation_history)
        messages = [
            {'role': 'system', 'content': '你是一个记忆提取助手。从对话中提取关于用户的关键事实。'},
            {'role': 'user', 'content': prompt},
        ]

        from ai_engine.service import AIEngine
        res = AIEngine.call_ai(
            messages, temperature=0.3, max_tokens=1000, operation='memory.extract'
        )

        if not res or 'choices' not in res:
            return

        content = res['choices'][0]['message']['content']
        memories = _parse_extraction_result(content)

        for mem in memories:
            if not mem.get('key') or not mem.get('value'):
                continue
            merge_fact(user, memory_type=mem['type'], key=mem['key'], value=mem['value'],
                       confidence=mem.get('confidence', 0.5), source='auto', write_revision=write_revision)

        logger.info("Extracted %d memories for user %s", len(memories), user_id)

    except Exception as e:
        logger.exception("Memory extraction error: %s", e)
    finally:
        connections.close_all()


def _latest_user_message(conversation_history):
    for msg in reversed(conversation_history or []):
        if msg.get('role') == 'user' and str(msg.get('content') or '').strip():
            return str(msg['content'])
    return ''


def _extract_memories_via_dsh(user_id, conversation_history, conversation_id, write_revision=None, *, source_message_id=None, answer_message_id=None):
    """Extract reviewed candidates through the server harness; one turn is processed once."""
    from django.db import connections
    try:
        from users.models import User
        from ai_assistant.services.dsh_tasks import run_structured

        user = User.objects.filter(id=user_id).first()
        user_message = _latest_user_message(conversation_history)
        if not user or not user_message or not conversation_id:
            return
        conversation_key = str(conversation_id)
        if write_revision is None:
            write_revision = fact_write_revision(user)
        from ..models import AIChatMessage
        questions = AIChatMessage.objects.filter(user=user, conversation_id=conversation_id,
            role='user', content=user_message)
        question = (questions.filter(pk=source_message_id) if source_message_id is not None else questions).order_by('-pk').first()
        if question is None:
            return
        message_hash = _extraction_hash(user_message, question.pk)
        if MemoryExtractionLog.objects.filter(user=user, conversation_id=conversation_key, message_hash=message_hash).exists():
            return
        known = list(AgentMemory.objects.filter(user=user).values('id', 'memory_type', 'key'))
        trace_id = (question.metadata or {}).get('trace_id') or (question.metadata or {}).get('runtime_request_id')
        with observe_background('legacy', f'memory:{conversation_key}', trace_id=trace_id,
                                source_message_id=question.pk, answer_message_id=answer_message_id):
            result = run_structured('assistant.memory_extract', _build_dsh_extraction_prompt(
                conversation_history, known_facts=known, observed_at=question.timestamp.isoformat()))
        candidates = result.get('memories') if isinstance(result, dict) else []
        if not isinstance(candidates, list):
            candidates = []
        saved = store_extracted_facts(user, candidates, user_message, conversation_key, write_revision,
            source_message_id=question.pk)
        logger.info("Extracted %d DSH memories for user %s", saved, user_id)
    except Exception:
        logger.exception("Server memory extraction error for user %s", user_id)
    finally:
        connections.close_all()


def store_extracted_facts(user, candidates, user_message, conversation_id, write_revision, *, source_message_id=None):
    from django.db import transaction
    from ..models import Conversation, AIChatMessage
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
        from ..models import MemoryWriteState
        state = MemoryWriteState.objects.select_for_update().get(user=user) if write_revision is not None else None
        saved = (0 if state and state.revision != write_revision else
            _merge_memory_candidates(user, candidates, user_message, conversation_id,
                write_revision=write_revision, question=question))
        log.saved_count = saved
        log.save(update_fields=['saved_count'])
        return saved


def _build_extraction_prompt(conversation_history):
    """构建提取 prompt。"""
    lines = []
    for msg in conversation_history[-10:]:  # 最近 10 条
        role = '用户' if msg.get('role') == 'user' else 'AI'
        lines.append(f"{role}: {msg.get('content', '')[:500]}")
    dialogue = "\n".join(lines)

    try:
        from core.prompt_manager import PromptManager
        template = PromptManager.get_prompt('ai_assistant', 'memory_extraction_prompt.txt')
        return template.replace('{dialogue}', dialogue)
    except Exception:
        return f"从以下对话中提取关键事实，返回 JSON 格式：\n\n{dialogue}"


def _parse_extraction_result(content):
    """解析 AI 返回的记忆提取结果。"""
    try:
        # 尝试从 markdown code block 中提取 JSON
        if '```json' in content:
            content = content.split('```json')[1].split('```')[0]
        elif '```' in content:
            content = content.split('```')[1].split('```')[0]
        data = json.loads(content.strip())
        if isinstance(data, dict) and 'memories' in data:
            return data['memories']
        if isinstance(data, list):
            return data
    except (json.JSONDecodeError, IndexError):
        pass
    return []


def extract_memories_with_mem0(user, conversation_history):
    """Use mem0 to extract and store memories from conversation."""
    if standalone_ulr() or not semantic_writes_allowed():
        return
    if not USE_MEM0:
        return
    if not user.institution_id:
        return

    messages = []
    for msg in conversation_history[-10:]:
        role = msg.get('role')
        content = str(msg.get('content', ''))[:500]
        if role in ('user', 'assistant') and content and content != '[Thinking...]':
            messages.append({'role': role, 'content': content})

    if not messages:
        return

    def _worker():
        from django.db import connections
        try:
            from ai_assistant.services.tenant_memory import TenantMemoryManager
            manager = TenantMemoryManager(institution_id=user.institution_id)
            manager.add(
                user_id=user.id,
                message=messages,
                metadata={"source": "auto_extract"},
            )
        except Exception:
            logger.exception("mem0 extraction failed for user %d", user.id)
        finally:
            connections.close_all()

    from ai_assistant.utils import _THREAD_POOL
    _THREAD_POOL.submit(_worker)


def build_memory_context(user, user_message: str = '', bot_type: str = 'planner', *, chat_context=None):
    """Build dual-layer memory context + adaptive directives for prompt injection.

    Returns (memory_context: str, adaptive_directives: str).
    Used by both polling (process_ai_chat) and streaming (AIChatStreamView) paths.
    """
    memory_context = ""
    adaptive_directives = ""

    try:
        from .fact_evidence import active
        if active():
            return get_memories_for_injection(user, chat_context=chat_context), ''
        structured = get_memories_for_injection(user)
        semantic = get_mem0_memories_for_injection(user, query=user_message)
        parts = [p for p in [structured, semantic] if p]
        memory_context = "\n\n".join(parts)

        if USE_MEM0 and user.institution_id and not prism_active():
            from ai_assistant.services.prompt_adapter import get_adaptive_directives_llm
            raw_memories = []
            if not standalone_ulr():
                from ai_assistant.services.tenant_memory import TenantMemoryManager
                mgr = TenantMemoryManager(institution_id=user.institution_id)
                raw_memories = mgr.get_all(user_id=user.id)[:20]
            adaptive_directives = get_adaptive_directives_llm(raw_memories, bot_type=bot_type, user_id=user.id)
    except Exception:
        logger.exception("Failed to build memory context for user %s", user.id)

    return memory_context, adaptive_directives


def get_mem0_memories_for_injection(user, query: str = '', limit: int = 5) -> str:
    """Retrieve semantically relevant memories from mem0 for prompt injection."""
    from .fact_evidence import active
    if not USE_MEM0 or prism_active() or active():
        return ''
    if not user.institution_id:
        return ''

    try:
        from ai_assistant.services.tenant_memory import TenantMemoryManager
        manager = TenantMemoryManager(institution_id=user.institution_id)

        if query:
            memories = manager.search(user_id=user.id, query=query, limit=limit)
        else:
            memories = manager.get_all(user_id=user.id)[:limit]

        if not memories:
            return ''

        lines = []
        for m in memories:
            text = m.get('memory', '')
            if text:
                lines.append(f"- {text}")

        if not lines:
            return ''

        return "## 用户记忆（语义检索）\n以下是与当前问题相关的用户记忆：\n" + "\n".join(lines)

    except Exception:
        logger.exception("mem0 retrieval failed for user %d", user.id)
        return ''
