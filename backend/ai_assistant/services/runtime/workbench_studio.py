"""Generate source-grounded studio artifacts and grade their private quizzes."""

import json
import logging
import unicodedata

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from jsonschema import Draft202012Validator
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from ai_engine.service import AICallError, AIEngine
from users.learning import confirm_ai_call, release_ai_call, reserve_ai_call

from ai_assistant.models import ProjectStudioArtifact
from ai_assistant.workbench_receipts import complete
from ai_assistant.services.dsh_runtime import DshUnavailable
from .project_learning_tools import obj
from .ulr_structured import InvalidStructuredOutput, StructuredOutputSchemaError, StructuredProviderFailure
from .workbench_grounding import CITATION_MARKER, WorkbenchGrounding, active_sources, extract_workbench_citations, workbench_prompt

logger = logging.getLogger(__name__)
Kind = ProjectStudioArtifact.Kind
Status = ProjectStudioArtifact.Status


def _string(max_length):
    return {'type': 'string', 'minLength': 1, 'maxLength': max_length, 'pattern': r'\S'}


def _array(items, minimum, maximum):
    return {'type': 'array', 'items': items, 'minItems': minimum, 'maxItems': maximum}


def _object(**properties):
    return obj(properties, properties)


_CITE_KEY = {'type': 'string', 'pattern': r'^S[1-9]\d*#C\d+$'}
_CARD = _object(front=_string(500), back=_string(1000), hint=_string(350), cite_key=_CITE_KEY)
_CARD_SCHEMA = _object(cards=_array(_CARD, 10, 16))
_CARD_VALIDATOR = Draft202012Validator(_CARD_SCHEMA)
_GRADING_SCHEMA = _object(
    matched_points={**_array({'type': 'integer', 'minimum': 1}, 0, 5), 'uniqueItems': True},
    feedback=_string(700),
)
_GRADING_VALIDATOR = Draft202012Validator(_GRADING_SCHEMA)


class StudioOutputError(ValueError):
    pass


_OUTPUT_ERRORS = (AICallError, DshUnavailable, StudioOutputError)


def _flashcard_markdown(cards):
    return '\n\n'.join(
        f"## {card['front']}\n\n{card['back']} [{card['cite_key']}]\n\n提示：{card['hint']}" for card in cards
    )


def artifact_note_markdown(artifact):
    if artifact.kind == Kind.FLASHCARDS:
        return _flashcard_markdown(artifact.structured_payload['cards'])
    return artifact.content_markdown


def _generate(grounding, excerpts, focus, request_id):
    context = {
        'custom_focus': focus,
        'sources': {grounding.aliases[source.pk]: source.title for source in grounding.sources.values()},
        'excerpts': {row['marker']: row['content'] for row in excerpts},
    }
    instruction = workbench_prompt('studio_grounding.txt') + '\n\n' + workbench_prompt('studio_flashcards.txt')
    result = AIEngine.structured_output(
        request_id=str(request_id),
        messages=[
            {'role': 'system', 'content': instruction},
            {'role': 'user', 'content': json.dumps(context, ensure_ascii=False)},
        ],
        schema=_CARD_SCHEMA, tool_name='submit_studio_artifact',
        operation='assistant.chat.planner.studio.flashcards', max_tokens=6500,
        temperature=0.25, raise_on_error=True,
    )
    schema_error = next(_CARD_VALIDATOR.iter_errors(result), None)
    if schema_error is not None:
        raise StructuredOutputSchemaError(schema_error)

    payload = {'cards': [
        {**card, 'id': f'fc_{i}', 'mastery': ProjectStudioArtifact.Mastery.UNSEEN}
        for i, card in enumerate(result['cards'], 1)
    ]}
    keys = [card['cite_key'] for card in payload['cards']]

    # Resolve explicit anchors in cards as well as inline Markdown markers.
    cited_content = ''.join(f'[{key}]' for key in keys)
    cited_content += json.dumps(result, ensure_ascii=False)
    citations = extract_workbench_citations(cited_content, grounding.citation_registry)
    if not citations or set(CITATION_MARKER.findall(cited_content)) != {row['cite_key'] for row in citations}:
        raise StudioOutputError('Missing or unknown source citation')
    if not set(keys) <= grounding.citation_registry.keys():
        raise StudioOutputError('Unknown card or question citation')
    return {'content_markdown': '', 'structured_payload': payload, 'citations': citations}


def generate_studio_artifact(project, *, kind, receipt=None, source_ids=None, custom_focus=''):
    if kind != Kind.FLASHCARDS:
        raise ValidationError({'kind': '仅支持生成记忆闪卡。'})
    sources = active_sources(project, source_ids, error_field='source_ids')
    if not sources:
        raise ValidationError({'source_ids': '请至少选择一份已就绪的资料。'})
    grounding = WorkbenchGrounding(project, sources)
    excerpts = grounding.studio_excerpts(custom_focus)

    artifacts = project.studio_artifacts.filter(user_id=project.user_id)
    with transaction.atomic():
        reservation = reserve_ai_call(project.user)
        artifact = ProjectStudioArtifact.objects.create(
            project=project, user_id=project.user_id, kind=kind, title=Kind(kind).label,
            source_ids=[str(source.pk) for source in sources],
        )
    target = artifacts.filter(pk=artifact.pk, status=Status.GENERATING)
    completed = False
    error_message = '生成失败，请重新生成。'
    try:
        try:
            output = _generate(grounding, excerpts, custom_focus, reservation.request_id)
        except (*_OUTPUT_ERRORS, InvalidStructuredOutput, StructuredProviderFailure) as exc:
            logger.warning('Studio generation failed for %s (%s)', artifact.pk, type(exc).__name__)
        else:
            with transaction.atomic():
                from .workbench_grounding import require_workbench_source_versions
                cited = {row['source_id'] for row in output['citations']}
                versions = {str(source.pk): source.updated_at.isoformat() for source in sources if str(source.pk) in cited}
                require_workbench_source_versions(project.user, project.pk, project.pk, versions, lock=True)
                if not target.update(**output, status=Status.READY, updated_at=timezone.now()):
                    raise NotFound()
                _confirm_reservation(reservation)
                complete(receipt, {'id': str(artifact.pk)})
            completed = True
    finally:
        if not completed:
            with transaction.atomic():
                target.update(status=Status.FAILED, error_message=error_message, updated_at=timezone.now())
                release_ai_call(reservation)
    return get_object_or_404(artifacts, pk=artifact.pk)


def _confirm_reservation(reservation):
    confirmed = confirm_ai_call(reservation)
    if confirmed.status != 'succeeded' or confirmed.attempt_id != reservation.attempt_id:
        raise DshUnavailable('AI 额度预留已失效，请重试。')


def _normalize(value):
    return ''.join(char for char in unicodedata.normalize('NFKC', value).casefold() if char.isalnum())


def _fallback_grade(question, answer):
    normalized = _normalize(answer)
    points = [point['criterion'] for point in question['rubric']
              if any(key and key in normalized for key in map(_normalize, point['keywords']))]
    feedback = f'按评分要点关键词匹配，命中 {len(points)}/{len(question["rubric"])} 项。'
    if points:
        feedback += ' 命中要点：' + '；'.join(points)
    return len(points), feedback, 'keyword'


def _grade_subjective(question, answer, citation, request_id):
    result = AIEngine.structured_output(
        request_id=str(request_id),
        messages=[
            {'role': 'system', 'content': workbench_prompt('studio_quiz_grade.txt')},
            {'role': 'user', 'content': json.dumps({
                'question': question['prompt'], 'reference_answer': question['reference_answer'],
                'rubric': question['rubric'], 'answer': answer, 'source_excerpt': citation['quote'],
            }, ensure_ascii=False)},
        ],
        schema=_GRADING_SCHEMA, tool_name='submit_studio_grade', operation='quizzes.grade.workbench_studio',
        temperature=0, max_tokens=1000, raise_on_error=True,
    )
    if (_GRADING_VALIDATOR.is_valid(result)
            and all(point <= len(question['rubric']) for point in result['matched_points'])):
        return len(result['matched_points']), result['feedback'], 'ai_rubric'
    raise StudioOutputError('Invalid rubric grade')


def _validate_answers(questions, answers):
    by_id = {question['id']: question for question in questions}
    for question_id, answer in answers.items():
        question = by_id.get(question_id)
        if question is None:
            raise ValidationError({'answers': f'题目 {question_id} 不属于本次自测。'})
        if question['type'] == 'single_choice':
            if type(answer) is not int or not 0 <= answer < len(question['options']):
                raise ValidationError({'answers': f'题目 {question_id} 的答案必须是有效的选项索引。'})
        elif not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
            raise ValidationError({'answers': f'题目 {question_id} 的答案必须是 1–4000 字的文本。'})


def grade_studio_quiz(artifact, answers, *, receipt=None):
    questions = artifact.structured_payload['questions']
    _validate_answers(questions, answers)
    citations = {row['cite_key']: row for row in artifact.citations}
    results, reservations, completed = [], [], False
    try:
        for question in questions:
            question_id, kind = question['id'], question['type']
            answer = answers.get(question_id)
            citation = citations[question['cite_key']]
            correct_answer = question['answer_index'] if kind == 'single_choice' else question['reference_answer']
            feedback = ''
            if answer is None:
                score, method = 0, 'unanswered'
            elif kind == 'single_choice':
                score, method = int(answer == correct_answer), 'answer_key'
            else:
                try:
                    reservation = reserve_ai_call(artifact.user)
                except PermissionDenied:
                    points, feedback, method = _fallback_grade(question, answer)
                else:
                    try:
                        points, feedback, method = _grade_subjective(question, answer, citation, reservation.request_id)
                    except _OUTPUT_ERRORS:
                        release_ai_call(reservation)
                        points, feedback, method = _fallback_grade(question, answer)
                    except Exception:
                        release_ai_call(reservation)
                        raise
                    else:
                        reservations.append(reservation)
                score = round(points / len(question['rubric']), 2)
            results.append({
                'question_id': question_id, 'answer': answer, 'correct_answer': correct_answer,
                'is_correct': score == 1, 'score': score, 'max_score': 1, 'grading_method': method,
                'explanation': question['explanation'], 'feedback': feedback, 'citation': citation,
            })

        attempt = {
            'score': round(sum(row['score'] for row in results), 2),
            'max_score': len(questions), 'platform_calls': sum(not r.unlimited for r in reservations), 'results': results, 'submitted_at': timezone.now().isoformat(),
        }
        with transaction.atomic():
            target = ProjectStudioArtifact.objects.filter(pk=artifact.pk, project_id=artifact.project_id,
                                                          user_id=artifact.user_id, status=Status.READY)
            if not target.update(structured_payload={**artifact.structured_payload, 'latest_attempt': attempt},
                                 updated_at=timezone.now()):
                raise NotFound()
            from core.analytics import record_personal_practice
            record_personal_practice(artifact.user, results, paper=True)
            complete(receipt, attempt)
            for reservation in reservations:
                _confirm_reservation(reservation)
        completed = True
        return attempt
    finally:
        if not completed:
            for reservation in reservations:
                release_ai_call(reservation)
