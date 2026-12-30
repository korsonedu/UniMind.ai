"""Reauthorize historical model input without altering the saved conversation."""
from contextlib import closing, nullcontext
from itertools import chain, pairwise
from math import isfinite
import json
import re

from django.apps import apps
from django.db.models import Case, F, Q, TextField, Value, When
from django.db.models.functions import Substr
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from ai_engine.config import DEEPSEEK_CONTEXT_TOKENS, chat_tokens
from ai_assistant.models import AIChatMessage, Conversation
from ai_assistant.services.facts.asset_citations import INLINE_MARKER
from ai_assistant.services.facts.learning_receipts import independent_request
from courses.models import TranscriptSegment
from quizzes.services.practice_results import practice_question_reviews
from ai_assistant.services.course_context import current_transcript_sources, require_current_transcript_sources
from ai_assistant.services.runtime.ulr_capabilities import (
    require_visible_course_sources, require_visible_practice_review_sources, visible_course_ids, visible_practice_review_sources,
)
from .ulr_continuation import DEFAULT_REPLIES, SHORT_ACCEPTANCES, resolve_reply, short_reply
from .workbench_grounding import current_workbench_source_versions, require_workbench_source_versions


COURSE_LINK = re.compile(r'/course/([1-9][0-9]*)(?:\?t=(-?[0-9.]+(?:e[+-]?[0-9]+)?))?')
SOURCE_FIELDS = {
    'course_id': F('metadata__course_context__course_id'),
    'course_transcript_id': F('metadata__course_context__transcript_id'),
    'course_revision': F('metadata__course_context__revision'),
    'sources': F('metadata__ulr_context_sources'),
    'cards': F('metadata__dsh_cards'),
    'attachments': F('metadata__note_attachments'),
    'note_selection': F('metadata__note_selection'),
}


def chat_history(user, bot, conversation_id, exclude_ids=(), limit=10):
    qs = AIChatMessage.objects.filter(user=user, bot=bot).select_related('user', 'bot')
    if conversation_id:
        qs = qs.filter(conversation_id=conversation_id)
    valid_exclude_ids = [message_id for message_id in exclude_ids if message_id is not None]
    if valid_exclude_ids:
        qs = qs.exclude(id__in=valid_exclude_ids)
    history_objs = qs.exclude(content='[Thinking...]').order_by('-timestamp', '-id')[:limit]
    return [
        {"role": message.role, "content": message.content}
        for message in reversed(history_objs)
    ]


def conversation_project_id(user, conversation_id):
    return Conversation.objects.filter(user=user, conversation_id=conversation_id, project__user=user).values_list(
        'project_id', flat=True,
    ).first()


def course_card_items(cards, tools):
    for card in cards or ():
        if not isinstance(card, dict) or card.get('tool') not in tools:
            continue
        payload = card.get('payload')
        items = payload.get('items') if isinstance(payload, dict) else None
        if not isinstance(items, list):
            continue
        for item in items:
            url = item.get('action_link') if isinstance(item, dict) else None
            if isinstance(url, str) and (link := COURSE_LINK.fullmatch(url)):
                yield int(link[1]), link[2], item


def legacy_courses(row):
    courses = {row['course_id']} if type(row['course_id']) is int else set()
    courses.update(course for course, _, _ in course_card_items(row['cards'], {'search_asr', 'search_courses'}))
    return courses


def reply_sources(prompt, reply):
    sources = reply['sources']
    if sources is not None:
        return set(sources.get('courses', ())), {tuple(note) for note in sources.get('notes', ())}, sources.get('selection')
    courses = legacy_courses(reply) | (legacy_courses(prompt) if prompt else set())
    notes = {(note['note_id'], note['version']) for note in prompt.get('attachments') or ()}
    return courses, notes, prompt.get('note_selection')


def reply_transcript_sources(prompt, reply):
    sources = {tuple(ref) for ref in (reply['sources'] or {}).get('transcripts', ())}
    for row in (prompt, reply):
        if row and type(row['course_id']) is int and type(row['course_revision']) is int:
            sources.add((row['course_id'], row['course_transcript_id'] or 0, row['course_revision']))
    return sources


def legacy_transcript_excerpts(cards, sources):
    versioned_courses = {course for course, _, _ in sources}
    excerpts = set()
    for course, timestamp, item in course_card_items(cards, {'search_asr'}):
        excerpt = item.get('value')
        if timestamp is None or course in versioned_courses or not isinstance(excerpt, str) or not excerpt.strip():
            continue
        try:
            start = float(timestamp)
        except ValueError:
            continue
        if isfinite(start) and start >= 0:
            excerpts.add((course, start, excerpt))
    return excerpts


def match_legacy_transcript_excerpts(excerpts):
    if not excerpts:
        return {}
    courses, starts, texts = zip(*excerpts)
    # The legacy search tool stored the first 200 characters of the segment in the card.
    segments = TranscriptSegment.objects.annotate(excerpt=Substr('text', 1, 200)).filter(
        transcript__asr_status='completed', transcript__course_id__in=set(courses),
        start_time__in=set(starts), excerpt__in=set(texts)).order_by().values_list(
            'transcript__course_id', 'start_time', 'excerpt', 'transcript_id', 'transcript__revision')
    return {(course, start, text): (course, transcript, revision)
            for course, start, text, transcript, revision in segments.iterator() if (course, start, text) in excerpts}


def require_origin(user, bot_id, origin_id):
    parent = AIChatMessage.objects.filter(pk=origin_id, user=user, bot_id=bot_id).values('role', 'metadata__engine').first()
    if not parent:
        raise ValidationError('原消息已不可用。')
    if parent['role'] == 'assistant':
        require_receipt_sources(user, {'done': True, 'engine': 'ulr' if parent['metadata__engine'] == 'ulr' else 'dsh',
                                       'message_id': origin_id})


def require_receipt_sources(user, receipt):
    if receipt.get('done') is not True or receipt.get('engine') not in ('dsh', 'ulr'):
        return
    messages = AIChatMessage.objects.filter(user=user)
    answer = messages.filter(pk=receipt['message_id'], role='assistant').values('bot_id', 'conversation_id', **SOURCE_FIELDS).first()
    if not answer:
        raise ValidationError('原答复已不可用。')
    project_id = conversation_project_id(user, answer['conversation_id'])
    answer_sources = answer['sources'] or {}
    if origin := answer_sources.get('origin_message'):
        require_origin(user, answer['bot_id'], origin)
    if refs := answer_sources.get('chat_references'):
        from .chat_materials import resolve
        resolve(user, answer['bot_id'], {'references': refs}, require_origin=require_origin)
    if 'workbench_sources' in answer_sources:
        require_workbench_source_versions(user, project_id, answer_sources['workbench_project'],
                                          answer_sources['workbench_sources'])
    history = messages.filter(bot_id=answer['bot_id'], conversation_id=answer['conversation_id'],
                              pk__lte=receipt['message_id']).order_by()
    legacy = receipt['engine'] == 'dsh' and answer['sources'] is None
    source = nullcontext((answer,))
    if legacy:
        # Older replies could quote an earlier turn without emitting another source card.
        source = closing(history.values(notes_context_used=F('metadata__notes_context_used'), **SOURCE_FIELDS).iterator())
    courses, transcripts, excerpts, notes = set(), set(), set(), set()
    question_answers, practice_reviews = set(), set()
    with source as rows:
        for row in rows:
            versions = reply_transcript_sources(None, row)
            transcripts.update(versions)
            excerpts.update(legacy_transcript_excerpts(row['cards'], versions))
            courses.update(legacy_courses(row))
            sources = row['sources'] or {}
            courses.update(sources.get('courses', ()))
            attached = {(note['note_id'], note['version']) for note in row['attachments'] or ()}
            if row.get('notes_context_used') and not attached and not row['note_selection']:
                raise ValidationError('旧笔记来源无法核对，请重新提问。')
            notes.update(attached)
            notes.update(map(tuple, sources.get('notes', ())))
            question_answers.update(reply_question_answers(row))
            practice_reviews.update(reply_practice_reviews(row))
    if not legacy and 'question_answers' not in (answer['sources'] or {}):
        earlier = history.filter(role='assistant', pk__lt=receipt['message_id']).values(
            sources=SOURCE_FIELDS['sources'], cards=SOURCE_FIELDS['cards'])
        for row in earlier.iterator():
            question_answers.update(reply_question_answers(row))
            question_answers.update(pk for pk, _ in reply_practice_reviews(row))
    require_current_practice_answers(user, question_answers)
    require_visible_practice_review_sources(user, practice_reviews)
    courses.update(course for course, _, _ in transcripts | excerpts)
    require_visible_course_sources(user, courses, project_id=project_id)
    require_current_transcript_sources(transcripts)
    if len(match_legacy_transcript_excerpts(excerpts)) != len(excerpts):
        raise ValidationError('当前课程讲稿已更新，请重新发起提问。')
    require_note_versions(user, answer['bot_id'], answer['conversation_id'], notes)


def recalled_history_sources(user, entries):
    # Only bind returned excerpts, never other hits or the entire room. Keep provenance out of tool text.
    ids = {int(entry['source'].split(':')[1]) for entry in entries
           if entry['role'] == 'assistant' or entry.get('course_segment')}
    if not ids:
        return
    rows = AIChatMessage.objects.filter(user=user, pk__in=ids).values('pk', **SOURCE_FIELDS)
    for row in rows:
        ids.remove(row['pk'])
        sources = row['sources'] or {}
        refs = {'workbench_sources': sources.get('workbench_sources', {}),
                'note_versions': map(tuple, sources.get('notes', ()))}
        transcripts = reply_transcript_sources(None, row)
        courses = legacy_courses(row) | set(sources.get('courses', ())) | {ref[0] for ref in transcripts}
        yield refs, courses, reply_question_answers(row), reply_practice_reviews(row), transcripts
    if ids:
        raise ValidationError('原对话已变化，请重新提问。')


def current_note_versions(user, bot_id, conversation_id, note_ids, temporary_ids=()):
    if not note_ids or not apps.is_installed('notes'):
        return {}
    from notes.models import Note, NoteAISettings

    available = Note.objects.filter(user=user, exclude_from_ai=False, deleted_at__isnull=True, pk__in=note_ids)
    if not NoteAISettings.objects.filter(user=user, enabled=True).exists():
        available = available.filter(Q(pk__in=temporary_ids) | Q(
            conversation_references__user=user, conversation_references__bot_id=bot_id,
            conversation_references__conversation__conversation_id=conversation_id))
    return dict(available.values_list('pk', 'version'))


def require_note_versions(user, bot_id, conversation_id, notes, *, temporary_ids=()):
    note_ids = {note_id for note_id, _ in notes}
    current = current_note_versions(user, bot_id, conversation_id, note_ids, temporary_ids)
    if note_ids != current.keys():
        raise PermissionDenied('引用笔记已不可访问，请重新提问。')
    if notes != current.items():
        raise ValidationError('引用笔记已更新，请重新提问。')


def card_question_answers(cards):
    return {row['id'] for card in cards or () if isinstance(card, dict)
            and card.get('tool') in ('lookup_question', 'get_user_wrong_questions') and card.get('type') == 'question_preview'
            for row in (card.get('payload') or {}).get('questions', ())
            if isinstance(row, dict) and type(row.get('id')) is int and 'answer' in row}


def reply_question_answers(reply):
    saved = (reply['sources'] or {}).get('question_answers')
    return set(saved) if saved is not None else card_question_answers(reply['cards'])


def bound_practice_answers(user, questions):
    return practice_question_reviews(user, questions).keys()


def require_current_practice_answers(user, question_ids):
    if bound_practice_answers(user, question_ids):
        raise PermissionDenied('原题已进入正式练习，请重新提问。')


def reply_practice_reviews(reply):
    return {tuple(reference) for reference in (reply['sources'] or {}).get('practice_reviews', ())}


def unversioned_history_courses(row):
    sources = row['sources'] or {}
    if row.get('engine') in {'dsh', 'ulr'} and 'transcripts' not in sources:
        return set(sources.get('courses', ()))
    return set()


USER_TURN_RECALL = re.compile(
    r'(?:回忆|回顾|复述)[^。！？\n]{0,40}?第\s*([1-9][0-9]{0,5})\s*轮(?:中|里|时)?[，,\s]*'
    r'我(?:给你|发给你|告诉你|(?:跟你|和你|对你)?(?:说|提到|提供|写下))'
    r'|\b(?:recall|repeat)\b[^.!?\n]{0,80}?\bI (?:told|gave|sent) you\b[^.!?\n]{0,40}?'
    r'\b(?:in|on) turn ([1-9][0-9]{0,5})\b', re.IGNORECASE,
)
TURN_NUMBER = re.compile(r'第\s*[0-9]+\s*轮|\bturn [0-9]+\b', re.IGNORECASE)


def with_displayed_choices(content, cards):
    # Keep the displayed order for typed follow-ups. Only an explicit card_reply can select an action.
    for card in cards or ():
        if not isinstance(card, dict) or card.get('type') != 'action_cards':
            continue
        payload = card['payload']
        lines = [payload.get('title') or '选项']
        for choice in payload['cards']:
            lines.append('- ' + ' · '.join(filter(None, (choice['title'], choice.get('description')))))
        content += '\n\n' + '\n'.join(lines)
    return content


def native_history_messages(history):
    messages = []
    for row, *_ in history:
        content = row['content']
        if row['role'] == 'assistant':
            content = INLINE_MARKER.sub('', content)
        messages.append({'role': row['role'], 'content': content})
    return messages


# Candidates for verbatim evidence only. They never establish facts or permissions.
CONSTRAINT_CUE = re.compile(
    r'更正|纠正|改(?:成|为)|作废|取消|撤回|不再|以后|始终|每(?:天|周|次)|只(?:能|用|有|允许)|'
    r'不得|不要|禁止|不许|不能|必须|务必|限制|原则|规则|约定|要求|偏好|习惯|喜欢|目标|截止|代号|记住|'
    r'\b(?:instead|correction|always|never|only|must|prefer|weekly|deadline|rule|constraint|no longer|from now on)\b', re.I)


def request_excerpt(text, side, marker):
    # Keep complete statements verbatim, prioritizing later corrections over repeated context.
    edge = max(1, side // 2)
    passages = []
    left = side
    for sentence in reversed(re.split(r'(?<=[。！？!?\n])|(?<=\.)(?=\s)', text[edge:-edge])):
        if sentence and CONSTRAINT_CUE.search(sentence):
            if len(sentence) > left:
                if not passages:
                    cue = 0
                    for match in CONSTRAINT_CUE.finditer(sentence):
                        cue = match.start()
                    start = max(0, min(cue - left // 4, len(sentence) - left))
                    passages.append(sentence[start:start + left])
                break
            passages.append(sentence)
            left -= len(sentence) + len(marker)
            if left <= 0:
                break
    if not passages:
        return text[:side] + marker + text[-side:]
    return marker.join((text[:edge], *reversed(passages), text[-edge:]))


def fit_history(messages, available, sources=(), *, measure=chat_tokens):
    """Keep the newest complete exchanges, then excerpt one boundary exchange without changing roles."""
    def size(row):
        # Inserting a history message into a nonempty JSON array also adds a separator.
        return (measure(row) if measure else len(json.dumps(row, ensure_ascii=False).encode())) + 2

    end = len(messages)
    for start in reversed([i for i, row in enumerate(messages) if row['role'] == 'user']):
        group = messages[start:end]
        sizes = [size(row) for row in group]
        total = sum(sizes)
        if total <= available:
            available -= total
            end = start
            continue
        excerpt = list(group)
        for n, i in enumerate(sorted(range(len(group)), key=sizes.__getitem__)):
            limit = available // (len(group) - n)
            if sizes[i] > limit:
                if limit < 256:
                    return messages[end:]
                source = f'，原文 message:{sources[start + i]}' if sources else ''
                marker = f'\n…[中间已省略{source}]…\n'
                text = group[i]['content']
                # Recheck the serialized excerpt, including the source marker and escaping.
                side = min(len(text) // 2, (limit - size({**group[i], 'content': marker})) // 2)
                while side > 0:
                    body = (request_excerpt(text, side, marker) if group[i]['role'] == 'user'
                            else text[:side] + marker + text[-side:])
                    excerpt[i] = {**group[i], 'content': body}
                    if size(excerpt[i]) <= limit:
                        break
                    side //= 2
                else:
                    return messages[end:]
            available -= size(excerpt[i])
        return [*excerpt, *messages[end:]]
    return messages[end:]


def scoped_history(user, current, *, include_continuation=False, include_workbench=False):
    rows, _, _ = scoped_history_window(user, current, include_continuation=include_continuation,
                                       include_workbench=include_workbench)
    return rows


TURN_COMPARISON = re.compile(
    r'(?:请|帮我|请帮我)?(?:对比|比较)(?:一下)?\s*(?:'
    r'第\s*([1-9]\d{0,5})\s*轮?\s*(?:和|与|跟|、)\s*第?\s*([1-9]\d{0,5})\s*轮(?:的?(?:问答|对话|回答|记录))?'
    r'|(?:第一次|最早一次|首条)(?:和|与|跟)(?:最后一次|最近一次|末条)的?([\w ]{2,40}))'
    r'[。？?!！]*')


def comparison_turns(message, window, visible):
    """Resolve positions before visibility filtering so a hidden turn never shifts an ordinal."""
    match = TURN_COMPARISON.fullmatch(message.strip())
    if not match:
        return []
    topic = match[3]
    positions = [i for i, row in enumerate(window) if row['role'] == 'user'
                 and (not topic or topic in row['content'] and not TURN_COMPARISON.fullmatch(row['content'].strip()))]
    numbers = (1, len(positions)) if topic else (int(match[1]), int(match[2]))
    if len(positions) < 2 or numbers[0] == numbers[1] or max(numbers) > len(positions):
        return []
    result = []
    for number in numbers:
        i = positions[number - 1]
        if i + 1 >= len(window):
            return []
        question, reply = window[i:i + 2]
        if (reply['role'] != 'assistant' or question['pk'] not in visible or reply['pk'] not in visible
                or (reply['completed_turn'] or {}).get('message_id', question['pk']) != question['pk']):
            return []
        result.append(question['pk'])
        if not message.rstrip(' 。？?!！').endswith('记录'):
            result.append(reply['pk'])
    return result


def _referenced_user_turn(history, message):
    match = USER_TURN_RECALL.search(message)
    if not match or len(TURN_NUMBER.findall(message)) != 1:
        return None
    ordinal = int(match[1] or match[2])
    earlier = history.filter(role='user')
    ids = earlier.order_by('timestamp', 'pk').values_list('pk', flat=True)[ordinal - 1:ordinal]
    return ids[0] if ids else None


def read_referenced_user_turn(user, source, chat_context, memory_version):
    # An ordinal gives an identifier only. The usual reader reauthorizes its current scope and records dependencies.
    from .bridge import execute_tool

    try:
        result = execute_tool(user, 'read_learning_source', {'source': source}, memory_version, chat_context=chat_context)
    except NotFound:
        return None
    row, = result['conversation']
    return {'source': source, 'text': row['text'], 'course_dependencies': result['course_dependencies'],
            **({'next_offset': result['next_offset']} if result.get('next_offset') else {})}


def restore_visible_exchanges(history, rows, compact_ids):
    # The first window was measured before authorization. Refill only from authorized earlier turns.
    room = DEEPSEEK_CONTEXT_TOKENS - sum(chat_tokens(row['content']) + 2 for row, *_ in rows
                                         if row['pk'] not in compact_ids)
    if room <= 0:
        return
    older = [row for row, *_ in reversed(rows) if row['pk'] in compact_ids]
    for start in range(0, len(older), 64):
        batch = older[start:start + 64]
        ids = [row['pk'] for row in batch if row['role'] == 'assistant']
        replies = {pk: with_displayed_choices(text, cards) if engine == 'ulr' else text
                   for pk, text, engine, cards in history.filter(pk__in=ids).values_list(
                       'pk', 'content', 'metadata__engine', 'metadata__dsh_cards')}
        for row in batch:
            pk = row['pk']
            if row['role'] == 'assistant':
                if pk not in replies:
                    continue
                row['content'] = replies[pk]
            compact_ids.remove(pk)
            room -= chat_tokens(row['content']) + 2
            if room <= 0 and row['role'] == 'user':
                return


def scoped_history_window(user, current, *, include_continuation=False, include_workbench=False,
                          recall_message='', turn_state=None):
    history = AIChatMessage.objects.filter(user_id=current.user_id, bot_id=current.bot_id,
        conversation_id=current.conversation_id, pk__lt=current.pk).exclude(content='[Thinking...]')
    fields = dict(SOURCE_FIELDS)
    if turn_state is not None:
        fields.update(completed_turn=F('metadata__learning_turn'), file_project=F('metadata__project_file_receipt__project_id'))
    if include_continuation:
        fields['continuation'] = F('metadata__ulr_continuation')
    # Stream candidates in reverse order. Page size controls DB fetches only, never the turn count.
    recent = []
    evicted = False
    remaining = DEEPSEEK_CONTEXT_TOKENS
    full_count = None
    empty_cost = chat_tokens('') + 2
    candidates = history.order_by('-timestamp', '-pk')
    for compact in (False, True):
        if compact:
            # Older replies are used only to authorize their paired requests. Leave the body in the DB.
            full_count = len(recent)
            boundary = recent[-1]
            candidates = candidates.filter(Q(timestamp__lt=boundary['timestamp']) |
                Q(timestamp=boundary['timestamp'], pk__lt=boundary['pk']))
            body = Case(When(role='user', then='content'), default=Value(''), output_field=TextField())
            remaining = DEEPSEEK_CONTEXT_TOKENS
            page = candidates.values('pk', 'timestamp', 'role', 'metadata', body=body)
        else:
            page = candidates.values('pk', 'timestamp', 'role', 'content', engine=F('metadata__engine'), **fields)
        with closing(page.iterator(chunk_size=64)) as stream:
            for row in stream:
                if remaining <= 0 and recent[-1]['role'] == 'user':
                    evicted = compact or turn_state is None
                    break
                if compact:
                    # Decode the stored receipt once, without retaining unrelated metadata.
                    meta = row.pop('metadata')
                    course = meta.get('course_context') or {}
                    row.update(content=row.pop('body'), engine=meta.get('engine'), completed_turn=meta.get('learning_turn'),
                               continuation=meta.get('ulr_continuation') if include_continuation else None,
                               sources=meta.get('ulr_context_sources'), cards=meta.get('dsh_cards'),
                               course_id=course.get('course_id'), course_transcript_id=course.get('transcript_id'),
                               course_revision=course.get('revision'), attachments=meta.get('note_attachments'),
                               note_selection=meta.get('note_selection'))
                elif row['role'] == 'assistant' and row['engine'] == 'ulr' and row['cards']:
                    row['content'] = with_displayed_choices(row['content'], row['cards'])
                recent.append(row)
                remaining -= chat_tokens(row['content']) + 2 if row['content'] else empty_cost
            else:
                break
        if evicted:
            break
    window = recent[::-1]
    window_ids = {row['pk'] for row in window}
    requested = _referenced_user_turn(history, recall_message)
    compact_ids = {row['pk'] for row in recent[full_count:]} if full_count is not None else set()
    project_id = conversation_project_id(user, current.conversation_id)
    workbench_ids = {pk for row in recent for pk in (row['sources'] or {}).get('workbench_sources', ())}
    workbench_versions = current_workbench_source_versions(user, project_id, workbench_ids)
    legacy = {'dsh', 'dsh_import'}
    older_engines = legacy | {'ulr'}
    infer_legacy_sources = any((row['engine'] in legacy and row['sources'] is None) or unversioned_history_courses(row)
                               for row in recent)
    infer_answers = any(row['engine'] in older_engines and 'question_answers' not in (row['sources'] or {})
                        for row in recent)
    earlier = ()
    if evicted and (infer_legacy_sources or infer_answers):
        oldest = recent[-1]
        earlier = history.filter(Q(timestamp__lt=oldest['timestamp']) |
            Q(timestamp=oldest['timestamp'], pk__lt=oldest['pk'])).order_by('timestamp', 'pk').values(
                'role', **SOURCE_FIELDS).iterator()
    prompt = {}
    entries = []
    all_courses, note_ids = set(), set()
    all_answers, previous_answers = set(), set()
    all_reviews, all_transcripts, previous_transcripts = set(), set(), set()
    all_excerpts, previous_excerpts = set(), set()
    previous_courses, previous_notes, previous_selection = set(), set(), False
    empty_sources = (frozenset(),) * 5
    for row in chain(earlier, reversed(recent)):
        # Rows before the window carry only provenance.
        in_window = row.get('pk') in window_ids
        if row['role'] == 'user':
            prompt = row
            if in_window:
                entries.append(({'role': 'user', 'content': row['content'], 'pk': row['pk']}, *empty_sources))
            continue
        if row['role'] != 'assistant':
            continue
        sources = row['sources'] or {}
        if origin := sources.get('origin_message'):
            try:
                require_origin(user, current.bot_id, origin)
            except (PermissionDenied, ValidationError, NotFound):
                continue
        if 'workbench_sources' in sources and (sources['workbench_project'] != project_id
                or not sources['workbench_sources'].items() <= workbench_versions.items()):
            continue
        courses, notes, selection = reply_sources(prompt, row)
        transcripts = reply_transcript_sources(prompt, row)
        excerpts = legacy_transcript_excerpts(row['cards'], transcripts)
        courses.update(course for course, _, _ in transcripts)
        courses.update(course for course, _, _ in excerpts)
        answers = reply_question_answers(row)
        reviews = reply_practice_reviews(row)
        if infer_answers:
            previous_answers.update(answers)
            previous_answers.update(pk for pk, _ in reviews)
            if row.get('engine') in older_engines and 'question_answers' not in (row['sources'] or {}):
                answers = previous_answers.copy()
        if infer_legacy_sources:
            # DSH replies may use earlier exchanges even when no new source card was emitted.
            if unversioned := unversioned_history_courses(row):
                unversioned.difference_update(ref[0] for ref in transcripts | excerpts)
                transcripts.update(ref for ref in previous_transcripts if ref[0] in unversioned)
                excerpts.update(ref for ref in previous_excerpts if ref[0] in unversioned)
            previous_courses.update(courses)
            previous_transcripts.update(transcripts)
            previous_excerpts.update(excerpts)
            previous_notes.update(notes)
            previous_selection = previous_selection or bool(selection)
            if row.get('engine') in legacy and row['sources'] is None:
                courses, notes, selection = previous_courses.copy(), previous_notes, previous_selection
                transcripts = previous_transcripts.copy()
                excerpts = previous_excerpts.copy()
        if in_window and not selection:
            all_courses.update(courses)
            all_answers.update(answers)
            all_reviews.update(reviews)
            all_transcripts.update(transcripts)
            all_excerpts.update(excerpts)
            visible_reply = {'role': 'assistant', 'content': row['content'], 'pk': row['pk']}
            if notes:
                note_ids.update(pk for pk, _ in notes)
                visible_reply['note_versions'] = notes
            if include_workbench and 'workbench_sources' in sources:
                visible_reply['workbench_sources'] = sources['workbench_sources']
            if row is recent[0]:
                if (continuation := row.get('continuation')) is not None:
                    if continuation or not any(isinstance(card, dict) and card.get('type') == 'action_cards'
                                               for card in row['cards'] or ()):
                        # Never promote legacy model summaries into user facts.
                        visible_reply['continuation'] = {k: v for k, v in continuation.items() if k != 'known'}
            entries.append((visible_reply, courses, answers, reviews, transcripts, excerpts))
    # Authorize history in one batch, independently of what the current message retrieved.
    note_versions = current_note_versions(user, current.bot_id, current.conversation_id, note_ids).items()
    authorized = visible_course_ids(user, all_courses, project_id=project_id)
    protected = bound_practice_answers(user, all_answers)
    visible_reviews = visible_practice_review_sources(user, all_reviews)
    current_transcripts = current_transcript_sources(all_transcripts)
    matched_excerpts = match_legacy_transcript_excerpts({ref for ref in all_excerpts if ref[0] in authorized})
    rows = [(row, courses, answers, reviews, transcripts | {matched_excerpts[ref] for ref in excerpts})
            for row, courses, answers, reviews, transcripts, excerpts in entries
            if ('note_versions' not in row or row['note_versions'] <= note_versions)
            and courses <= authorized and answers.isdisjoint(protected) and reviews <= visible_reviews
            and transcripts <= current_transcripts and excerpts <= matched_excerpts.keys()]
    if turn_state is not None:
        # Only a completed answer can identify its paired request.
        visible = {row['pk'] for row, *_ in rows}
        hidden = set()
        for answer in window:
            if answer['role'] != 'assistant':
                continue
            turn = answer['completed_turn'] or {}
            if answer['pk'] not in visible and turn.get('completed'):
                if turn.get('message_id') in visible:
                    hidden.add(turn['message_id'])
                    if answer is recent[0]:
                        turn_state['unavailable'] = True
            if answer is recent[0] and project_id and answer['file_project'] == project_id:
                turn_state['file_saved'] = True
        if hidden:
            # Only independent user text survives a revoked answer. Never restore the linked action.
            hidden -= {pk for pk, meta in history.filter(pk__in=hidden, role='user').values_list(
                'pk', 'metadata').iterator() if independent_request(meta)}
            rows = [entry for entry in rows if entry[0]['pk'] not in hidden]
        if include_continuation:
            # Recover decisions from adjacent, authorized originals, even after the task has ended.
            # Filtering first could pair a short reply with the wrong question.
            choices = {}
            for reply, offer in pairwise(recent):
                checkpoint = offer.get('continuation')
                if not (checkpoint and checkpoint.get('options') and offer['role'] == 'assistant'
                        and offer['pk'] in visible and reply['role'] == 'user'
                        and reply['pk'] in visible and reply['pk'] not in hidden):
                    continue
                # A generic acknowledgement can advance a step without confirming the suggested default.
                if short_reply(reply['content']) in SHORT_ACCEPTANCES - DEFAULT_REPLIES:
                    continue
                resolved = resolve_reply(checkpoint, reply['content'])
                if resolved and resolved.get('choice'):
                    choices[offer['pk']] = {'source': f"message:{reply['pk']}", 'reply': reply['content'].strip(),
                                            'offer': f"message:{offer['pk']}", 'choice': resolved['choice']}
                    if len(choices) == 12:
                        break
            if choices:
                offers = dict(history.filter(pk__in=choices.keys() & compact_ids).values_list('pk', 'content'))
                turn_state['choices'] = []
                for entry in rows:
                    row = entry[0]
                    if choice := choices.get(row['pk']):
                        text = offers.get(row['pk'], row['content'])
                        turn_state['choices'].append((choice, INLINE_MARKER.sub('', text), entry))
        if compact_ids and len(visible) < len(window):
            restore_visible_exchanges(history, rows, compact_ids)
        if ref := current.metadata.get('card_reply'):
            latest = recent[0] if recent else {}
            if (latest.get('pk') != ref['message_id'] or latest['pk'] not in visible
                    or latest['role'] != 'assistant' or latest.get('engine') != 'ulr'):
                raise ValidationError({'error': '该选项已过期，请查看最新答复。'})
            cards = latest['cards'] or []
            card = cards[ref['card']] if ref['card'] < len(cards) else {}
            choices = card['payload']['cards'] if card.get('type') == 'action_cards' else []
            choice = choices[ref['option']] if ref['option'] < len(choices) else {}
            action = choice.get('action', {})
            if (action.get('type') != 'reply' or action.get('reply_mode', 'single') != 'single'
                    or action.get('url', '').strip() != current.content.strip()):
                raise ValidationError({'error': '该选项与原答复不符，请重新选择。'})
            turn_state['selected_option'] = {key: choice.get(key, '') for key in ('title', 'description')}
        if not evicted and (ids := comparison_turns(recall_message, window, visible - hidden)):
            selected = {entry[0]['pk']: entry for entry in rows if entry[0]['pk'] in ids}
            turn_state['comparison'] = [(pk, selected[pk]) for pk in ids]
        if compact_ids:
            turn_state['older_requests'] = {row['pk']: row['content'] for row, *_ in rows
                                            if row['pk'] in compact_ids and row['role'] == 'user'}
            rows = [entry for entry in rows if entry[0]['pk'] not in compact_ids]
        turn_state['history_ids'] = [row['pk'] for row, *_ in rows]
        turn_state['requested_id'] = requested
    for row, *_ in rows:
        row.pop('pk')
    outside = requested in compact_ids or evicted and requested not in window_ids
    return rows, evicted or bool(compact_ids), f'message:{requested}' if requested and outside else None
