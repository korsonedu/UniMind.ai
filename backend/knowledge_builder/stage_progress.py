"""Project graph projection of persisted stage review evidence."""
from collections import defaultdict

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .block_retention import ASSESSMENT_REVIEW_EVENT
from .micro_lesson_service import cached_citations_visible, collect_atom_alignments
from .models import AtomMicroLesson, BlockStepAtom, KnowledgeTreeBuild, LearningBlock


def project_stage_progress(project):
    reviews = list(project.learning_events.filter(kind='stage_review').values_list('content', flat=True))
    assessment_reviews = list(project.learning_events.filter(kind=ASSESSMENT_REVIEW_EVENT).values_list('content', flat=True))
    if not (reviews or assessment_reviews):
        return {}

    from .views import _visible_builds

    visible_builds = _visible_builds(project.user).filter(status=KnowledgeTreeBuild.Status.COMPLETED)
    block_ids = {review['block_id'] for review in reviews}
    assignments = BlockStepAtom.objects.filter(step__block_id__in=block_ids, step__block__build__in=visible_builds)
    core_atoms = defaultdict(set)
    assignment_by_atom = {}
    for block_id, atom_id, membership in assignments.values_list('step__block_id', 'atom_id', 'membership_type'):
        assignment_by_atom[atom_id] = block_id
        if membership == 'core':
            core_atoms[block_id].add(atom_id)

    lessons = AtomMicroLesson.objects.filter(
        atom_id__in={review['atom_id'] for review in reviews if review['atom_id'] in assignment_by_atom},
        status=AtomMicroLesson.Status.READY, stage_script__schema_version='v2',
    ).select_related('atom', 'build').defer('build__checkpoint', 'stage_script', 'visuals', 'quick_check')
    lessons_by_atom = defaultdict(list)
    for lesson in lessons:
        lessons_by_atom[lesson.atom_id].append(lesson)
    reviewed = defaultdict(dict)
    now = timezone.now()
    for review in reviews:
        block_id, atom_id = review['block_id'], review['atom_id']
        candidates = lessons_by_atom[atom_id]
        if assignment_by_atom.get(atom_id) != block_id or not candidates or str(candidates[0].build_id) != review['build_id']:
            continue
        mastered = bool(review.get('mastered_at'))
        frozen_citations = [] if mastered else review.get('citations', [])
        if frozen_citations or all(lesson.citations for lesson in candidates):
            alignments = collect_atom_alignments(candidates[0].build, candidates[0].atom)
            if not any(cached_citations_visible(lesson.citations + frozen_citations, alignments) for lesson in candidates):
                continue
        due_at = parse_datetime(review['due_at'])
        reviewed[block_id][atom_id] = (mastered, due_at)

    progress = {}
    for block_id, atom_reviews in reviewed.items():
        required = core_atoms[block_id]
        complete = bool(required) and required.issubset(atom_reviews)
        mastered = complete and all(atom_reviews[atom_id][0] for atom_id in required)
        pending = (
            (due_at, atom_id) for atom_id, (passed, due_at) in atom_reviews.items()
            if not passed and (not complete or atom_id in required)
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
        visible_assessments = _visible_builds(project.user).filter(
            status__in=(KnowledgeTreeBuild.Status.COMPLETED, KnowledgeTreeBuild.Status.STREAMING),
        )
        visible_ids = set(LearningBlock.objects.filter(build__in=visible_assessments,
            pk__in=[review['block_id'] for review in assessment_reviews]).values_list('pk', flat=True))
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
    return progress
