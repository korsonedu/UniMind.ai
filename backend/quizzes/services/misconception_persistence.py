"""Cache per-choice diagnoses and attach diagnoses to graded attempts."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.db.models import QuerySet

from quizzes.models import (
    ExamQuestionResult,
    KnowledgePoint,
    Question,
    QuestionDistractorDiagnosis,
    UserQuestionStatus,
)
from quizzes.services.misconception_diagnosis import (
    build_static_catalog_prefix,
    load_active_catalog,
    normalize_diagnosis_answer,
    normalize_diagnosis_options,
)
from quizzes.services.practice_results import question_snapshot


_DIAGNOSIS_FIELDS = (
    'misconception_code', 'misconception_name', 'subject', 'topic', 'ranked_codes',
    'error_derivation', 'error_operation', 'alternative_hypothesis', 'distinguishing_probe',
    'catalog_match', 'confidence', 'evidence_level', 'model_used',
)
_DIAGNOSIS_KEY = 'misconception_diagnosis'
_RESULT_SUBJECT_KEY = 'misconception_subject'
_SNAPSHOT_DIAGNOSIS_FIELDS = ('q_type', 'text', 'options', 'correct_answer', 'kp_id', 'kp_name')


def question_subject(question):
    point = question.knowledge_point
    return (point.subject or '').strip() if point else ''


def _question_topic(question):
    point = question.knowledge_point
    return point.name if point else ''


def _objective_choices(question):
    if question.q_type != 'objective':
        return {}, ''
    options = normalize_diagnosis_options(question.options)
    correct_key = normalize_diagnosis_answer(question.correct_answer, options)
    return (options, correct_key) if options.get(correct_key) else ({}, '')


def normalize_distractor_option(question, option_key):
    options, correct_key = _objective_choices(question)
    normalized_key = normalize_diagnosis_answer(option_key, options)
    return normalized_key if normalized_key != correct_key and options.get(normalized_key) else ''


def distractor_question_fingerprint(question):
    """Identify the current question content on which a cache row depends."""
    options, correct_key = _objective_choices(question)
    content = [question.q_type, question.text, options, correct_key, question_subject(question), _question_topic(question)]
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return sha256(encoded).hexdigest()


def read_current_distractor_diagnosis(row, question, prefix):
    if (
        row is None
        or row.catalog_fingerprint != prefix.catalog_sha256
        or row.question_fingerprint != distractor_question_fingerprint(question)
        or any(code not in prefix.entries_by_code for code in row.ranked_codes)
    ):
        return None
    if row.catalog_match:
        top = prefix.entries_by_code.get(row.misconception_code)
        if (
            top is None or not row.ranked_codes or row.ranked_codes[0] != row.misconception_code
            or (row.misconception_name, row.subject, row.topic) != (top.name, top.subject, top.topic)
        ):
            return None
    return {field: getattr(row, field) for field in _DIAGNOSIS_FIELDS} | {
        'catalog_fingerprint': row.catalog_fingerprint,
    }


def _cache_key(question, option_key, prefix):
    return {
        'question_id': question.pk,
        'option_key': option_key,
        'catalog_fingerprint': prefix.catalog_sha256,
    }


def _read_cached_distractor(question, cache_key, prefix):
    row = QuestionDistractorDiagnosis.objects.filter(**cache_key).first()
    return read_current_distractor_diagnosis(row, question, prefix)


def get_cached_distractor_diagnosis(question, option_key, *, prefix=None):
    """Read a current objective diagnosis without invoking the model."""
    normalized_key = normalize_distractor_option(question, option_key)
    if not question.pk or not normalized_key:
        return None
    if prefix is None:
        prefix = build_static_catalog_prefix(question_subject(question))
    return _read_cached_distractor(question, _cache_key(question, normalized_key, prefix), prefix)


def _compute_distractor(question, option_key, *, prefix, llm_call, force_refresh=False):
    from quizzes.services.misconception_diagnosis import diagnose_single_error

    cache_key = _cache_key(question, option_key, prefix)
    if not force_refresh:
        cached = _read_cached_distractor(question, cache_key, prefix)
        if cached is not None:
            return cached, False

    fingerprint = distractor_question_fingerprint(question)
    options, correct_key = _objective_choices(question)
    diagnosis = diagnose_single_error(
        question=question.text, subject=question_subject(question), topic=_question_topic(question),
        q_type='objective', options=options, correct_answer=correct_key, student_answer=option_key,
        prefix=prefix, llm_call=llm_call,
    )
    payload = {field: diagnosis[field] for field in _DIAGNOSIS_FIELDS}
    payload['ranked_codes'] = diagnosis['ranked_codes'][:10]
    with transaction.atomic():
        current = Question.objects.select_related('knowledge_point').select_for_update(of=('self',)).filter(
            pk=question.pk,
        ).first()
        if current is not None and distractor_question_fingerprint(current) == fingerprint:
            if not force_refresh:
                cached = _read_cached_distractor(current, cache_key, prefix)
                if cached is not None:
                    return cached, True
            QuestionDistractorDiagnosis.objects.update_or_create(
                **cache_key, defaults=payload | {'question_fingerprint': fingerprint},
            )
    return payload | {'catalog_fingerprint': prefix.catalog_sha256}, True


def get_or_compute_distractor_diagnosis(question, option_key, *, llm_call=None, force_refresh=False):
    normalized_key = normalize_distractor_option(question, option_key)
    if not question.pk or not normalized_key:
        raise ValueError('Expected an incorrect option of a saved objective question')
    diagnosis, _ = _compute_distractor(
        question, normalized_key, prefix=build_static_catalog_prefix(question_subject(question)),
        llm_call=llm_call, force_refresh=force_refresh,
    )
    return diagnosis


def _snapshot_matches_question(snapshot, question):
    current = question_snapshot(question)
    return all(field not in snapshot or snapshot[field] == current[field] for field in _SNAPSHOT_DIAGNOSIS_FIELDS)


def get_result_distractor_option(result, question):
    """Resolve a selected option only when the saved result can share the current cache."""
    subject = (result.error_metadata or {}).get(_RESULT_SUBJECT_KEY)
    if subject is not None and subject != question_subject(question):
        return ''
    if question.pk and _snapshot_matches_question(result.question_snapshot or {}, question):
        return normalize_distractor_option(question, result.user_answer)
    return ''


def get_cached_exam_result_distractor_diagnosis(result, question):
    option_key = get_result_distractor_option(result, question)
    return get_cached_distractor_diagnosis(question, option_key) if option_key else None


def sync_status_misconception_diagnosis(result, diagnosis):
    """Mirror the latest wrong attempt while the caller holds the learner row lock."""
    if result.question_id is None:
        return
    user_id = result.exam.user_id
    latest_id = ExamQuestionResult.objects.filter(
        exam__user_id=user_id, question_id=result.question_id, status='graded', is_correct=False,
    ).order_by('-exam__created_at', '-pk').values_list('pk', flat=True).first()
    if result.pk != latest_id:
        return

    status_key = {'user_id': user_id, 'question_id': result.question_id}
    statuses = UserQuestionStatus.objects.select_for_update()
    status = statuses.filter(**status_key).first()
    if status is None:
        if diagnosis is None:
            return
        status, _ = statuses.get_or_create(**status_key)
    metadata = dict(status.error_metadata or {})
    if diagnosis is None:
        metadata.pop(_DIAGNOSIS_KEY, None)
    else:
        metadata[_DIAGNOSIS_KEY] = diagnosis
    if metadata != status.error_metadata:
        status.error_metadata = metadata
        status.save(update_fields=['error_metadata'])


def _diagnose_result(result, llm_call):
    from quizzes.services.misconception_diagnosis import diagnose_single_error

    question = result.question
    snapshot = result.question_snapshot or {}
    if question is None and not snapshot.get('text'):
        return None
    if question is not None:
        option_key = get_result_distractor_option(result, question)
        if option_key:
            return get_or_compute_distractor_diagnosis(question, option_key, llm_call=llm_call)

    current = question_snapshot(question) if question is not None else {}
    source = current | snapshot
    subject = (result.error_metadata or {}).get(_RESULT_SUBJECT_KEY)
    if subject is None:
        point_id = source.get('kp_id')
        if question is not None and question.knowledge_point_id == point_id:
            subject = question_subject(question)
        elif point_id is not None:
            subject = KnowledgePoint.objects.filter(pk=point_id).values_list('subject', flat=True).first() or ''
        else:
            subject = ''
    inputs = {
        'q_type': source['q_type'], 'question': source['text'], 'correct_answer': source['correct_answer'],
        'subject': subject, 'topic': source.get('kp_name', ''),
    }
    if inputs['q_type'] == 'objective':
        # Personal and edited questions can be diagnosed once for this attempt.
        frozen_question = Question(q_type='objective', options=source.get('options'), correct_answer=source['correct_answer'])
        option_key = normalize_distractor_option(frozen_question, result.user_answer)
        if not option_key:
            return None
        options, correct_key = _objective_choices(frozen_question)
        return diagnose_single_error(
            **(inputs | {'options': options, 'correct_answer': correct_key}),
            student_answer=option_key, llm_call=llm_call,
        )
    return diagnose_single_error(
        **inputs, student_answer=result.user_answer, student_work=result.user_answer,
        feedback=result.feedback, analysis=result.analysis, llm_call=llm_call,
    )


def diagnose_exam_result_and_persist(exam_result_id, *, llm_call=None):
    """Diagnose outside the transaction, then merge both metadata records atomically."""
    results = ExamQuestionResult.objects.filter(pk=exam_result_id, status='graded', is_correct=False)
    result = results.select_related('exam', 'question__knowledge_point').first()
    if result is None:
        return None
    diagnosis = (result.error_metadata or {}).get(_DIAGNOSIS_KEY)
    if diagnosis is None:
        diagnosis = _diagnose_result(result, llm_call)
    if diagnosis is None:
        return None

    with transaction.atomic():
        user = get_user_model().objects.select_for_update().filter(pk=result.exam.user_id).first()
        if user is None:
            return None
        locked = results.select_related('exam').select_for_update(of=('self',)).first()
        if locked is None:
            return None
        metadata = locked.error_metadata or {}
        if metadata.get(_DIAGNOSIS_KEY) is not None:
            diagnosis = metadata[_DIAGNOSIS_KEY]
        else:
            locked.error_metadata = metadata | {_DIAGNOSIS_KEY: diagnosis}
            locked.save(update_fields=['error_metadata'])
        sync_status_misconception_diagnosis(locked, diagnosis)
    return diagnosis


def batch_precompute_distractor_diagnoses(queryset_or_ids, *, llm_call=None):
    """Complete the first miss in each scope before submitting its other distractors."""
    ids = queryset_or_ids.values_list('pk', flat=True) if isinstance(queryset_or_ids, QuerySet) else queryset_or_ids
    questions = Question.objects.filter(pk__in=ids, q_type='objective').select_related('knowledge_point').order_by('pk')
    catalog = load_active_catalog()
    prefixes = {}
    groups = defaultdict(list)
    stats = {'questions': 0, 'cache_hits': 0, 'computed': 0}
    for question in questions:
        options, correct_key = _objective_choices(question)
        distractors = [key for key, text in options.items() if text and key != correct_key]
        if not distractors:
            continue
        subject = question_subject(question)
        if subject not in prefixes:
            prefixes[subject] = build_static_catalog_prefix(subject, catalog=catalog)
        prefix = prefixes[subject]
        groups[prefix.catalog_sha256].extend((question, key, prefix) for key in distractors)
        stats['questions'] += 1

    concurrency = settings.MISCONCEPTION_BATCH_CONCURRENCY
    if connection.vendor == 'sqlite' or llm_call is not None:
        concurrency = 1

    def compute(item):
        question, key, prefix = item
        _, computed = _compute_distractor(question, key, prefix=prefix, llm_call=llm_call)
        return computed

    def compute_in_thread(item):
        try:
            return compute(item)
        finally:
            connections.close_all()

    for group in groups.values():
        pending = iter(group)
        for item in pending:
            if compute(item):
                stats['computed'] += 1
                break
            stats['cache_hits'] += 1
        if concurrency > 1:
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                computed = list(pool.map(compute_in_thread, pending))
        else:
            computed = list(map(compute, pending))
        computed_count = sum(computed)
        stats['computed'] += computed_count
        stats['cache_hits'] += len(computed) - computed_count
    return stats
