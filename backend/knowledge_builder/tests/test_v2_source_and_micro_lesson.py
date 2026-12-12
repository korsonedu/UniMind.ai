"""Tests for unified source import, Tree-to-Tree alignment, and grounded micro-lessons."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import UUID

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from ai_assistant.models import ConversationProject, ProjectLearningEvent, ProjectSource, ProjectSourceChunk
from ai_assistant.services.dsh_cards import build_learning_visual
from ai_assistant.services.facts import workbench_parsers
from ai_assistant.tests.test_workbench_sources_pipeline import _docx, _pdf, _pptx
from ai_engine.service import AIEngine, _strict_tool_request
from knowledge_builder import block_study, micro_lesson_service, models, source_alignment
from knowledge_builder.exceptions import AIResponseError
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL
from knowledge_builder.tasks import sync_project_source_alignments
from users.models import UserAccessProfile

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
        archetype='institution_mechanism_theory',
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


def _teaching_stage():
    return {
        'kind': 'asset_sort',
        'prompt': '将两项存款按能否随时支取归类。',
        'buckets': [
            {'id': 'demand', 'title': '活期', 'sub': '可随时支取'},
            {'id': 'term', 'title': '定期', 'sub': '提前支取影响利息'},
        ],
        'items': [
            {'id': 'cash_account', 'label': '活期存款', 'target_bucket_id': 'demand',
             'wrong_hint': '活期存款可以随时支取。'},
            {'id': 'term_account', 'label': '三年期定存', 'target_bucket_id': 'term',
             'wrong_hint': '三年定存提前支取会影响利率。'},
        ],
    }


def _sort_dto():
    return {
        'kind': 'asset_sort',
        'prompt': '将两项存款按能否随时支取归类。',
        'buckets': [
            {'title': '活期', 'sub': '可随时支取', 'items': [
                {'label': '活期存款', 'wrong_hint': '活期存款可以随时支取。'},
            ]},
            {'title': '定期', 'sub': '提前支取影响利息', 'items': [
                {'label': '三年期定存', 'wrong_hint': '三年定存提前支取会影响利率。'},
            ]},
        ],
    }


def _diagram_stage():
    return {
        'kind': 'diagram_anatomy',
        'layout': 'node_edge',
        'title': '合伙基金所得如何计税',
        'lead': '把一笔收益想成一盘需要分给两人的蛋糕，先划分各自的份额。',
        'canvas_data': {
            'nodes': [
                {'id': 'fund', 'label': '基金所得'},
                {'id': 'partner', 'label': '合伙人所得'},
            ],
            'edges': [{'id': 'share', 'source_id': 'fund', 'target_id': 'partner'}],
        },
        'parts': [
            {'id': 'fund', 'label': '基金所得', 'highlight_ids': ['fund'], 'analogy': '分配前的整盘蛋糕。'},
            {'id': 'partner', 'label': '合伙人所得', 'highlight_ids': ['partner'], 'analogy': '切给其中一人的那一份。'},
        ],
    }


def _trap_dto():
    return {
        'kind': 'spot_the_trap',
        'title': '找到混淆缴税对象的一句',
        'transfer_check': {
            'prompt': '划好每一位合伙人的收益份额后，下一步该怎么做？',
            'correct_option': {'label': '由每个人对自己的份额缴税', 'feedback': '合伙人按各自身份对分得的所得缴税。'},
            'distractor_option': {'label': '由基金统一缴税', 'feedback': '基金先划分所得份额，各合伙人分别缴税。'},
            'more_distractors': [],
        },
        'trap_passage': {
            'lead_segment': '先划分每一位合伙人的所得份额。',
            'more_lead_segments': [],
            'bug_segment': {
                'text': '划好份额后，由基金统一缴所得税。',
                'fix_note': '划好份额后，由各合伙人按自己的身份缴所得税。',
            },
        },
    }


def _duel_dto():
    return {
        'kind': 'scenario_duel',
        'prompt': '划分合伙人的收益份额后，由谁缴税？',
        'optimal_option': {'icon': '人', 'title': '各合伙人', 'desc': '依各自身份分别计税。'},
        'distractor_options': [
            {'icon': '基', 'title': '合伙基金', 'desc': '基金申报全部收益。'},
        ],
        'reason_gate': {
            'question': '分别计税时，依据什么确定各人的税制？',
            'correct_option': {'label': '各合伙人的主体身份'},
            'distractor_options': [{'label': '合伙人的持有份额'}],
        },
        'reveal': {
            'summary': '先分配所得，再由各合伙人按其身份分别纳税。',
            'inline_terms': [],
            'left_title': '分配所得',
            'right_title': '分别纳税',
            'compare_rows': [{'dim': '依据', 'left': '合伙协议约定', 'right': '合伙人的主体身份'}],
        },
    }


def _derivation_dto():
    return {
        'kind': 'faded_derivation',
        'title': '从现金流比较投资回报',
        'lead': '年初投入 100 元，年末回收 110 元。',
        'lead_steps': [
            {'label': '净收益', 'expr': '110 - 100 = 10'},
        ],
        'gap_step': {'label': '计算收益率', 'expr': '10 / 100 = 10%'},
        'correct_option': {'label': '以期初投入为分母', 'feedback': '投入的本金为 100 元。'},
        'distractor_options': [
            {'label': '以期末回款为分母', 'feedback': '期末回款已经包含收益。'},
        ],
    }


def _teaching_plan(*kinds):
    tasks = {
        'asset_sort': ('分类', '根据可支取条件归类存款。', '调整存款分组，观察可随时支取的金额。'),
        'scenario_duel': ('应用', '根据合伙人的身份判断应当如何计税。', ''),
        'faded_derivation': ('推断', '根据本金和现金流补全收益率计算。', ''),
        'spot_the_trap': ('检查', '纠正对纳税主体的误解。', ''),
    }
    stages = []
    for kind in kinds:
        action, goal, experiment = tasks[kind]
        stages.append({'kind': kind, 'action': action, 'goal': goal, 'experiment': experiment})
    return {
        'knowledge_logic': {
            'type': '并列比较', 'elements': ['基金所得', '合伙人所得'],
            'relation': '比较各主体在所得分配与计税时的角色。',
        },
        'stage_plan': stages,
    }


def _micro_lesson_response(name, context, **kwargs):
    if name == 'atom_micro_lesson_plan':
        assert 'stage_plan' not in context
        return _teaching_plan('asset_sort', 'scenario_duel')
    assert name == 'atom_micro_lesson'
    stage = {
        'asset_sort': _sort_dto,
        'scenario_duel': _duel_dto,
        'spot_the_trap': _trap_dto,
        'faded_derivation': _derivation_dto,
    }[context['stage_kind']]()
    result = {'stage': stage}
    if context['stage_index'] == 0:
        result.update(
            hook_summary='合伙企业所得分配至各合伙人后，由各合伙人按其主体身份纳税。',
            pitfalls=['先分后税里的分指所得划分，实际发放现金时点与所得划分时点可能不同。'],
        )
    return result


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('failure', [
    'unconfigured', 'planning_error', 'invalid_plan', 'provider_error', 'malformed_result', 'sandbox_only', 'placeholder',
])
def test_micro_lesson_failed_generation_exposes_retry_without_template_content(client, sample_tree, monkeypatch, failure):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: failure != 'unconfigured')

    calls = []

    def ask(name, context, **kwargs):
        calls.append(name)
        if name == 'atom_micro_lesson_plan':
            if failure == 'planning_error':
                raise AIResponseError('invalid teaching plan')
            if failure == 'invalid_plan':
                return _teaching_plan()
            return _micro_lesson_response(name, context)
        if failure == 'provider_error':
            raise AIResponseError('no valid tool result')
        if failure == 'malformed_result':
            return []
        result = _micro_lesson_response(name, context)
        if failure == 'sandbox_only':
            result['stage'] = {'kind': 'custom_sandbox'}
        elif failure == 'placeholder':
            result['hook_summary'] = 'N/A'
        return result

    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)

    response = client.post(url, {}, format='json')
    assert response.status_code == 200
    if failure == 'unconfigured':
        assert not calls
    elif failure in ('planning_error', 'invalid_plan'):
        assert calls == ['atom_micro_lesson_plan']
    else:
        assert calls == ['atom_micro_lesson_plan', 'atom_micro_lesson', 'atom_micro_lesson']
    assert response.data['status'] == 'failed'
    assert not response.data.get('teaching_plan')
    assert response.data['error_message']
    assert response.data['failure_reason']
    assert response.data['hook_summary'] == ''
    assert response.data['narration_script'] == ''
    assert response.data['scenario_decision'] is None
    assert response.data['pitfalls'] == []
    assert response.data['visuals'] == []
    assert not response.data['quick_check']
    assert 'stages' not in response.data
    assert client.get(url).data == response.data

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', _micro_lesson_response)
    retried = client.post(url, {'regenerate': True}, format='json').data
    assert retried['status'] == 'ready'
    assert retried['version'] == 2
    assert retried['error_message'] == retried['failure_reason'] == ''
    assert retried['scenario_decision'] is None and not retried['quick_check']
    assert retried['key_terms'] == []
    assert retried['narration_script'] == ''
    assert client.get(url).data == retried


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_retry_after_reload_only_requests_the_failed_trap(client, sample_tree, monkeypatch, caplog):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    plan = _teaching_plan('asset_sort', 'spot_the_trap')
    calls, traps = [], []

    def provider(messages, *, tools, **kwargs):
        name = tools[0]['function']['name']
        context = json.loads(messages[1]['content'].split('\n', 1)[1])
        calls.append(context.get('stage_kind', name))
        result = plan if name == 'atom_micro_lesson_plan' else _micro_lesson_response(name, context)
        if context.get('stage_kind') == 'spot_the_trap':
            traps.append(context)
            bug = result['stage']['trap_passage']['bug_segment']
            if len(traps) == 1:
                del bug['fix_note']
            elif len(traps) == 2:
                bug['fix_note'] = {'private': '不要将这段材料写入日志'}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'call', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(result)},
        }]}}]}

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(AIEngine, 'call_provider', provider)
    caplog.set_level('INFO', logger=micro_lesson_service.__name__)
    failed = client.post(url, {}, format='json').data
    assert failed['status'] == 'failed' and failed['failure_reason'] == 'invalid_stage_structure'
    assert client.get(url).data == failed
    assert 'stages' not in failed and 'teaching_plan' not in failed
    assert not models.AtomMicroLesson.objects.get(atom=atom).stage_script
    assert calls == ['atom_micro_lesson_plan', 'asset_sort', 'spot_the_trap', 'spot_the_trap']
    path = '$.stage.trap_passage.bug_segment.fix_note'
    warnings = [r.getMessage() for r in caplog.records if 'micro-lesson validation failed' in r.getMessage()]
    assert len(warnings) == 2
    assert f'field={path} rule=required' in warnings[0] and 'attempt=1' in warnings[0]
    assert f'field={path} rule=type' in warnings[1] and 'attempt=2' in warnings[1]
    assert warnings[0].split('trace_id=')[1] == warnings[1].split('trace_id=')[1]
    assert '不要将这段材料写入日志' not in caplog.text
    assert path in traps[1]['repair_feedback']['instruction']

    calls.clear()
    ready = client.post(url, {'regenerate': True}, format='json').data
    assert calls == ['spot_the_trap']
    assert ready['status'] == 'ready' and ready['version'] == failed['version'] + 1
    assert ready['teaching_plan'] == plan
    assert [stage['kind'] for stage in ready['stages']] == ['asset_sort', 'spot_the_trap']
    assert ready['stages'][0]['prompt'] == _sort_dto()['prompt']
    assert traps[2] == traps[0] and traps[2]['lesson_hook'] == ready['hook_summary']
    assert traps[2]['previous_stage_summary'] == _sort_dto()['prompt']
    assert 'reused_stages=1 next_stage=2' in caplog.text
    assert client.get(url).data == ready
    calls.clear()
    client.post(url, {'regenerate': True}, format='json')
    assert calls == ['atom_micro_lesson_plan', 'asset_sort', 'spot_the_trap']


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_repeated_failures_advance_the_resume_point(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    calls = []
    plan = _teaching_plan('asset_sort', 'faded_derivation', 'spot_the_trap')

    def ask(name, context, **kwargs):
        calls.append(context.get('stage_kind', name))
        if name == 'atom_micro_lesson_plan':
            return plan
        if context['stage_index'] == failing:
            raise AIResponseError('invalid response')
        return _micro_lesson_response(name, context)

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
    for failing in range(3):
        assert client.post(url, {}, format='json').data['status'] == 'failed'
    failing = None
    lesson = client.post(url, {}, format='json').data
    assert lesson['status'] == 'ready' and lesson['teaching_plan'] == plan
    assert calls == ['atom_micro_lesson_plan', *[s['kind'] for s in plan['stage_plan'] for _ in range(3)]]
    assert len(lesson['stages']) == 3


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('change', [
    'restart', 'goal', 'level', 'style', 'version', 'source', 'revoke', 'during_retry', 'expired', 'model',
])
def test_retry_checks_current_inputs_and_evidence(client, sample_tree, monkeypatch, change):
    build, block, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    project = ConversationProject.objects.create(user=build.created_by, name='基金学习')
    source = _ready_project_source(project, '基金讲义')
    build.sources.add(source)
    chunk = source.chunks.first()
    models.SourceAlignment.objects.create(
        build=build, block=block, atom=atom, project_source=source, source_chunk=chunk,
        source_node_id=chunk.section_node_id, section_title='基金税务',
    )
    calls = []
    fail = True

    def ask(name, context, **kwargs):
        calls.append(context.get('stage_kind', name))
        if context.get('stage_index') == 1:
            if fail:
                raise AIResponseError('invalid response')
            if change == 'during_retry':
                ProjectSourceChunk.objects.filter(pk=chunk.pk).update(content='教学依据已更正。')
        return _micro_lesson_response(name, context)

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
    if change == 'expired':
        monkeypatch.setattr(micro_lesson_service, '_DRAFT_TTL', 0)
    failed = client.post(url, {}, format='json').data
    assert failed['status'] == 'failed' and failed['citations']
    calls.clear()
    fail = False
    args = {'regenerate': True}
    if change == 'restart':
        args['restart'] = True
    elif change == 'model':
        monkeypatch.setenv('AI_MODEL_CHAT', 'test-new-model')
    elif change == 'goal':
        models.TreeAtomPoint.objects.filter(pk=atom.pk).update(goal_statement='只考查个人合伙人。')
    elif change == 'level':
        args['learner_level'] = 'review'
    elif change == 'style':
        args['style'] = 'exam'
    elif change == 'version':
        models.AtomMicroLesson.objects.filter(atom=atom).update(version=5)
    elif change == 'source':
        ProjectSourceChunk.objects.filter(pk=chunk.pk).update(content='同一切片已有新版。')
    elif change == 'revoke':
        build.sources.remove(source)
    result = client.post(url, args, format='json').data
    if change == 'during_retry':
        assert result['failure_reason'] == 'source_changed' and 'stages' not in result
        assert calls == ['scenario_duel']
        calls.clear()
        result = client.post(url, args, format='json').data
    assert result['status'] == 'ready'
    assert calls == ['atom_micro_lesson_plan', 'asset_sort', 'scenario_duel']
    if change == 'revoke':
        assert not result['citations']


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_two_learners_on_one_public_tree_never_share_a_draft(client, sample_tree, admin_user, monkeypatch):
    build, _, atom, _ = sample_tree
    build.created_by = None
    build.save(update_fields=['created_by'])
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    calls = []

    def ask(name, context, **kwargs):
        calls.append(context.get('stage_kind', name))
        if context.get('stage_index') == 1:
            raise AIResponseError('invalid response')
        return _micro_lesson_response(name, context)

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
    assert client.post(url, {}, format='json').data['status'] == 'failed'
    client.force_authenticate(user=admin_user)
    calls.clear()
    assert client.post(url, {}, format='json').data['status'] == 'failed'
    assert calls == ['atom_micro_lesson_plan', 'asset_sort', 'scenario_duel', 'scenario_duel']


@pytest.mark.django_db(transaction=True)
@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_singleflight_prevents_duplicate_model_calls(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    model_entered = Event()
    release_model = Event()
    calls = []

    def ask(name, context, **kwargs):
        calls.append((name, context['style']))
        assert not connection.in_atomic_block
        model_entered.set()
        assert release_model.wait(timeout=10)
        return _micro_lesson_response(name, context, **kwargs)

    def generate():
        first_client = APIClient()
        first_client.force_authenticate(user=build.created_by)
        try:
            return first_client.post(url, {}, format='json')
        finally:
            connection.close()

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first_response = executor.submit(generate)
        try:
            assert model_entered.wait(timeout=10)
            duplicate = client.post(url, {}, format='json')
            assert duplicate.status_code == 200
            assert duplicate.data['status'] == 'generating'
            assert duplicate.data['atom'] == atom.pk
            assert client.get(url, {'poll_generation': 'true'}).data['status'] == 'generating'
            assert not models.AtomMicroLesson.objects.filter(atom=atom).exists()
            assert calls == [('atom_micro_lesson_plan', 'balanced')]
        finally:
            release_model.set()
        response = first_response.result(timeout=10)

    assert response.status_code == 200
    assert response.data['status'] == 'ready', response.data
    assert client.get(url, {'poll_generation': 'true'}).data == response.data
    assert models.AtomMicroLesson.objects.filter(atom=atom).count() == 1
    assert calls == [
        ('atom_micro_lesson_plan', 'balanced'),
        ('atom_micro_lesson', 'balanced'),
        ('atom_micro_lesson', 'balanced'),
    ]


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('old_protocol', [CURRENT_STAGE_PROTOCOL, '2.0.5'])
def test_micro_lesson_failed_refresh_preserves_ready_row_and_success_saves_snapshot(
    client, sample_tree, monkeypatch, old_protocol,
):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    project = ConversationProject.objects.create(user=build.created_by, name='基金学习')
    ProjectLearningEvent.objects.create(
        project=project, kind='stage_lesson', content={'build_id': str(build.pk), 'atom_id': atom.pk},
    )
    other_snapshot = {'schema_version': 'v2', 'stages': [_diagram_stage()]}
    old_script = {
        'schema_version': 'v2', 'protocol_version': old_protocol, 'stages': [_teaching_stage()],
    }
    lesson = models.AtomMicroLesson.objects.create(
        build=build, atom=atom, stage_script=old_script, previous_stage_script=other_snapshot,
        hook_summary='旧微课先检查基金的实际组织形式。', needs_refresh=True, stale_reason='new_source_aligned',
    )
    row = models.AtomMicroLesson.objects.filter(pk=lesson.pk)
    original_values = row.values().get()
    calls = []

    def invalid_response(name, context, **kwargs):
        if name == 'atom_micro_lesson_plan':
            return _micro_lesson_response(name, context)
        calls.append((context['stage_index'], context.get('repair_feedback')))
        result = _micro_lesson_response(name, context, **kwargs)
        if context['stage_index'] == 1:
            result['stage'] = {'kind': 'custom_sandbox'}
        return result

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', invalid_response)
    failed = client.post(url, {'regenerate': True}, format='json').data
    assert calls[:2] == [(0, None), (1, None)]
    assert len(calls) == 3 and calls[2][0] == 1 and calls[2][1]['error_code'] == 'invalid_stage_structure'
    assert failed['status'] == 'ready' and failed['id'] == lesson.pk
    assert failed['failure_reason'] and failed['error_message']
    assert failed['hook_summary'] == lesson.hook_summary and failed['stages'] == old_script['stages']
    assert not failed.get('teaching_plan')
    assert row.values().get() == original_values
    assert client.get(url, {'poll_generation': 'true'}).data['failure_reason'] == failed['failure_reason']
    assert row.values().get() == original_values
    if old_protocol == CURRENT_STAGE_PROTOCOL:
        assert client.get(url).data['failure_reason'] == ''

    def retry(name, context, **kwargs):
        assert name == 'atom_micro_lesson' and context['stage_index'] == 1
        return _micro_lesson_response(name, context)

    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', retry)
    refreshed = client.post(url, {'regenerate': True}, format='json').data
    assert refreshed['status'] == 'ready' and refreshed['id'] == lesson.pk
    assert refreshed['version'] == lesson.version + 1
    assert refreshed['protocol_version'] == CURRENT_STAGE_PROTOCOL
    assert refreshed['failure_reason'] == refreshed['error_message'] == ''
    lesson.refresh_from_db()
    assert lesson.stage_script['stages'] != old_script['stages']
    assert lesson.previous_stage_script == old_script
    assert (lesson.needs_refresh, lesson.stale_reason, lesson.failure_reason) == (False, '', '')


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
@pytest.mark.parametrize('protocol,shell,expected,stored_protocol,miss_reason', [
    (CURRENT_STAGE_PROTOCOL, False, True, CURRENT_STAGE_PROTOCOL, ''),
    ('2.1.3', False, True, '2.1.3', ''),
    ('2.0.5', False, True, CURRENT_STAGE_PROTOCOL, ''),
    ('1.9.0', False, False, '1.9.0', 'stale_protocol'),
    (CURRENT_STAGE_PROTOCOL, True, False, CURRENT_STAGE_PROTOCOL, 'empty_or_sandbox_shell'),
])
def test_micro_lesson_cache_gates_without_sources(
    client, sample_tree, monkeypatch, caplog, protocol, shell, expected, stored_protocol, miss_reason,
):
    build, _, atom, _ = sample_tree
    original = models.AtomMicroLesson.objects.create(build=build, atom=atom, stage_script={
        'schema_version': 'v2', 'protocol_version': protocol,
        'stages': [{'kind': 'custom_sandbox'}] if shell else [_teaching_stage()],
    })
    if shell:
        project = ConversationProject.objects.create(user=build.created_by, name='基金学习')
        ProjectLearningEvent.objects.create(
            project=project, kind='stage_lesson', content={'build_id': str(build.pk), 'atom_id': atom.pk},
        )
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    calls = []

    def ask(name, context, **kwargs):
        calls.append(name)
        return _micro_lesson_response(name, context, **kwargs)

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
    with caplog.at_level('INFO', logger=micro_lesson_service.__name__):
        cached = client.get(url).data
    assert cached['exists'] is expected
    assert cached['citations'] == []
    assert calls == []
    if miss_reason:
        assert f'miss_reason={miss_reason}' in caplog.text
    original.refresh_from_db()
    assert original.stage_script['protocol_version'] == stored_protocol
    if expected:
        assert cached['version'] == original.version
        assert not cached.get('teaching_plan')
        assert client.post(url, {}, format='json').data == cached
        assert calls == []
    else:
        new_lesson = client.post(url, {}, format='json').data
        assert new_lesson['version'] == original.version + 1
        assert new_lesson['protocol_version'] == CURRENT_STAGE_PROTOCOL
        assert new_lesson['teaching_plan'] == _teaching_plan('asset_sort', 'scenario_duel')
        assert client.post(url, {}, format='json').data == new_lesson
        assert calls == ['atom_micro_lesson_plan', 'atom_micro_lesson', 'atom_micro_lesson']


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
@pytest.mark.parametrize('version', [None, '1.9.0', CURRENT_STAGE_PROTOCOL])
def test_micro_lesson_keeps_usable_stale_content_for_learner_with_progress(
    client, sample_tree, monkeypatch, version,
):
    build, _, atom, _ = sample_tree
    project = ConversationProject.objects.create(user=build.created_by, name='基金学习')
    progress = ProjectLearningEvent.objects.create(
        project=project, kind='stage_lesson', content={'build_id': str(build.pk), 'atom_id': atom.pk},
    )
    script = {'schema_version': 'v2', 'stages': [_teaching_stage()]}
    if version is not None:
        script['protocol_version'] = version
    dirty = version == CURRENT_STAGE_PROTOCOL
    lesson = models.AtomMicroLesson.objects.create(
        build=build,
        atom=atom,
        stage_script=script,
        needs_refresh=dirty,
        stale_reason='new_source_aligned' if dirty else '',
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
        assert response.data['upgrade_available'] is True
        assert response.data['stale_reason'] == ('new_source_aligned' if dirty else 'stale_protocol')

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: False)
    failed_refresh = client.post(url, {'regenerate': True}, format='json').data
    assert failed_refresh['upgrade_available'] is True and failed_refresh['error_message']
    assert failed_refresh['failure_reason']
    assert failed_refresh['status'] == 'ready'
    assert client.get(url).data['error_message'] == ''
    lesson.refresh_from_db()
    assert lesson.stage_script == script and lesson.needs_refresh

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', _micro_lesson_response)
    refreshed = client.post(url, {'regenerate': True}, format='json').data
    assert refreshed['version'] == lesson.version + 1
    assert refreshed['upgrade_available'] is False
    assert refreshed['protocol_version'] == CURRENT_STAGE_PROTOCOL
    assert ProjectLearningEvent.objects.filter(pk=progress.pk).exists()
    lesson.refresh_from_db()
    assert (lesson.needs_refresh, lesson.stale_reason, lesson.failure_reason) == (False, '', '')
    assert lesson.previous_stage_script == script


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


def test_micro_lesson_sanitizers_accept_short_math_cells_and_moderate_decision_prompt():
    visual = micro_lesson_service.sanitize_micro_lesson_comparison({
        'columns': ['Θ(g)', 'o(g)'],
        'rows': [{'dimension': '是否成立', 'cells': ['成立', '不成立'], 'pitfall': 'O(1)'}],
    })
    assert visual is not None
    assert visual['payload']['rows'] == [
        {'dimension': '是否成立', 'cells': ['成立', '不成立'], 'pitfall': 'O(1)'},
    ]

    decision = micro_lesson_service.sanitize_micro_lesson_decision({
        'prompt': '当输入规模趋近无穷且两函数比值极限为零时，下列哪个渐近记号关系一定成立？',
        'options': [
            {'label': 'f(n) = o(g(n))', 'feedback': '比值趋于零说明 f 严格低阶于 g。', 'is_optimal': True},
            {'label': 'f(n) = Θ(g(n))', 'feedback': '同阶要求比值极限为正有限常数。', 'is_optimal': False},
        ],
    })
    assert 36 <= len(decision['prompt']) <= 60


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_sources_create_align_verify_delete_and_micro_lesson_flow(client, sample_tree, monkeypatch):
    build, block, atom1, atom2 = sample_tree
    monkeypatch.setattr(source_alignment.config, 'model_provider_configured', lambda operation: False)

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
    seen = {}
    plan_inputs = {}

    def ask(name, context, **kwargs):
        seen[context['atom']['code']] = context
        if name == 'atom_micro_lesson_plan':
            plan_inputs[context['atom']['code']] = context
            if context['atom']['code'] == atom2.code:
                return _teaching_plan('asset_sort', 'faded_derivation', 'spot_the_trap')
        return _micro_lesson_response(name, context, **kwargs)

    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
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
    assert gen_lesson.data['status'] == 'ready'
    assert gen_lesson.data['scenario_decision'] is None and not gen_lesson.data['quick_check']
    context = seen[atom1.code]
    assert context['grounding_mode'] == 'source_excerpts'
    assert 1 <= len(context['source_excerpts']) <= 3
    assert any('先分后税' in excerpt['excerpt'] for excerpt in context['source_excerpts'])
    assert plan_inputs[atom1.code]['source_excerpts'] == context['source_excerpts']
    assert plan_inputs[atom1.code]['atom']['step_role'] == 'foundation'

    # Subsequent GET hits cache directly
    cached_lesson = client.get(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/')
    assert cached_lesson.status_code == 200
    assert cached_lesson.data['exists'] is True
    assert cached_lesson.data['version'] == 1
    assert cached_lesson.data['protocol_version'] == CURRENT_STAGE_PROTOCOL
    assert [stage['kind'] for stage in cached_lesson.data['stages']] == ['asset_sort', 'scenario_duel']
    assert cached_lesson.data['teaching_plan'] == gen_lesson.data['teaching_plan']

    # Regenerate increments version
    regen_lesson = client.post(
        f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/',
        {'regenerate': True, 'style': 'exam'},
        format='json',
    )
    assert regen_lesson.status_code == 200
    assert regen_lesson.data['version'] == 2
    assert regen_lesson.data['style'] == 'exam'
    assert client.get(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/').data == cached_lesson.data
    assert client.get(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/', {'style': 'exam'}).data == regen_lesson.data

    models.TreeAtomEdge.objects.create(
        build=build, from_atom=atom1, to_atom=atom2, edge_strength='strong', rationale='先确定基金的组织形式。',
    )
    l3_lesson = client.post(f'/{build.pk}/atoms/{atom2.pk}/micro-lesson/', {}, format='json')
    assert l3_lesson.status_code == 200
    assert l3_lesson.data['status'] == 'ready'
    assert l3_lesson.data['difficulty_tier'] == 'L3'
    assert seen[atom2.code]['prerequisite_atoms'] == [atom1.name]
    assert plan_inputs[atom2.code]['prerequisite_atoms'] == [atom1.name]
    _, derivation, trap = l3_lesson.data['stages']
    assert [step['label'] for step in derivation['steps'] if step.get('is_gap')] == ['计算收益率']
    assert [option['label'] for option in derivation['gap_options'] if option['is_correct']] == ['以期初投入为分母']
    bugs = [segment for segment in trap['trap_passage']['segments'] if segment['is_bug']]
    bug, = bugs
    assert bug['fix_note'] == '划好份额后，由各合伙人按自己的身份缴所得税。'

    # 7. Delete alignment & source
    del_align = client.delete(f'/{build.pk}/sources/{source_id}/alignments/{first_align_id}/')
    assert del_align.status_code == 204
    del_source = client.delete(f'/{build.pk}/sources/{source_id}/')
    assert del_source.status_code == 204
    build.refresh_from_db()
    assert build.primary_source_id is None
    assert not build.sources.filter(pk=source.pk).exists()
    assert not build.source_alignments.filter(project_source=source).exists()
    project = ConversationProject.objects.create(user=build.created_by, name='基金学习')
    ProjectLearningEvent.objects.create(
        project=project, kind='stage_lesson', content={'build_id': str(build.pk), 'atom_id': atom1.pk},
    )
    after_source_delete = client.get(f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/').data
    assert after_source_delete['exists'] is False
    assert not after_source_delete.get('teaching_plan')
    assert after_source_delete['citations'] == []

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: False)
    failed_url = f'/{build.pk}/atoms/{atom1.pk}/micro-lesson/'
    old_lesson = models.AtomMicroLesson.objects.filter(atom=atom1, style='balanced')
    previous = old_lesson.values().get()
    failed = client.post(failed_url, {'regenerate': True}, format='json').data
    polled = client.get(failed_url, {'poll_generation': 'true'}).data
    for result in (failed, polled):
        assert result['status'] == 'failed' and result['exists'] is False
        assert result['citations'] == []
        assert 'stages' not in result
        assert not result.get('teaching_plan')
    assert old_lesson.values().get() == previous


@pytest.mark.parametrize('failure', [
    None, 'incomplete', 'truncated_length', 'wrong_kind', 'legacy_answer_flag', 'placeholder', 'missing_field',
])
@override_settings(ROOT_URLCONF='knowledge_builder.urls', UNIMIND_DSH_GENERATION_ENABLED=False)
def test_micro_lesson_narrow_schema_and_single_repair_through_structured_provider(
    client, sample_tree, monkeypatch, failure,
):
    build, block, atom, _ = sample_tree
    calls = []
    planning_calls = []
    plan = _teaching_plan('asset_sort', 'scenario_duel')

    def tool_result(name, result):
        return {'choices': [{
            'finish_reason': 'tool_calls',
            'message': {'tool_calls': [{
                'id': 'fixture_call',
                'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(result)},
            }]},
        }]}

    def fake_provider(messages, **kwargs):
        system, user = messages
        context = json.loads(user['content'].split('\n', 1)[1])
        assert kwargs['operation'] == 'knowledge_builder_micro_lesson'
        assert kwargs['strict_schema'] is True and kwargs['max_retries'] == 0
        assert kwargs.get('model_override') is None
        assert len(kwargs['tools']) == 1
        config, strict_body = _strict_tool_request(
            {'base_url': 'https://api.deepseek.com/chat/completions'}, {'tools': kwargs['tools']},
        )
        assert config['base_url'].endswith('/beta/chat/completions')
        function = strict_body['tools'][0]['function']
        params = function['parameters']
        assert function['strict'] is True
        assert not models.AtomMicroLesson.objects.filter(atom=atom).exists()
        if function['name'] == 'atom_micro_lesson_plan':
            assert not calls
            assert set(params['properties']) == {'knowledge_logic', 'stage_plan'}
            assert 'stage_kind' not in context and 'stage_plan' not in context
            assert context['atom']['name'] == atom.name
            planning_calls.append(context)
            return tool_result(function['name'], plan)
        assert len(planning_calls) == 1
        assert function['name'] == 'atom_micro_lesson'
        calls.append((system['content'], context))
        assert context['knowledge_logic'] == plan['knowledge_logic']
        assert context['stage_plan'] == plan['stage_plan']
        assert params['properties']['stage']['properties']['kind']['enum'] == [context['stage_kind']]
        assert all(field not in json.dumps(params) for field in (
            'anyOf', 'quick_check', 'scenario_decision', 'comparison_table', 'custom_sandbox',
            'visuals', 'narration_script', 'target_bucket_id', 'is_optimal', 'is_correct', '"id"',
        ))
        result = _micro_lesson_response('atom_micro_lesson', context)
        if context['stage_index'] == 0:
            result['hook_summary'] = f"<script>danger()</script><b>{result['hook_summary']}</b>"
            result['pitfalls'].extend(['机会成本要用同一口径。'] * 5)
            result['stage']['inline_terms'] = [
                {'term': '活期存款', 'definition': '可以随时支取的存款。'},
                {'term': '隔夜利率', 'definition': 'TBD'},
            ]
        else:
            result['stage']['prompt'] += '计算前请读完这个具体情景。' * 7
            result['stage']['reveal']['inline_terms'] = [{'term': '隔夜利率', 'definition': '待补充'}]
        if context['stage_index'] == 1 and 'repair_feedback' not in context:
            if failure == 'incomplete':
                return {'choices': []}
            if failure == 'truncated_length':
                return {'choices': [{'finish_reason': 'length'}]}
            if failure == 'wrong_kind':
                result['stage'] = {'kind': 'custom_sandbox'}
            if failure == 'legacy_answer_flag':
                result['stage']['distractor_options'][0]['is_optimal'] = True
            if failure == 'placeholder':
                result['stage']['reveal']['summary'] = '—'
            if failure == 'missing_field':
                del result['stage']['reason_gate']
        return tool_result(function['name'], result)

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(AIEngine, 'call_provider', fake_provider)
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    response = client.post(url, {}, format='json')
    assert response.status_code == 200
    assert response.data['status'] == 'ready', response.data
    prefix, _ = calls[0]
    _, shared_prefix = prefix.split('\n\nBlock 共享上下文：\n', 1)
    block_json, atom_json = shared_prefix.split('\n\nAtom 上下文：\n', 1)
    shared_block, shared_atom = json.loads(block_json), json.loads(atom_json)
    assert shared_block['block_title'] == block.short_title and shared_block['block_source_excerpts'] == []
    assert shared_atom['atom']['name'] == atom.name and shared_atom['prerequisite_atoms'] == []
    assert shared_atom['source_excerpts'] == [] and shared_atom['grounding_mode'] == 'canonical_curriculum'
    assert 'stage_plan' not in shared_atom and calls[0][1]['stage_plan'] == calls[1][1]['stage_plan']
    assert all(system == prefix for system, _ in calls)
    assert [context['stage_index'] for _, context in calls] == ([0, 1, 1] if failure else [0, 1])
    if failure:
        repair = calls[2][1]['repair_feedback']
        assert repair['error_code'] and repair['instruction']
        assert calls[2][1] == {**calls[1][1], 'repair_feedback': repair}
    assert 'repair_feedback' not in calls[0][1] and 'repair_feedback' not in calls[1][1]

    cache = models.AtomMicroLesson.objects.get(atom=atom)
    assert len(cache.pitfalls) == 4
    assert cache.hook_summary == '合伙企业所得分配至各合伙人后，由各合伙人按其主体身份纳税。'
    first, second = cache.stage_script['stages']
    legacy = _teaching_stage()
    assert set(first) == {*legacy, 'inline_terms'}
    assert (first['kind'], first['prompt']) == (legacy['kind'], legacy['prompt'])
    assert first['inline_terms'] == [{'term': '活期存款', 'definition': '可以随时支取的存款。'}]
    buckets = {bucket['id']: bucket['title'] for bucket in first['buckets']}
    assert len(buckets) == 2 and len({item['id'] for item in first['items']}) == 2
    for bucket in first['buckets']:
        assert set(bucket) == {'id', 'title', 'sub'}
    assert {bucket['title']: bucket['sub'] for bucket in first['buckets']} == {
        bucket['title']: bucket['sub'] for bucket in legacy['buckets']
    }
    for item in first['items']:
        assert set(item) == {'id', 'label', 'target_bucket_id', 'wrong_hint'}
    legacy_buckets = {bucket['id']: bucket['title'] for bucket in legacy['buckets']}
    assert {item['label']: (buckets[item['target_bucket_id']], item['wrong_hint']) for item in first['items']} == {
        item['label']: (legacy_buckets[item['target_bucket_id']], item['wrong_hint']) for item in legacy['items']
    }
    assert [option['title'] for option in second['options'] if option['is_optimal']] == ['各合伙人']
    assert [option['label'] for option in second['reason_gate']['options'] if option['is_correct']] == [
        '各合伙人的主体身份',
    ]
    assert second['reveal']['inline_terms'] == [] and len(second['prompt']) > 60
    assert response.data['stages'] == cache.stage_script['stages']
    assert response.data['teaching_plan'] == plan
    assert client.get(url).data == response.data
    assert client.post(url, {}, format='json').data == response.data
    assert len(planning_calls) == 1
    assert len(calls) == (3 if failure else 2)


@override_settings(ROOT_URLCONF='knowledge_builder.urls', UNIMIND_LEARNING_EXPERIMENTS_ENABLED=False,
                   UNIMIND_LEARNING_EXPERIMENTS_PROTOTYPE=False)
def test_experiment_access_rechecked_on_each_cached_lesson_read(client, user, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', _micro_lesson_response)

    lesson = client.post(url, {}, format='json').data
    assert lesson['teaching_plan']['stage_plan'][0]['experiment']
    assert lesson['experiments_available'] is False

    def unexpected_generation(operation):
        pytest.fail(f'Checking experiment access must not regenerate the lesson: {operation}')

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', unexpected_generation)
    with override_settings(UNIMIND_LEARNING_EXPERIMENTS_ENABLED=True):
        assert client.get(url).data == {**lesson, 'experiments_available': True}
        profile = UserAccessProfile.objects.create(user=user, blocked_permissions=['ai.assistant'])
        assert client.post(url, {}, format='json').data == lesson
        profile.blocked_permissions = []
        profile.save(update_fields=['blocked_permissions'])
        assert client.get(url).data == {**lesson, 'experiments_available': True}
    assert client.get(url).data == lesson


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_does_not_gate_on_legacy_interaction_fields(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)

    def ask(name, context, **kwargs):
        assert 'repair_feedback' not in context
        if name == 'atom_micro_lesson_plan':
            return _micro_lesson_response(name, context)
        return {
            **_micro_lesson_response(name, context),
            'comparison_table': {'rows': ['—']},
            'visuals': [{'type': 'comparison_table', 'payload': {'rows': ['—']}}],
            'scenario_decision': {'prompt': '向' * 100},
            'quick_check': {'options': [None], 'answer': 'missing'},
        }

    monkeypatch.setattr(micro_lesson_service.prompts, 'ask', ask)
    lesson = client.post(f'/{build.pk}/atoms/{atom.pk}/micro-lesson/', {}, format='json').data
    assert lesson['status'] == 'ready'
    assert lesson['visuals'] == []
    assert lesson['scenario_decision'] is None and not lesson['quick_check']


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_learner_level_selects_independent_cache_versions(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    build.requirements = {'learner_level': 'review'}
    build.save(update_fields=['requirements'])
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'
    seen = []

    def ask(name, context, **kwargs):
        seen.append((name, context['learner_level']))
        if name == 'atom_micro_lesson_plan' and context['learner_level'] == 'review':
            return _teaching_plan('scenario_duel')
        return _micro_lesson_response(name, context)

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
    assert seen == [
        ('atom_micro_lesson_plan', 'review'), ('atom_micro_lesson', 'review'),
        ('atom_micro_lesson_plan', 'novice'), ('atom_micro_lesson', 'novice'), ('atom_micro_lesson', 'novice'),
        ('atom_micro_lesson_plan', 'review'), ('atom_micro_lesson', 'review'),
    ]


@override_settings(ROOT_URLCONF='knowledge_builder.urls')
def test_micro_lesson_review_does_not_read_existing_novice_slot(client, sample_tree, monkeypatch):
    build, _, atom, _ = sample_tree
    original = models.AtomMicroLesson.objects.create(
        build=build, atom=atom, hook_summary='已备好的基础微课。',
        stage_script={'schema_version': 'v2', 'protocol_version': CURRENT_STAGE_PROTOCOL, 'stages': [_teaching_stage()]},
    )
    url = f'/{build.pk}/atoms/{atom.pk}/micro-lesson/'

    def unexpected_generation(operation):
        pytest.fail(f'Cache lookup called generation operation {operation}.')

    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', unexpected_generation)

    novice = client.get(url).data
    assert novice['learner_level'] == 'novice'
    assert novice['id'] == original.pk
    review = client.get(url, {'learner_level': 'review'}).data
    assert review['learner_level'] == 'review'
    assert review['exists'] is False
    assert client.get(url, {'style': 'unknown'}).status_code == 400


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
    monkeypatch.setattr(source_alignment.config, 'model_provider_configured', lambda operation: False)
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


def test_new_source_chunks_mark_only_the_aligned_atoms_across_slots(sample_tree, user, monkeypatch):
    build, _, atom, other_atom = sample_tree
    project = ConversationProject.objects.create(user=user, name='基金学习')
    source = _ready_project_source(project, '基金讲义')
    build.sources.add(source)
    lessons = models.AtomMicroLesson.objects
    novice = lessons.create(build=build, atom=atom)
    review = lessons.create(build=build, atom=atom, learner_level='review', style='exam', version=2)
    unmatched = lessons.create(build=build, atom=other_atom)
    monkeypatch.setattr(source_alignment.config, 'model_provider_configured', lambda operation: False)
    monkeypatch.setattr(source_alignment, '_heuristic_align_batch', lambda batch, nodes, sections, role: [{
        'atom_code': atom.code, 'source_node_id': source.chunks.first().section_node_id, 'confidence': 0.9,
    }])

    first = source_alignment.align_project_source(build, source)
    assert first['created_count'] == 1
    assert [row.atom_id for row in first['alignments']] == [atom.pk]
    assert set(lessons.filter(needs_refresh=True, stale_reason='new_source_aligned').values_list('pk', flat=True)) == {
        novice.pk, review.pk,
    }
    unmatched.refresh_from_db()
    assert (unmatched.needs_refresh, unmatched.stale_reason) == (False, '')

    lessons.filter(atom=atom).update(needs_refresh=False, stale_reason='')
    refreshed = source_alignment.align_project_source(build, source)
    assert refreshed['created_count'] == 0
    assert refreshed['alignments'][0].pk == first['alignments'][0].pk
    assert not lessons.filter(needs_refresh=True).exists()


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
    monkeypatch.setattr(source_alignment.config, 'model_provider_configured', lambda operation: False)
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
    monkeypatch.setattr(source_alignment.config, 'model_provider_configured', lambda operation: False)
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
    rows.update(updated_at=current.updated_at - timedelta(seconds=1))
    source_alignment.sync_project_sources_to_build(project)
    assert set(rows.values_list('pk', flat=True)) == current_ids
    assert not rows.filter(updated_at__lt=current.updated_at).exists()
    assert align(build, current, skip_if_current=True)['created_count'] == 0
    assert set(rows.values_list('pk', flat=True)) == current_ids


def test_streaming_source_alignment_preserves_previous_rows_and_skips_skeletons(sample_tree, user, monkeypatch):
    monkeypatch.setattr(source_alignment.config, 'model_provider_configured', lambda operation: False)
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
