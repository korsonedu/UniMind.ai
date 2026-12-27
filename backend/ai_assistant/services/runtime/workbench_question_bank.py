"""Digitize workbench questions in ordered units, then resolve printed answer keys."""

import hashlib
import json
import logging
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from itertools import groupby
from pathlib import Path
from uuid import uuid4

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from jsonschema import Draft202012Validator
from kombu.exceptions import OperationalError
from PIL import Image
from pypdfium2 import PdfiumError
from rest_framework.exceptions import PermissionDenied

from ai_assistant.models import WORKBENCH_SOURCE_PREFIX, ProjectQuestionBank, ProjectQuestionItem, ProjectSource
from ai_assistant.services.facts.workbench_ingest import is_personal_space
from ai_assistant.services.facts.workbench_pdf_render import (
    IMAGE_FORMATS, crop_page_figure, image_data_uri, load_uploaded_image, render_pdf_page,
)

from .workbench_grounding import workbench_prompt
from users.learning import release_ai_call, reserve_ai_call
from .workbench_question_practice import _grading, _settle, AI_OUTPUT_ERRORS, normalize_reference_answer, option_key, qbank_ai_output

logger = logging.getLogger(__name__)
Status = ProjectQuestionBank.Status
QBANK_TASK_TIME_LIMIT = 5400
WINDOW_SIZE = 3500
WINDOW_OVERLAP = 350


def _object(properties, optional=()):
    return {
        'type': 'object', 'properties': properties, 'additionalProperties': False,
        'required': [key for key in properties if key not in optional],
    }


def _text(limit):
    return {'type': 'string', 'maxLength': limit}


def _array(items, limit):
    return {'type': 'array', 'items': items, 'maxItems': limit}


_ANSWER_ENTRY = {
    'number_label': _text(40), 'section_title': _text(200),
    'correct_answer': {'anyOf': [_text(6000), _array(_text(1500), 40), {'type': 'null'}]},
    'explanation': _text(6000),
    'rubric': _array(_object({'criterion': _text(500), 'keywords': _array(_text(120), 12)}), 20),
}
_EXTRACT_SCHEMA = _object({
    'questions': _array(_object({
        **_ANSWER_ENTRY,
        'question_type': {'enum': list(ProjectQuestionItem.Type.values)},
        'material_stem': _text(8000),
        'prompt': {**_text(6000), 'pattern': r'\S'},
        'options': _array(_object({'key': {**_text(4), 'pattern': r'\S'}, 'text': _text(2000)}), 26),
        'has_figure': {'type': 'boolean'},
        'figure_bbox': {'anyOf': [{**_array({'type': 'number'}, 4), 'minItems': 4}, {'type': 'null'}]},
        'confidence': {'type': 'number', 'minimum': 0, 'maximum': 1},
        'source_quote': _text(1800),
        'chunk_id': {'type': ['integer', 'null']},
    }, optional=('chunk_id', 'figure_bbox')), 80),
    'answer_entries': _array(_object(_ANSWER_ENTRY), 150),
})
_EXTRACT_VALIDATOR = Draft202012Validator(_EXTRACT_SCHEMA)


@dataclass(frozen=True)
class ExtractionUnit:
    source: ProjectSource
    excerpts: tuple
    page: int | None = None

    def question_anchor(self, row):
        quote = row['source_quote'].strip()
        if quote:
            for chunk, excerpt in self.excerpts:
                if quote in excerpt:
                    return chunk
        return next((chunk for chunk, _ in self.excerpts if chunk.pk == row.get('chunk_id')), self.excerpts[0][0])


def _text_units(source, chunks):
    if not chunks:
        return
    parts = [chunk.content for chunk in chunks]
    text = '\n\n'.join(parts)
    offsets = [0]
    for part in parts:
        offsets.append(offsets[-1] + len(part) + 2)
    start = 0
    while start < len(text):
        end = min(len(text), start + WINDOW_SIZE)
        excerpts = tuple(
            (chunks[i], text[max(start, offsets[i]):min(end, offsets[i] + len(parts[i]))])
            for i in range(bisect_right(offsets, start) - 1, bisect_right(offsets, end - 1))
            if offsets[i] + len(parts[i]) > start
        )
        if excerpts:
            yield ExtractionUnit(source, excerpts)
        if end == len(text):
            break
        start = end - WINDOW_OVERLAP


def ready_sources(bank):
    return {
        str(source.pk): source for source in ProjectSource.objects.filter(
            pk__in=[*bank.source_ids, *bank.answer_source_ids], project_id=bank.project_id,
            user_id=bank.user_id, status=ProjectSource.Status.READY,
        )
    }


def _source_units(source):
    chunks = list(source.chunks.all())
    if source.source_type == ProjectSource.Type.IMAGE:
        if chunks:
            yield ExtractionUnit(source, ((chunks[0], chunks[0].content),), page=1)
        return
    if source.source_type != ProjectSource.Type.PDF:
        yield from _text_units(source, chunks)
        return

    text_chunks = []
    scanned_pages = set(source.metadata.get('scanned_pages', []))
    for page, group in groupby(chunks, key=lambda chunk: chunk.page_number):
        page_chunks = list(group)
        scanned = page is not None and (
            page in scanned_pages or any(chunk.metadata.get('is_scanned') for chunk in page_chunks)
            or sum(len(chunk.content.strip()) for chunk in page_chunks) < 30
        )
        if scanned:
            yield from _text_units(source, text_chunks)
            text_chunks = []
            yield ExtractionUnit(source, tuple((chunk, chunk.content) for chunk in page_chunks), page=page)
        else:
            text_chunks.extend(page_chunks)
    yield from _text_units(source, text_chunks)


def _page_image(source, page):
    if not source.file or not source.file.name.startswith(f'{WORKBENCH_SOURCE_PREFIX}{source.user_id}/'):
        raise ValueError('原始资料文件已不可用。')
    with source.file.storage.open(source.file.name, 'rb') as file:
        if source.source_type == ProjectSource.Type.IMAGE:
            return load_uploaded_image(file, IMAGE_FORMATS[Path(source.file.name).suffix.lower()])
        return render_pdf_page(file, page)


def _extract(bank, unit, png, reservations):
    source_id = str(unit.source.pk)
    answer_only = source_id not in bank.source_ids
    context = {
        'source_title': unit.source.title,
        'source_role': 'answers' if answer_only else 'questions_and_answers',
        'excerpts': [
            {'chunk_id': chunk.pk, 'locator': chunk.locator_label, 'text': excerpt}
            for chunk, excerpt in unit.excerpts
        ],
    }
    content = json.dumps(context, ensure_ascii=False)
    prompt = 'qbank_extract_text.txt'
    if png is not None:
        prompt = 'qbank_extract_vision.txt'
        content = [
            {'type': 'text', 'text': content},
            {'type': 'image_url', 'image_url': {'url': image_data_uri(png)}},
        ]
    extraction = qbank_ai_output(
        bank.user, validator=_EXTRACT_VALIDATOR, reservations=reservations,
        messages=[{'role': 'system', 'content': workbench_prompt(prompt)}, {'role': 'user', 'content': content}],
        tool_name='submit_qbank_extraction', operation='assistant.chat.planner.workbench.qbank_extract',
        temperature=0, max_tokens=8192,
    )
    if answer_only:
        extraction['questions'] = []
    return extraction


def _normalized_label(value):
    return ''.join(unicodedata.normalize('NFC', value).split())


def _matching_labels(section, number):
    digits = str.maketrans('０１２３４５６７８９．', '0123456789.')
    label = _normalized_label(number).translate(digits).rstrip('.、:：')
    return _normalized_label(section), label.removeprefix('第').removesuffix('题')


def _question_text(text):
    # Preserve mathematical operators, which can distinguish otherwise identical questions.
    return ''.join(unicodedata.normalize('NFC', text).split())


def _question_key(item):
    section, number = _matching_labels(item.section_title, item.number_label)
    options = tuple((opt['key'], _question_text(opt['text'])) for opt in item.options)
    return (item.source_id, section, number, item.question_type, _question_text(item.material_stem),
            _question_text(item.prompt), options)


def _item_from_row(bank, unit, row):
    chunk = unit.question_anchor(row)
    options = [{'key': option_key(option['key']), 'text': option['text']} for option in row['options']]
    keys = {option['key'] for option in options}
    if len(keys) != len(options) or any(not re.fullmatch('[A-Z]', key) for key in keys):
        raise ValueError('题目含有无效或重复的选项编号。')
    answer = normalize_reference_answer(row['question_type'], row['correct_answer'], options)
    return ProjectQuestionItem(
        bank=bank, source=unit.source, source_chunk_id=chunk.pk,
        source_page=chunk.page_number, source_locator=chunk.locator_label,
        **{key: row[key] for key in (
            'number_label', 'section_title', 'question_type', 'material_stem', 'prompt', 'explanation',
            'rubric', 'has_figure', 'source_quote', 'confidence',
        )},
        options=options, correct_answer=answer, has_official_answer=answer is not None,
    )


def _save_figure(item, bbox, images):
    page = item.source_page
    if page is None or item.source.source_type not in (ProjectSource.Type.IMAGE, ProjectSource.Type.PDF):
        return
    if page not in images:
        images[page] = _page_image(item.source, page)
    figure = crop_page_figure(images[page], bbox)
    item.figure_caption = (
        item.source.title if item.source.source_type == ProjectSource.Type.IMAGE else f'原卷第 {page} 页配图'
    )
    item.figure_image.save('figure.png', ContentFile(figure), save=False)


def _persist_unit(active, unit, result, png, known, next_order, key, reservations):
    rows = result['questions']
    images = {unit.page: png} if png is not None else {}
    new_keys, stored_files = {}, []
    try:
        with transaction.atomic():
            locked = active.select_for_update().first()
            if locked is None:
                return None
            if not ProjectSource.objects.select_for_update().filter(
                pk=unit.source.pk, updated_at=unit.source.updated_at, project_id=locked.project_id, user_id=locked.user_id, status=ProjectSource.Status.READY,
            ).exists():
                raise ValueError('来源已删除或正在重新解析。')

            delivered = False
            added = 0
            for row in rows:
                candidate = _item_from_row(locked, unit, row)
                identity = _question_key(candidate)
                existing_id = new_keys.get(identity) or known.get(identity)
                if existing_id is None:
                    candidate.order_index = next_order + added
                    if candidate.has_figure:
                        _save_figure(candidate, row.get('figure_bbox'), images)
                        if candidate.figure_image:
                            stored_files.append(candidate.figure_image)
                    candidate.save()
                    added += 1
                    existing_id = candidate.pk
                else:
                    existing = locked.items.filter(pk=existing_id, is_edited=False).first()
                    if existing and not existing.has_official_answer and candidate.has_official_answer:
                        answer = normalize_reference_answer(existing.question_type, candidate.correct_answer, existing.options)
                        if answer is not None:
                            delivered = True
                            existing.invalidate_grades()
                            existing.correct_answer = answer
                            existing.has_official_answer = True
                            existing.explanation = candidate.explanation or existing.explanation
                            existing.rubric = candidate.rubric or existing.rubric
                            existing.save(update_fields=['correct_answer', 'has_official_answer', 'explanation',
                                                         'rubric', 'updated_at'])
                new_keys[identity] = existing_id

            answers = result['answer_entries']
            if rows or answers:
                locked.checkpoints[key] = answers
            if added or delivered:
                _settle(reservations)
                locked.platform_calls += sum(not r.unlimited for r in reservations)
            elif answers and reservations:
                # Only the final match can establish whether this unit delivered an answer.
                locked.checkpoints[key] = {'answers': answers, 'request_id': str(reservations[0].request_id)}
            else:
                for reservation in reservations:
                    release_ai_call(reservation)
            locked.processed_units += 1
            locked.question_count += added
            locked.save(update_fields=['processed_units', 'question_count', 'checkpoints', 'platform_calls', 'updated_at'])
    except Exception:
        for figure in stored_files:
            figure.storage.delete(figure.name)
        raise
    known.update(new_keys)
    return next_order + added


def _unambiguous(items, source_id):
    if len(items) == 1:
        return items[0]
    local = [item for item in items if item.source_id == source_id]
    return local[0] if len(local) == 1 else None


def _backfill(bank, entries):
    by_label, by_number = defaultdict(list), defaultdict(list)
    for item in bank.items.all():
        section, number = _matching_labels(item.section_title, item.number_label)
        if number:
            by_label[section, number].append(item)
            by_number[number].append(item)
    matches = {}

    def priority(entry):
        source_id, row, key = entry
        return (-bool(row['rubric']), -len(row['explanation']), str(source_id), key,
                json.dumps(row, sort_keys=True))

    for source_id, row, key in sorted(entries, key=priority):
        section, number = _matching_labels(row['section_title'], row['number_label'])
        if not number:
            continue
        item = _unambiguous(by_label[section, number], source_id)
        exact = item is not None
        if item is None and len(by_number[number]) == 1:
            candidate = by_number[number][0]
            if not section or not _normalized_label(candidate.section_title):
                item = candidate
        if item is None or item.is_edited:
            continue
        if str(source_id) in bank.source_ids and item.source_id != source_id:
            continue
        answer = normalize_reference_answer(item.question_type, row['correct_answer'], item.options)
        if answer is None:
            continue
        # Prefer an exact label match and a key from the same document.
        rank = (exact, item.source_id == source_id)
        if item.pk not in matches or rank > matches[item.pk][0]:
            matches[item.pk] = rank, item, answer, row, key
        elif rank == matches[item.pk][0] and answer != matches[item.pk][2]:
            matches[item.pk] = rank, item, None, None, None

    changed = set()
    for _, item, answer, row, key in matches.values():
        if answer is None:
            continue
        if (item.has_official_answer and item.correct_answer == answer
                and (not row['explanation'] or row['explanation'] == item.explanation)
                and (not row['rubric'] or row['rubric'] == item.rubric)):
            continue
        changed.add(key)
        if (not item.has_official_answer or item.correct_answer != answer
                or (row['rubric'] and row['rubric'] != item.rubric)):
            item.invalidate_grades()
        item.correct_answer = answer
        item.has_official_answer = True
        item.explanation = row['explanation'] or item.explanation
        item.rubric = row['rubric'] or item.rubric
        item.save(update_fields=['correct_answer', 'has_official_answer', 'explanation', 'rubric', 'updated_at'])
    return changed


def _finish(active, entries, failed_units, *, interrupted=False):
    with transaction.atomic():
        bank = active.select_for_update().first()
        if bank is None:
            return None
        versions = dict(ProjectSource.objects.select_for_update().filter(
            pk__in={source.pk for source, _, _ in entries}, project_id=bank.project_id, user_id=bank.user_id,
            status=ProjectSource.Status.READY).values_list('pk', 'updated_at'))
        valid = [(source.pk, row, key) for source, row, key in entries if versions.get(source.pk) == source.updated_at]
        if len(valid) != len(entries):
            interrupted = True
        pending = {key: value['request_id'] for key, value in bank.checkpoints.items() if isinstance(value, dict)}
        if valid and not interrupted and not failed_units:
            try:
                with transaction.atomic():
                    changed = _backfill(bank, valid)
                    calls = [reserve_ai_call(bank.user, request_id=pending[key]) for key in changed & pending.keys()]
                    _settle(calls)
            except (PermissionDenied, *AI_OUTPUT_ERRORS):
                interrupted = True
            else:
                bank.platform_calls += sum(not r.unlimited for r in calls)
                for key in pending:
                    bank.checkpoints[key] = bank.checkpoints[key]['answers']
        if pending:
            bank.user.ai_reservations.filter(request_id__in=pending.values(), status='pending').update(
                status='released', updated_at=timezone.now())
        bank.question_count = bank.items.count()
        messages = []
        if not bank.question_count:
            messages.append('未识别到题目，请检查题目来源后重试。')
        if failed_units:
            messages.append(f'有 {failed_units} 个处理单元未完成，请检查资料或 AI 额度后重试。')
        if interrupted:
            messages.append('识别任务中断，可重试。')
        bank.status = (Status.FAILED if not bank.question_count
                       else Status.PARTIAL if failed_units or interrupted else Status.READY)
        bank.error_message = ''.join(messages)
        bank.save(update_fields=['question_count', 'status', 'error_message', 'platform_calls', 'checkpoints', 'updated_at'])
    return bank


def digitize_project_question_bank(bank_id):
    with transaction.atomic():
        bank = ProjectQuestionBank.objects.select_for_update().filter(pk=bank_id, status=Status.PENDING).first()
        if bank is None:
            return None
        bank.status = Status.PROCESSING
        bank.processed_units = bank.total_units = 0
        bank.error_message = ''
        trace_id = uuid4().hex
        bank.metadata = {**bank.metadata, 'digitization_trace_id': trace_id}
        bank.save(update_fields=['status', 'processed_units', 'total_units', 'error_message', 'metadata', 'updated_at'])

    active = ProjectQuestionBank.objects.filter(
        pk=bank_id, status=Status.PROCESSING, metadata__digitization_trace_id=trace_id,
    )
    entries, failed_units = [], 0
    try:
        if not bank.user.is_active or not is_personal_space(bank.user) or bank.project.user_id != bank.user_id:
            return _finish(active, entries, failed_units, interrupted=True)
        sources = ready_sources(bank)
        units = []
        for source_id in dict.fromkeys([*bank.source_ids, *bank.answer_source_ids]):
            source = sources.get(source_id)
            source_units = list(_source_units(source)) if source else []
            units.extend(source_units)
            failed_units += int(not source_units)
        if not active.update(total_units=len(units) + failed_units, processed_units=failed_units,
                             updated_at=timezone.now()):
            return None
        pending = list(bank.items.all())
        known = {_question_key(item): item.pk for item in pending}
        next_order = max((item.order_index for item in pending), default=-1) + 1
        for index, unit in enumerate(units, 1):
            if not active.exists():
                return None
            try:
                png = _page_image(unit.source, unit.page) if unit.page is not None else None
                digest = hashlib.sha256(str((unit.source.pk, unit.page, [
                    (chunk.pk, text) for chunk, text in unit.excerpts])).encode())
                digest.update(png or b'')
                key = digest.hexdigest()
                if key in bank.checkpoints:
                    checkpoint = bank.checkpoints[key]
                    answers = checkpoint['answers'] if isinstance(checkpoint, dict) else checkpoint
                    active.update(processed_units=F('processed_units') + 1, updated_at=timezone.now())
                else:
                    with _grading() as reservations:
                        result = _extract(bank, unit, png, reservations)
                        next_order = _persist_unit(active, unit, result, png, known, next_order, key, reservations)
                        if next_order is None:
                            for reservation in reservations:
                                release_ai_call(reservation)
                            return None
                        answers = result['answer_entries']
                entries.extend((unit.source, row, key) for row in answers)
            except (PermissionDenied, ValueError, OSError, PdfiumError, Image.DecompressionBombError, *AI_OUTPUT_ERRORS) as exc:
                logger.warning('Question bank %s trace %s unit %s failed (%s)', bank_id, trace_id, index, type(exc).__name__)
                failed_units += 1
                active.update(processed_units=F('processed_units') + 1, updated_at=timezone.now())
    except SoftTimeLimitExceeded:
        return _finish(active, entries, failed_units, interrupted=True)
    except Exception:
        _finish(active, entries, failed_units, interrupted=True)
        raise
    return _finish(active, entries, failed_units)


def question_bank_can_retry(bank):
    return bank.status in (Status.PARTIAL, Status.FAILED) or (
        bank.status in (Status.PENDING, Status.PROCESSING)
        and bank.updated_at <= timezone.now() - timedelta(seconds=QBANK_TASK_TIME_LIMIT)
    )


def dispatch_question_bank_digitization(bank, *, sync=False):
    def dispatch():
        from ai_assistant.tasks import digitize_project_question_bank_task

        if sync or settings.CELERY_TASK_ALWAYS_EAGER:
            digitize_project_question_bank(bank.pk)
            return
        try:
            digitize_project_question_bank_task.apply_async(args=(str(bank.pk),), retry=False)
        except OperationalError:
            logger.warning('Workbench question bank queue unavailable for bank %s', bank.pk)
            if not settings.IS_PROD:
                digitize_project_question_bank(bank.pk)
            else:
                ProjectQuestionBank.objects.filter(pk=bank.pk, status=Status.PENDING).update(
                    status=Status.FAILED, error_message='识别队列暂不可用，请稍后重试。', updated_at=timezone.now(),
                )

    transaction.on_commit(dispatch, using=bank._state.db)
