"""Tests for unified source import, Tree-to-Tree alignment, and grounded micro-lessons."""
import json
from datetime import timedelta
from uuid import UUID

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from ai_assistant.models import ConversationProject, ProjectSource, ProjectSourceChunk
from ai_assistant.services.dsh_cards import build_learning_visual
from ai_assistant.services.facts import workbench_parsers
from ai_assistant.tests.test_workbench_sources_pipeline import _docx, _pdf, _pptx
from ai_engine.service import AIEngine, _strict_tool_request
from knowledge_builder import block_study, micro_lesson_service, models, source_alignment
from knowledge_builder.exceptions import AIResponseError
from knowledge_builder.tasks import sync_project_source_alignments

pytestmark = pytest.mark.django_db


@pytest.fixture
def client(user):
    api = APIClient()
    api.force_authenticate(user=user)
    return api


@pytest.fixture
def sample_tree(user):
    build = models.KnowledgeTreeBuild.objects.create(
        subject='私募股权投资基金',
        status=models.KnowledgeTreeBuild.Status.COMPLETED,
        created_by=user,
    )
    mod = models.TreeModule.objects.create(
        build=build, code='M1', title='基金组织形式与税负', path='M1', depth=1, order=1,
    )
    atom1 = models.TreeAtomPoint.objects.create(
        build=build, module=mod, code='A1', name='合伙型基金税负规则',
        goal_statement='区分合伙型与公司型基金的所得税穿透原则与双重征税差异。',
        parent_path='M1', goal_type='对比区分', granularity_minutes=4, cognitive_level='分析',
        key_elements=['先分后税', '自然人LP', '法人LP', '双重征税'],
        common_misconceptions=['合伙企业本身缴纳企业所得税'],
        order=1,
    )
    atom2 = models.TreeAtomPoint.objects.create(
        build=build, module=mod, code='A2', name='估值倍数计算与IRR推演',
        goal_statement='熟练运用市盈率法与现金流折现推导基金内部收益率 IRR。',
        parent_path='M1', goal_type='实操计算', granularity_minutes=6, cognitive_level='应用',
        key_elements=['市盈率倍数', 'IRR折现率', 'DPI与TVPI'],
        common_misconceptions=['混淆TVPI与已分配收益DPI'],
        order=2,
    )
    block = models.LearningBlock.objects.create(
        build=build, code='B1', short_title='基金组织与估值基础',
        narrative_summary='掌握合伙型税负穿透与核心估值指标。', layer=1, is_entry_block=True, order=1,
    )
    step = models.BlockStep.objects.create(
        block=block, step_index=1, step_title='核心机制与计算', step_role='foundation',
    )
    models.BlockStepAtom.objects.create(step=step, atom=atom1, membership_type='core', position=1)
    models.BlockStepAtom.objects.create(step=step, atom=atom2, membership_type='core', position=2)
    return build, block, atom1, atom2


def test_clean_resource_excerpt_strips_html_and_markdown():
    raw = '<script>alert(1)</script><div># 标题 **加粗** [外链](https://example.com)   正文内容</div>'
    cleaned = workbench_parsers.clean_resource_excerpt(raw)
    assert 'alert' not in cleaned
    assert '<div' not in cleaned
    assert 'https://example.com' not in cleaned
    assert '加粗' in cleaned and '正文内容' in cleaned


def _micro_lesson_response(name, context, **kwargs):
    assert name == 'atom_micro_lesson'
    if context['preferred_visual_type'] == 'storyboard':
        return {
            'hook_summary': '把各期现金流折算到期初，净现值恰好为零时的折现率就是 IRR。',
            'narration_script': '期初投出 100 万元，一年后收回 110 万元。把 110 万元按 10% 折回期初正好是 100 万元，因此这笔投资的 IRR 是 10%。',
            'pitfalls': ['遇到多期现金流，需要按每笔现金流发生时点折现。'],
            'scenario_decision': {
                'prompt': '投入100万，一年收回110万，哪档折现率使净现值为零？',
                'options': [
                    {'label': '按9%折现', 'feedback': '以9%折现，回款现值高于期初投入。', 'is_optimal': False},
                    {'label': '按10%折现', 'feedback': '回款现值刚好抵消期初投入。', 'is_optimal': True},
                ],
            },
            'visuals': [{'type': 'storyboard', 'payload': {'frames': [
                {'heading': '列出现金流', 'board': '期初支付 100，期末收到 110。'},
                {'heading': '联立净现值', 'board': '求使 -100 + 110/(1+r) = 0 的 r。'},
            ]}}, {'type': 'comparison_table', 'payload': {
                'columns': ['9%折现率', '10%折现率'],
                'rows': [{'dimension': '净现值结果', 'cells': ['净现值为正', '净现值为零']}],
            }}],
            'quick_check': {
                'question': '期初投入 100 万元，一年后收到 110 万元，IRR 为多少？',
                'options': [
                    {'key': 'A', 'label': '10%', 'feedback': '110 万元以 10% 折回期初，价值正好是 100 万元。'},
                    {'key': 'B', 'label': '9.09%', 'feedback': '9.09% 用期末回款作分母，把实际投入的 100 万元忽略了。'},
                ],
                'answer': 'A',
                'explanation': '净现值为 0 时，110/(1+r)=100，因此 r=10%。',
            },
        }
    return {
        'hook_summary': '合伙企业所得分配至各合伙人后，由各合伙人按其主体身份纳税。',
        'narration_script': '先分后税中的分指确定每位合伙人应分得的所得。确定份额后，自然人和法人合伙人依各自税制纳税。',
        'pitfalls': ['先分后税里的分指所得划分，实际发放现金时点与所得划分时点可能不同。'],
        'key_terms': [{'term': '先分后税', 'explanation': '先划分收益归属，再由各合伙人分别纳税。划分收益无需等到实际汇款。'}],
        'scenario_decision': {
            'prompt': '合伙型基金把收益分给法人，谁来缴所得税？',
            'options': [
                {'label': '法人合伙人', 'feedback': '法人合伙人按分得的所得适用自己的税制。', 'is_optimal': True},
                {'label': '合伙型基金', 'feedback': '合伙型基金先划分所得，各合伙人分别计税。', 'is_optimal': False},
            ],
        },
        'visuals': [{'type': 'comparison_table', 'payload': {
            'columns': ['合伙型基金', '公司型基金'],
            'rows': [{'dimension': '所得税主体', 'cells': ['各合伙人', '公司依法纳税']}],
        }}],
        'quick_check': {
            'question': '某合伙型基金确认了所得，其中一家法人合伙人分得 20 万元。该所得由谁纳税？',
            'options': [
                {'key': 'A', 'label': '法人合伙人', 'feedback': '所得划分至法人合伙人后，由其依适用税制处理。'},
                {'key': 'B', 'label': '合伙企业直接缴纳企业所得税', 'feedback': '该选项把合伙企业视为公司制所得税主体，忽略了税负穿透。'},
            ],
            'answer': 'A',
            'explanation': '先划分基金所得，再由各合伙人按其各自的税制纳税。',
        },
    }


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('failure', [
    'unconfigured', 'provider_error', 'incomplete_result', 'malformed_result',
    'missing_decision', 'long_decision', 'empty_comparison', 'long_comparison',
])
def test_micro_lesson_failed_generation_exposes_retry_without_template_content(client, sample_tree, monkeypatch, failure):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: failure != 'unconfigured')

    def ask(*args, **kwargs):
        if failure == 'provider_error':
            raise AIResponseError('no valid tool result')
        result = _micro_lesson_response(*args, **kwargs)
        if failure == 'incomplete_result':
            result['quick_check'] = {}
        elif failure == 'malformed_result':
            result['quick_check'] = {'options': [None, 'A']}
        elif failure == 'missing_decision':
            result.pop('scenario_decision')
        elif failure == 'long_decision':
            result['scenario_decision']['prompt'] = '向' * 36
        elif failure in ('empty_comparison', 'long_comparison'):
            cells = ['—', '—'] if failure == 'empty_comparison' else ['各合伙人依法分别申报并缴纳税款', '公司依法纳税']
            result['visuals'][0]['payload']['rows'][0]['cells'] = cells
        return result

    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)

    response = client.post(url, {}, format='json')
    assert response.status_code == 200
    assert response.data['status'] == 'failed'
    assert response.data['error_message']
    assert response.data['hook_summary'] == ''
    assert response.data['narration_script'] == ''
    assert response.data['scenario_decision'] is None
    assert response.data['pitfalls'] == []
    assert response.data['visuals'] == []
    assert response.data['quick_check'] == {}
    assert client.get(url).data['status'] == 'failed'

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', _micro_lesson_response)
    retried = client.post(url, {'regenerate': True}, format='json')
    assert retried.data['status'] == 'ready'
    assert retried.data['version'] == 2
    assert '税负穿透' in retried.data['quick_check']['option_feedback']['B']
    cached = client.get(url).data
    assert cached['quick_check'] == retried.data['quick_check']
    assert cached['scenario_decision'] == retried.data['scenario_decision']
    assert [option['is_optimal'] for option in cached['scenario_decision']['options']] == [True, False]
    assert cached['key_terms'] == retried.data['key_terms'] == [
        {'term': '先分后税', 'explanation': '先划分收益归属，再由各合伙人分别纳税。划分收益无需等到实际汇款。'},
    ]


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('legacy_placeholder', [True, False])
def test_micro_lesson_ignores_legacy_placeholder_and_empty_cached_rows(client, sample_tree, monkeypatch, legacy_placeholder):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    legacy_lesson = models.AtomMicroLesson.objects.create(build=build, atom=atom)
    if legacy_placeholder:
        legacy_lesson.hook_summary = '旧版本用 atom 字段填充的摘要'
        legacy_lesson.quick_check = {
            'options': [
                {'key': 'A', 'label': '核心在于把握：先分后税'},
                {'key': 'B', 'label': '可以直接按“忽略前提条件直接套用结论”处理，无需区分边界'},
            ],
        }
        legacy_lesson.save(update_fields=['hook_summary', 'quick_check'])
    assert client.get(url).data['exists'] is False

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', _micro_lesson_response)
    response = client.post(url, {}, format='json')
    assert response.data['status'] == 'ready'
    assert response.data['version'] == 2
    assert response.data['id'] == legacy_lesson.pk
    assert response.data['hook_summary'] == '合伙企业所得分配至各合伙人后，由各合伙人按其主体身份纳税。'


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_keeps_real_legacy_content_without_new_fields(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    lesson = models.AtomMicroLesson.objects.create(
        build=build,
        atom=atom,
        hook_summary='先确定各合伙人的所得份额，再按其主体身份分别计税。',
        quick_check={
            'question': '法人合伙人分得的所得由谁纳税？',
            'options': [{'key': 'A', 'label': '法人合伙人'}, {'key': 'B', 'label': '合伙企业'}],
            'answer': 'A',
            'explanation': '合伙基金的所得划分至各合伙人。',
        },
    )
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'

    def unexpected_model_request(operation):
        pytest.fail('A genuine ready lesson must preserve the cache without invoking the model.')

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', unexpected_model_request)
    for response in (client.get(url), client.post(url, {}, format='json')):
        assert response.data['status'] == 'ready'
        assert response.data['id'] == lesson.pk
        assert response.data['version'] == lesson.version
        assert response.data['quick_check'] == lesson.quick_check
        assert response.data['scenario_decision'] is None


@pytest.mark.parametrize('row', [
    ['法定估值', '银币被高估', '金币被低估'],
    {'label': '法定估值', 'values': ['银币被高估', '金币被低估']},
    {'维度': '法定估值', '银币': '银币被高估', '金币': '金币被低估'},
])
def test_micro_lesson_comparison_keeps_values_and_explicit_dimension_header(row):
    visual = micro_lesson_service.sanitize_micro_lesson_comparison({
        'title': '复本位制下的金银估值',
        'headers': ['维度', '银币', '金币'],
        'rows': [row],
    })

    assert visual['payload']['columns'] == ['维度', '银币', '金币']
    assert visual['payload']['rows'] == [
        {'dimension': '法定估值', 'cells': ['银币被高估', '金币被低估'], 'pitfall': ''},
    ]


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_sources_create_align_verify_delete_and_micro_lesson_flow(client, sample_tree, monkeypatch):
    build, block, atom1, atom2 = sample_tree
    monkeypatch.setattr('ai_engine.config._get_api_key', lambda: '')

    # 1. Create Markdown source document with auto_align
    md_content = (
        '# 第2章 组织形式与税负\n'
        '## 2.1 合伙型基金税负规则\n'
        '合伙型基金遵循先分后税原则，自然人LP与法人LP分别计税，区别于公司型基金双重征税。\n'
        '## 2.2 估值倍数与IRR推演\n'
        '基金估值使用市盈率倍数，绩效衡量采用DPI与TVPI以及IRR折现率。\n'
    )
    create_resp = client.post(
        f'/{build.pk}/sources/',
        {
            'source_kind': 'markdown',
            'title': '基金从业协会教材',
            'content': md_content,
            'is_primary': True,
            'auto_align': True,
        },
        format='json',
    )
    assert create_resp.status_code == 201, create_resp.data
    source_data = create_resp.data['source']
    assert source_data['parse_status'] == 'ready'
    assert source_data['node_count'] == 3
    root, = source_data['toc_tree']
    assert [node['title'] for node in root['children']] == ['2.1 合伙型基金税负规则', '2.2 估值倍数与IRR推演']
    assert create_resp.data['coverage']['aligned_atom_count'] >= 1
    source_id = source_data['id']
    assert source_id == source_data['project_source_id']
    source = ProjectSource.objects.get(pk=UUID(source_id))
    assert source.source_type == ProjectSource.Type.TEXT
    assert source.owner_scope == ProjectSource.OwnerScope.STANDALONE_BUILD
    assert source.project_id is None
    assert source.user_id == build.created_by_id
    build.refresh_from_db()
    assert build.primary_source_id == source.pk
    assert build.sources.get() == source

    # 2. List sources
    list_resp = client.get(f'/{build.pk}/sources/')
    assert list_resp.status_code == 200
    assert [entry['id'] for entry in list_resp.data['sources']] == [source_id]
    detail_resp = client.get(f'/{build.pk}/sources/{source_id}/')
    assert detail_resp.status_code == 200
    assert detail_resp.data['project_source_id'] == source_id

    # 3. Manual re-align & verify/delete an alignment
    align_resp = client.post(f'/{build.pk}/sources/{source_id}/align/', {}, format='json')
    assert align_resp.status_code == 200
    alignments = align_resp.data['alignments']
    assert len(alignments) >= 1
    atom_alignment = next(item for item in alignments if item['atom'] == atom1.pk)
    chunk = source.chunks.get(pk=atom_alignment['source_chunk_id'])
    assert build.source_alignments.get(pk=atom_alignment['id']).source_chunk_id == chunk.pk
    assert atom_alignment['source_document'] == atom_alignment['project_source_id'] == source_id
    assert chunk.section_node_id == atom_alignment['source_node_id']
    assert atom_alignment['heading_path'] == chunk.heading_path == '第2章 组织形式与税负 > 2.1 合伙型基金税负规则'
    assert atom_alignment['locator'] == chunk.locator_label
    assert '先分后税' in atom_alignment['full_excerpt']
    assert atom_alignment['excerpt_quote'] in atom_alignment['full_excerpt']
    first_align_id = alignments[0]['id']

    patch_resp = client.patch(
        f'/{build.pk}/sources/{source_id}/alignments/{first_align_id}/',
        {'is_verified': True},
        format='json',
    )
    assert patch_resp.status_code == 200
    assert patch_resp.data['is_verified'] is True

    # 4. Block resources fast load (include_candidates=0) returns source_alignments without candidates
    fast_resp = client.get(f'/{build.pk}/blocks/{block.pk}/resources/?include_candidates=0')
    assert fast_resp.status_code == 200
    assert fast_resp.data['internal_candidates'] == []
    assert fast_resp.data['wiki_candidates'] == []
    fast_alignment = next(item for item in fast_resp.data['source_alignments'] if item['id'] == atom_alignment['id'])
    assert fast_alignment['source_chunk_id'] == chunk.pk
    assert fast_alignment['heading_path'] == chunk.heading_path

    # 5. Micro-lesson GET before generation -> exists: False with grounded citations
    get_lesson = client.get(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/')
    assert get_lesson.status_code == 200
    assert get_lesson.data['exists'] is False
    assert get_lesson.data['difficulty_tier'] == 'L2'

    # 6. Micro-lesson POST lazy generation -> caches in DB & injects source citations
    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', _micro_lesson_response)
    gen_lesson = client.post(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/', {'style': 'balanced'}, format='json')
    assert gen_lesson.status_code == 200
    assert gen_lesson.data['exists'] is True
    assert gen_lesson.data['version'] == 1
    assert gen_lesson.data['is_source_grounded'] is True
    assert atom_alignment['id'] in gen_lesson.data['grounded_source_ids']
    citation = next(citation for citation in gen_lesson.data['citations'] if citation['alignment_id'] == atom_alignment['id'])
    assert citation['source_id'] == citation['project_source_id'] == source_id
    assert citation['source_chunk_id'] == chunk.pk
    assert citation['heading_path'] == chunk.heading_path
    assert citation['locator'] == chunk.locator_label
    assert '先分后税' in citation['full_excerpt']
    assert len(gen_lesson.data['visuals']) == 1
    assert gen_lesson.data['visuals'][0]['type'] == 'comparison_table'
    assert gen_lesson.data['quick_check']['answer'] in ('A', 'B', 'C', 'D')

    # Subsequent GET hits cache directly
    cached_lesson = client.get(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/')
    assert cached_lesson.status_code == 200
    assert cached_lesson.data['exists'] is True
    assert cached_lesson.data['version'] == 1
    assert 'schema_version' not in cached_lesson.data
    assert 'stages' not in cached_lesson.data

    # Regenerate increments version
    regen_lesson = client.post(
        f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/',
        {'regenerate': True, 'style': 'exam'},
        format='json',
    )
    assert regen_lesson.status_code == 200
    assert regen_lesson.data['version'] == 2
    assert regen_lesson.data['style'] == 'exam'

    # L3 atom produces storyboard visual
    l3_lesson = client.post(f'/{build.pk}/atoms/{atom2.pk}/micro-lesson/', {}, format='json')
    assert l3_lesson.status_code == 200
    assert l3_lesson.data['difficulty_tier'] == 'L3'
    assert [visual['type'] for visual in l3_lesson.data['visuals']] == ['storyboard', 'comparison_table']

    # 7. Delete alignment & source
    del_align = client.delete(f'/{build.pk}/sources/{source_id}/alignments/{first_align_id}/')
    assert del_align.status_code == 204
    del_source = client.delete(f'/{build.pk}/sources/{source_id}/')
    assert del_source.status_code == 204
    build.refresh_from_db()
    assert build.primary_source_id is None
    assert not build.sources.filter(pk=source.pk).exists()
    assert not build.source_alignments.filter(project_source=source).exists()


@pytest.mark.parametrize('has_valid_stage', [True, False])
@override_settings(ROOT_URLCONF='knowledge_builder.urls', UNIMIND_DSH_GENERATION_ENABLED=False)
def test_micro_lesson_structured_stage_isolation_and_versioned_cache(
    client, sample_tree, monkeypatch, has_valid_stage,
):
    build, _, atom, _ = sample_tree
    stage = {
        'kind': 'asset_sort',
        'prompt': '将两项财产按能否随时提取归类。',
        'buckets': [
            {'id': 'demand', 'title': '活期', 'sub': '可随时支取'},
            {'id': 'term', 'title': '定期', 'sub': '存期内提前取款影响利息'},
        ],
        'items': [
            {'id': 'cash_account', 'label': '活期存款', 'target_bucket_id': 'demand',
             'wrong_hint': '柜台可以随时支取。'},
            {'id': 'term_account', 'label': "三年期'定存'", 'target_bucket_id': 'term',
             'wrong_hint': '提前支取会影响定期利率。'},
        ],
    }
    invalid_stage = {**stage, 'items': [{**stage['items'][0], 'target_bucket_id': 'missing'}, stage['items'][1]]}
    raw_lesson = {
        'schema_version': 'v2',
        'stages': [invalid_stage, stage] if has_valid_stage else [invalid_stage],
        'hook_summary': '存款按支取安排分类。',
        'pitfalls': ['提前支取会影响定期利率。'],
        'narration_script': '先看存期内能否随时支取，再比较实际拿到的利息。',
        'key_terms': [{'term': '存期', 'explanation': '在存入时约定的期限。'}],
        'scenario_decision': {
            'prompt': '下月要交房租，这笔钱应存在哪种账户？',
            'options': [
                {'label': '活期账户', 'feedback': '活期允许按期支取房租。', 'is_optimal': True},
                {'label': '三年定存', 'feedback': '提前支取会影响利息。', 'is_optimal': False},
            ],
        },
        'visuals': [
            {'type': 'concept_diagram', 'payload': {'nodes': [{'label': '活期'}, {'label': '定期'}]}},
            {'type': 'comparison_table', 'payload': {
                'headers': ['维度', '活期', '定期'],
                'rows': [['支取安排', '随时可以支取', '提前影响利息']],
            }},
        ],
        'quick_check': {
            'question': '哪类存款可以随时支取？',
            'options': [
                {'key': 'A', 'label': '活期', 'feedback': '活期没有固定存期。'},
                {'key': 'B', 'label': '定期', 'feedback': '提前支取会影响定期利率。'},
            ],
            'answer': 'A',
            'explanation': '活期没有固定存期。',
        },
    }
    calls = []

    def fake_provider(messages, **kwargs):
        calls.append(kwargs)
        assert kwargs['operation'] == 'knowledge_builder_micro_lesson'
        assert '互动剧本字段' in messages[0]['content']
        assert kwargs['strict_schema'] is True
        config, strict_body = _strict_tool_request(
            {'base_url': 'https://api.deepseek.com/chat/completions'}, {'tools': kwargs['tools']},
        )
        assert config['base_url'].endswith('/beta/chat/completions')
        function = strict_body['tools'][0]['function']
        assert function['strict'] is True
        assert {'schema_version', 'stages'} <= set(function['parameters']['required'])
        return {'choices': [{
            'finish_reason': 'tool_calls',
            'message': {'tool_calls': [{
                'id': 'fixture_call_1',
                'type': 'function',
                'function': {
                    'name': function['name'],
                    'arguments': json.dumps(raw_lesson).replace("'", r"'"),
                },
            }]},
        }]}

    monkeypatch.setattr('ai_engine.config.model_provider_configured', lambda operation: True)
    monkeypatch.setattr(AIEngine, 'call_provider', fake_provider)
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    response = client.post(url, {}, format='json')
    assert response.status_code == 200
    assert response.data['hook_summary'] == raw_lesson['hook_summary']
    assert response.data['visuals'][0]['payload']['nodes'][0]['label'] == '活期'
    assert response.data['visuals'][1]['payload']['columns'] == ['维度', '活期', '定期']
    assert response.data['visuals'][1]['payload']['rows'][0]['cells'] == ['随时可以支取', '提前影响利息']
    assert response.data['key_terms'] == raw_lesson['key_terms']
    assert response.data['scenario_decision'] == raw_lesson['scenario_decision']
    cache = models.AtomMicroLesson.objects.get(atom=atom)
    if has_valid_stage:
        assert cache.stage_script == {'schema_version': 'v2', 'stages': [stage]}
        assert response.data['schema_version'] == 'v2'
        assert response.data['stages'] == [stage]
    else:
        assert cache.stage_script == {}
        assert 'schema_version' not in response.data
        assert 'stages' not in response.data

    assert client.get(url).data == response.data
    assert client.post(url, {}, format='json').data == response.data
    assert len(calls) == 1


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_learner_level_selects_independent_cache_versions(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    build.requirements = {'learner_level': 'review'}
    build.save(update_fields=['requirements'])
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    seen = []

    def ask(name, context, **kwargs):
        seen.append(context['learner_level'])
        return kwargs['normalize_result'](_micro_lesson_response(name, context))

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)

    assert client.get(url).data['learner_level'] == 'review'
    review = client.post(url, {}, format='json').data
    assert (review['learner_level'], review['status'], review['version']) == ('review', 'ready', 1)
    assert client.get(url, {'learner_level': 'novice'}).data['exists'] is False

    novice = client.post(url, {'learner_level': 'novice'}, format='json').data
    assert (novice['learner_level'], novice['status'], novice['version']) == ('novice', 'ready', 2)
    assert client.get(url, {'learner_level': 'novice'}).data == novice
    assert client.post(url, {}, format='json').data == review
    assert client.get(url, {'learner_level': 'unknown'}).status_code == 400
    assert client.post(url, {'learner_level': 'unknown'}, format='json').status_code == 400

    refreshed = client.post(url, {'regenerate': True}, format='json').data
    assert (refreshed['learner_level'], refreshed['version']) == ('review', 3)
    assert client.post(url, {'learner_level': 'novice'}, format='json').data == novice
    assert seen == ['review', 'novice', 'review']


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_review_can_read_existing_novice_without_generation(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    original = models.AtomMicroLesson.objects.create(build=build, atom=atom, hook_summary='已备好的基础微课。')
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'

    def unexpected_generation(operation):
        pytest.fail(f'Cache lookup called generation operation {operation}.')

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', unexpected_generation)

    novice = client.get(url).data
    assert novice['learner_level'] == 'novice'
    review_bootstrap = client.get(url, {'learner_level': 'review'}).data
    assert review_bootstrap == novice
    assert review_bootstrap['id'] == original.pk


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_sources_multipart_markdown_file_upload_and_bilibili_outline(client, sample_tree, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    build, _, _, _ = sample_tree
    uploaded = SimpleUploadedFile('notes.md', '# 第一讲 基金税务\n合伙型基金先分后税。'.encode('utf-8'), content_type='text/markdown')
    resp = client.post(f'/{build.pk}/sources/', {'file': uploaded}, format='multipart')
    assert resp.status_code == 201
    assert resp.data['source']['source_kind'] == 'markdown'
    assert resp.data['source']['node_count'] == 1
    assert ProjectSource.objects.get(pk=resp.data['source']['id']).source_type == ProjectSource.Type.TEXT

    bili_resp = client.post(
        f'/{build.pk}/sources/',
        {
            'source_kind': 'bilibili_series',
            'title': '基金精讲合集',
            'url': 'https://www.bilibili.com/video/BV1xx411c7mD',
            'outline_text': 'P1 合伙型基金税负规则\nP2 估值倍数与IRR计算',
        },
        format='json',
    )
    assert bili_resp.status_code == 201
    assert bili_resp.data['source']['node_count'] == 2
    assert bili_resp.data['source']['toc_tree'][0]['locator'] == 'P1'


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('kind, data_factory, anchor, text', [
    ('pdf', lambda: _pdf(['Private Equity Tax Rules and IRR Valuation']), 'page', 'Private Equity'),
    ('pptx', _pptx, 'slide', '分组文本'),
    ('docx', _docx, 'section', '正文在表格前'),
])
def test_sources_infer_office_upload_type_and_create_anchored_chunks(
    client, sample_tree, settings, tmp_path, kind, data_factory, anchor, text,
):
    settings.MEDIA_ROOT = tmp_path
    build, _, _, _ = sample_tree
    uploaded = SimpleUploadedFile(f'lecture.{kind}', data_factory())
    response = client.post(f'/{build.pk}/sources/', {'file': uploaded}, format='multipart')
    assert response.status_code == 201, response.data
    source = ProjectSource.objects.get(pk=response.data['source']['id'])
    assert response.data['source']['source_kind'] == source.source_type == kind
    assert response.data['source']['parse_status'] == 'ready'
    chunk = source.chunks.filter(content__contains=text).first()
    assert chunk is not None
    assert chunk.anchor_type == anchor
    assert chunk.locator_label and chunk.heading_path
    assert chunk.section_node_id in {
        node['node_id'] for node in workbench_parsers.flatten_toc_nodes(source.toc_tree)
    }


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_sources_import_web_url_into_toc_and_chunks(client, sample_tree, monkeypatch):
    build, _, _, _ = sample_tree
    url = 'https://example.com/handbook'
    html = '<title>基金教材</title><h1>基金税务</h1><h2>合伙型基金</h2><p>合伙型基金实行先分后税。</p>'
    monkeypatch.setattr(workbench_parsers.learning_resources, 'public_text', lambda requested_url: (requested_url, html))
    response = client.post(f'/{build.pk}/sources/', {'source_kind': 'web_url', 'url': url}, format='json')
    assert response.status_code == 201, response.data
    source = build.sources.get(pk=response.data['source']['id'])
    assert source.source_type == ProjectSource.Type.WEB_URL
    assert response.data['source']['url'] == url
    chunk = source.chunks.get(content__contains='先分后税')
    assert chunk.heading_path == '基金税务 > 合伙型基金'
    assert source.toc_tree[0]['children'][0]['node_id'] == chunk.section_node_id


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_attach_existing_project_source_and_unlink_only_from_current_build(client, sample_tree, user, monkeypatch):
    monkeypatch.setattr('ai_engine.config._get_api_key', lambda: '')
    build, _, _, _ = sample_tree
    project = ConversationProject.objects.create(user=user, name='私募基金资料')
    build.project = project
    build.save(update_fields=['project'])
    second_build = models.KnowledgeTreeBuild.objects.create(subject='复习私募基金', project=project, created_by=user)
    heading = '合伙型基金税负规则'
    content = '合伙型基金实行先分后税，自然人LP和法人LP分别计税。'
    source = ProjectSource.objects.create(
        project=project, user=user, source_type='text', status='ready', title='基金税务教材',
        toc_tree=[{
            'node_id': 'N1', 'parent_id': None, 'title': heading, 'locator': '第1节',
            'summary': content, 'char_count': len(content), 'url': '', 'children': [],
        }],
    )
    chunk = ProjectSourceChunk.objects.create(
        source=source, chunk_index=0, anchor_type='section', locator_label='第1节',
        section_node_id='N1', heading=heading, heading_path=heading, content=content,
    )
    for target in (build, second_build):
        response = client.post(
            f'/{target.pk}/sources/', {'project_source_id': str(source.pk), 'is_primary': True}, format='json',
        )
        assert response.status_code == 201, response.data
        assert response.data['source']['id'] == str(source.pk)
        assert response.data['source']['project_source_id'] == str(source.pk)
        target.refresh_from_db()
        assert target.primary_source_id == source.pk
        assert target.sources.get() == source
    alignment = client.post(f'/{build.pk}/sources/{source.pk}/align/', {}, format='json')
    assert alignment.status_code == 200, alignment.data
    alignment_id = alignment.data['alignments'][0]['id']
    second_source = client.get(f'/{second_build.pk}/sources/{source.pk}/')
    assert second_source.status_code == 200
    assert second_source.data['alignments'] == []
    assert client.patch(
        f'/{second_build.pk}/sources/{source.pk}/alignments/{alignment_id}/', {'is_verified': True}, format='json',
    ).status_code == 404
    assert client.delete(f'/{build.pk}/sources/{source.pk}/').status_code == 204
    build.refresh_from_db()
    second_build.refresh_from_db()
    assert build.primary_source_id is None
    assert not build.sources.exists()
    assert not build.source_alignments.exists()
    assert second_build.primary_source_id == source.pk
    assert second_build.sources.get() == source
    assert source.chunks.get().pk == chunk.pk


def _ready_project_source(project, title, *, status=ProjectSource.Status.READY):
    chunks = workbench_parsers.parse_text_content(
        '# 合伙型基金税负规则\n\n合伙型基金遵循先分后税原则，自然人LP和法人LP分别计税。',
    )
    source = ProjectSource.objects.create(
        project=project, user_id=project.user_id, title=title, source_type=ProjectSource.Type.TEXT,
        status=status, toc_tree=workbench_parsers.build_toc_from_chunks(chunks, title=title),
    )
    ProjectSourceChunk.objects.bulk_create(
        ProjectSourceChunk(source=source, chunk_index=index, **chunk) for index, chunk in enumerate(chunks)
    )
    return source


def test_block_activity_context_limits_excerpts_to_the_focused_atom_and_selected_project_source(sample_tree, user):
    build, block, atom, other_atom = sample_tree
    project = ConversationProject.objects.create(user=user, name='当前项目')
    other_project = ConversationProject.objects.create(user=user, name='另一个项目')
    selected = _ready_project_source(project, '本项目教材')
    unrelated = _ready_project_source(project, '另一个知识点教材')
    external = _ready_project_source(other_project, '其他项目资料')
    build.sources.add(selected, unrelated, external)
    for source, target_atom in [(selected, atom), (unrelated, other_atom), (external, atom)]:
        chunk = source.chunks.first()
        models.SourceAlignment.objects.create(build=build, block=block, atom=target_atom, project_source=source,
            source_chunk=chunk, source_node_id=chunk.section_node_id, section_title=chunk.heading, is_verified=True)

    snapshot = block_study.block_activity_content(block, project, atom_id=atom.pk)
    assert [item['id'] for item in snapshot['atoms']] == [atom.pk]
    assert [item['source_title'] for item in snapshot['aligned_excerpts']] == ['本项目教材']
    assert '先分后税' in snapshot['aligned_excerpts'][0]['excerpt']
    explicitly_deselected = block_study.block_activity_content(block, project, atom_id=atom.pk, source_ids=[])
    assert not explicitly_deselected['aligned_excerpts']

    sibling = models.LearningBlock.objects.create(build=build, code='B2', short_title='其他知识块')
    with pytest.raises(ValidationError, match='当前知识块'):
        block_study.block_activity_content(sibling, project, atom_id=atom.pk)


def test_project_sync_allows_only_owned_cross_project_links(sample_tree, user, django_user_model, monkeypatch):
    monkeypatch.setattr('ai_engine.config._get_api_key', lambda: '')
    build, _, atom, _ = sample_tree
    other_project = ConversationProject.objects.create(user=user, name='原图谱项目')
    build.project = other_project
    build.save(update_fields=['project'])
    project = ConversationProject.objects.create(user=user, name='采用该图谱的项目')
    unaffiliated = ConversationProject.objects.create(user=user, name='无关项目')
    source = _ready_project_source(project, '就绪资料')
    pending = _ready_project_source(project, '解析中', status=ProjectSource.Status.PROCESSING)
    unrelated = _ready_project_source(unaffiliated, '未经关联的资料')
    foreign_user = django_user_model.objects.create_user(username='other-reader')
    foreign = models.KnowledgeTreeBuild.objects.create(subject='别人的图谱', created_by=foreign_user, status='COMPLETED')
    shared = models.KnowledgeTreeBuild.objects.create(subject='共享图谱', status='COMPLETED')

    assert not source_alignment.accessible_sources(build).filter(pk=source.pk).exists()
    for blocked_build in (foreign, shared):
        source_alignment.sync_project_sources_to_build(project, blocked_build)
        assert not blocked_build.sources.exists()
        assert not blocked_build.source_alignments.exists()
    source_alignment.sync_project_sources_to_build(project, build)
    build.refresh_from_db()
    assert build.project_id == other_project.pk
    assert build.primary_source_id == source.pk
    assert list(source_alignment.linked_sources(build)) == [source]
    assert not build.sources.filter(pk=pending.pk).exists()
    assert not source_alignment.accessible_sources(build).filter(pk=unrelated.pk).exists()
    assert source_alignment.build_alignments(build).filter(atom=atom, source_chunk__source=source).exists()


def test_project_sync_continues_after_one_failure_and_refreshes_stale_alignment(sample_tree, user, monkeypatch, caplog):
    monkeypatch.setattr('ai_engine.config._get_api_key', lambda: '')
    build, _, atom, _ = sample_tree
    project = ConversationProject.objects.create(user=user, name='图谱项目')
    build.project = project
    build.save(update_fields=['project'])
    failing = _ready_project_source(project, '对齐失败资料')
    current = _ready_project_source(project, '先分后税讲义')
    align = source_alignment.align_project_source

    def align_source(target, source, **kwargs):
        if source.pk == failing.pk:
            raise RuntimeError('source parsing error')
        return align(target, source, **kwargs)

    monkeypatch.setattr(source_alignment, 'align_project_source', align_source)
    source_alignment.sync_project_sources_to_build(project)
    assert f'Could not align project source {failing.pk}' in caplog.text
    failing.refresh_from_db()
    assert failing.status == ProjectSource.Status.READY
    assert build.sources.filter(pk=failing.pk).exists()
    rows = build.source_alignments.filter(project_source=current, atom=atom)
    current_ids = set(rows.values_list('pk', flat=True))
    assert current_ids
    source_alignment.sync_project_sources_to_build(project)
    assert set(rows.values_list('pk', flat=True)) == current_ids
    rows.update(created_at=current.updated_at - timedelta(seconds=1))
    source_alignment.sync_project_sources_to_build(project)
    refreshed_ids = set(rows.values_list('pk', flat=True))
    assert refreshed_ids and refreshed_ids.isdisjoint(current_ids)
    assert align(build, current, skip_if_current=True)['created_count'] == 0
    assert set(rows.values_list('pk', flat=True)) == refreshed_ids


def test_streaming_source_alignment_preserves_previous_rows_and_skips_skeletons(sample_tree, user, monkeypatch):
    monkeypatch.setattr('ai_engine.config._get_api_key', lambda: '')
    build, entry, _, later_atom = sample_tree
    project = ConversationProject.objects.create(user=user, name='边学边长')
    build.project = project
    build.status = models.KnowledgeTreeBuild.Status.STREAMING
    build.requirements = {'streaming_cold_start': True}
    build.save(update_fields=['project', 'status', 'requirements'])
    source = _ready_project_source(project, '先分后税讲义')
    unselected = _ready_project_source(project, '未选的讲义')
    unselected.is_selected = False
    unselected.save(update_fields=['is_selected'])
    later = models.LearningBlock.objects.create(build=build, code='B2', short_title='先分后税练习',
        materialization_status=models.LearningBlock.MaterializationStatus.SKELETON)
    step = models.BlockStep.objects.create(block=later, step_index=1, step_title='税负穿透', step_role='foundation')
    later_atom.name = '先分后税'
    later_atom.save(update_fields=['name'])
    models.BlockStepAtom.objects.filter(atom=later_atom).update(step=step, position=1)

    sync_project_source_alignments(project.pk, str(build.pk), later.pk)
    assert not source_alignment.build_alignments(build).exists()
    sync_project_source_alignments(project.pk, str(build.pk), entry.pk)
    alignments = source_alignment.build_alignments(build)
    entry_rows = set(alignments.filter(block=entry).values_list('pk', flat=True))
    assert entry_rows
    assert not alignments.filter(block=later).exists()
    assert not build.sources.filter(pk=unselected.pk).exists()

    later.materialization_status = models.LearningBlock.MaterializationStatus.READY
    later.save(update_fields=['materialization_status'])
    build.status = models.KnowledgeTreeBuild.Status.COMPLETED
    build.save(update_fields=['status'])
    sync_project_source_alignments(project.pk, str(build.pk), later.pk)
    assert alignments.filter(block=later, atom=later_atom, project_source=source).exists()
    assert set(alignments.filter(block=entry).values_list('pk', flat=True)) == entry_rows


def test_dsh_visual_cards_validate_v2_multimodal_types():
    cd = build_learning_visual({
        'type': 'concept_diagram',
        'payload': {
            'title': '合伙税负流程',
            'layout': 'flow',
            'nodes': [
                {'id': 'n1', 'label': '基金实现收益', 'detail': '项目退出分红'},
                {'id': 'n2', 'label': '先分后税', 'detail': '穿透至各合伙人纳税', 'highlight': True},
            ],
            'edges': [{'from': 'n1', 'to': 'n2', 'label': '分配'}],
        },
    })
    assert cd is not None and cd['type'] == 'concept_diagram'

    ct = build_learning_visual({
        'type': 'comparison_table',
        'payload': {
            'title': '公司型 vs 合伙型',
            'columns': ['公司型', '合伙型'],
            'rows': [{'dimension': '税负', 'cells': ['双重征税', '先分后税'], 'pitfall': '合伙企业不缴企业所得税'}],
        },
    })
    assert ct is not None and ct['type'] == 'comparison_table'

    sb = build_learning_visual({
        'type': 'storyboard',
        'payload': {
            'title': 'IRR 推导板书',
            'frames': [
                {'step': 1, 'heading': '写出净现值方程', 'board': '令 NPV = 0', 'formula': r'\sum \frac{CF_t}{(1+IRR)^t}=0'},
                {'step': 2, 'heading': '试算插值求解', 'board': '找一正一负两个折现率做线性插值'},
            ],
        },
    })
    assert sb is not None and sb['type'] == 'storyboard'
