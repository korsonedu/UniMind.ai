"""Exercise Workbench sources, grafts, and canonical import through the API."""

import json
from uuid import uuid4

import numpy as np
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.urls import reverse
from rest_framework.test import APIClient

from ai_assistant.models import ConversationProject, ProjectSource, ProjectSourceChunk
from knowledge_builder import embedding_client, incremental_graft, pipeline
from knowledge_builder.canonical_ir import IR_VERSION, load_and_validate_canonical_ir
from knowledge_builder.models import AtomMicroLesson, BlockResource, KnowledgeTreeBuild, SourceAlignment
from knowledge_builder.source_alignment import MOTHER_TREE_EVIDENCE_REASON
from knowledge_builder.source_corpus import build_corpus_from_project_sources
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL
from knowledge_builder.tasks import build_knowledge_tree
from knowledge_builder.tests.build_fixtures import PROFILE, SemanticFixture
from knowledge_builder.tests.test_canonical_ir import curated_payload  # noqa: F401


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
    def ask(self, prompt, payload, _operation):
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
        assert prompt == 'grounded_block_internals'
        return self.block_internals(payload)

    def atom_names(self, block, chunks):
        assert block['code'] == 'B99'
        return NEW_NAMES

    def evidence_keys(self, name, chunks):
        return [chunk['cite_key'] for chunk in chunks if name in chunk['content']]

    def block_internals(self, payload):
        result = super().block_internals(payload)
        for atom in result['atoms']:
            atom.update(kind='概念', goal_type='概念辨析')
        return result


@pytest.fixture
def submissions(settings, monkeypatch):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    model = WorkbenchModel()

    def embed(texts):
        names = [*NAMES, *NEW_NAMES]
        return np.eye(len(names) + 1)[[
            next((i for i, name in enumerate(names) if name in text), len(names)) for text in texts
        ]]

    monkeypatch.setattr(incremental_graft, '_default_ask', model.ask)
    monkeypatch.setattr(embedding_client, '_request_batch', embed)
    submitted = []

    def enqueue(*, args, queue):
        assert queue == 'high_priority'
        submitted.extend(args)

    monkeypatch.setattr(build_knowledge_tree, 'apply_async', enqueue)
    return submitted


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


def publish_tree(build_id):
    """Publish a small validated graph for tests of completed trees."""
    build = KnowledgeTreeBuild.objects.get(pk=build_id)
    sources = pipeline._linked_sources(build)
    corpus = build_corpus_from_project_sources(sources)
    cite_keys = [chunk.cite_key for chunk in corpus.chunks]
    atoms = [
        {
            'code': f'B{block:02d}-A{index}', 'module_code': 'M1', 'name': name, 'kind': '概念',
            'evidence_chunk_keys': cite_keys,
            'evidence_roles': [{'cite_key': key, 'role': 'primary'} for key in cite_keys],
        }
        for block, names in enumerate((NAMES[:3], NAMES[3:]), 1)
        for index, name in enumerate(names, 1)
    ]
    blocks = [
        {'code': 'B01', 'short_title': '货币与市场', 'core_question': '如何理解货币与市场？'},
        {'code': 'B02', 'short_title': '银行运作', 'core_question': '银行如何运作？'},
    ]
    result = load_and_validate_canonical_ir({
        'version': IR_VERSION, 'subject': build.subject, 'archetype': PROFILE,
        'track': 'fast' if sources else 'ungrounded',
        'modules': [{'code': 'M1', 'title': '货币与银行'}],
        'atoms': atoms,
        'blocks': blocks,
        'block_edges': [{'from_block': 'B01', 'to_block': 'B02', 'directness_score': 4}],
        'steps': {
            block['code']: [
                {'step_title': '辨析概念', 'points': [f'{block["code"]}-A1', f'{block["code"]}-A2']},
                {'step_title': '解释实际用途', 'points': [f'{block["code"]}-A3']},
            ]
            for block in blocks
        },
        'interfaces': [{
            'from_block': 'B01', 'to_block': 'B02',
            'from_atom': 'B01-A3', 'to_atom': 'B02-A3', 'target_step_index': 2,
            'interface_role': 'prerequisite_handoff', 'bridge_explanation': '先理解货币市场，再解释银行负债。',
        }],
        'sources': [document.to_ref_dict() for document in corpus.documents],
    })
    pipeline._persist(build, result, corpus=corpus, sources=sources)
    return build


def test_multiple_evidence_chunks_can_share_a_section(auth_client, project, submissions):
    source = workbench_source(auth_client, project, '货币与银行', '# 第一章\n\n原文片段一。')
    first = source.chunks.get()
    second = ProjectSourceChunk.objects.create(
        source=source, chunk_index=first.chunk_index + 1, anchor_type=first.anchor_type,
        heading=first.heading, heading_path=first.heading_path, section_node_id=first.section_node_id,
        locator_label='同章下一段', content='原文片段二。',
    )

    build_id = request_build(auth_client, project, [source], submissions)['id']
    build = publish_tree(build_id)
    point = build.atoms.get(name=NAMES[0])
    assert point.source_support_count == 1
    assert set(point.source_alignments.values_list('source_chunk_id', 'source_node_id')) == {
        (first.pk, first.section_node_id), (second.pk, first.section_node_id),
    }


@pytest.mark.parametrize('prelinked', [False, True], ids=['new-sources', 'linked-but-ungrounded'])
def test_graft_matches_evidence_and_atomically_adds_graph(auth_client, project, submissions, prelinked):
    textbook = workbench_source(auth_client, project, '教材', '# 银行\n\n货币与银行。\n\n# 市场\n\n金融市场。')
    build_id = request_build(auth_client, project, [textbook], submissions)['id']
    build = publish_tree(build_id)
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


def test_graft_rolls_back_graph_if_evidence_write_fails(auth_client, project, submissions, monkeypatch):
    textbook = workbench_source(auth_client, project, '教材', '货币与银行。')
    build_id = request_build(auth_client, project, [textbook], submissions)['id']
    build = publish_tree(build_id)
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


def test_project_filter_and_source_write_boundaries(auth_client, user, admin_user, project, submissions):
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
        (other_source.pk, 404), (foreign_source.pk, 404), (uuid4(), 404),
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
    request_build(auth_client, project, [pending, scan], submissions, subject='先构建，再等待资料解析')
    response = auth_client.post(build_url(first, 'graft/'), {'source_ids': [str(pending.pk)]}, format='json')
    assert response.status_code == 409, response.data
    publish_tree(first)
    for source, expected in [(pending, 400), (empty, 400), (scan, 400), (other_source, 404), (foreign_source, 404)]:
        response = auth_client.post(build_url(first, 'graft/'), {'source_ids': [str(source.pk)]}, format='json')
        assert response.status_code == expected, response.data
    foreign_client = APIClient()
    foreign_client.force_authenticate(user=admin_user)
    assert foreign_client.post(build_url(first, 'graft/'), {
        'source_ids': [str(foreign_source.pk)],
    }, format='json').status_code == 404
    assert KnowledgeTreeBuild.objects.get(pk=first).version == 1


def test_workbench_reparse_invalidates_published_and_cached_citations(auth_client, project, submissions):
    source = workbench_source(auth_client, project, '教材', '货币与银行。')
    build_id = request_build(auth_client, project, [source], submissions)['id']
    publish_tree(build_id)
    evidence = SourceAlignment.objects.filter(build_id=build_id, project_source=source)
    row = evidence.first()
    from knowledge_builder.micro_lesson_service import cached_citations_visible, collect_atom_alignments
    frozen = [{'alignment_id': row.pk, 'source_id': str(source.pk), 'source_chunk_id': row.source_chunk_id}]
    assert cached_citations_visible(frozen, collect_atom_alignments(row.build, row.atom))
    lesson = AtomMicroLesson.objects.create(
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
        citations=frozen,
    )

    # Emulate a dangling citation written before the new chunk deletion policy.
    evidence.filter(pk=row.pk).update(source_chunk_id=None)
    source_url = reverse('project-source-detail', args=[project.pk, source.pk])
    assert auth_client.patch(source_url, {'action': 'retry'}, format='json').status_code == 200
    source.refresh_from_db()
    assert source.status == 'ready'
    assert evidence.count() == 1
    sources = auth_client.get(build_url(build_id, 'sources/')).data['sources']
    assert sources[0]['alignments'] == []
    lesson.refresh_from_db()
    assert not cached_citations_visible(frozen, collect_atom_alignments(row.build, row.atom))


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
