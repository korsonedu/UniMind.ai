from unittest.mock import Mock

import pytest
from celery.exceptions import Reject
from django.contrib.auth import get_user_model
from kombu.exceptions import OperationalError

from ai_assistant.models import (
    ConversationProject, LearningKnowledgeVersion, ProjectLearning, ProjectSource, ProjectSourceChunk,
)
from knowledge_builder.models import AtomMicroLesson, KnowledgeTreeBuild, LearningBlock
from knowledge_builder.pipeline import run_build
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL
from knowledge_builder.tasks import materialize_single_block
from knowledge_builder.tests.streaming_fixtures import entry_lesson, seed_plan  # noqa: F401


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def knowledge_builder_urls(settings):
    settings.ROOT_URLCONF = 'knowledge_builder.urls'


@pytest.fixture
def new_build(auth_client, user, monkeypatch):
    def create(*, project=None, **payload):
        submitted = Mock()
        monkeypatch.setattr('knowledge_builder.views.build_knowledge_tree.apply_async', submitted)
        data = {'subject': '公司理财', 'intent_mode': 'quick_concept', **payload}
        if project:
            data['project_id'] = project.pk
        response = auth_client.post('/', data, format='json')
        assert response.status_code == 202, response.data
        submitted.assert_called_once_with(args=(response.data['id'],), queue='high_priority')
        build = KnowledgeTreeBuild.objects.get(pk=response.data['id'])
        assert build.created_by == user
        return build

    return create


@pytest.fixture
def streaming_tree(new_build, seed_plan, entry_lesson, monkeypatch):
    def start(*, before_entry=None, model_requests=None, **payload):
        build = new_build(**payload)

        def ask(name, context, operation, **options):
            if model_requests is not None:
                model_requests.append((name, context, options))
            if name == 'streaming_seed':
                assert context['subject'] == build.subject
                return seed_plan
            assert name == 'streaming_entry'
            if before_entry is not None:
                before_entry(build)
            return entry_lesson

        monkeypatch.setattr('knowledge_builder.streaming_seed.prompts.ask', ask)
        run_build(build.pk)
        build.refresh_from_db()
        return build

    return start


def test_only_interest_entry_omits_the_separate_quick_check(entry_lesson):
    import jsonschema
    from knowledge_builder.schemas import schema_for

    schema = schema_for('streaming_entry', {'intent_mode': 'quick_concept'})
    assert 'quick_check' not in schema['properties']
    assert 'scenario_decision' in schema['required']
    jsonschema.validate({k: v for k, v in entry_lesson.items() if k != 'quick_check'}, schema)
    for intent in ('hands_on', 'deep_exam'):
        standard = schema_for('streaming_entry', {'intent_mode': intent})
        assert 'quick_check' in standard['required']
        jsonschema.validate(entry_lesson, standard)


def test_seed_publishes_skeleton_then_only_b01_can_be_studied(
    auth_client, user, streaming_tree, seed_plan, entry_lesson,
):
    project = ConversationProject.objects.create(user=user, name='折现学习')
    observed_ids = {}

    def before_entry(build):
        response = auth_client.get(f'/{build.pk}/')
        assert response.status_code == 200, response.data
        assert response.data['planned_blocks'] == len(seed_plan['blocks'])
        assert response.data['completed_blocks'] == 0
        assert len(response.data['block_edges']) == len(seed_plan['edges'])
        assert all(row['materialization_status'] == 'skeleton' and not row['steps'] for row in response.data['blocks'])
        observed_ids.update((row['code'], row['id']) for row in response.data['blocks'])

    requests = []
    build = streaming_tree(project=project, before_entry=before_entry, model_requests=requests)
    assert build.status == 'STREAMING'
    assert build.current_stage == 'streaming_blocks'
    assert (build.completed_blocks, build.planned_blocks) == (1, 5)
    assert dict(build.blocks.values_list('code', 'pk')) == observed_ids
    assert list(build.blocks.values_list('code', 'layer', 'is_entry_block')) == [
        ('B01', 1, True), ('B02', 2, False), ('B03', 2, False), ('B04', 3, False), ('B05', 3, False),
    ]
    assert dict(build.blocks.values_list('code', 'materialization_status')) == {
        'B01': 'ready', 'B02': 'skeleton', 'B03': 'skeleton', 'B04': 'skeleton', 'B05': 'skeleton',
    }
    entry = build.blocks.get(code='B01')
    assert entry.steps.count() == len(entry_lesson['steps'])
    assert build.atoms.count() == len(entry_lesson['steps'])
    first_atom = entry.steps.first().step_atoms.get().atom
    lesson = AtomMicroLesson.objects.get(build=build, atom=first_atom)
    assert lesson.status == AtomMicroLesson.Status.READY
    assert lesson.hook_summary == entry_lesson['hook_summary']
    assert lesson.stage_script['protocol_version'] == CURRENT_STAGE_PROTOCOL
    assert lesson.stage_script['stages'][0]['kind'] == 'diagram_anatomy'
    lesson_url = f'/{build.pk}/atoms/{first_atom.pk}/micro-lesson/'
    warmed = auth_client.get(lesson_url).data
    assert warmed['id'] == lesson.pk
    assert warmed['style'] == 'balanced'
    assert warmed['prefer_micro_lesson_view'] is True
    assert warmed['stages'] == lesson.stage_script['stages']
    assert not warmed.get('teaching_plan')
    assert auth_client.post(lesson_url, {}, format='json').data == warmed
    assert [name for name, _, _ in requests] == ['streaming_seed', 'streaming_entry']
    assert lesson.scenario_decision == entry_lesson['scenario_decision']
    diagram, comparison = lesson.visuals
    assert diagram['type'] == 'concept_diagram'
    assert comparison['type'] == 'comparison_table'
    assert comparison['payload']['columns'] == ['复利', '单利']
    assert [row['cells'] for row in comparison['payload']['rows']] == [['110 元', '100 元'], ['121 元', '120 元']]
    assert lesson.quick_check is None
    assert lesson.atom.point_question == entry.core_question
    assert lesson.key_terms == entry_lesson['key_terms']
    assert not build.cross_block_interfaces.exists()
    state = ProjectLearning.objects.get(project=project)
    assert state.planning_enabled
    assert len(state.plan['stages']) == 1
    snapshot = LearningKnowledgeVersion.objects.get(pk=state.plan['knowledge_path']['version_id']).snapshot
    node, = snapshot['nodes']
    assert node['builder_block_ids'] == [entry.pk]


def test_adjustment_rebuilds_the_whole_project_graph_from_new_material(
    auth_client, user, streaming_tree, seed_plan, entry_lesson, monkeypatch,
):
    project = ConversationProject.objects.create(user=user, name='折现学习')
    original = streaming_tree(project=project)
    original_entry = original.blocks.get(code='B01')
    old_version = ProjectLearning.objects.get(project=project).plan['knowledge_path']['version_id']
    old_source, new_source = [
        ProjectSource.objects.create(
            user=user, project=project, source_type='text', title=title, status='ready',
        ) for title in ('原讲义', '新讲义')
    ]
    original.sources.add(old_source)
    ProjectSourceChunk.objects.create(
        source=new_source, chunk_index=0, anchor_type='section', locator_label='正文', content='先从年金现金流开始。',
    )
    new_source.is_selected = False
    new_source.save(update_fields=['is_selected'])
    instruction = '按新讲义重做整个知识图谱。\n只要三块，先从年金讲起。'

    def ask(name, context, operation, **options):
        if name == 'adjust_streaming_graph':
            assert context['instruction'] == instruction
            assert context['blocks'][0]['locked']
            source = next(row for row in context['sources'] if row['title'] == new_source.title)
            if 'validation_error' not in context:
                return {'action': 'edit', 'source_refs': [source['ref']], 'remove_codes': [],
                        'new_blocks': [], 'rename_blocks': [], 'links': []}
            return {'action': 'rebuild', 'subject': '', 'source_refs': [source['ref']], 'question': '',
                    'block_count': 3, 'remove_codes': [], 'new_blocks': [], 'rename_blocks': [], 'links': []}
        assert context['requirements']['graph_revision'] == instruction
        assert context['source_preview'][0]['excerpt'] == '先从年金现金流开始。'
        assert [row['title'] for row in context['source_preview']] == ['新讲义']
        if name == 'streaming_seed':
            assert context['block_count'] == [3, 3]
            return {'blocks': seed_plan['blocks'][:3], 'edges': seed_plan['edges'][:2]}
        return entry_lesson

    monkeypatch.setattr('knowledge_builder.prompts.ask', ask)
    response = auth_client.post(f'/{original.pk}/adjust/', {'instruction': instruction}, format='json')
    assert response.status_code == 202, response.data
    rebuilt = KnowledgeTreeBuild.objects.get(pk=response.data['id'], parent_build=original)
    assert rebuilt.project == project
    assert response.data['source_ids'] == [str(new_source.pk)]
    assert ProjectLearning.objects.get(project=project).plan['knowledge_path']['version_id'] == old_version

    run_build(rebuilt.pk)
    assert rebuilt.blocks.count() == 3
    new_version = ProjectLearning.objects.get(project=project).plan['knowledge_path']['version_id']
    assert new_version != old_version
    assert LearningKnowledgeVersion.objects.get(pk=new_version).snapshot['builder']['build_id'] == str(rebuilt.pk)
    assert original.blocks.get(code='B01').pk == original_entry.pk


def test_seed_persists_duplicate_edges_once_in_first_seen_order(streaming_tree, seed_plan):
    expected_edges = [(edge['from_block'], edge['to_block']) for edge in seed_plan['edges']]
    seed_plan['edges'].insert(2, seed_plan['edges'][0].copy())
    seed_plan['edges'].append(seed_plan['edges'][1].copy())

    build = streaming_tree()

    assert build.status == 'STREAMING'
    assert list(build.block_edges.order_by('pk').values_list('from_block__code', 'to_block__code')) == expected_edges


def test_seed_persists_layers_from_longest_prerequisite_path(streaming_tree, seed_plan):
    seed_plan['edges'].append({'from_block': 'B02', 'to_block': 'B03'})

    build = streaming_tree()

    assert build.status == 'STREAMING'
    assert dict(build.blocks.values_list('code', 'layer')) == {
        'B01': 1, 'B02': 2, 'B03': 3, 'B04': 4, 'B05': 3,
    }


@pytest.mark.parametrize('failed_index, status, category', [
    pytest.param(0, 429, 'upstream_4xx', id='seed-rate-limit'),
    pytest.param(1, 0, 'connect_timeout', id='entry-connect-timeout'),
])
def test_cold_start_retries_transient_provider_errors_without_validation_feedback(
    new_build, seed_plan, entry_lesson, monkeypatch, failed_index, status, category,
):
    from ai_engine.service import AICallError
    from knowledge_builder import llm_runtime

    build = new_build()
    replies = [seed_plan, entry_lesson]
    replies.insert(failed_index, AICallError('transient failure', upstream_status=status, error_category=category))
    ask = Mock(side_effect=replies)
    monkeypatch.setattr('knowledge_builder.streaming_seed.prompts.ask', ask)
    monkeypatch.setattr(llm_runtime, 'sleep', Mock())

    run_build(build.pk)

    build.refresh_from_db()
    assert (build.status, build.completed_blocks) == ('STREAMING', 1)
    expected_stages = ['streaming_seed', 'streaming_entry']
    expected_stages.insert(failed_index, expected_stages[failed_index])
    assert [request.args[0] for request in ask.call_args_list] == expected_stages
    first_request, retry = ask.call_args_list[failed_index:failed_index + 2]
    assert retry == first_request
    assert retry.kwargs['max_attempts'] == 1
    assert 'validation_errors' not in retry.args[1]
    assert 'previous_reply' not in retry.args[1]


@pytest.mark.parametrize('option_changes, answer, error_message', [
    pytest.param({'key': 'A'}, 'A', '选项编号不能重复', id='duplicate-key'),
    pytest.param({'label': '100 元'}, 'A', '选项文本不能重复', id='duplicate-label'),
    pytest.param({}, 'C', "答案 'C' 必须在选项编号中", id='answer-outside-options'),
])
def test_streaming_entry_repairs_invalid_quick_check(
    new_build, seed_plan, entry_lesson, monkeypatch, option_changes, answer, error_message,
):
    build = new_build(intent_mode='hands_on')
    seed_plan['blocks'].append(dict(code='B06', short_title='应用', core_question='如何选择方案？'))
    seed_plan['edges'].append({'from_block': 'B05', 'to_block': 'B06'})
    quick_check = entry_lesson['quick_check']
    first, second = quick_check['options']
    invalid_lesson = {
        **entry_lesson,
        'quick_check': {**quick_check, 'options': [first, {**second, **option_changes}], 'answer': answer},
    }
    ask = Mock(side_effect=[seed_plan, invalid_lesson, entry_lesson])
    monkeypatch.setattr('knowledge_builder.streaming_seed.prompts.ask', ask)

    run_build(build.pk)

    build.refresh_from_db()
    assert (build.status, build.completed_blocks) == ('STREAMING', 1)
    entry = build.blocks.get(code='B01')
    assert entry.materialization_status == LearningBlock.MaterializationStatus.READY
    lesson = AtomMicroLesson.objects.get(build=build)
    assert lesson.status == AtomMicroLesson.Status.READY
    assert lesson.quick_check['answer'] == quick_check['answer']
    assert lesson.quick_check['option_feedback']['B'] == quick_check['options'][1]['feedback']
    assert [(option['key'], option['label']) for option in lesson.quick_check['options']] == [
        (option['key'], option['label']) for option in quick_check['options']
    ]
    assert [request.args[0] for request in ask.call_args_list] == [
        'streaming_seed', 'streaming_entry', 'streaming_entry',
    ]
    _, first_request, repair_request = ask.call_args_list
    repair_context = dict(repair_request.args[1])
    error, = repair_context.pop('validation_errors')
    assert error_message in error['message']
    assert repair_context.pop('previous_reply') == invalid_lesson
    assert repair_context == first_request.args[1]
    assert repair_request.args[2] == first_request.args[2]
    assert repair_request.kwargs['max_attempts'] == first_request.kwargs['max_attempts'] == 1


def test_light_anchor_accepts_a_pending_owned_source(user, new_build):
    project = ConversationProject.objects.create(user=user, name='折现学习')
    source = ProjectSource.objects.create(
        user=user, project=project, source_type=ProjectSource.Type.PDF, title='公司理财讲义',
        status=ProjectSource.Status.PROCESSING,
    )
    build = new_build(
        project=project, source_ids=[str(source.pk)], intent_mode='hands_on',
        baseline_level='intermediate', custom_note='只看第 3–5 章',
    )
    assert build.project_id == project.pk
    assert list(build.sources.all()) == [source]
    assert {field: build.requirements[field] for field in ('intent_mode', 'baseline_level', 'custom_note')} == {
        'intent_mode': 'hands_on', 'baseline_level': 'intermediate', 'custom_note': '只看第 3–5 章',
    }
    assert build.learner_signal['intent_mode'] == 'hands_on'
    assert build.learner_signal['baseline_level'] == 'intermediate'
    assert build.learner_signal['custom_note'] == '只看第 3–5 章'


def test_seed_uses_only_toc_or_bounded_early_source_text(user, streaming_tree):
    pdf = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD, source_type=ProjectSource.Type.PDF,
        title='公司理财讲义', status=ProjectSource.Status.PROCESSING,
        toc_tree=[{'title': '第 1 章：现值与估值', 'children': []}],
    )
    video = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD,
        source_type=ProjectSource.Type.EXTERNAL_VIDEO, title='估值课', status=ProjectSource.Status.PROCESSING,
    )
    unindexed_pdf = ProjectSource.objects.create(
        user=user, owner_scope=ProjectSource.OwnerScope.STANDALONE_BUILD, source_type=ProjectSource.Type.PDF,
        title='公司理财习题', status=ProjectSource.Status.PROCESSING,
    )
    ProjectSourceChunk.objects.create(
        source=pdf, chunk_index=1, anchor_type=ProjectSourceChunk.Anchor.PAGE,
        page_number=1, locator_label='第 1 页', content='使用目录，正文留给后台解析。',
    )
    ProjectSourceChunk.objects.create(
        source=video, chunk_index=1, anchor_type=ProjectSourceChunk.Anchor.TIMESTAMP,
        start_seconds=20, end_seconds=50, locator_label='00:20', content='估值以未来现金流为基础。',
    )
    ProjectSourceChunk.objects.create(
        source=video, chunk_index=2, anchor_type=ProjectSourceChunk.Anchor.TIMESTAMP,
        start_seconds=901, end_seconds=1100, locator_label='15:01', content='前十五分钟之外的字幕',
    )
    ProjectSourceChunk.objects.create(
        source=unindexed_pdf, chunk_index=1, anchor_type=ProjectSourceChunk.Anchor.PAGE,
        page_number=1, locator_label='第 1 页', content='现金流' * 900,
    )
    requests = []
    build = streaming_tree(source_ids=[str(pdf.pk), str(video.pk), str(unindexed_pdf.pk)], model_requests=requests)
    assert build.status == 'STREAMING'
    assert [name for name, _, _ in requests] == ['streaming_seed', 'streaming_entry']
    assert requests[0][2]['max_tokens'] <= 800
    assert requests[1][2]['max_tokens'] <= 1500
    for _, context, options in requests:
        assert options['max_attempts'] == 1
        book, lecture, exercise = context['source_preview']
        assert book['toc'] == ['第 1 章：现值与估值']
        assert 'excerpt' not in book
        assert lecture['excerpt'] == '估值以未来现金流为基础。'
        assert exercise['excerpt'].startswith('现金流')
        assert sum(len(item.get('excerpt', '')) for item in context['source_preview']) <= 2000


@pytest.mark.parametrize(('extra_edge', 'expected_details'), [
    pytest.param(('B02', 'B16'), ('未知块', 'B02', 'B16'), id='unknown-block'),
    pytest.param(('B04', 'B02'), ('有向环', 'B02 -> B04 -> B02'), id='cycle'),
    pytest.param(None, ('unreachable_blocks', 'B05'), id='unreachable-block'),
])
@pytest.mark.parametrize('remaining_seconds', [4.0, 3.9])
def test_invalid_seed_is_repaired_only_with_enough_time(
    new_build, seed_plan, entry_lesson, monkeypatch, caplog, extra_edge, expected_details, remaining_seconds,
):
    from time import monotonic

    from knowledge_builder.exceptions import InvariantViolationError

    build = new_build()
    invalid_edges = seed_plan['edges'].copy()
    if extra_edge is None:
        invalid_edges.pop()  # Remove the only edge into B05.
    else:
        source, target = extra_edge
        invalid_edges.append({'from_block': source, 'to_block': target})
    invalid_seed = {**seed_plan, 'edges': invalid_edges}
    now = monotonic()
    requests = []

    def ask(name, context, operation, **options):
        nonlocal now
        requests.append((name, context, operation, options))
        if len(requests) == 1:
            now = options['deadline'] - remaining_seconds
            return invalid_seed
        if name == 'streaming_seed':
            return seed_plan
        assert name == 'streaming_entry'
        return entry_lesson

    monkeypatch.setattr('knowledge_builder.streaming_seed.monotonic', lambda: now)
    monkeypatch.setattr('knowledge_builder.streaming_seed.prompts.ask', ask)

    if remaining_seconds < 4:
        with pytest.raises(InvariantViolationError) as failure:
            run_build(build.pk)
        assert all(detail in str(failure.value) for detail in expected_details)
        assert [name for name, *_ in requests] == ['streaming_seed']
        build.refresh_from_db()
        assert build.status == 'FAILED'
        assert not build.blocks.exists()
    else:
        run_build(build.pk)
        assert [name for name, *_ in requests] == ['streaming_seed', 'streaming_seed', 'streaming_entry']
        _, initial_context, operation, initial_options = requests[0]
        _, repair_context, repair_operation, repair_options = requests[1]
        assert repair_context['previous_reply'] == invalid_seed
        errors = repair_context['validation_errors']
        assert all(any(detail in error['message'] for error in errors) for detail in expected_details)
        assert initial_context == {
            key: value for key, value in repair_context.items() if key not in ('validation_errors', 'previous_reply')
        }
        assert repair_operation == operation
        assert initial_options['deadline'] == repair_options['deadline']
        assert initial_options['max_attempts'] == repair_options['max_attempts'] == 1
        build.refresh_from_db()
        assert build.status == 'STREAMING'
        assert (build.completed_blocks, build.planned_blocks) == (1, len(seed_plan['blocks']))

    warning, = [record for record in caplog.records if record.name == 'knowledge_builder.streaming_seed']
    assert warning.build_id == build.pk
    assert warning.stage == 'streaming_seed'
    assert warning.attempt == 1
    assert warning.block_codes == [block['code'] for block in invalid_seed['blocks']]
    assert warning.edges == [(edge['from_block'], edge['to_block']) for edge in invalid_edges]
    assert all(any(detail in error['message'] for error in warning.validation_errors) for detail in expected_details)


def test_seed_schema_failure_retries_only_once_without_a_parsed_reply(new_build, monkeypatch):
    from knowledge_builder.exceptions import AIResponseError

    build = new_build()
    ask = Mock(side_effect=[AIResponseError('无法解析输出'), AIResponseError('修复后仍无法解析输出')])
    monkeypatch.setattr('knowledge_builder.streaming_seed.prompts.ask', ask)

    with pytest.raises(AIResponseError, match='修复后仍无法解析输出'):
        run_build(build.pk)

    first, repair = ask.call_args_list
    assert first.args[0] == repair.args[0] == 'streaming_seed'
    assert 'previous_reply' not in repair.args[1]
    issue, = repair.args[1]['validation_errors']
    assert issue['message'] == '无法解析输出'
    build.refresh_from_db()
    assert build.status == 'FAILED'
    assert not build.blocks.exists()


@pytest.mark.parametrize('payload', [
    {'intent_mode': 'unknown'}, {'baseline_level': 'unknown'},
    {'custom_note': '字' * 201}, {'custom_note': '范围\n第 5 章'},
])
def test_create_validates_light_anchor(auth_client, payload):
    response = auth_client.post('/', {'subject': '公司理财', **payload}, format='json')
    assert response.status_code == 400, response.data
    assert not KnowledgeTreeBuild.objects.exists()


def test_streaming_mutations_are_owner_only(auth_client):
    other = get_user_model().objects.create_user(username='other')
    for owner in (other, None):
        build = KnowledgeTreeBuild.objects.create(subject='公司理财', created_by=owner, status='STREAMING')
        block = LearningBlock.objects.create(
            build=build, code='B01', short_title='现值', materialization_status='skeleton',
        )
        assert auth_client.post(f'/{build.pk}/blocks/{block.pk}/prioritize/').status_code == 404
        assert auth_client.post(
            f'/{build.pk}/learner-signal/', {'event': 'need_intuition', 'block_code': block.code}, format='json',
        ).status_code == 404
        block.refresh_from_db()
        build.refresh_from_db()
        assert not block.priority
        assert not build.learner_signal


def test_existing_block_defaults_to_ready(auth_client, user):
    build = KnowledgeTreeBuild.objects.create(subject='公司理财', created_by=user, status='COMPLETED')
    LearningBlock.objects.create(build=build, code='B1', short_title='现值')
    response = auth_client.get(f'/{build.pk}/')
    assert response.status_code == 200, response.data
    block, = response.data['blocks']
    assert block['materialization_status'] == 'ready'
    assert block['materialization_error'] == ''


def test_quick_check_correction_does_not_count_as_first_try_mastery(auth_client, user):
    build = KnowledgeTreeBuild.objects.create(
        subject='公司理财', created_by=user, status='STREAMING',
        learner_signal={'baseline_level': 'beginner', 'effective_depth': 'beginner'},
    )
    entry = LearningBlock.objects.create(build=build, code='B01', short_title='现值与复利')
    origin = {'source': 'quick_check', 'step_index': 1, 'atom_code': 'B01-A1', 'lesson_version': 1}

    def send(event, detail):
        response = auth_client.post(f'/{build.pk}/learner-signal/', {
            'event': event, 'block_code': entry.code, 'detail': detail,
        }, format='json')
        assert response.status_code == 200, response.data
        return response.data['learner_signal']

    send('misconception', {**origin, 'tag': '混淆现值与终值'})
    corrected = send('quick_check_first_try_pass', origin)
    assert corrected['misconception_tags'] == ['混淆现值与终值']
    assert not corrected.get('quick_check_first_try_passes')
    fluent = send('quick_check_first_try_pass', {**origin, 'step_index': 2, 'atom_code': 'B01-A2'})
    assert len(fluent['quick_check_first_try_passes']) == 1
    assert fluent['effective_depth'] == 'beginner'
    adapted = send('fast_forward', {'step_index': 1, 'atom_code': 'B01-A1'})
    assert adapted['fast_forward_blocks'] == ['B01']
    assert adapted['effective_depth'] == 'intermediate'


@pytest.fixture
def generate_block(monkeypatch):
    def generate(call, context, block, module_path, predecessors, chunks, profile, **options):
        code = f"{block['code']}-A01"
        return {
            'atoms': [{
                'code': code, 'module_code': block['module_code'], 'name': block['short_title'],
                'goal_statement': block['core_question'], 'parent_path': module_path,
                'goal_type': '概念辨析', 'granularity_minutes': 4, 'cognitive_level': '理解',
                'key_elements': [block['short_title']], 'order': 1,
            }],
            'atom_edges': [],
            'plan': {
                'narrative_summary': block['core_question'],
                'steps': [{
                    'step_index': 1, 'step_title': block['short_title'], 'step_role': profile.step_roles[0],
                    'core_atoms': [code], 'extension_atoms': [], 'branch_condition': '', 'intra_lines': [],
                }],
            },
            'interfaces': [],
        }

    provider = Mock(side_effect=generate)
    monkeypatch.setattr('knowledge_builder.streaming_queue.generate_block_internals', provider)
    return provider


def test_prioritize_selects_requested_block_before_topological_order(
    auth_client, streaming_tree, monkeypatch, django_capture_on_commit_callbacks,
):
    build = streaming_tree()
    blocks = {block.code: block for block in build.blocks.all()}
    submission = Mock()
    monkeypatch.setattr(materialize_single_block, 'apply_async', submission)

    with django_capture_on_commit_callbacks(execute=True):
        response = auth_client.post(f"/{build.pk}/blocks/{blocks['B05'].pk}/prioritize/")
    assert response.status_code in (200, 202), response.data
    build.refresh_from_db()
    blocks['B05'].refresh_from_db()
    assert build.priority_block_codes[0] == 'B05'
    assert blocks['B05'].priority > 0
    assert [call.kwargs['args'] for call in submission.call_args_list] == [
        (str(build.pk), blocks['B05'].pk), (str(build.pk), blocks['B02'].pk),
    ]


def test_new_learner_signal_is_used_by_next_block_and_published_once(
    auth_client, user, streaming_tree, generate_block, seed_plan,
):
    project = ConversationProject.objects.create(user=user, name='折现学习')
    build = streaming_tree(project=project, baseline_level='intermediate')
    state = ProjectLearning.objects.get(project=project)
    entry_stage_id = state.current_stage
    version_id = state.plan['knowledge_path']['version_id']
    blocks = list(build.blocks.all())
    entry, next_block = blocks[:2]
    for _ in range(2):
        response = auth_client.post(f'/{build.pk}/learner-signal/', {
            'event': 'need_intuition', 'block_code': entry.code,
        }, format='json')
        assert response.status_code == 200, response.data
    signal = response.data['learner_signal']
    assert signal['intuition_requests'] == 2
    assert signal['effective_depth'] == 'beginner'

    materialize_single_block.run(str(build.pk), next_block.pk)
    build.refresh_from_db()
    next_block.refresh_from_db()
    assert build.status == 'STREAMING'
    assert build.completed_blocks == 2
    assert next_block.materialization_status == 'ready'
    step, = list(next_block.steps.all())
    atom_id = step.step_atoms.get().atom_id
    assert generate_block.call_args.args[1]['learner_signal'] == signal
    assert generate_block.call_args.args[2]['code'] == next_block.code

    materialize_single_block.run(str(build.pk), next_block.pk)
    assert generate_block.call_count == 1
    assert next_block.steps.get().pk == step.pk
    assert step.step_atoms.get().atom_id == atom_id
    build.refresh_from_db()
    assert build.completed_blocks == 2

    for block in blocks[2:]:
        materialize_single_block.run(str(build.pk), block.pk)
    build.refresh_from_db()
    assert build.status == 'COMPLETED'
    assert build.completed_at is not None
    assert build.completed_blocks == build.planned_blocks == len(blocks)
    assert set(build.blocks.values_list('materialization_status', flat=True)) == {'ready'}
    assert set(build.cross_block_interfaces.values_list('from_block__code', 'to_block__code')) == {
        (edge['from_block'], edge['to_block']) for edge in seed_plan['edges']
    }
    for interface in build.cross_block_interfaces.select_related('target_step'):
        assert interface.target_step.step_atoms.filter(atom=interface.to_atom).exists()
    state.refresh_from_db()
    assert state.current_stage == entry_stage_id
    assert state.plan['knowledge_path']['version_id'] == version_id
    assert len(state.plan['stages']) == len(blocks)
    snapshot = LearningKnowledgeVersion.objects.get(pk=version_id).snapshot
    assert {node['builder_block_ids'][0] for node in snapshot['nodes']} == {block.pk for block in blocks}


@pytest.mark.parametrize(('status', 'category'), [
    (429, 'upstream_4xx'),
    (503, 'upstream_5xx'),
    (0, 'connect_timeout'),
])
def test_streaming_block_retries_transient_provider_failures_before_publishing(
    streaming_tree, monkeypatch, status, category,
):
    from ai_engine.service import AICallError
    from knowledge_builder import llm_runtime
    from knowledge_builder.tests.build_fixtures import BlockFirstModel

    build = streaming_tree()
    block = build.blocks.get(code='B02')
    drafts = BlockFirstModel()
    attempts = []

    def ask(name, payload, operation):
        attempts.append((name, payload, operation))
        if len(attempts) == 1:
            raise AICallError('transient failure', upstream_status=status, error_category=category)
        return drafts(name, payload, operation)

    monkeypatch.setattr(llm_runtime, '_default_ask', ask)
    monkeypatch.setattr(llm_runtime, 'sleep', Mock())
    materialize_single_block.run(str(build.pk), block.pk)

    first, retry = attempts
    assert first == retry
    assert retry[0] == 'block_internals'
    assert retry[2] == 'knowledge_tree_block'
    assert 'validation_errors' not in retry[1]
    block.refresh_from_db()
    assert block.materialization_status == 'ready'
    assert block.steps.exists()


def test_streaming_block_escalates_when_primary_validation_repair_fails(
    streaming_tree, monkeypatch, settings, caplog,
):
    from knowledge_builder import llm_runtime
    from knowledge_builder.tests.build_fixtures import BlockFirstModel

    monkeypatch.setenv('AI_MODEL_GENERATE_KNOWLEDGE_TREE', 'deepseek-v4-flash')
    settings.AI_MODEL_KNOWLEDGE_TREE_FALLBACK = 'deepseek-v4-pro'
    build = streaming_tree()
    block = build.blocks.get(code='B02')
    drafts = BlockFirstModel()
    attempts = []

    def ask(name, payload, operation, *, model_override=None):
        attempts.append((name, payload, model_override))
        draft = drafts(name, payload, operation)
        if model_override is None:
            draft['atoms'][0]['order'] = 2_147_483_648
        return draft

    monkeypatch.setattr(llm_runtime, '_default_ask', ask)
    with caplog.at_level('INFO', logger='ai_engine.observability'):
        materialize_single_block.run(str(build.pk), block.pk)

    first, repair, escalation = attempts
    assert [(name, override) for name, _, override in attempts] == [
        ('block_internals', None),
        ('block_internals', None),
        ('block_internals', 'deepseek-v4-pro'),
    ]
    assert 'validation_errors' not in first[1]
    for _, payload, _ in (repair, escalation):
        assert 'order' in str(payload['validation_errors'])
        assert payload['previous_reply']['atoms'][0]['order'] == 2_147_483_648
    assert any(
        'operation=knowledge_tree.model_escalation success=True' in message
        and 'deepseek-v4-pro' in message and 'B02' in message
        for message in caplog.messages
    )
    block.refresh_from_db()
    assert block.materialization_status == 'ready'
    assert block.steps.exists()


@pytest.mark.django_db(transaction=True)
def test_redelivery_after_ready_recovers_broker_dispatch_without_regenerating(
    streaming_tree, generate_block, monkeypatch,
):
    build = streaming_tree()
    block = build.blocks.get(code='B02')
    args = (str(build.pk), block.pk)
    broker = Mock(side_effect=OperationalError('unavailable broker'))
    monkeypatch.setattr(materialize_single_block, 'apply_async', broker)
    with pytest.raises(Reject) as rejected:
        materialize_single_block.run(*args)
    assert rejected.value.requeue
    original_step_id = block.steps.get().pk

    broker.reset_mock(side_effect=True)
    materialize_single_block.push_request(id='redelivered-completion', retries=0, delivery_info={'redelivered': True})
    try:
        materialize_single_block.run(*args)
    finally:
        materialize_single_block.pop_request()
    next_ids = list(build.blocks.filter(code__in=('B03', 'B04')).values_list('pk', flat=True))
    assert [call.kwargs['args'] for call in broker.call_args_list] == [(str(build.pk), pk) for pk in next_ids]
    assert generate_block.call_count == 1
    assert block.steps.get().pk == original_step_id
    build.refresh_from_db()
    assert build.completed_blocks == 2


def test_exhausted_block_retries_leave_other_blocks_studyable_and_allow_manual_retry(
    auth_client, streaming_tree, generate_block, monkeypatch, django_capture_on_commit_callbacks,
):
    build = streaming_tree()
    failed = build.blocks.get(code='B02')
    sibling = build.blocks.get(code='B03')
    generate = generate_block.side_effect

    def sometimes_fails(*args, **kwargs):
        if args[2]['code'] == failed.code:
            raise RuntimeError('temporary provider failure')
        return generate(*args, **kwargs)

    submissions = []
    retry_deliveries = []

    def submit(*, args, retries=None, **options):
        if retries is None:
            submissions.append(args)
        else:
            retry_deliveries.append((args, retries, options))

    monkeypatch.setattr(materialize_single_block, 'apply_async', submit)
    generate_block.side_effect = sometimes_fails
    args = (str(build.pk), failed.pk)
    task_id = 'failed-block-attempt'
    materialize_single_block.apply(args=args, task_id=task_id, throw=True)
    for attempt, countdown in enumerate((1, 2), 1):
        retry_args, retries, options = retry_deliveries.pop(0)
        assert retry_args == args and retries == attempt
        assert options['task_id'] == task_id and options['countdown'] == countdown
        materialize_single_block.apply(
            args=retry_args, kwargs=options['kwargs'], task_id=task_id, retries=retries, throw=True,
        )
    assert not retry_deliveries
    assert generate_block.call_count == 3
    build.refresh_from_db()
    failed.refresh_from_db()
    assert (build.status, build.completed_blocks) == ('STREAMING', 1)
    assert failed.materialization_status == 'failed'
    assert failed.materialization_error
    assert not failed.steps.exists()

    materialize_single_block.run(str(build.pk), sibling.pk)
    sibling.refresh_from_db()
    assert sibling.materialization_status == 'ready'
    assert sibling.steps.exists()

    with django_capture_on_commit_callbacks(execute=True):
        retry = auth_client.post(f'/{build.pk}/blocks/{failed.pk}/prioritize/')
    assert retry.status_code in (200, 202), retry.data
    assert submissions[0] == (str(build.pk), failed.pk)

    generate_block.side_effect = generate
    materialize_single_block.run(str(build.pk), failed.pk)
    failed.refresh_from_db()
    build.refresh_from_db()
    assert (failed.materialization_status, failed.materialization_error) == ('ready', '')
    assert (build.status, build.completed_blocks) == ('STREAMING', 3)
