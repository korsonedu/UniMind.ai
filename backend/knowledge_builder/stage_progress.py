"""Project graph projection of persisted learning and review evidence."""
from collections import defaultdict

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ai_assistant.models import ProjectLearningEvent, ProjectLearningTask

from .block_retention import ASSESSMENT_REVIEW_EVENT
from .models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild, LearningBlock
from .stage_registry import normalize_cached_stages


LESSON_EVENT = 'stage_lesson'
REVIEW_EVENT = 'stage_review'
PASSIVE_STAGE_KINDS = {'diagram_anatomy', 'slot_builder', 'step_trace'}
PRACTICE_OPTIONS = {'faded_derivation': 'gap_options', 'decision_probe': 'options'}
ANSWER_STAGE_KINDS = {'scenario_duel', 'balance_sim', 'spot_the_trap', 'asset_sort', 'feynman_skeleton', *PRACTICE_OPTIONS}


def has_complete_lesson_evidence(stages, evidence):
    if not stages or stages[-1]['kind'] not in ANSWER_STAGE_KINDS | PASSIVE_STAGE_KINDS:
        return False
    # Passive intermediate scenes have no answer to record. The final scene must
    # have been submitted, and every answer-bearing scene must have an attempt.
    last = len(stages) - 1
    return all(str(index) in evidence for index, stage in enumerate(stages)
               if index == last or stage['kind'] in ANSWER_STAGE_KINDS)


def _completed_steps(lessons, assignment_by_atom):
    steps = defaultdict(set)
    legacy_attempts = {}
    for lesson in lessons:
        atom_id = lesson.get('atom_id')
        assignment = assignment_by_atom.get(atom_id)
        if (assignment is None or assignment.step.block_id != lesson.get('block_id')
                or str(assignment.atom.build_id) != lesson.get('build_id')):
            continue
        if lesson.get('completed_at'):
            steps[assignment.step.block_id].add(assignment.step_id)
        elif lesson.get('stages') and 'lesson_version' in lesson:
            legacy_attempts[(atom_id, lesson['lesson_version'])] = (assignment, lesson['stages'])

    if legacy_attempts:
        scripts = AtomMicroLesson.objects.filter(
            atom_id__in={atom_id for atom_id, _ in legacy_attempts}, status=AtomMicroLesson.Status.READY,
        ).values_list('atom_id', 'version', 'stage_script')
        for atom_id, version, raw_script in scripts:
            attempt = legacy_attempts.get((atom_id, version))
            if attempt is None:
                continue
            assignment, evidence = attempt
            script = normalize_cached_stages(raw_script)
            if script and has_complete_lesson_evidence(script['stages'], evidence):
                steps[assignment.step.block_id].add(assignment.step_id)
    return steps


def has_started_atom(user, build, atom):
    """Find persisted learning by this user across the atom's lesson versions."""
    events = ProjectLearningEvent.objects.filter(project__user=user, content__build_id=str(build.pk))
    if events.filter(kind__in=(LESSON_EVENT, REVIEW_EVENT), content__atom_id=atom.pk).exists():
        return True

    if build.created_by_id == user.pk:
        for key in ('quick_check_first_try_passes', 'quick_check_first_try_misses', 'fast_forward_observations'):
            for attempt in build.learner_signal.get(key, []):
                observation = attempt.rsplit('@', 1)[0] if key.startswith('quick_check') else attempt
                if observation.split(':', 2)[2:] == [atom.code]:
                    return True

    task_ids = [
        item['task_id']
        for items in events.filter(kind='block_assessment').values_list('content__items', flat=True)
        for item in items
        if item['atom_id'] == atom.pk
    ]
    return bool(task_ids) and ProjectLearningTask.objects.filter(
        pk__in=task_ids, project__user=user, exam__user=user,
    ).exists()


def project_stage_progress(project):
    reviews = list(project.learning_events.filter(kind=REVIEW_EVENT).values_list('content', flat=True))
    assessment_reviews = list(project.learning_events.filter(kind=ASSESSMENT_REVIEW_EVENT).values_list('content', flat=True))
    lessons = list(project.learning_events.filter(kind=LESSON_EVENT)
                   .values_list('content', flat=True))
    if not (reviews or assessment_reviews or lessons):
        return {}

    from .micro_lesson_service import cached_citations_visible, collect_atom_alignments
    from .views import _visible_builds

    visible_builds = _visible_builds(project.user).filter(
        status__in=(KnowledgeTreeBuild.Status.COMPLETED, KnowledgeTreeBuild.Status.STREAMING),
    )
    block_ids = {review['block_id'] for review in reviews} | {lesson.get('block_id') for lesson in lessons}
    assignments = BlockStepAtom.objects.filter(
        step__block_id__in=block_ids, step__block__build__in=visible_builds,
    ).select_related('step__block__build', 'atom').defer('step__block__build__checkpoint')
    core_atoms = defaultdict(set)
    assignment_by_atom = {}
    exploration_steps = defaultdict(set)
    for assignment in assignments:
        if assignment.step.block.build.is_interest_learning:
            exploration_steps[assignment.step.block_id].add(assignment.step_id)
        assignment_by_atom[assignment.atom_id] = assignment
        if assignment.membership_type == 'core':
            core_atoms[assignment.step.block_id].add(assignment.atom_id)
    reviewed = defaultdict(dict)
    now = timezone.now()
    for review in reviews:
        block_id, atom_id = review['block_id'], review['atom_id']
        assignment = assignment_by_atom.get(atom_id)
        if assignment is None or assignment.step.block_id != block_id or str(assignment.atom.build_id) != review['build_id']:
            continue
        if block_id in exploration_steps:
            continue
        mastered = bool(review.get('mastered_at'))
        due_at = parse_datetime(review['due_at'])
        if not mastered and (frozen_citations := review.get('citations')):
            alignments = collect_atom_alignments(assignment.step.block.build, assignment.atom)
            if not cached_citations_visible(frozen_citations, alignments):
                due_at = None
        reviewed[block_id][atom_id] = (mastered, due_at)

    progress = {}
    for block_id, atom_reviews in reviewed.items():
        required = core_atoms[block_id]
        complete = bool(required) and required.issubset(atom_reviews)
        mastered = complete and all(atom_reviews[atom_id][0] for atom_id in required)
        pending = (
            (due_at, atom_id) for atom_id, (passed, due_at) in atom_reviews.items()
            if not passed and due_at is not None and (not complete or atom_id in required)
        )
        next_review = min(pending, default=None)
        due = next_review is not None and next_review[0] <= now
        result = {'status': 'partial'}
        if complete:
            result['status'] = 'mastered' if mastered else 'due' if due else 'initial'
        if next_review is not None:
            result['review_due_at'] = next_review[0].isoformat()
            if due:
                result['review_atom_id'] = next_review[1]
        progress[block_id] = result
    if assessment_reviews:
        candidates = LearningBlock.objects.filter(
            build__in=visible_builds, pk__in=[review['block_id'] for review in assessment_reviews],
        ).select_related('build').only('pk', 'build__requirements')
        visible_ids = {block.pk for block in candidates if not block.build.is_interest_learning}
        for review in assessment_reviews:
            block_id = review['block_id']
            current = progress.get(block_id, {})
            if block_id not in visible_ids or current.get('status') == 'mastered':
                continue
            if review.get('mastered_at'):
                progress[block_id] = {'status': 'mastered'}
                continue
            due_at = parse_datetime(review['due_at'])
            status = 'due' if now >= due_at or current.get('status') == 'due' else 'initial'
            result = {'status': status, 'review_due_at': min(review['due_at'], current.get('review_due_at', review['due_at']))}
            if 'review_atom_id' in current:
                result['review_atom_id'] = current['review_atom_id']
            progress[block_id] = result
    for block_id, step_ids in _completed_steps(lessons, assignment_by_atom).items():
        progress.setdefault(block_id, {'status': 'partial'})['completed_step_ids'] = sorted(step_ids)
    # Keep old review records intact, but do not surface them as interest-course mastery.
    for lesson in lessons:
        block_id = lesson.get('block_id')
        if block_id not in exploration_steps:
            continue
        assignment = assignment_by_atom.get(lesson.get('atom_id'))
        if not assignment or assignment.step.block_id != block_id or str(assignment.atom.build_id) != lesson.get('build_id'):
            continue
        state = progress.setdefault(block_id, {})
        done = exploration_steps[block_id].issubset(state.get('completed_step_ids', []))
        state['status'] = 'explored' if done else 'exploring'
    return progress
