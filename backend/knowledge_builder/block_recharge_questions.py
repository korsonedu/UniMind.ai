"""Prepare brief, single-choice reviews for already-learned graph blocks."""

import logging
from collections import Counter, defaultdict
from time import monotonic
from uuid import UUID

from django.utils.translation import get_language
from rest_framework.exceptions import PermissionDenied, ValidationError

from ai_assistant.models import ProjectLearningEvent
from ai_assistant.services.facts.learning_tasks import task_prompt_hash, task_result_snapshot
from ai_assistant.services.ulr_structured import StructuredProviderFailure
from ai_engine import config
from quizzes.models import ExamQuestionResult
from users.feature_access import has_learning_feature

from . import micro_lesson_service, prompts
from .exceptions import AIResponseError
from .intake import _normalize_question
from .models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild, LearningBlock

logger = logging.getLogger(__name__)
_OPERATION = 'knowledge_builder_block_recharge'
_GENERATION_SECONDS = 15


def _question(block, prompt, choices, correct_index, explanation):
    choices = [choice.strip() for choice in choices]
    if not prompt.strip() or not all(choices) or len(set(choices)) != len(choices) or not 0 <= correct_index < len(choices):
        return None
    return {
        'block_id': block.pk, 'block_title': block.short_title, 'prompt': prompt.strip(),
        'choices': choices, 'correct_index': correct_index, 'explanation': explanation.strip(),
    }


def _stored_question(block, raw):
    normalized = _normalize_question(raw)
    if not normalized:
        return None
    options = normalized['options']
    correct_index = [option['key'] for option in options].index(normalized['correct_answer'])
    return _question(block, normalized['stem'], [option['label'] for option in options],
                     correct_index, normalized['explanation'])


def _quick_checks(build, user, blocks):
    lessons = AtomMicroLesson.objects.filter(
        build=build, atom__build=build, status=AtomMicroLesson.Status.READY,
        atom__block_assignment__step__block_id__in=blocks,
    ).select_related('atom', 'atom__block_assignment__step').order_by(
        'atom__block_assignment__membership_type',
        'atom__block_assignment__step__step_index',
        'atom__block_assignment__position', 'pk',
    )
    questions = {}
    for lesson in lessons:
        block_id = lesson.atom.block_assignment.step.block_id
        if block_id in questions:
            continue
        # Use the checked version of any cached text grounded in source alignments.
        if lesson.citations:
            lesson, _ = micro_lesson_service.get_or_generate_micro_lesson(
                build, lesson.atom, style=lesson.style, learner_level=lesson.learner_level, user=user,
            )
        if lesson is None or lesson.status != AtomMicroLesson.Status.READY:
            continue
        raw = lesson.quick_check
        if not isinstance(raw, dict):
            continue
        question = _stored_question(blocks[block_id], {**raw, 'correct_answer': raw.get('answer')})
        if question:
            questions[block_id] = question
    return questions


def _wrong_questions(build, user, blocks):
    assessments = ProjectLearningEvent.objects.filter(
        project__user=user, kind='block_assessment', content__build_id=str(build.pk),
        content__block_id__in=blocks,
    ).values_list('project_id', 'content')
    if not assessments or not has_learning_feature(user, 'quiz.exam'):
        return {}
    task_blocks = {
        UUID(item['task_id']): (project_id, content['block_id'])
        for project_id, content in assessments for item in content['items']
        if item['q_type'] == 'objective'
    }
    results = ExamQuestionResult.objects.filter(
        exam__user=user, exam__learning_task__pk__in=task_blocks, status='graded', is_correct=False,
    ).select_related('exam__learning_task__project__user', 'question__knowledge_point').order_by('-pk')
    counts = defaultdict(Counter)
    candidates = {}
    for result in results.iterator():
        task = result.exam.learning_task
        project_id, block_id = task_blocks[task.pk]
        if task.project_id != project_id:
            continue
        try:
            snapshot = task_result_snapshot(task, result)
        except (PermissionDenied, ValidationError):
            continue
        if snapshot['q_type'] != 'objective':
            continue
        question = _stored_question(blocks[block_id], {
            **snapshot, 'stem': snapshot['text'], 'explanation': snapshot['ai_answer'],
        })
        if not question or len(question['prompt']) > 160 or any(len(choice) > 100 for choice in question['choices']):
            continue
        prompt_hash = task_prompt_hash(snapshot)
        counts[block_id][prompt_hash] += 1
        candidates.setdefault((block_id, prompt_hash), question)
    return {block_id: candidates[block_id, count.most_common(1)[0][0]] for block_id, count in counts.items()}


def _generate_questions(build, blocks):
    if not config.model_provider_configured(_OPERATION):
        return {}
    atoms = defaultdict(list)
    assignments = BlockStepAtom.objects.filter(
        step__block_id__in=blocks, atom__build=build, membership_type='core',
    ).order_by('step__step_index', 'position', 'pk').values_list(
        'step__block_id', 'atom__name', 'atom__goal_statement',
    )
    for block_id, name, goal in assignments:
        if len(atoms[block_id]) < 2:
            atoms[block_id].append({'name': name, 'goal': goal[:300]})
    context = {
        'subject': build.subject, 'language': 'English' if get_language() == 'en' else '简体中文',
        'blocks': [
            {'block_id': block.pk, 'title': block.short_title, 'summary': block.narrative_summary[:600],
             'core_question': block.core_question[:300], 'atoms': atoms[block.pk]}
            for block in blocks.values()
        ],
    }
    try:
        response = prompts.ask('block_recharge', context, operation=_OPERATION, max_attempts=1,
                               deadline=monotonic() + _GENERATION_SECONDS)
    except (AIResponseError, StructuredProviderFailure) as exc:
        logger.info('Block recharge generation unavailable: build=%s request_id=%s category=%s',
                    build.pk, getattr(exc, 'request_id', None), getattr(exc, 'error_category', type(exc).__name__))
        return {}
    questions = {}
    for raw in response['questions']:
        block_id = raw['block_id']
        if block_id not in blocks or block_id in questions:
            continue
        question = _question(blocks[block_id], raw['prompt'], raw['choices'], raw['correct_index'], raw['explanation'])
        if question and len(raw['choice_feedback']) == len(raw['choices']):
            questions[block_id] = {**question, 'choice_feedback': [hint.strip() for hint in raw['choice_feedback']]}
    return questions


def prepare_recharge_questions(build: KnowledgeTreeBuild, user, blocks: list[LearningBlock]) -> dict:
    """Return cached checks where possible and use one fast request for the rest."""
    requested = {block.pk: block for block in blocks}
    if not requested:
        return {'questions': []}
    questions = _quick_checks(build, user, requested)
    missing = {block_id: block for block_id, block in requested.items() if block_id not in questions}
    if missing:
        questions.update(_wrong_questions(build, user, missing))
    missing = {block_id: block for block_id, block in missing.items() if block_id not in questions}
    if missing:
        questions.update(_generate_questions(build, missing))
    response = {'questions': [questions[block_id] for block_id in requested if block_id in questions]}
    unavailable = [block_id for block_id in missing if block_id not in questions]
    if unavailable:
        response['unavailable_block_ids'] = unavailable
    return response
