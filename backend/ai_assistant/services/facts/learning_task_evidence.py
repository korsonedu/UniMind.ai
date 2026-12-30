"""Recheck task provenance; a model rubric grade remains a model judgement."""
import hashlib
import json
import math
from rest_framework.exceptions import PermissionDenied, ValidationError
from users.feature_access import has_learning_feature
from core.utils import get_content_institution_id
from quizzes.models import ExamQuestionResult, Question
from quizzes.services.practice_results import question_snapshot
from quizzes.services.question_normalizer import normalize_objective_answer, normalize_options
from ai_assistant.models import ProjectLearningEvent, ProjectLearningTask
from django.contrib.auth import get_user_model
from ai_assistant.services.state.bep.bayesian_evidence import ALGORITHM_VERSION


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def task_prompt_hash(snapshot):
    return _hash([''.join(snapshot['text'].split()).casefold(), normalize_options(snapshot.get('options') or [])])


def _current_user(project):
    return get_user_model().objects.filter(pk=project.user_id, is_active=True).first()


def task_answer_hash(result):
    text = result.user_answer.strip()
    return _hash([text, result.answer_manifest] if result.answer_manifest else text)


def task_question_hash(snapshot):
    return _hash({key: value for key, value in snapshot.items() if key != 'learning_task_id'})


def assessment_snapshot(question):
    return question_snapshot(question) | {'max_score': question.get_max_score(), 'rubric': question.rubric,
                                         'institution_id': question.institution_id}


def personal_question(definition):
    """A grading input only: this Question is never inserted into the shared bank."""
    objective = definition['response_type'] == 'objective'
    return Question(text=definition['prompt'], q_type='objective' if objective else 'subjective',
        subjective_type='calculate' if definition['response_type'] == 'calculation' else 'short',
        options=definition.get('options', []), correct_answer=definition.get('reference_answer', ''),
        ai_answer=definition.get('explanation', ''),
        grading_points='\n'.join(definition['criteria']), difficulty_level='normal')


def _personal_snapshot(task):
    return assessment_snapshot(personal_question(task.definition)) | {
        'learning_task_id': str(task.pk), 'source_kind': 'personal_task',
        'response_type': task.definition['response_type'], 'criteria': task.definition['criteria'],
        'sources': task.definition.get('sources', []),
        **({'submission': task.definition['submission']} if task.definition.get('submission') else {}),
        'label_source': 'objective_answer_key' if task.definition['response_type'] == 'objective' else 'model_rubric_grade',
    }


def validate_task_question(task, question):
    original = task.question_snapshot.get(str(question.pk)) or {}
    if any(original.get(key) != value for key, value in assessment_snapshot(question).items()
           if key not in {'kp_name', 'kp_code'}):
        raise ValidationError('任务题目已变化，请重新创建任务。')


def task_result_snapshot(task, result):
    """Recheck ownership and frozen content for grading, review and BEP replay."""
    if not has_learning_feature(_current_user(task.project), 'quiz.exam'):
        raise PermissionDenied('当前账号尚未开放习题训练。')
    if (result.exam_id != task.exam_id or result.exam.user_id != task.project.user_id
            or not ProjectLearningTask.objects.filter(pk=task.pk, project__user_id=result.exam.user_id, project__user__is_active=True).exists()):
        raise ValidationError('任务与实际作答归属不一致。')
    return _task_result_content(task, result)


def _task_result_content(task, result):
    """Check content after the caller verifies current access and result ownership."""
    if task.definition:
        expected = _personal_snapshot(task)
        if result.question_id is not None or task.question_snapshot != {'0': expected} or result.question_snapshot != expected:
            raise ValidationError('开放任务原始定义或提交快照已变化。')
        return expected
    snapshot = task.question_snapshot.get(str(result.question_id))
    if not snapshot or not result.question or result.question.institution_id != get_content_institution_id(task.project.user):
        raise ValidationError('任务题目已不可核验。')
    validate_task_question(task, result.question)
    if any(result.question_snapshot.get(key) != snapshot.get(key) for key in result.question_snapshot if key not in {'kp_name', 'kp_code'}):
        raise ValidationError('原始提交快照已变化。')
    return snapshot


def task_label_source(task, result):
    return 'objective_answer_key' if result.question_snapshot.get('q_type') == 'objective' else 'model_rubric_grade'


def verified_task_events(project, version_id, *, cutoff=None):
    events = ProjectLearningEvent.objects.filter(project=project, kind='assessment', content__version_id=version_id)
    if cutoff:
        events = events.filter(created_at__lte=cutoff)
    events = list(events.order_by('created_at', 'pk'))
    valid, excluded, repeated = [], 0, 0
    seen = set()
    user = get_user_model().objects.filter(pk=project.user_id, is_active=True).first()
    if not has_learning_feature(user, 'quiz.exam'):
        return {'events': [], 'excluded_provenance': len(events), 'repeated_questions': 0}
    results = {result.pk: result for result in ExamQuestionResult.objects.select_related(
        'exam__learning_task__project', 'question__knowledge_point').filter(
            pk__in=[event.content.get('result_id') for event in events], exam__user_id=project.user_id, status='graded',
            exam__learning_task__project=project, exam__learning_task__project__user__is_active=True,
            exam__learning_task__knowledge_version_id=version_id)}
    for event in events:
        check = event.content
        result = results.get(check.get('result_id'))
        if not result:
            excluded += 1
            continue
        task = result.exam.learning_task
        try:
            snapshot = _task_result_content(task, result)
            label_source = task_label_source(task, result)
        except (PermissionDenied, ValidationError):
            excluded += 1
            continue
        if (not result.graded_at or (cutoff and result.graded_at > cutoff) or task.created_at > result.exam.created_at
                or result.graded_at < result.exam.created_at or not result.max_score
                or not math.isfinite(result.score) or not 0 <= result.score <= result.max_score
                or result.max_score != snapshot['max_score']):
            excluded += 1
            continue
        success = result.score / result.max_score >= .6
        if label_source == 'objective_answer_key':
            options = normalize_options(snapshot['options'])
            answer = normalize_objective_answer(result.user_answer, options)
            correct = normalize_objective_answer(snapshot['correct_answer'], options)
            success = bool(answer and answer == correct)
            if (not correct or not options.get(correct) or result.score != (snapshot['max_score'] if success else 0)
                    or result.max_score != snapshot['max_score']):
                excluded += 1
                continue
        expected = {
            'task_id': str(task.pk), 'result_id': result.pk, 'version_id': version_id,
            'node_id': task.node_id, 'stage_id': task.stage_id, 'mode': task.mode,
            'assistance': task.assistance, 'outcome': 'success' if success else 'failure',
            'score': result.score, 'max_score': result.max_score,
            'label_source': label_source, 'algorithm': ALGORITHM_VERSION,
            'question_hash': task_question_hash(snapshot), 'answer_hash': task_answer_hash(result),
        }
        if any(check.get(key) != value for key, value in expected.items()):
            excluded += 1
            continue
        valid.append((event, task, result))
    unique = []
    for event, task, result in sorted(valid, key=lambda row: (row[2].graded_at, row[2].pk)):
        snapshot = task.question_snapshot['0' if task.definition else str(result.question_id)]
        keys = {(task.node_id, 'hash', event.content['question_hash']), (task.node_id, 'prompt', task_prompt_hash(snapshot))}
        if result.question_id is not None:
            keys.add((task.node_id, 'id', result.question_id))
        if seen.intersection(keys):
            repeated += 1
            continue
        seen.update(keys)
        unique.append((event, task, result))
    return {'events': unique, 'excluded_provenance': excluded, 'repeated_questions': repeated}


def formal_observations(project, version_id, *, cutoff=None):
    from quizzes.services.assessment_policy import block_assessment_passed, format_rubric

    verified = verified_task_events(project, version_id, cutoff=cutoff)
    rows = []
    for event, task, result in verified['events']:
        snapshot = task.question_snapshot['0' if task.definition else str(result.question_id)]
        objective = event.content['label_source'] == 'objective_answer_key'
        rubric = '单选题按标准答案确定性判分。'
        if not objective:
            rubric = (format_rubric(snapshot.get('rubric')) or snapshot.get('grading_points')
                      or '模型按任务标准评价，未独立复核。')
        rows.append({**event.content, 'event_id': event.pk, 'task_at': task.created_at.isoformat(),
            'at': result.graded_at.isoformat(), 'evidence_type': 'formal', 'question': snapshot['text'],
            'quote': result.user_answer, 'reason': result.feedback or '参照冻结标准给出的本次评价。',
            'rubric': rubric, 'assistance': result.exam.assistance_for_mastery(task),
            'source': result.user_answer, 'conversation_id': None, 'message_id': None, 'exam_id': result.exam_id})
    verified['block_tasks'] = {}
    # Multiple atom questions from one block assessment are one observation.
    # Incomplete, unverified or repeated questions cannot complete its coverage.
    groups = ProjectLearningEvent.objects.filter(project=project, kind='block_assessment', content__version_id=version_id)
    if cutoff:
        groups = groups.filter(created_at__lte=cutoff)
    for group in groups:
        manifest = group.content['items']
        for position, item in enumerate(manifest):
            verified['block_tasks'][item['task_id']] = {
                'block': group.content['block_id'], 'round': group.pk, 'position': position}
        ids = {item['task_id'] for item in manifest}
        members = [row for row in rows if row['task_id'] in ids]
        rows = [row for row in rows if row['task_id'] not in ids]
        by_task = {row['task_id']: row for row in members}
        if not members or len(members) != len(by_task) or len(by_task) != len(manifest):
            continue
        members = [by_task[item['task_id']] for item in manifest]
        ratios = {row['task_id']: row['score'] / row['max_score'] for row in members}
        passed = block_assessment_passed(manifest, ratios)
        rows.append({**members[0], 'event_id': group.pk, 'builder_block_id': group.content['block_id'],
            'task_ids': sorted(ids), 'score': sum(row['score'] for row in members), 'max_score': sum(row['max_score'] for row in members), 'task_at': min(row['task_at'] for row in members), 'at': max(row['at'] for row in members),
            'outcome': 'success' if passed else 'failure',
            'assistance': 'independent' if all(row['assistance'] == 'independent' for row in members) else 'unknown',
            'question_hash': _hash(sorted(row['question_hash'] for row in members)),
            'question': '\n'.join(row['question'] for row in members), 'quote': '\n'.join(row['quote'] for row in members),
            'source': '\n'.join(row['source'] for row in members),
            'rubric': '每个核心点及全轮平均得分率均须达到 75%。\n' + '\n'.join(
                f"第{i}题　{row['rubric']}" for i, row in enumerate(members, 1)),
            'reason': '本轮核心点均达到 75%，且平均得分率达到 75%。' if passed else '本轮核心点或总得分率尚未达到检测标准。',
            'label_source': 'model_rubric_grade' if any(row['label_source'] == 'model_rubric_grade' for row in members) else 'objective_answer_key'})
    return rows, verified
