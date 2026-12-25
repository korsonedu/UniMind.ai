"""Extract memory from a specific, persisted question and completed answer."""
from hashlib import blake2b

from django.db import connection, transaction
from rest_framework.exceptions import PermissionDenied

from notes.context import conversation_uses_notes
from ai_engine.observability import observe_background
from users.feature_access import has_learning_feature
from ai_assistant.models import AIChatMessage, Conversation, MemoryExtractionLog, MemoryWriteState, PendingMemoryExtraction
from ai_assistant.services.dsh_tasks import MEMORY_EXTRACTION_SCHEMA
from ai_assistant.services.fact_evidence import active as fact_evidence_active
from ai_assistant.services.memory_core import fact_snapshot, fact_write_revision
from ai_assistant.services.memory_service import _build_dsh_extraction_prompt, _extraction_hash, _merge_memory_candidates
from ai_assistant.services.runtime.ulr_outbox import consume_job, publish_after_commit, publish_job
from ai_assistant.services.runtime.ulr_structured import DEFAULT_PROMPT_BUDGET_BYTES, run_collector


def scoped_conditions(memory):
    # Unknown slots with no visible claims can belong to another project. Even their keys stay private.
    visible = {row['id'] for row in memory.get('resolution', {}).get('claims', ()) if row['evidence']}
    unavailable = [item for item in memory.get('unavailable', ()) if item['id'] in visible]
    items = [{key: item[key] for key in ('key', 'value', 'memory_type', 'source', 'source_message_id', 'scope_project_id')
              if key in item} for item in memory['items']
             if item.get('scope_project_id') or item['memory_type'] in ('preference', 'interaction')]
    return {'items': items, 'unavailable': unavailable} if items or unavailable else {}


def schedule_memory_extraction(question_id, answer_id):
    if not AIChatMessage.objects.filter(pk=answer_id, role='assistant',
            metadata__learning_turn__message_id=question_id, metadata__learning_turn__completed=True).exists():
        return
    job, _ = PendingMemoryExtraction.objects.get_or_create(
        answer_message_id=answer_id, defaults={'source_message_id': question_id},
    )
    publish_after_commit(publish_memory_extraction, job.pk)


def publish_memory_extraction(job_id):
    from ai_assistant.tasks import extract_memory_turn

    return publish_job(PendingMemoryExtraction.objects.filter(pk=job_id), lambda job:
        extract_memory_turn.apply_async((job.source_message_id, job.answer_message_id), {'pending_job_id': job.pk},
                                        retry=False, ignore_result=True))


def extract_pending_memory(job_id, question_id, answer_id):
    jobs = PendingMemoryExtraction.objects.filter(pk=job_id, source_message_id=question_id, answer_message_id=answer_id)
    # An older delivery for the same question may already hold the extraction lock.
    return consume_job(jobs, lambda job, _:
        extract_answer_memory(job.source_message_id, job.answer_message_id, redelivered=True),
        retry_provider_failure=True) or 0


def question_for_answer(question_id, answer_id, *, lock=False):
    messages = AIChatMessage.objects.select_related('user', 'bot')
    if lock:
        messages = messages.select_for_update(of=('self',))
    question = messages.filter(pk=question_id, role='user').first()
    if (not question or not question.bot or not question.bot.is_xiaoyu or not question.bot.is_active
            or not question.user.is_active or not question.content.strip()):
        return None
    if not messages.filter(pk=answer_id, role='assistant', user_id=question.user_id, bot_id=question.bot_id,
                           conversation_id=question.conversation_id, metadata__learning_turn__message_id=question_id,
                           metadata__learning_turn__completed=True).exists():
        return None
    try:
        allowed = (has_learning_feature(question.user, 'ai.assistant')
                   and has_learning_feature(question.user, 'full.report'))
    except PermissionDenied:
        return None
    if not allowed:
        return None
    if conversation_uses_notes(question.user, question.conversation_id):
        return None
    return question


def extract_answer_memory(question_id, answer_id, *, redelivered=False):
    original = question_for_answer(question_id, answer_id)
    if original is None:
        return 0
    conversations = Conversation.objects.filter(user_id=original.user_id, bot_id=original.bot_id,
                                                 conversation_id=original.conversation_id)
    conversation = conversations.select_related('project').first()
    if not conversation or conversation.project_id and conversation.project.user_id != original.user_id:
        return 0
    conversation_pk = conversation.pk
    message_hash = _extraction_hash(original.content, question_id)
    identity = {'user_id': original.user_id, 'conversation_id': str(original.conversation_id), 'message_hash': message_hash}
    records = MemoryExtractionLog.objects.filter(**identity)
    if fact_evidence_active():
        records |= MemoryExtractionLog.objects.filter(user=original.user, source_message_id=question_id)
    postgres = connection.vendor == 'postgresql'
    if postgres:
        digest = blake2b(f'{conversation_pk}:{message_hash}'.encode(), digest_size=8, person=b'ulr-memory').digest()
        key = int.from_bytes(digest, 'big', signed=True)
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s)', [key])
            if not cursor.fetchone()[0]:
                if not redelivered:
                    return 0
                cursor.execute('SELECT pg_advisory_lock(%s)', [key])
    try:
        current = question_for_answer(question_id, answer_id)
        if current is None or current.content != original.content or records.exists():
            return 0
        write_revision = fact_write_revision(current.user) if fact_evidence_active() else None
        known = {}
        if write_revision is not None:
            view = fact_snapshot(current.user, project=conversation.project, now=current.timestamp)
            known = {row['id']: {key: row[key] for key in ('id', 'memory_type', 'key', 'scope_project_id') if key in row}
                     for row in view['items']}
        prompt = _build_dsh_extraction_prompt([], known_facts=list(known.values()), observed_at=current.timestamp.isoformat()) + '用户: '
        content = current.content.encode()
        room = DEFAULT_PROMPT_BUDGET_BYTES - len(prompt.encode())
        if len(content) > room:
            # The background collector has a smaller window. Keep closing corrections too.
            marker = '\n…[中间已省略]…\n'.encode()
            side = (room - len(marker)) // 2
            content = content[:side] + marker + content[-side:]
        trace_id = (current.metadata or {}).get('trace_id') or (current.metadata or {}).get('runtime_request_id')
        with observe_background('ulr', f'memory:{current.conversation_id}', trace_id=trace_id,
                                source_message_id=question_id, answer_message_id=answer_id):
            result = run_collector(prompt + content.decode(errors='ignore'),
                operation='assistant.memory_extract', name='submit_memories',
                instruction='只提交用户明确陈述的长期事实及原话。没有明确依据时返回空列表。',
                schema=MEMORY_EXTRACTION_SCHEMA, max_tokens=800, temperature=0.2)
        candidates = result['memories']
        if write_revision is not None:
            candidates = [c for c in candidates if c.get('_existing_id') is None or (
                c['_existing_id'] in known and (not known[c['_existing_id']].get('scope_project_id')
                                                or c.get('scope') == 'project'))]
        with transaction.atomic():
            if not conversations.filter(pk=conversation_pk, project_id=conversation.project_id).select_for_update().exists():
                return 0
            current = question_for_answer(question_id, answer_id, lock=True)
            if current is None or current.content != original.content:
                return 0
            log, created = MemoryExtractionLog.objects.get_or_create(**identity, defaults={
                'source_message_id': question_id, 'answer_message_id': answer_id, 'candidate_count': len(candidates),
            })
            if not created:
                return 0
            if write_revision is None or MemoryWriteState.objects.select_for_update().get(
                    user_id=current.user_id).revision == write_revision:
                log.saved_count = _merge_memory_candidates(current.user, candidates, current.content,
                    identity['conversation_id'], ulr=True, write_revision=write_revision, question=current)
            log.save(update_fields=['saved_count'])
            return log.saved_count
    finally:
        if postgres:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s)', [key])
