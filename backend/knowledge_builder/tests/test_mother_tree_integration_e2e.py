"""WorkBench sources through the real API, worker, publication and graft."""

import json
from datetime import UTC, datetime
from threading import Barrier, Event, get_ident
from uuid import uuid4

import numpy as np
import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.urls import reverse
from kombu.exceptions import OperationalError
from rest_framework.test import APIClient

from ai_assistant.models import ConversationProject, ProjectSource, ProjectSourceChunk
from ai_assistant.services import dsh_generation
from ai_engine.service import AICallError
from knowledge_builder import embedding_client, incremental_graft, mother_tree_engine, pipeline, tasks
from knowledge_builder.build_state import CONTINUATION_KEY
from knowledge_builder.exceptions import AIResponseError, StaleBuildAttempt, WorkerTimeWindowExceeded
from knowledge_builder.models import AtomMicroLesson, BlockResource, KnowledgeTreeBuild, SourceAlignment
from knowledge_builder.source_alignment import MOTHER_TREE_EVIDENCE_REASON
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL
from knowledge_builder.tasks import build_knowledge_tree
from knowledge_builder.tests.test_canonical_ir import curated_payload  # noqa: F401
from knowledge_builder.tests.test_pipeline_e2e import SemanticFixture


pytestmark = pytest.mark.django_db(transaction=True)

BUILD_LIST = '/api/knowledge-builder/'
SUMMARY_FIELDS = {
    'id', 'subject', 'status', 'current_stage', 'build_track', 'grounding_mode',
    'project_id', 'source_ids', 'version', 'stats', 'error_message', 'created_at',
    'completed_at', 'can_resume', 'planned_blocks', 'completed_blocks', 'last_progress_at', 'stop_reason',
}
NAMES = ('流动性定义', '期限定义', '票据市场', '回购机制', '中央银行资产', '银行负债')
NEW_NAMES = ('场景现金流', '连续折现')


def build_url(build_id, suffix=''):
    return f'{BUILD_LIST}{build_id}/{suffix}'


def workbench_source(client, project, title, content):
    response = client.post(reverse('project-source-import', args=[project.pk]), {
        'kind': 'text', 'title': title, 'content': content,
    }, format='json')
    assert response.status_code == 201, response.data
    assert response.data['status'] == 'ready'
    return ProjectSource.objects.get(pk=response.data['id'])


class WorkbenchModel(SemanticFixture):
    def __init__(self):
        super().__init__()
        self.profile = 'institution_mechanism_theory'
        self.requests = []

    def ask(self, prompt, payload, operation):
        self.requests.append((prompt, payload))
        if prompt == 'incremental_graft':
            return {
                'assignments': [{'cite_key': chunk['cite_key'], 'block_code': 'B99'} for chunk in payload['chunks']],
                'new_blocks': [{
                    'code': 'B99', 'short_title': '现金流折现应用', 'core_question': '如何折现现金流？',
                    'module_code': 'M1',
                }],
                'block_edges': [dict(from_block='B01', to_block='B99', directness_score=4,
                                     rationale='理解流动性后分析折现情景')],
            }
        return super().ask(prompt, payload, operation)

    def atom_names(self, block, chunks):
        if block['code'] == 'B99':
            return NEW_NAMES
        if block['code'] == 'B01':
            return NAMES[:3]
        if block['code'] == 'B02':
            return NAMES[3:]
        return super().atom_names(block, chunks)

    def evidence_keys(self, name, chunks):
        if name in NEW_NAMES:
            return [chunk['cite_key'] for chunk in chunks if name in chunk['content']]
        return super().evidence_keys(name, chunks)

    def block_internals(self, payload):
        result = super().block_internals(payload)
        for atom in result['atoms']:
            atom.update(kind='概念', goal_type='概念辨析')
        return result


@pytest.fixture
def worker(settings, monkeypatch):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_KB_ONLINE_AUTO_MOUNT = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('knowledge_builder.public_asset_resolvers.load_seed_public_assets', lambda *a, **k: [])
    model = WorkbenchModel()

    def embed(texts):
        names = [*NAMES, *NEW_NAMES]
        return np.eye(len(names) + 1)[[
            next((i for i, name in enumerate(names) if name in text), len(names)) for text in texts
        ]]

    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    monkeypatch.setattr(incremental_graft, '_default_ask', model.ask)
    monkeypatch.setattr(embedding_client, '_request_batch', embed)
    submissions = []
    monkeypatch.setattr(build_knowledge_tree, 'delay', submissions.append)
    return model, submissions


@pytest.fixture
def project(user):
    return ConversationProject.objects.create(user=user, name='货币银行学工作台')


def request_build(client, project, sources, submissions, **payload):
    response = client.post(BUILD_LIST, {
        'project_id': project.pk, 'source_ids': [str(source.pk) for source in sources], **payload,
    }, format='json')
    assert response.status_code == 202, response.data
    assert SUMMARY_FIELDS <= response.data.keys()
    assert response.data['project_id'] == project.pk
    assert response.data['version'] == 1
    assert set(response.data['source_ids']) == {str(source.pk) for source in sources}
    assert response.data['status'] == 'PENDING'
    assert response.data['planned_blocks'] == response.data['completed_blocks'] == 0
    assert response.data['last_progress_at'] is None
    assert submissions.pop(0) == response.data['id']
    return response.data


@pytest.mark.parametrize(('preference', 'track', 'source_count'), [
    ('auto', 'fast', 1), ('full', 'full', 2), ('fast', 'ungrounded', 0),
])
def test_workbench_build_publishes_graph_and_sources(auth_client, project, worker, preference, track, source_count):
    model, submissions = worker
    sources = [workbench_source(auth_client, project, f'教材{i}', f'# 第{i}章\n\n货币与银行。')
               for i in range(1, source_count + 1)]
    explicit = {} if sources else {'subject': '通用金融主题'}
    queued = request_build(auth_client, project, sources, submissions, build_track=preference, **explicit)
    assert queued['subject'] == (sources[0].title if sources else explicit['subject'])
    build_id = queued['id']
    assert build_knowledge_tree(build_id) == build_id

    status = auth_client.get(build_url(build_id, 'status/')).data
    detail = auth_client.get(build_url(build_id)).data
    rows = auth_client.get(BUILD_LIST, {'project': project.pk}).data
    assert [row['id'] for row in rows] == [build_id]
    block_count = source_count or 10
    for summary in (status, detail, *rows):
        assert SUMMARY_FIELDS <= summary.keys()
        assert summary['status'] == 'COMPLETED'
        assert summary['current_stage'] == 'completed'
        assert summary['build_track'] == track
        assert summary['grounding_mode'] == ('source_grounded' if sources else 'ungrounded')
        assert summary['stats']['atom_count'] == 3 * block_count
        assert summary['stats']['block_count'] == block_count
        assert summary['planned_blocks'] == summary['completed_blocks'] == block_count
        assert summary['last_progress_at'] and summary['stop_reason'] == ''
        assert set(summary['source_ids']) == {str(source.pk) for source in sources}
    assert all(row['kind'] == '概念' and row['overview_role'] == 'concrete' for row in detail['atoms'])
    assert all(row['point_question'] and row['parent_question'] and row['covered_concepts']
               for row in detail['atoms'])
    assert all({'core_level', 'coverage_tier'} <= row.keys() for row in detail['atoms'])
    assert all(row['core_question'] and len(row['steps']) == 2 for row in detail['blocks'])
    assert model.calls['plan_blocks'] == int(not sources)
    assert model.calls['plan_source_blocks'] == int(bool(sources))
    assert model.calls['grounded_block_internals' if sources else 'block_internals'] == block_count
    assert model.calls['interblock_review'] == int(block_count > 1)
    assert len(detail['atom_edges']) == 2 * block_count
    memberships = {
        membership['atom']: block['id']
        for block in detail['blocks'] for step in block['steps'] for membership in step['step_atoms']
    }
    for edge in detail['atom_edges']:
        assert memberships[edge['from_atom']] == memberships[edge['to_atom']]

    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    assert build.checkpoint == {}
    drawer = auth_client.get(build_url(build_id, 'sources/')).data
    alignments = [row for item in drawer['sources'] for row in item['alignments']]
    chunks = {chunk.pk: chunk for source in sources for chunk in source.chunks.all()}
    if sources:
        assert build.primary_source_id == sources[0].pk
        assert {row['source_chunk_id'] for row in alignments} == chunks.keys()
        grounded_atom = next(row for row in detail['atoms'] if row['name'] == NAMES[0])
        assert grounded_atom['source_support_count'] == 1
        prompts = [payload for name, payload in model.requests if name == 'grounded_block_internals']
        assert len(prompts) == source_count
        assert {frozenset(chunk['source_id'] for chunk in payload['chunks']) for payload in prompts} == {
            frozenset([str(source.pk)]) for source in sources
        }
        assert {row['atom'] for row in alignments} == {row['id'] for row in detail['atoms']}
        for row in alignments:
            chunk = chunks[row['source_chunk_id']]
            assert row['project_source_id'] == str(chunk.source_id)
            assert row['source_node_id'] == chunk.section_node_id
            assert row['locator'] == chunk.locator_label
            assert row['excerpt_quote'] and row['excerpt_quote'] in ' '.join(chunk.content.split())
        lesson = auth_client.get(build_url(build_id, f"atoms/{grounded_atom['id']}/micro-lesson/")).data
        assert lesson['is_source_grounded'] is True
        assert {row['source_chunk_id'] for row in lesson['citations']} == set(sources[0].chunks.values_list('pk', flat=True))
        assert not AtomMicroLesson.objects.filter(build=build).exists()
    else:
        assert alignments == []
        assert all(row['source_support_count'] == 0 for row in detail['atoms'])

    assert len(detail['interfaces']) == block_count - 1
    for interface in detail['interfaces']:
        assert interface['block_edge'] is not None
        assert interface['target_step_index'] == 2
        target_block = next(row for row in detail['blocks'] if row['id'] == interface['to_block'])
        step = target_block['steps'][interface['target_step_index'] - 1]
        assert step['id'] == interface['target_step']
        assert interface['to_atom'] in {row['atom'] for row in step['step_atoms']}


def test_resume_uses_persisted_engine_checkpoint(auth_client, project, worker, monkeypatch):
    model, submissions = worker
    build_id = request_build(auth_client, project, [], submissions, subject='续建测试')['id']

    def interrupted(prompt, payload, operation):
        if prompt == 'repair_block_edges':
            assert 'R5 ' in str(payload['validation_errors'])
            first = payload['atom_edges'][0]
            assert first['relation_label'] == '包含'
            return {'remove': [], 'upsert': [{**first, 'relation_label': '比较输入'}]}
        if prompt != 'block_internals':
            return model.ask(prompt, payload, operation)
        if payload['block']['code'] == 'B02':
            raise RuntimeError('worker interrupted')
        result = model.ask(prompt, payload, operation)
        result['atom_edges'][0]['relation_label'] = '包含'
        return result

    monkeypatch.setattr(mother_tree_engine, '_default_ask', interrupted)
    with pytest.raises(RuntimeError, match='worker interrupted'):
        build_knowledge_tree(build_id)
    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    assert build.status == 'FAILED'
    assert build.current_stage == 'block_internals'
    checkpoint = build.checkpoint[mother_tree_engine.CHECKPOINT_KEY]['stages']
    assert 'blocks_and_graph' in checkpoint
    assert set(checkpoint['block_internals']) == {'B01'}
    saved_edge = checkpoint['block_internals']['B01']['atom_edges'][0]
    assert saved_edge['relation_label'] == '比较输入'
    assert not build.atoms.exists()
    assert auth_client.get(build_url(build_id, 'status/')).data['can_resume']
    response = auth_client.post(build_url(build_id, 'resume/'))
    assert response.status_code == 202, response.data
    assert submissions.pop() == build_id
    model.requests.clear()
    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    build_knowledge_tree(build_id)
    assert [(name, payload['block']['code']) for name, payload in model.requests] == [
        ('block_internals', f'B{i:02}') for i in range(2, 11)
    ]
    assert auth_client.get(build_url(build_id, 'status/')).data['status'] == 'COMPLETED'
    published_edge = build.atom_edges.get(from_atom__code='B01-A1', to_atom__code='B01-A2')
    assert published_edge.relation_label == '比较输入'


def test_cancel_during_model_call_keeps_last_completed_block(auth_client, project, worker, monkeypatch):
    model, submissions = worker
    build_id = request_build(auth_client, project, [], submissions, subject='取消在途构建')['id']
    recorded_status = {}

    def cancel_mid_call(prompt, payload, operation):
        result = model.ask(prompt, payload, operation)
        if prompt == 'block_internals' and payload['block']['code'] == 'B02':
            previous = auth_client.get(build_url(build_id, 'status/')).data
            assert (previous['status'], previous['planned_blocks'], previous['completed_blocks']) == ('RUNNING', 10, 1)
            response = auth_client.post(build_url(build_id, 'cancel/'))
            assert response.status_code == 200
            assert response.data['last_progress_at'] == previous['last_progress_at']
            recorded_status.update(response.data)
        return result

    monkeypatch.setattr(mother_tree_engine, '_default_ask', cancel_mid_call)
    assert build_knowledge_tree(build_id) == build_id

    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    saved = build.checkpoint[mother_tree_engine.CHECKPOINT_KEY]['stages']['block_internals']
    assert set(saved) == {'B01'}
    status = auth_client.get(build_url(build_id, 'status/')).data
    assert status == recorded_status
    assert (status['status'], status['stop_reason'], status['completed_blocks']) == ('CANCELLED', 'user_cancelled', 1)
    assert not status['can_resume'] and not build.blocks.exists()
    assert [payload['block']['code'] for name, payload in model.requests if name == 'block_internals'] == ['B01', 'B02']


@pytest.mark.parametrize('runtime', ['ulr', 'legacy'], ids=['standalone-ulr', 'ulr-prototype'])
def test_parallel_branches_checkpoint_independently_before_join(worker, settings, monkeypatch, runtime):
    model, _ = worker
    settings.UNIMIND_LEARNING_RUNTIME = runtime
    settings.DEBUG = True
    settings.UNIMIND_ULR_PROTOTYPE = runtime == 'legacy'
    settings.KNOWLEDGE_TREE_BLOCK_CONCURRENCY = 2
    settings.UNIMIND_DSH_GENERATION_ENABLED = True
    build = pipeline.create_build('并行分支发布')
    branches = Barrier(2, timeout=5)
    right_saved = Event()
    save_block = pipeline.BuildCheckpoint.save_block

    def ask(name, payload, operation):
        if name == 'interblock_review':
            first, left, right, join, *tail = [block['code'] for block in payload['blocks']]
            edges = [(first, left), (first, right), (left, join), (right, join), *zip([join, *tail], tail)]
            return {'entry_blocks': [first], 'edges': [
                {'from_block': source, 'to_block': target, 'edge_kind': 'unidirectional',
                 'rationale': '以前置步骤的结论开始学习后续内容。', 'directness_score': 4}
                for source, target in edges
            ]}
        if name == 'block_internals':
            code = payload['block']['code']
            if code in ('B02', 'B03'):
                branches.wait()
            if code == 'B02':
                assert right_saved.wait(5)
            if code == 'B04':
                assert {row['code'] for row in payload['predecessors']} == {'B02', 'B03'}
                stored = KnowledgeTreeBuild.objects.get(pk=build.pk).checkpoint
                assert set(stored[mother_tree_engine.CHECKPOINT_KEY]['stages']['block_internals']) == {
                    'B01', 'B02', 'B03',
                }
        return model.ask(name, payload, operation)

    def observe_save(self, fingerprint, code, attempt, result):
        save_block(self, fingerprint, code, attempt, result)
        if code == 'B03':
            assert self['active_block_attempts'].keys() == {'B02'}
            right_saved.set()

    monkeypatch.setattr(mother_tree_engine, '_default_ask', ask)
    monkeypatch.setattr(pipeline.BuildCheckpoint, 'save_block', observe_save)
    build_knowledge_tree(str(build.pk))
    build.refresh_from_db()
    assert build.status == 'COMPLETED' and build.completed_blocks == 10
    assert list(build.blocks.order_by('pk').values_list('code', flat=True)) == [f'B{i:02}' for i in range(1, 11)]


def test_legacy_dsh_generates_blocks_serially(worker, settings, monkeypatch):
    model, _ = worker
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_DSH_GENERATION_ENABLED = True
    settings.UNIMIND_ULR_PROTOTYPE = False
    settings.KNOWLEDGE_TREE_BLOCK_CONCURRENCY = 2
    assert dsh_generation.enabled('knowledge_tree_block')
    build = pipeline.create_build('共享 DSH 容量下串行构建')
    block_threads = []

    def ask(name, payload, operation):
        if name == 'block_internals':
            block_threads.append(get_ident())
        return model.ask(name, payload, operation)

    monkeypatch.setattr(mother_tree_engine, '_default_ask', ask)
    assert build_knowledge_tree(str(build.pk)) == str(build.pk)
    build.refresh_from_db()
    assert build.status == 'COMPLETED'
    assert block_threads == [get_ident()] * 10


@pytest.mark.parametrize('soft_limit', [False, True], ids=['planned-boundary', 'celery-soft-limit'])
def test_worker_window_retains_progress_and_resumes_next_block(
        auth_client, project, worker, monkeypatch, soft_limit):
    model, submissions = worker
    build_id = request_build(auth_client, project, [], submissions, subject='Worker 窗口续建')['id']
    calls = []
    clock = [100.0]
    save_block = pipeline.BuildCheckpoint.save_block

    def save_and_advance(self, fingerprint, code, attempt_id, snapshot):
        save_block(self, fingerprint, code, attempt_id, snapshot)
        if code == 'B01':
            clock[0] = 221.0

    def ask(prompt, payload, operation):
        if prompt == 'block_internals':
            code = payload['block']['code']
            calls.append(code)
            if soft_limit and code == 'B02':
                raise SoftTimeLimitExceeded()
        return model.ask(prompt, payload, operation)

    monkeypatch.setattr(mother_tree_engine, '_default_ask', ask)
    if soft_limit:
        assert build_knowledge_tree(build_id) == build_id
        assert calls == ['B01', 'B02']
    else:
        monkeypatch.setattr(pipeline, 'monotonic', lambda: clock[0])
        monkeypatch.setattr(mother_tree_engine, 'monotonic', lambda: clock[0])
        monkeypatch.setattr('knowledge_builder.graph_math.monotonic', lambda: clock[0])
        monkeypatch.setattr(tasks, 'monotonic', lambda: clock[0])
        monkeypatch.setattr(pipeline.BuildCheckpoint, 'save_block', save_and_advance)
        build_knowledge_tree.push_request(timelimit=(150, 110))
        try:
            assert build_knowledge_tree.run(build_id) == build_id
        finally:
            build_knowledge_tree.pop_request()
        assert calls == ['B01']

    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    saved = build.checkpoint[mother_tree_engine.CHECKPOINT_KEY]['stages']['block_internals']
    assert set(saved) == {'B01'}
    status = auth_client.get(build_url(build_id, 'status/')).data
    assert (status['status'], status['stop_reason']) == ('PAUSED', 'worker_time_window')
    assert (status['planned_blocks'], status['completed_blocks']) == (10, 1)
    assert status['last_progress_at'] and status['can_resume'] and not build.blocks.exists()

    response = auth_client.post(build_url(build_id, 'resume/'))
    assert response.status_code == 202
    assert submissions.pop() == build_id
    assert response.data['last_progress_at'] == status['last_progress_at']
    model.requests.clear()
    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    assert build_knowledge_tree(build_id) == build_id
    assert [(name, payload['block']['code']) for name, payload in model.requests] == [
        ('block_internals', f'B{i:02}') for i in range(2, 11)
    ]
    status = auth_client.get(build_url(build_id, 'status/')).data
    assert (status['status'], status['completed_blocks'], status['stop_reason']) == ('COMPLETED', 10, '')


def test_late_block_from_timed_out_attempt_is_rejected_after_resume(auth_client, project, worker, monkeypatch):
    model, submissions = worker
    build_id = request_build(auth_client, project, [], submissions, subject='超时与迟到结果')['id']
    attempts, transport_calls = [], []
    begin_block = pipeline.BuildCheckpoint.begin_block

    def capture_attempt(self, fingerprint, code):
        attempt_id = begin_block(self, fingerprint, code)
        if code == 'B02':
            if attempts:
                old_checkpoint, old_fingerprint, old_code, old_attempt_id = attempts[-1]
                current = KnowledgeTreeBuild.objects.get(pk=build_id).checkpoint
                assert (old_fingerprint, old_code) == (fingerprint, code) and old_attempt_id != attempt_id
                with pytest.raises(StaleBuildAttempt):
                    old_checkpoint.save_block(fingerprint, code, old_attempt_id, {})
                assert KnowledgeTreeBuild.objects.get(pk=build_id).checkpoint == current
            attempts.append((self, fingerprint, code, attempt_id))
        return attempt_id

    def interrupted_provider(prompt, payload, operation):
        if prompt == 'block_internals' and payload['block']['code'] == 'B02':
            transport_calls.append(attempts[-1][-1])
            raise AICallError('测试传输空闲', error_category='read_idle_timeout', retryable=True)
        return model.ask(prompt, payload, operation)

    monkeypatch.setattr(pipeline.BuildCheckpoint, 'begin_block', capture_attempt)
    monkeypatch.setattr(mother_tree_engine, '_default_ask', interrupted_provider)
    with pytest.raises(AIResponseError, match='测试传输空闲'):
        build_knowledge_tree(build_id)
    status = auth_client.get(build_url(build_id, 'status/')).data
    assert (status['status'], status['stop_reason'], status['completed_blocks']) == ('FAILED', 'read_idle_timeout', 1)
    assert status['can_resume']
    assert len(attempts) == 1
    assert transport_calls == [attempts[0][-1]] * 3

    assert auth_client.post(build_url(build_id, 'resume/')).status_code == 202
    assert submissions.pop() == build_id
    model.requests.clear()
    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    assert build_knowledge_tree(build_id) == build_id
    assert len({attempt_id for _, _, _, attempt_id in attempts}) == 2
    assert attempts[1][0] is not attempts[0][0]
    assert [(name, payload['block']['code']) for name, payload in model.requests] == [
        ('block_internals', f'B{i:02}') for i in range(2, 11)
    ]
    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    assert build.status == 'COMPLETED' and build.blocks.count() == 10


def test_auto_continuation_enqueues_after_commit_and_respects_generation_and_cap(
        auth_client, project, worker, settings, monkeypatch):
    model, submissions = worker
    settings.KNOWLEDGE_TREE_MAX_CONTINUATIONS = 2
    build_id = request_build(auth_client, project, [], submissions, subject='自动续跑')['id']
    messages = []

    def ask(prompt, payload, operation):
        if prompt == 'block_internals' and payload['block']['code'] == 'B02':
            raise WorkerTimeWindowExceeded('pause at block boundary')
        return model.ask(prompt, payload, operation)

    def enqueue(*, args, retry):
        assert not retry
        paused = KnowledgeTreeBuild.objects.get(pk=build_id)
        assert not transaction.get_connection().in_atomic_block
        assert paused.status == 'PAUSED' and paused.run_id is None
        assert args == (build_id, paused.checkpoint[CONTINUATION_KEY]['token'])
        messages.append(args)

    monkeypatch.setattr(mother_tree_engine, '_default_ask', ask)
    monkeypatch.setattr(build_knowledge_tree, 'apply_async', enqueue)
    with transaction.atomic():
        build_knowledge_tree(build_id)
        assert not messages
    first, = messages
    build_knowledge_tree(*first)
    first, second = messages
    assert first != second
    build_knowledge_tree(*first)
    assert len(messages) == 2
    assert KnowledgeTreeBuild.objects.get(pk=build_id).checkpoint[CONTINUATION_KEY]['token'] == second[1]
    build_knowledge_tree(*second)
    paused = KnowledgeTreeBuild.objects.get(pk=build_id)
    assert paused.status == 'PAUSED' and paused.completed_blocks == 1
    assert paused.checkpoint[CONTINUATION_KEY] == {'count': 2}
    assert len(messages) == 2

    assert auth_client.post(build_url(build_id, 'resume/')).status_code == 202
    assert submissions.pop() == build_id
    build_knowledge_tree(*second)
    assert KnowledgeTreeBuild.objects.get(pk=build_id).status == 'PENDING'
    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    build_knowledge_tree(build_id)
    assert KnowledgeTreeBuild.objects.get(pk=build_id).status == 'COMPLETED'


def test_failed_auto_enqueue_preserves_manual_resume(auth_client, project, worker, monkeypatch, caplog):
    model, submissions = worker
    build_id = request_build(auth_client, project, [], submissions, subject='消息代理故障')['id']

    def pause(*args):
        raise WorkerTimeWindowExceeded('pause before graph')

    def unavailable(**kwargs):
        raise OperationalError('test broker unavailable')

    monkeypatch.setattr(mother_tree_engine, '_default_ask', pause)
    monkeypatch.setattr(build_knowledge_tree, 'apply_async', unavailable)
    build_knowledge_tree(build_id)
    assert 'Could not queue continuation' in caplog.text
    status = auth_client.get(build_url(build_id, 'status/')).data
    assert status['status'] == 'PAUSED' and status['can_resume']
    assert auth_client.post(build_url(build_id, 'resume/')).status_code == 202
    assert submissions.pop() == build_id
    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    build_knowledge_tree(build_id)
    assert KnowledgeTreeBuild.objects.get(pk=build_id).status == 'COMPLETED'


def test_redelivered_task_repairs_lost_postcommit_continuation(worker, monkeypatch):
    model, _ = worker
    build = pipeline.create_build('暂停落库后的消息补发')
    build_id = str(build.pk)
    lost_callbacks, submitted = [], []

    def pause_after_first_block(name, payload, operation):
        if name == 'block_internals' and payload['block']['code'] == 'B02':
            raise WorkerTimeWindowExceeded('pause after first checkpoint', retry_delay=17.5)
        return model.ask(name, payload, operation)

    monkeypatch.setattr(mother_tree_engine, '_default_ask', pause_after_first_block)
    monkeypatch.setattr(build_knowledge_tree, 'apply_async', lambda **kwargs: submitted.append(kwargs))
    with monkeypatch.context() as crashed:
        # Simulate the worker disappearing after the write commits, before on_commit can publish.
        crashed.setattr(tasks.transaction, 'on_commit', lambda callback, **kwargs: lost_callbacks.append(callback))
        assert build_knowledge_tree(build_id) == build_id

    build.refresh_from_db()
    state = build.checkpoint[CONTINUATION_KEY]
    assert build.status == 'PAUSED' and build.completed_blocks == 1
    assert state['dispatched'] is False and state['count'] == 1
    assert not submitted and len(lost_callbacks) == 1

    monkeypatch.setattr(mother_tree_engine, '_default_ask', model.ask)
    model.requests.clear()
    build_knowledge_tree.push_request(delivery_info={'redelivered': True})
    try:
        with monkeypatch.context() as clock:
            redispatch_at = datetime.fromtimestamp(state['not_before'] - 3.5, UTC)
            clock.setattr(tasks.timezone, 'now', lambda: redispatch_at)
            assert build_knowledge_tree.run(build_id) == build_id
            assert build_knowledge_tree.run(build_id) == build_id
    finally:
        build_knowledge_tree.pop_request()
    lost_callbacks[0]()
    message, = submitted
    assert message['args'] == (build_id, state['token'])
    assert message['countdown'] == 4
    assert not model.requests
    build.refresh_from_db()
    assert build.checkpoint[CONTINUATION_KEY] == {**state, 'dispatched': True}

    assert build_knowledge_tree(*message['args']) == build_id
    build.refresh_from_db()
    assert build.status == 'COMPLETED' and build.completed_blocks == 10
    assert [(name, payload['block']['code']) for name, payload in model.requests] == [
        ('block_internals', f'B{i:02}') for i in range(2, 11)
    ]


def test_retry_after_delays_continuation_and_old_delivery_cannot_reclaim_it(worker, monkeypatch):
    build = pipeline.create_build('按上游限流窗口续跑')
    messages = []
    now = tasks.timezone.now()
    monkeypatch.setattr(tasks.timezone, 'now', lambda: now)

    def postpone(*args):
        raise WorkerTimeWindowExceeded('retry does not fit', retry_delay=17.5)

    monkeypatch.setattr(mother_tree_engine, '_default_ask', postpone)
    monkeypatch.setattr(build_knowledge_tree, 'apply_async', lambda **options: messages.append(options))
    build_knowledge_tree(str(build.pk))
    submission, = messages
    assert submission['countdown'] == 18
    _, token = submission['args']
    claimed, started = pipeline._claim_build(build.pk, native=True, resume_running=False, continuation=token)
    assert started and claimed.status == 'RUNNING'
    for stale_token in (None, str(uuid4())):
        stale, started = pipeline._claim_build(build.pk, native=True, resume_running=True, continuation=stale_token)
        assert not started and stale.run_id == claimed.run_id
    recovered, started = pipeline._claim_build(build.pk, native=True, resume_running=True, continuation=token)
    assert started and recovered.run_id != claimed.run_id


def test_multiple_evidence_chunks_can_share_a_section(auth_client, project, worker):
    _, submissions = worker
    source = workbench_source(auth_client, project, '货币与银行', '# 第一章\n\n原文片段一。')
    first = source.chunks.get()
    second = ProjectSourceChunk.objects.create(
        source=source, chunk_index=first.chunk_index + 1, anchor_type=first.anchor_type,
        heading=first.heading, heading_path=first.heading_path, section_node_id=first.section_node_id,
        locator_label='同章下一段', content='原文片段二。',
    )

    build_id = request_build(auth_client, project, [source], submissions)['id']
    build_knowledge_tree(build_id)
    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    point = build.atoms.get(name=NAMES[0])
    assert point.source_support_count == 1
    assert set(point.source_alignments.values_list('source_chunk_id', 'source_node_id')) == {
        (first.pk, first.section_node_id), (second.pk, first.section_node_id),
    }


@pytest.mark.parametrize('prelinked', [False, True], ids=['new-sources', 'linked-but-ungrounded'])
def test_graft_matches_evidence_and_atomically_adds_graph(auth_client, project, worker, prelinked):
    _, submissions = worker
    textbook = workbench_source(auth_client, project, '教材', '# 银行\n\n货币与银行。\n\n# 市场\n\n金融市场。')
    build_id = request_build(auth_client, project, [textbook], submissions)['id']
    build_knowledge_tree(build_id)
    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    pending = ProjectSource.objects.create(
        project=project, user=project.user, source_type='text', title='待解析资料',
    )
    attached = auth_client.post(build_url(build_id, 'sources/'), {
        'project_source_id': str(pending.pk), 'auto_align': False,
    }, format='json')
    assert attached.status_code == 201, attached.data
    atoms_before = set(build.atoms.values_list('pk', flat=True))
    blocks_before = set(build.blocks.values_list('pk', flat=True))
    first_atom = build.atoms.get(name=NAMES[0])
    original_interface = build.cross_block_interfaces.get()
    resource = BlockResource.objects.create(
        build=build, block=build.blocks.first(), title='已收藏的资料', url='https://example.org/reference',
    )
    evidence = workbench_source(auth_client, project, '讲义', f'# {NAMES[0]}\n\n解释{NAMES[0]}的定义与用途。')
    supplement = workbench_source(auth_client, project, '新章节', '# 场景现金流\n\n案例。\n\n# 连续折现\n\n公式。')
    if prelinked:
        build.sources.add(evidence, supplement)
        chunk = evidence.chunks.get()
        prior = build.source_alignments.create(
            project_source=evidence, source_chunk=chunk, source_node_id=chunk.section_node_id,
            atom=first_atom, block=first_atom.block_assignment.step.block,
            section_title=chunk.heading, match_reason='人工确认对齐', is_verified=True, confidence=.8,
        )
    payload = {'source_ids': [str(evidence.pk), str(supplement.pk)]}
    response = auth_client.post(build_url(build_id, 'graft/'), payload, format='json')
    assert response.status_code == 200, response.data
    assert response.data == {
        'build_id': build_id, 'status': 'COMPLETED', 'matched_atoms_count': 1,
        'grafted_atoms_count': 2, 'grafted_blocks_count': 1,
        'updated_source_ids': payload['source_ids'],
    }
    build.refresh_from_db()
    assert build.version == 2
    assert build.stats['atom_count'] == len(atoms_before) + 2
    assert build.stats['block_count'] == len(blocks_before) + 1
    assert atoms_before < set(build.atoms.values_list('pk', flat=True))
    assert blocks_before < set(build.blocks.values_list('pk', flat=True))
    assert build.block_resources.filter(pk=resource.pk).exists()
    first_atom.refresh_from_db()
    assert first_atom.source_support_count == 2
    assert set(first_atom.source_alignments.values_list('project_source_id', flat=True)) == {textbook.pk, evidence.pk}
    if prelinked:
        prior.refresh_from_db()
        assert prior.match_reason == MOTHER_TREE_EVIDENCE_REASON and prior.is_verified
        assert first_atom.source_alignments.get(project_source=evidence).pk == prior.pk
    new_block = build.blocks.get(code='B99')
    assert set(new_block.source_alignments.values_list('source_chunk_id', flat=True)) == set(
        supplement.chunks.values_list('pk', flat=True),
    )
    retained_interface = build.cross_block_interfaces.get(pk=original_interface.pk)
    assert retained_interface.to_atom_id == original_interface.to_atom_id
    assert retained_interface.target_step_id == original_interface.target_step_id
    assert build.cross_block_interfaces.count() == 2
    interface = build.cross_block_interfaces.get(to_block=new_block)
    assert interface.target_step_index == 2
    assert interface.target_step.step_atoms.get().atom_id == interface.to_atom_id
    summary = auth_client.get(build_url(build_id, 'status/')).data
    assert summary['version'] == 2
    assert set(summary['source_ids']) == {str(textbook.pk), str(pending.pk), *payload['source_ids']}

    count = build.source_alignments.count()
    repeat = auth_client.post(build_url(build_id, 'graft/'), payload, format='json')
    assert repeat.status_code == 200, repeat.data
    assert repeat.data == {
        'build_id': build_id, 'status': 'COMPLETED', 'matched_atoms_count': 0,
        'grafted_atoms_count': 0, 'grafted_blocks_count': 0, 'updated_source_ids': [],
    }
    build.refresh_from_db()
    assert build.version == 2 and build.source_alignments.count() == count


def test_graft_rolls_back_graph_if_evidence_write_fails(auth_client, project, worker, monkeypatch):
    _, submissions = worker
    textbook = workbench_source(auth_client, project, '教材', '货币与银行。')
    build_id = request_build(auth_client, project, [textbook], submissions)['id']
    build_knowledge_tree(build_id)
    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    evidence = workbench_source(auth_client, project, '讲义', f'解释{NAMES[0]}的定义与用途。')
    previous_stats = build.stats

    def cannot_write(rows):
        assert rows and rows[0].project_source_id == evidence.pk
        raise IntegrityError('evidence write interrupted')

    monkeypatch.setattr(SourceAlignment.objects, 'bulk_create', cannot_write)
    with pytest.raises(IntegrityError, match='evidence write interrupted'):
        auth_client.post(build_url(build_id, 'graft/'), {'source_ids': [str(evidence.pk)]}, format='json')
    build.refresh_from_db()
    assert build.version == 1 and build.stats == previous_stats
    assert set(build.sources.values_list('pk', flat=True)) == {textbook.pk}
    assert build.atoms.get(name=NAMES[0]).source_support_count == 1


def test_project_filter_and_source_write_boundaries(auth_client, user, admin_user, project, worker):
    _, submissions = worker
    other_project = ConversationProject.objects.create(user=user, name='我的另一个项目')
    foreign_project = ConversationProject.objects.create(user=admin_user, name='其他用户项目')
    other_source = workbench_source(auth_client, other_project, '教材', '我的另一个项目资料')
    pending = ProjectSource.objects.create(project=project, user=user, source_type='text', title='排队中的资料')
    empty = ProjectSource.objects.create(
        project=project, user=user, source_type='text', title='空资料', status='ready',
    )
    scan = ProjectSource.objects.create(project=project, user=user, source_type='pdf', title='扫描件', status='ready')
    scan.chunks.create(
        chunk_index=0, anchor_type='page', locator_label='P.1', page_number=1,
        content='[扫描页 P.1]', metadata={'needs_vision': True},
    )
    foreign_source = ProjectSource.objects.create(
        project=foreign_project, user=admin_user, source_type='text', title='他人资料', status='ready',
    )
    assert auth_client.get(BUILD_LIST, {'project': foreign_project.pk}).status_code == 404
    for source_id, expected in [
        (other_source.pk, 404), (foreign_source.pk, 404), (pending.pk, 400), (scan.pk, 400), (uuid4(), 404),
    ]:
        response = auth_client.post(BUILD_LIST, {
            'project_id': project.pk, 'subject': '主题', 'source_ids': [str(source_id)],
        }, format='json')
        assert response.status_code == expected, response.data
    assert not submissions
    first = request_build(auth_client, project, [], submissions, subject='第一项')['id']
    second = request_build(auth_client, project, [], submissions, subject='第二项')['id']
    request_build(auth_client, other_project, [], submissions, subject='其他项')
    assert [row['id'] for row in auth_client.get(BUILD_LIST, {'project': project.pk}).data] == [second, first]
    response = auth_client.post(build_url(first, 'graft/'), {'source_ids': [str(pending.pk)]}, format='json')
    assert response.status_code == 409, response.data
    build_knowledge_tree(first)
    for source, expected in [(pending, 400), (empty, 400), (scan, 400), (other_source, 404), (foreign_source, 404)]:
        response = auth_client.post(build_url(first, 'graft/'), {'source_ids': [str(source.pk)]}, format='json')
        assert response.status_code == expected, response.data
    foreign_client = APIClient()
    foreign_client.force_authenticate(user=admin_user)
    assert foreign_client.post(build_url(first, 'graft/'), {
        'source_ids': [str(foreign_source.pk)],
    }, format='json').status_code == 404
    assert KnowledgeTreeBuild.objects.get(pk=first).version == 1


def test_workbench_reparse_invalidates_published_and_cached_citations(auth_client, project, worker):
    _, submissions = worker
    source = workbench_source(auth_client, project, '教材', '货币与银行。')
    build_id = request_build(auth_client, project, [source], submissions)['id']
    build_knowledge_tree(build_id)
    evidence = SourceAlignment.objects.filter(build_id=build_id, project_source=source)
    row = evidence.first()
    lesson_url = build_url(build_id, f'atoms/{row.atom_id}/micro-lesson/')
    lesson = auth_client.get(lesson_url).data
    assert lesson['is_source_grounded']
    AtomMicroLesson.objects.create(
        build_id=build_id,
        atom_id=row.atom_id,
        hook_summary='货币让交易双方能用同一个单位报价，并让买入和卖出分开进行。',
        stage_script={
            'schema_version': 'v2',
            'protocol_version': CURRENT_STAGE_PROTOCOL,
            'stages': [{
                'kind': 'asset_sort', 'prompt': '按支付功能归类。',
                'buckets': [
                    {'id': 'payment', 'title': '支付手段', 'sub': '交易中用来付款'},
                    {'id': 'goods', 'title': '普通商品', 'sub': '交易中被购买'},
                ],
                'items': [
                    {'id': 'cash', 'label': '流通中的现金', 'target_bucket_id': 'payment', 'wrong_hint': '现金可以直接支付。'},
                    {'id': 'book', 'label': '一本书', 'target_bucket_id': 'goods', 'wrong_hint': '书是购买的商品。'},
                ],
            }],
        },
        citations=lesson['citations'],
    )
    assert auth_client.get(lesson_url).data['exists']

    # Emulate a dangling citation written before the new chunk deletion policy.
    evidence.filter(pk=row.pk).update(source_chunk_id=None)
    source_url = reverse('project-source-detail', args=[project.pk, source.pk])
    assert auth_client.patch(source_url, {'action': 'retry'}, format='json').status_code == 200
    source.refresh_from_db()
    assert source.status == 'ready'
    assert evidence.count() == 1
    sources = auth_client.get(build_url(build_id, 'sources/')).data['sources']
    assert sources[0]['alignments'] == []
    lesson = auth_client.get(lesson_url).data
    assert not lesson['exists'] and not lesson['citations']


@pytest.mark.parametrize('retained', [True, False])
def test_canonical_import_publishes_public_tree_and_exact_step(auth_client, tmp_path, curated_payload, retained):
    curated_payload['block_edges'][0]['is_retained'] = retained
    path = tmp_path / 'curated.json'
    path.write_text(json.dumps(curated_payload, ensure_ascii=False), encoding='utf-8')
    args = ('import_canonical_mother_tree', '--input', str(path), '--subject', '标准金融母树', '--public')
    call_command(*args)
    build = KnowledgeTreeBuild.objects.get(subject='标准金融母树')
    assert build.created_by_id is None
    detail = auth_client.get(build_url(build.pk)).data
    assert detail['build_track'] == 'canonical'
    assert detail['grounding_mode'] == 'canonical_import'
    assert detail['status'] == 'COMPLETED'
    assert detail['source_ids'] == []
    point = next(row for row in detail['atoms'] if row['code'] == 'MBK-0025')
    assert (point['kind'], point['overview_role'], point['core_level'], point['coverage_tier']) == (
        '公式计算', 'intro', '常考', '通用核心',
    )
    interface = build.cross_block_interfaces.get()
    assert (interface.block_edge_id is not None) == retained
    assert interface.target_step_index == 2
    assert interface.target_step.step_atoms.get().atom.code == 'MBK-0032'
    with pytest.raises(CommandError):
        call_command(*args)
    curated_payload['atoms'][0]['core_level'] = '重点'
    path.write_text(json.dumps(curated_payload, ensure_ascii=False), encoding='utf-8')
    call_command(*args, '--force')
    revision = build.derived_builds.get()
    assert (revision.version, revision.status, revision.subject) == (2, 'COMPLETED', build.subject)
    assert revision.atoms.get(code='MBK-0025').core_level == '重点'
    assert build.atoms.get(code='MBK-0025').core_level == '常考'
