"""Project learning evidence and Memorix transitions for graph blocks."""

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from ai_assistant.models import (
    LearningKnowledgeVersion,
    ProjectLearning,
    ProjectLearningEvent,
    ProjectLearningTask,
)
from ai_assistant.services.state.knowledge.learning_knowledge import knowledge_state
from quizzes.memorix.optimizer import W_INIT_D
from quizzes.memorix.service import load_optimizer
from quizzes.models import ExamQuestionResult, UserQuestionStatus
from quizzes.services.question_normalizer import normalize_objective_answer, normalize_options


INITIAL_STABILITY_DAYS = 5.0
FRESH_RETENTION = 80
FADING_RETENTION = 55
BATCH_SIZE = 3
LEARNED_STATES = {'supported', 'review', 'recheck'}
RECHARGE_EVENT = 'block_recharge'
ASSESSMENT_REVIEW_EVENT = 'block_quiz_review'


@dataclass
class BlockMemory:
    project_id: int
    version_id: int
    last_reviewed_at: datetime
    stability_days: float = INITIAL_STABILITY_DAYS
    difficulty: float | None = None
    stability_updated_at: datetime | None = None
    recharged: bool = False
    assessment_review_due_at: datetime | None = None

    def elapsed_days(self, now):
        return max(0.0, (now - self.last_reviewed_at).total_seconds() / 86400)

    def retrievability(self, now):
        return math.exp(-self.elapsed_days(now) / self.stability_days)

    def snapshot(self, now):
        retention = round(self.retrievability(now) * 100)
        if self.assessment_review_due_at is not None:
            retention = max(FRESH_RETENTION, retention) if now < self.assessment_review_due_at else min(FRESH_RETENTION - 1, retention)
        state = 'fresh' if retention >= FRESH_RETENTION else 'fading' if retention >= FADING_RETENTION else 'rusty'
        return {
            'retention': retention,
            'state': state,
            'stability_days': self.stability_days,
            'last_reviewed_at': self.last_reviewed_at.isoformat(),
        }


def assessment_review(project, build_id, block_id):
    return project.learning_events.filter(kind=ASSESSMENT_REVIEW_EVENT,
        content__build_id=build_id, content__block_id=block_id).first()


def schedule_assessment_review(project, group):
    from .block_assessments import assessment_passed
    from .block_recharge_questions import _stored_question
    from .models import LearningBlock
    from .stage_signals import _request_key

    manifest = group['items']
    build_id, block_id = group['build_id'], group['block_id']
    key = _request_key(ASSESSMENT_REVIEW_EVENT, project.pk, build_id, block_id)
    if project.learning_events.filter(request_key=key).exists():
        return
    scores = {row['task_id']: row for row in project.learning_events.filter(kind='assessment',
        content__task_id__in=[item['task_id'] for item in manifest]).values_list('content', flat=True) if row['max_score']}
    if len(scores) != len(manifest) or not assessment_passed(manifest, {
        task_id: row['score'] / row['max_score'] for task_id, row in scores.items()
    }):
        return
    results = ExamQuestionResult.objects.filter(pk__in=[row['result_id'] for row in scores.values()],
        exam__user_id=project.user_id, exam__learning_task__project=project, status='graded', graded_at__isnull=False)
    grades = {row['id']: row for row in results.values('id', 'graded_at', 'question_snapshot')}
    if len(grades) != len(manifest):
        return
    graded_at = max(row['graded_at'] for row in grades.values())
    candidates = (grades[scores[item['task_id']]['result_id']]['question_snapshot'] for item in manifest
                  if item['membership_type'] == 'core' and item['q_type'] == 'objective')
    block = LearningBlock.objects.select_related('build').filter(pk=block_id, build_id=build_id).first()
    if block is None or block.build.is_interest_learning:
        return
    questions = []
    for snapshot in candidates:
        options = normalize_options(snapshot['options'])
        question = _stored_question(block, {
            'options': options, 'correct_answer': normalize_objective_answer(snapshot['correct_answer'], options),
            'stem': snapshot['text'], 'explanation': snapshot['ai_answer'],
        })
        if question:
            questions.append(question)
    if not questions:
        return
    question = min(questions, key=lambda row: len(row['prompt']) + sum(map(len, row['choices'])))
    project.learning_events.get_or_create(request_key=key, defaults={'kind': ASSESSMENT_REVIEW_EVENT, 'content': {
        'build_id': build_id, 'block_id': block_id, 'version_id': group['version_id'],
        'passed_at': graded_at.isoformat(), 'due_at': (graded_at + timedelta(hours=72)).isoformat(), 'question': question,
    }})


def _assessment_reviews(user, build):
    return ProjectLearningEvent.objects.filter(project__user=user,
        kind=ASSESSMENT_REVIEW_EVENT, content__build_id=str(build.pk))


def _latest_block_reviews(reviews):
    latest = {}
    for review in reviews:
        latest.setdefault(review.content['block_id'], review)
    return latest


def _learning_states(user, build, *, lock):
    version_ids = list(LearningKnowledgeVersion.objects.filter(
        knowledge_map__user=user, snapshot__builder__build_id=str(build.pk),
    ).values_list('pk', flat=True))
    states = ProjectLearning.objects.filter(
        project__user=user, plan__knowledge_path__version_id__in=version_ids,
    ).select_related('project').order_by('pk')
    return states.select_for_update(of=('self',)) if lock else states


def _observed_blocks(user, build, *, lock):
    memories = {}
    task_blocks = defaultdict(set)
    build_blocks = set(build.blocks.values_list('pk', flat=True))
    for state in _learning_states(user, build, lock=lock):
        knowledge = knowledge_state(state.project, state, include_observations=True)
        for node in knowledge['nodes']:
            if node['learning_status'] not in LEARNED_STATES:
                continue
            block_ids = build_blocks.intersection(node['builder_block_ids'])
            for evidence in knowledge['observations'].get((node['id'], 'apply'), ()):
                # Explicit block assessments and block-chat activity narrow a merged node's evidence.
                specific_block_id = evidence.get('builder_block_id') or evidence.get('review_block_id')
                related = block_ids & {specific_block_id} if specific_block_id else block_ids
                task_ids = evidence.get('task_ids') or ([evidence['task_id']] if 'task_id' in evidence else [])
                # A bank question can seed a block only when its task identifies that block.
                if len(related) == 1:
                    for task_id in task_ids:
                        task_blocks[task_id].update(related)
                observed_at = datetime.fromisoformat(evidence['at'])
                for block_id in related:
                    earlier = memories.get(block_id)
                    if earlier is None or observed_at > earlier.last_reviewed_at:
                        memories[block_id] = BlockMemory(state.project_id, knowledge['version_id'], observed_at)
    return memories, task_blocks


def _seed_from_quiz_memory(user, memories, task_blocks):
    question_blocks = defaultdict(set)
    for task_id, question_ids in ProjectLearningTask.objects.filter(
        project__user=user, pk__in=task_blocks,
    ).values_list('pk', 'question_ids'):
        for question_id in question_ids:
            question_blocks[question_id].update(task_blocks[str(task_id)])
    statuses = UserQuestionStatus.objects.filter(
        user=user, question_id__in=question_blocks, reps__gt=0, stability__gt=0, last_review__isnull=False,
    ).order_by('last_review', 'pk')
    for status in statuses:
        for block_id in question_blocks[status.question_id]:
            memory = memories[block_id]
            memory.stability_days = status.stability
            memory.difficulty = status.difficulty
            memory.stability_updated_at = status.last_review
            if status.last_correct:
                memory.last_reviewed_at = max(memory.last_reviewed_at, status.last_review)


def _recharge_events(user, build):
    return ProjectLearningEvent.objects.filter(
        project__user=user, kind=RECHARGE_EVENT, content__build_id=str(build.pk),
    )


def _block_memories(user, build, *, lock=False):
    if build.is_interest_learning:
        return {}
    memories, task_blocks = _observed_blocks(user, build, lock=lock)
    _seed_from_quiz_memory(user, memories, task_blocks)
    reviews = _latest_block_reviews(_assessment_reviews(user, build))
    for block_id, review in reviews.items():
        content = review.content
        passed_at = parse_datetime(content['passed_at'])
        memory = memories.setdefault(block_id, BlockMemory(review.project_id, content['version_id'], passed_at))
        if not content.get('mastered_at'):
            memory.assessment_review_due_at = parse_datetime(content['due_at'])
    # An unchanged block keeps its recharge history when a new path still has evidence for it.
    events = _recharge_events(user, build).filter(content__block_id__in=list(memories)).order_by('-pk')
    seen = set()
    for event in events:
        content = event.content
        block_id = content['block_id']
        if block_id in seen:
            continue
        seen.add(block_id)
        memory = memories[block_id]
        reviewed_at = datetime.fromisoformat(content['last_reviewed_at'])
        memory.last_reviewed_at = max(memory.last_reviewed_at, reviewed_at)
        if memory.stability_updated_at is None or memory.stability_updated_at <= event.created_at:
            memory.stability_days = content['stability_days']
            memory.difficulty = content['difficulty']
            memory.recharged = content['passed'] and memory.last_reviewed_at == reviewed_at
    return memories


def _streak_days(user, build, now):
    days = list(_recharge_events(user, build).filter(content__passed=True)
        .annotate(day=TruncDate('created_at')).order_by('-day').values_list('day', flat=True).distinct())
    today = timezone.localdate(now)
    if not days or days[0] < today - timedelta(days=1):
        return 0
    for index, day in enumerate(days):
        if day != days[0] - timedelta(days=index):
            return index
    return len(days)


def _due_ids(blocks):
    due_ids = [block_id for block_id, block in blocks.items() if block['state'] != 'fresh']
    due_ids.sort(key=lambda block_id: (blocks[block_id]['retention'], block_id))
    return due_ids


def build_retention(user, build):
    now = timezone.now()
    memories = _block_memories(user, build)
    blocks = {block_id: memory.snapshot(now) for block_id, memory in memories.items()}
    due = _due_ids(blocks)
    return {'blocks': blocks, 'due_block_ids': due, 'streak_days': _streak_days(user, build, now),
            'assessment_due_block_ids': [block_id for block_id in due if memories[block_id].assessment_review_due_at]}


def recharge_blocks(user, build, block_ids):
    now = timezone.now()
    due_ids = _due_ids({block_id: memory.snapshot(now) for block_id, memory in _block_memories(user, build).items()})
    if block_ids is None:
        block_ids = due_ids[:BATCH_SIZE]
    if not set(block_ids).issubset(due_ids):
        raise ValidationError({'block_ids': '请选择当前图谱中待回血的知识块。'})
    blocks = build.blocks.in_bulk(block_ids)
    return [blocks[block_id] for block_id in block_ids]


def assessment_recharge_questions(user, build, block_ids):
    questions = {}
    reviews = _latest_block_reviews(_assessment_reviews(user, build).filter(content__block_id__in=block_ids))
    for block_id, review in reviews.items():
        if review.content.get('mastered_at'):
            continue
        question = review.content['question']
        questions[block_id] = {key: question[key] for key in ('block_id', 'block_title', 'prompt', 'choices')}
        questions[block_id]['review_id'] = review.pk
    return questions


@transaction.atomic
def complete_assessment_recharge(user, build, block_id, review_id, choice_index):
    get_user_model().objects.select_for_update(no_key=True).get(pk=user.pk)
    reviews = _assessment_reviews(user, build).filter(content__block_id=block_id)
    review = reviews.select_for_update().filter(pk=review_id).first()
    if review is None or parse_datetime(review.content['due_at']) > timezone.now():
        raise ValidationError('当前知识块的闭卷回血尚未到期。')
    question = review.content['question']
    if choice_index >= len(question['choices']):
        raise ValidationError('所选项不在本次闭卷回血题中。')
    if choice_index != question['correct_index']:
        return {'passed': False, 'feedback': '这次还没选对，想想判断依据再试一次。'}
    if result := review.content.get('result'):
        return result
    if reviews.values_list('pk', flat=True).first() != review.pk:
        raise ValidationError('闭卷回血题已更新，请返回图谱后重新打开。')
    result = {**complete_recharge(user, build, block_id, passed=True, verified_review=review),
              'passed': True, 'explanation': question['explanation']}
    review.content.update(mastered_at=result['last_reviewed_at'], result=result)
    review.save(update_fields=['content'])
    return result


@transaction.atomic
def complete_recharge(user, build, block_id, passed, *, verified_review=None):
    # Match Memorix's user-first locking. A path writer holding ProjectLearning can still take user FK locks.
    get_user_model().objects.select_for_update(no_key=True).get(pk=user.pk)
    memory = _block_memories(user, build, lock=True).get(block_id)
    now = timezone.now()
    if memory is None:
        raise ValidationError({'block_id': '请选择当前图谱中待回血的知识块。'})
    if memory.assessment_review_due_at is not None and verified_review is None:
        raise ValidationError('请提交本次闭卷回血的选项。')
    if memory.snapshot(now)['state'] == 'fresh':
        if not (passed and memory.recharged):
            raise ValidationError({'block_id': '该知识块当前无需回血。'})
    else:
        elapsed = memory.elapsed_days(now)
        retrievability = memory.retrievability(now)
        optimizer = load_optimizer(user.pk)
        difficulty = memory.difficulty or float(optimizer.serving_weights()[W_INIT_D])
        stability, difficulty = optimizer.update_stability(
            grade=3 if passed else 1,
            stability=memory.stability_days,
            difficulty=difficulty,
            retrievability=retrievability,
            use_ema=True,
        )
        if passed:
            memory.last_reviewed_at = now
            memory.stability_days = stability
            memory.assessment_review_due_at = None
        else:
            # A lapse leaves the existing clock in place and cannot increase stability.
            memory.stability_days = max(0.01, min(stability, memory.stability_days * 0.8))
        ProjectLearningEvent.objects.create(project_id=memory.project_id, kind=RECHARGE_EVENT, content={
            'build_id': str(build.pk), 'version_id': memory.version_id, 'block_id': block_id,
            'passed': passed, 'stability_days': memory.stability_days, 'difficulty': difficulty,
            'last_reviewed_at': memory.last_reviewed_at.isoformat(), 'elapsed_days': elapsed,
            'predicted_retrievability': retrievability,
        })
    # Advise reviewing when this graph's exponential curve reaches the fresh threshold.
    days_until_due = -math.log(FRESH_RETENTION / 100) * memory.stability_days - memory.elapsed_days(now)
    return {
        'block_id': block_id, **memory.snapshot(now),
        'next_review_days': round(max(0.0, days_until_due), 1),
        'streak_days': _streak_days(user, build, now),
    }
