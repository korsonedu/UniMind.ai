"""Build and publish mother trees, including in-place incremental grafts."""

import json
import logging
from collections import defaultdict
from threading import local
from time import monotonic
from uuid import uuid4

from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from ai_assistant.models import ProjectSource
from ai_assistant.services import dsh_generation
from ai_assistant.services.facts.workbench_parsers import clean_resource_excerpt, flatten_toc_nodes
from ai_assistant.services.ulr_config import ulr_enabled
from ai_engine.observability import log_ai_operation, observe_background, runtime_observation
from ai_engine.service import AICallError
from ai_engine.transport import provider_scope

from . import incremental_graft, mother_tree_engine, source_corpus
from .archetypes import get_profile
from .build_state import (
    CONTINUATION_KEY, WORKER_WINDOW_STOP, build_lock_key, can_claim_continuation, is_block_first_run,
    pending_continuation,
)
from .canonical_ir import IR_VERSION, load_and_validate_canonical_ir, validate_result_storage
from .exceptions import AIResponseError, InvariantViolationError, StaleBuildAttempt, WorkerTimeWindowExceeded
from .graph_math import derive_step_anchored_interfaces
from .models import (
    BlockEdge, BlockStep, BlockStepAtom, CrossBlockInterface, KnowledgeTreeBuild,
    LearningBlock, SourceAlignment, TreeAtomEdge, TreeAtomPoint, TreeModule,
)
from .source_alignment import MOTHER_TREE_EVIDENCE_REASON, _default_role_for_source, mark_lessons_for_new_evidence


STAGE_NAMES = {name: name for name in mother_tree_engine.STAGE_NAMES}
logger = logging.getLogger(__name__)
MODULE_FIELDS = ('title', 'path', 'depth', 'order')
ATOM_FIELDS = (
    'name', 'goal_statement', 'parent_path', 'goal_type', 'granularity_minutes', 'cognitive_level',
    'key_elements', 'prerequisites_hint', 'common_misconceptions', 'branch_condition', 'order',
    'kind', 'overview_role', 'point_question', 'parent_question', 'covered_concepts',
    'source_support_count', 'core_level', 'coverage_tier',
)
ATOM_EDGE_FIELDS = ('edge_strength', 'relation_label', 'rationale', 'confidence', 'similarity')
BLOCK_FIELDS = ('short_title', 'layer', 'contraction_group', 'is_entry_block', 'node_shape',
                'core_question', 'structure_type', 'intra_lines')
BLOCK_EDGE_FIELDS = (
    'edge_kind', 'directness_score', 'hard_constraint_count', 'hard_net', 'similarity',
    'is_retained', 'exclusion_reason', 'rationale',
)
STEP_FIELDS = ('step_title', 'step_role', 'branch_condition', 'intra_lines')
INTERFACE_FIELDS = ('interface_role', 'bridge_explanation')


class GraftConflictError(InvariantViolationError):
    """The tree or its sources changed while the graft was being planned."""


class GraftSourceError(InvariantViolationError):
    """A source has no usable text for a graft."""


@transaction.atomic
def create_build(
    subject: str, archetype_override: str = 'auto', created_by=None, requirements: dict | None = None,
    *, project=None, sources=None, build_track='auto', grounding_mode=None, learner_signal=None,
) -> KnowledgeTreeBuild:
    subject = subject.strip()
    if not subject or len(subject) > 200:
        raise InvariantViolationError('subject must contain 1..200 characters')
    if archetype_override != 'auto':
        get_profile(archetype_override)
    if requirements is not None and not isinstance(requirements, dict):
        raise InvariantViolationError('requirements must be an object')
    json.dumps(requirements, allow_nan=False)
    sources = tuple(sources) if sources is not None else ()
    if grounding_mode is None:
        grounding_mode = 'source_grounded' if sources else 'ungrounded'
    if grounding_mode not in KnowledgeTreeBuild.GroundingMode.values:
        raise InvariantViolationError(f'unsupported grounding mode: {grounding_mode!r}')
    tracks = ('canonical',) if grounding_mode == 'canonical_import' else ('auto', 'fast', 'full')
    if build_track not in tracks:
        raise InvariantViolationError(f'unsupported requested track: {build_track!r}')
    build = KnowledgeTreeBuild.objects.create(
        subject=subject, archetype=archetype_override, created_by=created_by,
        requirements=requirements or {}, learner_signal=learner_signal or {},
        requires_ulr=ulr_enabled(), project=project,
        primary_source=sources[0] if sources else None, build_track=build_track,
        grounding_mode=grounding_mode,
    )
    build.sources.add(*sources)
    return build


def _linked_sources(build):
    return list(build.sources.order_by('created_at', 'pk').prefetch_related('chunks'))


def _values(data, fields):
    return {field: data[field] for field in fields if field in data}


def _row_values(row, fields):
    return {field: getattr(row, field) for field in fields}


def _upsert(model, existing, key, **fields):
    row = existing.pop(key, None)
    if row is None:
        return model.objects.create(**fields)
    changes = {field: value for field, value in fields.items() if getattr(row, field) != value}
    if changes:
        for field, value in changes.items():
            setattr(row, field, value)
        row.save(update_fields=changes.keys())
    return row


def _write_graph(build, result, *, updating=False):
    # Keep existing database identities during grafts. Study progress, public assets
    # and micro-lessons reference these rows independently of the graph relations.
    modules = {}
    old_modules = {row.code: row for row in build.modules.all()} if updating else {}
    for data in result.modules:
        code = data['code']
        parent = modules[data['parent_code']] if data['parent_code'] else None
        modules[code] = _upsert(TreeModule, old_modules, code, build_id=build.pk, code=code,
                                parent_id=parent.pk if parent else None, **_values(data, MODULE_FIELDS))

    atoms = {}
    old_atoms = {row.code: row for row in build.atoms.all()} if updating else {}
    for data in result.atoms:
        code = data['code']
        atoms[code] = _upsert(TreeAtomPoint, old_atoms, code, build_id=build.pk, code=code,
                              module_id=modules[data['module_code']].pk, **_values(data, ATOM_FIELDS))

    old_atom_edges = {}
    if updating:
        old_atom_edges = {(row.from_atom_id, row.to_atom_id, row.edge_strength): row
                          for row in build.atom_edges.all()}
    for data in result.atom_edges:
        a, b = (atoms[data[field]].pk for field in ('from_atom', 'to_atom'))
        _upsert(TreeAtomEdge, old_atom_edges, (a, b, data['edge_strength']), build_id=build.pk,
                from_atom_id=a, to_atom_id=b, **_values(data, ATOM_EDGE_FIELDS))

    old_blocks = {row.code: row for row in build.blocks.all()} if updating else {}
    old_steps, old_assignments = {}, {}
    if updating:
        old_steps = {(row.block_id, row.step_index): row for row in BlockStep.objects.filter(block__build=build)}
        old_assignments = {row.atom_id: row for row in BlockStepAtom.objects.filter(step__block__build=build)}
    blocks, steps, memberships = {}, {}, {}
    for order, data in enumerate(result.blocks):
        code = data['code']
        plan = result.plans[code]
        block = _upsert(LearningBlock, old_blocks, code, build_id=build.pk, code=code, order=order,
                        narrative_summary=plan['narrative_summary'], **_values(data, BLOCK_FIELDS))
        blocks[code] = block
        for step in plan['steps']:
            index = step['step_index']
            row = _upsert(BlockStep, old_steps, (block.pk, index), block_id=block.pk, step_index=index,
                          **_values(step, STEP_FIELDS))
            steps[code, index] = row
            for field, membership in (('core_atoms', 'core'), ('extension_atoms', 'extension')):
                for position, atom_code in enumerate(step[field]):
                    atom = atoms[atom_code]
                    _upsert(BlockStepAtom, old_assignments, atom.pk, step_id=row.pk, atom_id=atom.pk,
                            membership_type=membership, position=position)
                    memberships[atom_code] = block

    old_edges = {}
    if updating:
        old_edges = {frozenset((row.from_block_id, row.to_block_id)): row for row in build.block_edges.all()}
    retained_edges = {}
    for data in result.block_edges:
        a, b = (blocks[data[field]].pk for field in ('from_block', 'to_block'))
        key = frozenset((a, b))
        row = _upsert(BlockEdge, old_edges, key, build_id=build.pk, from_block_id=a, to_block_id=b,
                      **_values(data, BLOCK_EDGE_FIELDS))
        if row.is_retained:
            retained_edges[a, b] = row
            if row.edge_kind == 'bidirectional':
                retained_edges[b, a] = row

    old_interfaces = {}
    if updating:
        old_interfaces = {(row.from_atom_id, row.to_atom_id): row for row in build.cross_block_interfaces.all()}
    for data in result.interfaces:
        a, b = (blocks[data[field]].pk for field in ('from_block', 'to_block'))
        source, target = (atoms[data[field]].pk for field in ('from_atom', 'to_atom'))
        index = data['target_step_index']
        edge = retained_edges.get((a, b))
        _upsert(CrossBlockInterface, old_interfaces, (source, target), build_id=build.pk,
                block_edge_id=edge.pk if edge else None, from_atom_id=source, to_atom_id=target,
                from_block_id=a, to_block_id=b, target_step_id=steps[data['to_block'], index].pk,
                target_step_index=index, **_values(data, INTERFACE_FIELDS))

    if old_modules or old_atoms or old_blocks or old_assignments:
        raise InvariantViolationError('incremental graft cannot remove existing modules, atoms or blocks')
    for model, obsolete in ((CrossBlockInterface, old_interfaces), (BlockEdge, old_edges),
                            (TreeAtomEdge, old_atom_edges), (BlockStep, old_steps)):
        if obsolete:
            model.objects.filter(pk__in=[row.pk for row in obsolete.values()]).delete()
    return atoms, memberships


def _locked_sources(sources):
    versions = {source.pk: source.updated_at for source in sources}
    rows = list(ProjectSource.objects.select_for_update().filter(pk__in=versions).order_by('pk').prefetch_related('chunks'))
    if len(rows) != len(versions) or any(
        row.updated_at != versions[row.pk] or row.status != ProjectSource.Status.READY for row in rows
    ):
        raise GraftConflictError('构建所用的资料已更新或移除，请重新执行。')
    return rows


def _write_evidence(build, result, atoms, memberships, sources, corpus, *, updating=False):
    source_by_id = {str(source.pk): source for source in sources}
    chunks = {(str(source.pk), chunk.chunk_index): chunk for source in sources for chunk in source.chunks.all()}
    cited_chunks = {
        key: chunks[(str(document['source_id']), int(key.split('#C', 1)[1]))]
        for document in result.sources if str(document['source_id']) in source_by_id
        for key in document['cite_keys']
    }
    snapshot = {(chunk.source_id, chunk.chunk_index): chunk for chunk in corpus.chunks}
    by_node = {
        (str(source.pk), node['node_id']): node
        for source in sources for node in flatten_toc_nodes(source.toc_tree)
    }
    def evidence_key(row):
        return row.project_source_id, row.block_id, row.atom_id, row.source_node_id, row.source_chunk_id

    existing = {}
    if updating:
        # Grafting can promote a suggestion that already has the citation's unique key.
        existing = {evidence_key(row): row for row in build.source_alignments.filter(
            project_source__in=sources, atom__isnull=False, source_chunk__isnull=False,
        )}
    rows, promoted = [], []
    now = timezone.now()
    for data in result.atoms:
        atom = atoms[data['code']]
        for key in data['evidence_chunk_keys']:
            if key not in cited_chunks:
                # Grafts supply only the new sources to this write.
                continue
            chunk = cited_chunks[key]
            source_id = str(chunk.source_id)
            source = source_by_id[source_id]
            original = snapshot[source_id, chunk.chunk_index]
            if chunk.content != original.content:
                raise GraftConflictError('构建所用的资料内容已更新，请重新执行。')
            node = by_node.get((source_id, original.section_node_id), {})
            evidence = SourceAlignment(
                build=build, project_source=source, source_chunk=chunk,
                block=memberships[data['code']], atom=atom,
                source_node_id=original.section_node_id,
                section_title=(node.get('title') or chunk.heading or source.title)[:240],
                locator=original.locator_label[:160], source_url=(node.get('url') or source.source_url)[:1000],
                excerpt_quote=clean_resource_excerpt(chunk.content, max_len=300),
                alignment_role=_default_role_for_source(source.source_type),
                match_reason=MOTHER_TREE_EVIDENCE_REASON, confidence=1.0,
            )
            if prior := existing.get(evidence_key(evidence)):
                prior.match_reason = evidence.match_reason
                prior.confidence = evidence.confidence
                prior.updated_at = now
                promoted.append(prior)
            else:
                rows.append(evidence)
    SourceAlignment.objects.bulk_create(rows)
    SourceAlignment.objects.bulk_update(promoted, ('match_reason', 'confidence', 'updated_at'))
    if updating:
        prior_chunks = {(row.atom_id, row.source_chunk_id) for row in existing.values()}
        mark_lessons_for_new_evidence(build, {
            row.atom_id for row in rows if (row.atom_id, row.source_chunk_id) not in prior_chunks
        })


@transaction.atomic
def _persist(build, result, *, corpus=None, sources=()):
    """Atomically publish an engine result or a validated canonical import."""
    if corpus is not None:
        validate_result_storage(result)
    locked = KnowledgeTreeBuild.objects.select_for_update().get(pk=build.pk)
    if build.run_id is not None and (locked.run_id != build.run_id or locked.status != build.status):
        raise StaleBuildAttempt('build changed before publication')
    if locked.status != build.status or set(locked.sources.values_list('pk', flat=True)) != {source.pk for source in sources}:
        raise GraftConflictError('构建状态或关联资料已更新，请重新执行。')
    sources = _locked_sources(sources)
    atoms, memberships = _write_graph(build, result)
    if corpus is not None and result.track in ('fast', 'full'):
        _write_evidence(build, result, atoms, memberships, sources, corpus)
    build.stats = result.stats
    build.archetype = result.archetype
    build.dispatch_profile = get_profile(result.archetype).as_dict()
    if build.grounding_mode != 'canonical_import':
        build.build_track = result.track
        build.grounding_mode = 'source_grounded' if result.track in ('fast', 'full') else 'ungrounded'
    build.status = KnowledgeTreeBuild.Status.COMPLETED
    build.completed_at = timezone.now()
    build.current_stage = 'completed'
    build.error_message = ''
    build.stop_reason = ''
    build.run_id = None
    build.planned_blocks = build.completed_blocks = result.stats['block_count']
    build.last_progress_at = build.completed_at
    build.checkpoint = {}
    build.save(update_fields=[
        'status', 'completed_at', 'current_stage', 'error_message', 'checkpoint', 'stats',
        'archetype', 'dispatch_profile', 'grounding_mode', 'build_track', 'updated_at',
        'stop_reason', 'run_id', 'planned_blocks', 'completed_blocks', 'last_progress_at',
    ])


class BuildCheckpoint(dict):
    def __init__(self, build, deadline=None):
        if build.run_id is None:
            raise InvariantViolationError('build checkpoint requires an active run')
        super().__init__(build.checkpoint)
        self.build = build
        self.run_id = build.run_id
        self.deadline = deadline
        self.replayed = True
        self.owner_checks = local()

    def _owner(self):
        return KnowledgeTreeBuild.objects.filter(pk=self.build.pk, status='RUNNING', run_id=self.run_id)

    def _locked_owner(self):
        locked = self._owner().select_for_update().first()
        if locked is None:
            raise StaleBuildAttempt('build ownership changed')
        return locked

    def check_owner(self):
        now = monotonic()
        if now >= getattr(self.owner_checks, 'next_check', 0.0):
            if not self._owner().exists():
                raise StaleBuildAttempt('build ownership changed')
            self.owner_checks.next_check = now + 1

    def expired(self):
        return self.deadline is not None and monotonic() >= self.deadline

    def check_window(self):
        if self.expired():
            raise WorkerTimeWindowExceeded('worker time window exhausted')

    def enter_stage(self, name):
        self.check_window()
        if not self._owner().update(current_stage=name, updated_at=timezone.now()):
            raise StaleBuildAttempt('build ownership changed')
        self.build.current_stage = name

    def _write_snapshot(self, locked, value):
        stages = value[mother_tree_engine.CHECKPOINT_KEY]['stages']
        locked.checkpoint = value
        locked.planned_blocks = len(stages.get('blocks_and_graph', {}).get('blocks', ()))
        locked.completed_blocks = len(stages.get('block_internals', {}))
        locked.last_progress_at = timezone.now()
        locked.save(update_fields=['checkpoint', 'planned_blocks', 'completed_blocks', 'last_progress_at', 'updated_at'])
        self.clear()
        self.update(value)
        self.replayed = False

    def __setitem__(self, key, value):
        with transaction.atomic():
            locked = self._locked_owner()
            snapshot = {key: value}
            if CONTINUATION_KEY in locked.checkpoint:
                snapshot[CONTINUATION_KEY] = locked.checkpoint[CONTINUATION_KEY]
            self._write_snapshot(locked, snapshot)

    @transaction.atomic
    def begin_block(self, fingerprint, code):
        self.check_window()
        locked = self._locked_owner()
        value = locked.checkpoint
        saved = value[mother_tree_engine.CHECKPOINT_KEY]
        stages = saved['stages']
        internals = stages.get('block_internals', {})
        graph = stages['blocks_and_graph']
        predecessors = mother_tree_engine._predecessors(graph).get(code, ())
        if (saved['fingerprint'] != fingerprint or code not in graph['generation_order']
                or code in internals or not all(source in internals for source in predecessors)):
            raise StaleBuildAttempt('block no longer matches the current checkpoint')
        attempt_id = str(uuid4())
        value.pop('active_block_attempt', None)  # Checkpoints from the serial worker.
        value.setdefault('active_block_attempts', {})[code] = attempt_id
        locked.save(update_fields=['checkpoint', 'updated_at'])
        return attempt_id

    @transaction.atomic
    def save_block(self, fingerprint, code, attempt_id, generated):
        locked = self._locked_owner()
        value = locked.checkpoint
        saved = value[mother_tree_engine.CHECKPOINT_KEY]
        attempts = value.get('active_block_attempts', {})
        if saved['fingerprint'] != fingerprint or attempts.get(code) != attempt_id:
            raise StaleBuildAttempt('block attempt is no longer current')
        saved['stages'].setdefault('block_internals', {})[code] = generated
        del attempts[code]
        self._write_snapshot(locked, value)
        logger.info('Block saved build_id=%s block_code=%s attempt_id=%s', self.build.pk, code, attempt_id)

    def pause(self, *, retry_delay=None):
        from .tasks import dispatch_build_continuation

        with transaction.atomic():
            locked = self._owner().select_for_update().first()
            if locked is not None:
                checkpoint = locked.checkpoint
                count = checkpoint.get(CONTINUATION_KEY, {}).get('count', 0)
                schedule = count < settings.KNOWLEDGE_TREE_MAX_CONTINUATIONS
                state = {'count': count + int(schedule)}
                if schedule:
                    state.update(token=str(self.run_id), dispatched=False)
                    if retry_delay:
                        state['not_before'] = timezone.now().timestamp() + retry_delay
                checkpoint[CONTINUATION_KEY] = state
                checkpoint.pop('active_block_attempts', None)
                checkpoint.pop('active_block_attempt', None)
                locked.status = KnowledgeTreeBuild.Status.PAUSED
                locked.run_id = None
                locked.stop_reason = WORKER_WINDOW_STOP
                locked.error_message = ''
                locked.save(update_fields=['status', 'run_id', 'stop_reason', 'error_message', 'checkpoint', 'updated_at'])
                if schedule:
                    dispatch_build_continuation(locked.pk, state['token'], using=locked._state.db)
                logger.info('Build paused build_id=%s build_run_id=%s continuation_count=%s scheduled=%s',
                            locked.pk, self.run_id, state['count'], schedule)
        self.build.refresh_from_db()

    def stop(self, status, reason, message='', *, request_id=None):
        changed = self._owner().update(status=status, run_id=None, stop_reason=reason, error_message=message,
                                       updated_at=timezone.now())
        if changed:
            logger.info('Build stopped build_id=%s build_run_id=%s status=%s reason=%s request_id=%s',
                        self.build.pk, self.run_id, status, reason, request_id)
        self.build.refresh_from_db()


def run_build(build_id, progress=None, *, redelivered=False, deadline=None, continuation=None):
    if connection.vendor != 'postgresql':
        return _run_build(build_id, progress, redelivered=redelivered, deadline=deadline, continuation=continuation)
    # The database releases the session lock when the worker exits.
    key = build_lock_key(build_id)
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)', [key])
        if not cursor.fetchone()[0]:
            if continuation is not None:
                build = KnowledgeTreeBuild.objects.get(pk=build_id)
                if not can_claim_continuation(build, continuation, redelivered=redelivered):
                    return build
            elif not redelivered:
                build = KnowledgeTreeBuild.objects.only('status', 'requirements').get(pk=build_id)
                if build.status in (KnowledgeTreeBuild.Status.PAUSED, KnowledgeTreeBuild.Status.CANCELLED):
                    return build
                if build.requirements.get('streaming_cold_start') and build.status != KnowledgeTreeBuild.Status.PENDING:
                    return build
                if build.status != KnowledgeTreeBuild.Status.PENDING:
                    raise InvariantViolationError('build is already running')
            cursor.execute('SELECT pg_advisory_lock(%s)', [key])
    try:
        return _run_build(build_id, progress, redelivered=redelivered, deadline=deadline, continuation=continuation)
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)', [key])


@transaction.atomic
def _claim_build(build_id, *, native, resume_running, continuation):
    statuses = KnowledgeTreeBuild.Status
    builds = KnowledgeTreeBuild.objects.filter(pk=build_id)
    changes = dict(status=statuses.RUNNING, run_id=uuid4(), updated_at=timezone.now())
    if native:
        changes['requires_ulr'] = True
    if continuation is not None:
        build = builds.select_for_update().get()
        if ((build.requires_ulr and not native)
                or not can_claim_continuation(build, continuation, redelivered=resume_running)):
            return build, False
        build.checkpoint[CONTINUATION_KEY]['claimed_run_id'] = str(changes['run_id'])
        changes['checkpoint'] = build.checkpoint
        if builds.filter(status=build.status, run_id=build.run_id, updated_at=build.updated_at).update(**changes):
            return builds.get(), True
        return builds.get(), False
    if builds.filter(status=statuses.PENDING).update(**changes):
        return builds.get(), True
    build = builds.first()
    if build is None:
        raise InvariantViolationError('build must be PENDING to start')
    if build.requirements.get('streaming_cold_start'):
        if resume_running and build.status == statuses.RUNNING:
            if builds.filter(status=statuses.RUNNING, run_id=build.run_id).update(**changes):
                return builds.get(), True
        return builds.get(), False
    if build.status in (statuses.PAUSED, statuses.CANCELLED) or (resume_running and build.status == statuses.COMPLETED):
        return build, False
    if resume_running and build.status == statuses.RUNNING and (build.requires_ulr or is_block_first_run(build)):
        if build.checkpoint.get(CONTINUATION_KEY, {}).get('claimed_run_id') == str(build.run_id):
            return build, False
        if builds.filter(status=statuses.RUNNING, run_id=build.run_id).update(**changes):
            return builds.get(), True
        return builds.get(), False
    raise InvariantViolationError('build must be PENDING to start')


def _run_build(build_id, progress, *, redelivered, deadline, continuation):
    native = ulr_enabled()
    resume_running = redelivered and connection.vendor == 'postgresql'
    build, claimed = _claim_build(build_id, native=native, resume_running=resume_running, continuation=continuation)
    if not claimed:
        if redelivered and (state := pending_continuation(build)):
            from .tasks import dispatch_build_continuation

            dispatch_build_continuation(build.pk, state['token'], using=build._state.db)
        return build
    logger.info('Build claimed build_id=%s build_run_id=%s', build.pk, build.run_id)
    with observe_background('ulr' if native else 'legacy', f'build:{build.pk}',
                            build_id=build.pk, build_run_id=build.run_id):
        return _build_stages(build, progress, native=native, deadline=deadline)


def _failure_reason(exc):
    error = exc
    while error is not None:
        category = getattr(error, 'error_category', '')
        if category and category != 'unknown':
            return category
        if getattr(error, 'upstream_status', 0) == 429:
            return 'rate_limit'
        if getattr(error, 'upstream_status', 0) == 503:
            return 'upstream_5xx'
        error = error.__cause__
    if isinstance(exc, (AIResponseError, InvariantViolationError)):
        return 'validation_failed'
    return 'build_failed'


def _build_stages(build, progress, *, native, deadline):
    started = monotonic()
    checkpoint = BuildCheckpoint(build, deadline=deadline)

    def stage(name):
        checkpoint.enter_stage(name)
        runtime_observation.get()['stage'] = name
        if progress:
            progress(name)

    try:
        if build.requires_ulr and not native:
            log_ai_operation('knowledge_tree.worker_guard', False, (monotonic() - started) * 1000, 'runtime_mismatch',
                             metadata={'kind': 'build_local', 'attempts': 0})
            raise InvariantViolationError('build requires an ULR worker')
        if build.requirements.get('streaming_cold_start'):
            from .streaming_seed import run_streaming_seed

            return run_streaming_seed(build, checkpoint, stage)
        if build.checkpoint.keys() - {CONTINUATION_KEY} and mother_tree_engine.CHECKPOINT_KEY not in build.checkpoint:
            if build.checkpoint.get('version') != 1:
                raise InvariantViolationError('unsupported knowledge build checkpoint')
            # The previous engine's stage values cannot be replayed by the IR engine.
            checkpoint.clear()
        sources = _linked_sources(build)
        corpus = source_corpus.build_corpus_from_project_sources(sources)
        if build.grounding_mode == 'source_grounded' and (
            not sources or any(not document.chunks for document in corpus.documents)
        ):
            raise InvariantViolationError(source_corpus.MISSING_SOURCE_TEXT)
        block_concurrency = settings.KNOWLEDGE_TREE_BLOCK_CONCURRENCY
        block_operation = mother_tree_engine.PROMPT_OPERATIONS['block_internals']
        if connection.in_atomic_block or (not native and dsh_generation.enabled(block_operation)):
            block_concurrency = 1
        with provider_scope(deadline=deadline, check_active=checkpoint.check_owner):
            result = mother_tree_engine.run_mother_tree_pipeline(
                subject=build.subject, corpus=corpus, requirements=build.requirements,
                archetype=build.archetype, requested_track=build.build_track,
                checkpoint_store=checkpoint, on_stage=lambda name: stage(STAGE_NAMES[name]),
                on_block_start=checkpoint.begin_block, on_block_complete=checkpoint.save_block,
                block_concurrency=block_concurrency,
            )
        checkpoint.check_window()
        _persist(build, result, corpus=corpus, sources=sources)
        logger.info('Build published build_id=%s build_run_id=%s completed_blocks=%d',
                    build.pk, checkpoint.run_id, build.completed_blocks)
        online_mount = getattr(settings, 'UNIMIND_KB_ONLINE_AUTO_MOUNT', False)
        try:
            from .block_study import auto_mount_internal_resources
            from .public_asset_service import auto_mount_public_assets
            with transaction.atomic():
                auto_mount_internal_resources(build)
                auto_mount_public_assets(build)
            if online_mount:
                from .public_asset_discovery import auto_discover_and_mount_public_assets
                auto_discover_and_mount_public_assets(build)
        except Exception:
            logger.exception('Initial resource matching failed for build %s', build.pk)
        if native and checkpoint.replayed and not online_mount:
            log_ai_operation('knowledge_tree.checkpoint_publication', True, (monotonic() - started) * 1000,
                             metadata={'kind': 'build_local', 'attempts': 0})
        return build
    except StaleBuildAttempt:
        build.refresh_from_db()
        return build
    except Exception as exc:
        reason = _failure_reason(exc)
        if isinstance(exc, (WorkerTimeWindowExceeded, SoftTimeLimitExceeded)) or (
            reason == 'attempt_deadline_exceeded' and checkpoint.expired()
        ):
            checkpoint.pause(retry_delay=getattr(exc, 'retry_delay', None))
            return build
        # Preserve the original exception at the orchestration boundary.
        failure = exc
        if isinstance(exc, AICallError):
            failure = AIResponseError(str(exc))
            failure.request_id = exc.request_id
            failure.error_category = exc.error_category
        message = f'{build.current_stage}: {type(failure).__name__}: {failure}'
        checkpoint.stop(KnowledgeTreeBuild.Status.FAILED, reason, message, request_id=getattr(failure, 'request_id', None))
        if build.status == KnowledgeTreeBuild.Status.CANCELLED:
            return build
        if failure is not exc:
            raise failure from exc
        raise


def _export_tree(build, corpus):
    cite_by_chunk = {(chunk.source_id, chunk.chunk_index): chunk.cite_key for chunk in corpus.chunks}
    evidence = defaultdict(list)
    for atom_id, source_id, chunk_index in build.source_alignments.filter(
        atom__isnull=False, source_chunk__isnull=False, match_reason=MOTHER_TREE_EVIDENCE_REASON,
    ).order_by('id').values_list('atom_id', 'project_source_id', 'source_chunk__chunk_index'):
        key = cite_by_chunk.get((str(source_id), chunk_index))
        if key is not None:
            evidence[atom_id].append(key)

    modules = [
        {'code': row.code, 'parent_code': row.parent.code if row.parent else '', **_row_values(row, MODULE_FIELDS)}
        for row in build.modules.select_related('parent')
    ]
    atoms = []
    for row in build.atoms.select_related('module'):
        values = _row_values(row, ATOM_FIELDS)
        # Older published trees predate the optional rich fields. The IR validator
        # supplies their established defaults and calculates support from surviving chunks.
        for field in ('kind', 'point_question', 'parent_question', 'core_level', 'coverage_tier'):
            if not values[field]:
                values.pop(field)
        keys = evidence[row.pk]
        atoms.append({
            'code': row.code, 'module_code': row.module.code, **values, 'evidence_chunk_keys': keys,
            'grounding_mode': 'source_grounded' if keys else 'ungrounded',
        })

    blocks, plans = [], {}
    queryset = build.blocks.prefetch_related('steps__step_atoms__atom')
    for row in queryset:
        values = _row_values(row, BLOCK_FIELDS)
        values['core_question'] = row.core_question or f'如何理解{row.short_title}？'
        steps = []
        for step in row.steps.all():
            memberships = {'core_atoms': [], 'extension_atoms': []}
            for member in step.step_atoms.all():
                memberships[f'{member.membership_type}_atoms'].append(member.atom.code)
            steps.append({'step_index': step.step_index, **_row_values(step, STEP_FIELDS), **memberships})
        blocks.append({
            'code': row.code, **values,
            'atom_codes': [code for step in steps for field in ('core_atoms', 'extension_atoms') for code in step[field]],
        })
        plans[row.code] = {'narrative_summary': row.narrative_summary, 'steps': steps}

    atom_edges = [
        {'from_atom': row.from_atom.code, 'to_atom': row.to_atom.code, **_row_values(row, ATOM_EDGE_FIELDS)}
        for row in build.atom_edges.select_related('from_atom', 'to_atom').order_by('pk')
    ]
    block_edges = [
        {'from_block': row.from_block.code, 'to_block': row.to_block.code, **_row_values(row, BLOCK_EDGE_FIELDS)}
        for row in build.block_edges.select_related('from_block', 'to_block').order_by('pk')
    ]
    # Historical rows may have been created before explicit step anchoring.
    interfaces = {(row['from_atom'], row['to_atom']): row
                  for row in derive_step_anchored_interfaces(blocks, plans, atom_edges, block_edges)}
    stored = build.cross_block_interfaces.select_related('from_block', 'to_block', 'from_atom', 'to_atom').order_by('pk')
    for row in stored:
        pair = (row.from_atom.code, row.to_atom.code)
        labels = _row_values(row, INTERFACE_FIELDS)
        if row.from_block_id and row.to_block_id and row.target_step_index is not None:
            interfaces[pair] = {
                'from_block': row.from_block.code, 'to_block': row.to_block.code,
                'from_atom': pair[0], 'to_atom': pair[1],
                'target_step_index': row.target_step_index, **labels,
            }
        elif pair in interfaces:
            interfaces[pair].update(labels)
    return {
        'version': IR_VERSION, 'subject': build.subject,
        'track': build.build_track if build.build_track != 'auto' else 'ungrounded',
        'archetype': build.archetype, 'stats': build.stats, 'modules': modules, 'atoms': atoms,
        'atom_edges': atom_edges, 'blocks': blocks, 'plans': plans, 'block_edges': block_edges,
        'interfaces': list(interfaces.values()),
        'sources': [document.to_ref_dict() for document in corpus.documents if document.chunks],
    }


def _graft_summary(build, *, matched=0, atoms=0, blocks=0, sources=()):
    return {
        'build_id': str(build.pk), 'status': build.status, 'matched_atoms_count': matched,
        'grafted_atoms_count': atoms, 'grafted_blocks_count': blocks,
        'updated_source_ids': [str(source.pk) for source in sources],
    }


def run_incremental_graft(build, new_sources, *, ask_fn=None, embed_fn=None):
    """Plan from a stable graph version, then publish the graft in one transaction."""
    with transaction.atomic():
        original = KnowledgeTreeBuild.objects.select_for_update().get(pk=build.pk)
        if original.status != KnowledgeTreeBuild.Status.COMPLETED:
            raise GraftConflictError('仅可为已完成的知识母树追加资料。')
        linked_sources = _linked_sources(original)
        linked_by_id = {source.pk: source for source in linked_sources}
        requested = {source.pk: linked_by_id.get(source.pk, source) for source in new_sources}
        ready_sources = [source for source in linked_sources if source.status == ProjectSource.Status.READY]
        corpus = source_corpus.build_corpus_from_project_sources(ready_sources)
        existing_ir = _export_tree(original, corpus)
        new_sources = incremental_graft.ungrounded_sources(existing_ir, requested.values())
        if not new_sources:
            return _graft_summary(original)

    new_corpus = source_corpus.build_corpus_from_project_sources(new_sources)
    if any(not document.chunks for document in new_corpus.documents):
        raise GraftSourceError(source_corpus.MISSING_SOURCE_TEXT)
    old_evidence = {atom['code']: set(atom['evidence_chunk_keys']) for atom in existing_ir['atoms']}
    native = ulr_enabled()
    if original.requires_ulr and not native:
        raise GraftConflictError('此知识母树需要启用 ULR 才能追加资料。')
    with observe_background('ulr' if native else 'legacy', f'build:{build.pk}:graft'):
        runtime_observation.get()['stage'] = 'incremental_graft'
        graft = incremental_graft.plan_and_apply_incremental_graft(
            existing_ir, new_corpus, ask_fn=ask_fn, embed_fn=embed_fn, requirements=original.requirements,
        )
    result = load_and_validate_canonical_ir(graft.tree_ir)
    validate_result_storage(result)
    matched = sum(
        bool(set(atom['evidence_chunk_keys']) - old_evidence[atom['code']])
        for atom in result.atoms if atom['code'] in old_evidence
    )
    with transaction.atomic():
        locked = KnowledgeTreeBuild.objects.select_for_update().get(pk=build.pk)
        if (locked.status != original.status or locked.version != original.version
                or set(locked.sources.values_list('pk', flat=True)) != linked_by_id.keys()):
            raise GraftConflictError('知识母树或关联资料已更新，请重新追加。')
        current_sources = _locked_sources([*ready_sources, *new_sources])
        new_ids = {source.pk for source in new_sources}
        current_new = [source for source in current_sources if source.pk in new_ids]
        atoms, memberships = _write_graph(locked, result, updating=True)
        _write_evidence(locked, result, atoms, memberships, current_new, new_corpus, updating=True)
        locked.sources.add(*current_new)
        locked.version += 1
        locked.stats = result.stats
        locked.planned_blocks = locked.completed_blocks = result.stats['block_count']
        locked.last_progress_at = timezone.now()
        locked.save(update_fields=['version', 'stats', 'planned_blocks', 'completed_blocks', 'last_progress_at', 'updated_at'])
    build.version, build.stats = locked.version, locked.stats
    return _graft_summary(
        locked, matched=matched, atoms=graft.graft_diff['added_atom_count'],
        blocks=len(graft.graft_diff['added_blocks']), sources=new_sources,
    )
