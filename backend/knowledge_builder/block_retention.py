"""Project learning evidence and Memorix transitions for graph blocks."""

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ai_assistant.models import (
    LearningKnowledgeVersion,
    ProjectLearning,
    ProjectLearningEvent,
    ProjectLearningTask,
)
from ai_assistant.services.state.knowledge.learning_knowledge import knowledge_state
from quizzes.models import UserQuestionStatus


INITIAL_STABILITY_DAYS = 5.0
FRESH_RETENTION = 80
FADING_RETENTION = 55
BATCH_SIZE = 3
LEARNED_STATES = {'supported', 'review', 'recheck'}
RECHARGE_EVENT = 'block_recharge'
ASSESSMENT_REVIEW_EVENT = 'block_quiz_review'


def assessment_review(project, build_id, block_id):
    return project.learning_events.filter(kind=ASSESSMENT_REVIEW_EVENT,
        content__build_id=build_id, content__block_id=block_id).first()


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
                if evidence['assistance'] != 'independent' or evidence['outcome'] != 'success':
                    continue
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
