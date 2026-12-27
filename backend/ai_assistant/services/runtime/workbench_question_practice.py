"""Grade workbench questions and persist practice and mock exam results."""

from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID
import json
import re
import unicodedata

from django.db import transaction
from django.utils import timezone
from jsonschema import Draft202012Validator
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from ai_assistant.workbench_receipts import complete
from ai_assistant.models import (
    ProjectQuestionBank, ProjectQuestionExamAttempt, ProjectQuestionItem, ProjectQuestionProgress,
)
from ai_engine.service import AICallError, AIEngine
from users.learning import confirm_ai_call, release_ai_call, reserve_ai_call

from .generation_gateway import DshUnavailable
from .ulr_structured import InvalidStructuredOutput, StructuredProviderFailure
from .workbench_grounding import workbench_prompt

QuestionType = ProjectQuestionItem.Type
AI_OUTPUT_ERRORS = (AICallError, DshUnavailable, InvalidStructuredOutput, StructuredProviderFailure)
_TRUE_FALSE = {
    'T': 'T', 'TRUE': 'T', '正确': 'T', '对': 'T', '√': 'T',
    'F': 'F', 'FALSE': 'F', '错误': 'F', '错': 'F', '×': 'F',
}
_GRADE_SCHEMA = {
    'type': 'object',
    'properties': {
        'score': {'type': 'number', 'minimum': 0, 'maximum': 1},
        'feedback': {'type': 'string', 'pattern': r'\S', 'maxLength': 1500},
    },
    'required': ['score', 'feedback'],
    'additionalProperties': False,
}
_GRADE_VALIDATOR = Draft202012Validator(_GRADE_SCHEMA)


def option_key(value):
    return unicodedata.normalize('NFKC', value).strip().upper()


def normalize_question_answer(kind, answer):
    """Return the stored answer shape, or None when the input has no valid answer."""
    if kind == QuestionType.SINGLE_CHOICE:
        key = option_key(answer) if isinstance(answer, str) else ''
        return key if re.fullmatch('[A-Z]', key) else None
    if kind == QuestionType.MULTIPLE_CHOICE:
        if isinstance(answer, str):
            answer = list(re.sub(r'[\s,，、;；]+', '', option_key(answer)))
        if isinstance(answer, list) and answer and all(isinstance(value, str) for value in answer):
            keys = {option_key(value) for value in answer}
            if all(re.fullmatch('[A-Z]', key) for key in keys):
                return sorted(keys)
        return None
    if kind == QuestionType.TRUE_FALSE:
        return _TRUE_FALSE.get(option_key(answer)) if isinstance(answer, str) else None
    if kind == QuestionType.FILL_BLANK:
        if isinstance(answer, str):
            answer = [answer]
        if isinstance(answer, list) and answer and all(isinstance(value, str) for value in answer):
            values = [value.strip() for value in answer]
            return values if any(values) else None
        return None
    return (answer.strip() or None) if isinstance(answer, str) else None


def normalize_reference_answer(kind, answer, options):
    normalized = normalize_question_answer(kind, answer)
    if kind == QuestionType.FILL_BLANK and normalized and not all(normalized):
        return None
    if kind in (QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE) and normalized and options:
        if not set(normalized).issubset(option['key'] for option in options):
            return None
    return normalized


def _normalized_text(value):
    value = unicodedata.normalize('NFKC', value).casefold()
    return ''.join(value.split()).rstrip('.!?。')


def _keyword_grade(item, answer):
    normalized = _normalized_text(answer)
    if item.rubric:
        matched = []
        for point in item.rubric:
            keywords = map(_normalized_text, point['keywords'])
            if any(key and key in normalized for key in keywords):
                matched.append(point['criterion'])
        feedback = f'按评分要点关键词匹配，命中 {len(matched)}/{len(item.rubric)} 项。'
        if matched:
            feedback += ' 命中要点：' + '；'.join(matched)
        return len(matched) / len(item.rubric), feedback, 'keyword'
    reference = _normalized_text(item.correct_answer or '')
    matched = bool(reference) and reference == normalized
    return float(matched), '按参考答案文本匹配。', 'keyword'


def qbank_ai_output(user, *, validator, reservations=None, **kwargs):
    reservation = reserve_ai_call(user)
    try:
        result = AIEngine.structured_output(**kwargs, schema=validator.schema, raise_on_error=True,
                                            request_id=str(reservation.request_id))
        # Legacy structured output can return unvalidated data.
        error = next(validator.iter_errors(result), None)
        if error is not None:
            raise InvalidStructuredOutput(f'题库结构化输出未通过 {error.validator} 校验。')
        json.dumps(result, allow_nan=False)
        if reservations is None:
            confirm_ai_call(reservation)
        else:
            reservations.append(reservation)
    except Exception:
        release_ai_call(reservation)
        raise
    return result


def _grade_subjective(user, item, answer, reservations):
    if answer:
        try:
            result = qbank_ai_output(
                user, reservations=reservations, validator=_GRADE_VALIDATOR, tool_name='submit_qbank_grade',
                operation='quizzes.grade.workbench_qbank', temperature=0, max_tokens=1000,
                messages=[
                    {'role': 'system', 'content': workbench_prompt('qbank_grade_subjective.txt')},
                    {'role': 'user', 'content': json.dumps({
                        'material_stem': item.material_stem, 'prompt': item.prompt, 'answer': answer,
                        'reference_answer': item.correct_answer, 'rubric': item.rubric,
                        'source_excerpt': item.source_quote,
                    }, ensure_ascii=False)},
                ],
            )
            return float(result['score']), result['feedback'], 'ai_rubric'
        except (PermissionDenied, ValueError, *AI_OUTPUT_ERRORS):
            pass
    return _keyword_grade(item, answer or '')


def _can_auto_grade(item):
    return item.has_official_answer or (item.question_type == QuestionType.SUBJECTIVE and bool(item.rubric))


def _evaluate(user, item, answer, reservations, self_correct=None):
    kind = item.question_type
    expected = item.correct_answer
    normalized = normalize_question_answer(kind, answer)
    method, feedback = 'answer_key', ''
    if not item.has_official_answer and self_correct is not None:
        score, method = float(self_correct), 'self_check'
    elif kind == QuestionType.SUBJECTIVE and _can_auto_grade(item):
        score, feedback, method = _grade_subjective(user, item, normalized, reservations)
    elif not item.has_official_answer:
        score, method = None, 'ungraded'
        feedback = '该题原卷未附标准答案，可核对解析或手动标记对错。'
    elif kind == QuestionType.FILL_BLANK:
        answers = normalized or []
        hits = sum(
            i < len(answers) and bool(text := _normalized_text(value)) and _normalized_text(answers[i]) == text
            for i, value in enumerate(expected)
        )
        score = hits / len(expected)
        feedback = f'答对 {hits}/{len(expected)} 个空。'
    else:
        score = float(normalized is not None and normalized == expected)
        if kind == QuestionType.MULTIPLE_CHOICE and not score:
            feedback = '多选题须选全正确选项，且不能错选。'
    return {
        'item_id': str(item.pk), 'is_correct': None if score is None else score == 1.0,
        'score': score, 'max_score': 0.0 if score is None else 1.0,
        'grading_method': method, 'feedback': feedback, 'correct_answer': expected,
    }


def _record_progress(user, item, answer, result):
    progress, _ = ProjectQuestionProgress.objects.get_or_create(user=user, bank_id=item.bank_id, item=item)
    supplement = (result['grading_method'] == 'self_check' and progress.last_grading_method == 'ungraded'
                  and progress.last_answer == answer)
    progress.last_answer = answer
    progress.is_correct = result['is_correct']
    progress.last_score = result['score']
    progress.last_feedback = result['feedback']
    progress.last_grading_method = result['grading_method']
    progress.attempt_count += int(not supplement)
    progress.wrong_count += int(result['is_correct'] is False)
    progress.last_answered_at = timezone.now()
    progress.save()
    return progress, supplement


def _lock_bank_for_grades(user, original, items, *, whole_bank=False):
    # All practice mutations and digitization writes acquire the bank row first.
    bank = ProjectQuestionBank.objects.select_for_update().filter(pk=original.pk, user=user).first()
    if bank is None:
        raise NotFound()
    if bank.metadata.get('progress_version') != original.metadata.get('progress_version'):
        raise ValidationError('题库进度已重置，请重新作答。')
    expected = {item.pk: item.updated_at for item in items}
    current = bank.items.all() if whole_bank else bank.items.filter(pk__in=expected)
    if dict(current.values_list('pk', 'updated_at')) != expected:
        raise ValidationError('题目已更新，请刷新后重新提交。')
    return bank


@contextmanager
def _grading():
    reservations = []
    try:
        yield reservations
    except Exception:
        for reservation in reservations:
            release_ai_call(reservation)
        raise


def _settle(reservations):
    for reservation in reservations:
        confirmed = confirm_ai_call(reservation)
        if confirmed.status != 'succeeded' or confirmed.attempt_id != reservation.attempt_id:
            raise DshUnavailable('批改额度预留已失效，请重试。')


def grade_question_item(user, item, answer, self_correct=None, *, bank, receipt=None):
    from ai_assistant.serializers_workbench_qbank import ProjectQuestionProgressSerializer

    with _grading() as reservations:
        result = _evaluate(user, item, answer, reservations, self_correct)
        with transaction.atomic():
            _lock_bank_for_grades(user, bank, [item])
            progress, supplement = _record_progress(user, item, answer, result)
            data = {**result, 'explanation': item.explanation, 'progress': ProjectQuestionProgressSerializer(progress).data}
            from core.analytics import record_personal_practice
            record_personal_practice(user, [{**result, 'answer': answer}], paper=False, supplement=supplement)
            complete(receipt, data)
            _settle(reservations)
        return data


def _reuse_paper(bank, paper, answers, receipt):
    prior = bank.exam_attempts.filter(paper=paper).first()
    if prior:
        if {UUID(row['item_id']): row['answer'] for row in prior.results} != answers:
            raise ValidationError('本场考试已提交其他答案，请保留草稿并查看原成绩。')
        complete(receipt, {'id': str(prior.pk)})
    return prior


def submit_question_bank_exam(user, bank, answers, duration_seconds, *, receipt=None, paper_id=None):
    paper = None
    if paper_id:
        paper = bank.papers.filter(pk=paper_id).first()
        if not paper:
            raise NotFound()
        if prior := _reuse_paper(bank, paper, answers, receipt):
            return prior
        items = [SimpleNamespace(**row, pk=UUID(row['id'])) for row in paper.items]
    else:
        items = list(bank.items.all())
    by_id = {item.pk: item for item in items}
    if answers.keys() - by_id.keys():
        raise ValidationError({'answers': '含有不属于该题库的题目。'})
    submitted = [item for item in items if item.pk in answers]
    with _grading() as reservations:
        results = [{**_evaluate(user, item, answers[item.pk], reservations), 'answer': answers[item.pk]} for item in submitted]
        with transaction.atomic():
            if paper:
                bank = ProjectQuestionBank.objects.select_for_update().get(pk=bank.pk, user=user)
                if not bank.papers.filter(pk=paper.pk).exists():
                    raise ValidationError('试卷已重置，请重新开考。')
                if prior := _reuse_paper(bank, paper, answers, receipt):
                    for reservation in reservations:
                        release_ai_call(reservation)
                    return prior
                current = bank.items.filter(updated_at__lte=paper.created_at).in_bulk()
            else:
                bank = _lock_bank_for_grades(user, bank, items, whole_bank=True)
                current = by_id
            for item, result in zip(submitted, results):
                if item.pk in current:
                    _record_progress(user, current[item.pk], answers[item.pk], result)
            attempt = ProjectQuestionExamAttempt.objects.create(
                bank=bank, user=user, paper=paper, duration_seconds=duration_seconds,
                platform_calls=sum(not r.unlimited for r in reservations),
                score=round(sum(row['score'] or 0 for row in results), 10),
                max_score=sum(_can_auto_grade(item) for item in items),
                correct_count=sum(row['is_correct'] is True for row in results),
                answered_count=len(results), total_count=len(items), results=results,
            )
            complete(receipt, {'id': str(attempt.pk)})
            _settle(reservations)
        return attempt


_EXPORT_FIELDS = (
    'number_label', 'section_title', 'question_type', 'material_stem', 'prompt', 'options',
    'correct_answer', 'has_official_answer', 'explanation', 'rubric', 'source_locator', 'source_page',
)


def export_question_bank(bank, fmt='json'):
    questions = list(bank.items.values(*_EXPORT_FIELDS))
    if fmt == 'json':
        return {
            'schema_version': bank.schema_version, 'title': bank.title, 'exported_at': timezone.now().isoformat(),
            'question_count': len(questions), 'questions': questions,
        }
    if fmt != 'markdown':
        raise ValueError(f'Unsupported question bank export format: {fmt}')
    lines = [f'# {bank.title}', '']
    section = None
    for index, item in enumerate(questions, 1):
        if item['section_title'] != section:
            section = item['section_title']
            if section:
                lines += [f'## {section}', '']
        lines += [f"### {item['number_label'] or index}", '']
        if item['material_stem']:
            lines += [item['material_stem'], '']
        lines += [item['prompt'], '']
        if item['options']:
            lines += [f"- {option['key']}. {option['text']}" for option in item['options']] + ['']
        answer = item['correct_answer']
        if isinstance(answer, list):
            answer = '、'.join(answer)
        lines += [f"答案：{answer or '原卷未附标准答案'}", '']
        if item['explanation']:
            lines += [f"解析：{item['explanation']}", '']
    return '\n'.join(lines)
