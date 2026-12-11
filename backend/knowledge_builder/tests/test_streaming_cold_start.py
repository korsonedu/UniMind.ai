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


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def knowledge_builder_urls(settings):
    settings.ROOT_URLCONF = 'knowledge_builder.urls'


@pytest.fixture
def seed_plan():
    topics = [
        ('B01', '现值与复利', '如何把未来的钱换算成现在的钱？', 1),
        ('B02', '折现率', '如何选用与现金流风险对应的折现率？', 2),
        ('B03', '现金流估算', '哪些现金流属于项目增量？', 2),
        ('B04', '净现值', '如何将增量现金流折算为净现值？', 3),
        ('B05', '敏感性分析', '折现率变化会怎样影响投资判断？', 3),
    ]
    return {
        'blocks': [
            dict(code=code, short_title=title, core_question=question, layer=layer, is_entry_block=code == 'B01')
            for code, title, question, layer in topics
        ],
        'edges': [
            {'from_block': source, 'to_block': target}
            for source, target in [('B01', 'B02'), ('B01', 'B03'), ('B02', 'B04'), ('B03', 'B04'), ('B02', 'B05')]
        ],
    }


@pytest.fixture
def entry_lesson():
    return {
        'steps': [
            {
                'step_title': '先看终值',
                'atom_name': '复利的终值',
                'explanation': '本金 100 元按 10% 计息一年，年末变成 110 元。',
                'key_elements': ['本金', '复利'],
            },
            {
                'step_title': '再看现值',
                'atom_name': '折现的现值',
                'explanation': '将一年后的 110 元除以 1.1，换算回今天的 100 元。',
                'key_elements': ['折现率', '现值'],
            },
        ],
        'hook_summary': '复利把每期利息计入本金，再一起计息。',
        'scenario_decision': {
            'prompt': '100 元按年利率 10% 复利两年，能拿回多少？',
            'options': [
                {'label': '120 元', 'feedback': '120 元只算了每年本金的利息，漏掉了第一年的利息再次计息。', 'is_optimal': False},
                {'label': '121 元', 'feedback': '第二年按 110 元计息，会再赚 11 元。', 'is_optimal': True},
            ],
        },
        'comparison_table': {
            'title': '复利与单利',
            'columns': ['复利', '单利'],
            'rows': [
                {'dimension': '第二年计息基数', 'cells': ['110 元', '100 元']},
                {'dimension': '两年到期金额', 'cells': ['121 元', '120 元']},
            ],
        },
        'key_terms': [{'term': '本金', 'explanation': '本金是最初拿去计息的钱。这里用起初的 100 元计算第一年的利息。'}],
        'quick_check': {
            'question': '年利率为 10% 时，一年后的 110 元值今天多少钱？',
            'options': [
                {'key': 'A', 'label': '100 元', 'feedback': '以 10% 折现一年，110 元除以 1.1 得到 100 元。'},
                {'key': 'B', 'label': '110 元', 'feedback': '110 元是到期收到的金额，还需要按利率折回今天。'},
            ],
            'answer': 'A',
            'explanation': '110 除以 1.1 等于 100。',
        },
    }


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

    build = streaming_tree(project=project, before_entry=before_entry)
    assert build.status == 'STREAMING'
    assert build.current_stage == 'streaming_blocks'
    assert (build.completed_blocks, build.planned_blocks) == (1, 5)
    assert dict(build.blocks.values_list('code', 'pk')) == observed_ids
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
    warmed = auth_client.get(f'/{build.pk}/atoms/{first_atom.pk}/micro-lesson/').data
    assert warmed['id'] == lesson.pk
    assert warmed['style'] == 'balanced'
    assert warmed['prefer_micro_lesson_view'] is True
    assert warmed['stages'] == lesson.stage_script['stages']
    assert lesson.scenario_decision == entry_lesson['scenario_decision']
    diagram, comparison = lesson.visuals
    assert diagram['type'] == 'concept_diagram'
    assert comparison['type'] == 'comparison_table'
    assert comparison['payload']['columns'] == ['复利', '单利']
    assert [row['cells'] for row in comparison['payload']['rows']] == [['110 元', '100 元'], ['121 元', '120 元']]
    assert lesson.quick_check['question'] == entry_lesson['quick_check']['question']
    assert lesson.quick_check['option_feedback']['B'] == entry_lesson['quick_check']['options'][1]['feedback']
    assert lesson.key_terms == entry_lesson['key_terms']
    assert not build.cross_block_interfaces.exists()
    state = ProjectLearning.objects.get(project=project)
    assert state.planning_enabled
    assert len(state.plan['stages']) == 1
    snapshot = LearningKnowledgeVersion.objects.get(pk=state.plan['knowledge_path']['version_id']).snapshot
    node, = snapshot['nodes']
    assert node['builder_block_ids'] == [entry.pk]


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
