from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient

from ai_assistant.models import (
    AIChatMessage,
    ConversationProject,
    LearningKnowledgeMap,
    LearningKnowledgeVersion,
    ProjectLearning,
    ProjectLearningEvent,
)
from ai_assistant.services.bayesian_evidence import ALGORITHM_VERSION
from knowledge_builder.models import (
    AtomMicroLesson,
    BlockStep,
    BlockStepAtom,
    KnowledgeTreeBuild,
    LearningBlock,
    TreeAtomPoint,
    TreeModule,
)


pytestmark = pytest.mark.django_db


def _record_knowledge_check(project, version, block, at, outcome='success', *, block_scope=None):
    conversation_id = uuid4()

    def message(role, content, timestamp, **extra):
        row = AIChatMessage.objects.create(
            user=project.user, conversation_id=conversation_id, role=role, content=content, **extra,
        )
        AIChatMessage.objects.filter(pk=row.pk).update(timestamp=timestamp)
        return row

    metadata = {'learning_activity': {'block_id': block_scope}} if block_scope else {}
    trigger = message('user', f'练习{block.short_title}', at - timedelta(minutes=3), metadata=metadata)
    question = f'请解释{block.short_title}的核心原理。'
    probe = ProjectLearningEvent.objects.create(
        project=project, message=trigger, kind='probe', content={
            'version_id': version.pk, 'node_id': f'kb_{block.pk}', 'mode': 'apply',
            'question': question, 'rubric': '说明核心原理和适用条件。',
        },
    )
    ProjectLearningEvent.objects.filter(pk=probe.pk).update(created_at=at - timedelta(minutes=3))
    reply_at = at - timedelta(minutes=2)
    message('assistant', question, reply_at, metadata={'learning_turn': {
        'message_id': trigger.pk, 'completed': True, 'completed_at': reply_at.isoformat(),
    }})
    answer = message('user', f'{block.short_title}需要先判断适用条件。', at - timedelta(minutes=1))
    check = ProjectLearningEvent.objects.create(
        project=project, message=answer, kind='progress', content={'knowledge_check': {
            'algorithm': ALGORITHM_VERSION, 'probe_id': probe.pk, 'version_id': version.pk,
            'node_id': f'kb_{block.pk}', 'mode': 'apply', 'outcome': outcome,
            'assistance': 'independent', 'quote': answer.content,
        }},
    )
    ProjectLearningEvent.objects.filter(pk=check.pk).update(created_at=at)


@pytest.fixture
def learned_graph(user):
    now = timezone.now()
    project = ConversationProject.objects.create(user=user, name='公司理财')
    build = KnowledgeTreeBuild.objects.create(
        subject=project.name, created_by=user, project=project,
        status=KnowledgeTreeBuild.Status.COMPLETED, completed_at=now - timedelta(days=301),
    )
    blocks = [
        LearningBlock.objects.create(build=build, code=f'B{index}', short_title=title, narrative_summary=title)
        for index, title in enumerate(('利率', '现金流折现', '净现值', '内部收益率'), start=1)
    ]
    knowledge_map = LearningKnowledgeMap.objects.create(user=user, title=project.name)
    nodes = [
        {'id': f'kb_{block.pk}', 'title': block.short_title, 'prerequisites': [], 'builder_block_ids': [block.pk]}
        for block in blocks
    ]
    version = LearningKnowledgeVersion.objects.create(
        knowledge_map=knowledge_map, revision=1, snapshot={
            'title': project.name, 'nodes': nodes,
            'builder': {'build_id': str(build.pk), 'block_ids': [block.pk for block in blocks]},
        },
    )
    ProjectLearning.objects.create(project=project, planning_enabled=True, status='active', plan={
        'knowledge_path': {'version_id': version.pk, 'targets': [node['id'] for node in nodes], 'depth': 'apply'},
    })
    fresh, fading, rusty, _ = blocks
    _record_knowledge_check(project, version, fresh, now - timedelta(days=2))
    _record_knowledge_check(project, version, fresh, now - timedelta(days=1))
    _record_knowledge_check(project, version, fading, now - timedelta(days=2, hours=1))
    _record_knowledge_check(project, version, fading, now - timedelta(days=2), outcome='failure')
    _record_knowledge_check(project, version, rusty, now - timedelta(days=300))
    return build, blocks


@pytest.fixture
def quick_checks(learned_graph):
    build, (_, fading, rusty, _) = learned_graph
    module = TreeModule.objects.create(build=build, code='M1', title=build.subject)
    checks = {}
    for block in (fading, rusty):
        atom = TreeAtomPoint.objects.create(
            build=build, module=module, code=f'A{block.code}', name=block.short_title,
            goal_statement=f'解释{block.short_title}', cognitive_level='理解', goal_type='机制', granularity_minutes=5,
        )
        step = BlockStep.objects.create(block=block, step_index=1, step_title=block.short_title, step_role='foundation')
        BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core')
        quick_check = {
            'question': f'判断{block.short_title}时应考虑时间价值吗？',
            'options': [{'key': 'A', 'label': '忽略时间价值'}, {'key': 'B', 'label': '考虑时间价值'}],
            'answer': 'B',
            'explanation': '不同时间收到的现金流应先折算到同一时点。',
        }
        AtomMicroLesson.objects.create(build=build, atom=atom, quick_check=quick_check)
        checks[block.pk] = quick_check
    return checks


def _url(build, endpoint):
    return f'/api/knowledge-builder/{build.pk}/{endpoint}/'


def test_retention_tracks_learning_checks_and_orders_due_blocks(auth_client, learned_graph):
    build, (fresh, fading, rusty, unassessed) = learned_graph
    response = auth_client.get(_url(build, 'retention'))

    assert response.status_code == 200, response.data
    retention = response.json()['blocks']
    assert str(unassessed.pk) not in retention
    for block, status in ((fresh, 'fresh'), (fading, 'fading'), (rusty, 'rusty')):
        assert retention[str(block.pk)]['state'] == status
        assert retention[str(block.pk)]['stability_days'] == 5.0
        assert parse_datetime(retention[str(block.pk)]['last_reviewed_at']) is not None
    assert 80 <= retention[str(fresh.pk)]['retention'] <= 100
    assert 55 <= retention[str(fading.pk)]['retention'] < 80
    assert 0 <= retention[str(rusty.pk)]['retention'] < 55
    assert response.data['due_block_ids'] == [rusty.pk, fading.pk]


def test_block_chat_refreshes_only_the_assessed_member_of_a_merged_node(auth_client, learned_graph):
    build, (_, _, block, sibling) = learned_graph
    state = build.project.learning
    version = LearningKnowledgeVersion.objects.get(pk=state.plan['knowledge_path']['version_id'])
    merged_id, sibling_id = f'kb_{block.pk}', f'kb_{sibling.pk}'
    version.snapshot['nodes'] = [node for node in version.snapshot['nodes'] if node['id'] != sibling_id]
    next(node for node in version.snapshot['nodes'] if node['id'] == merged_id)['builder_block_ids'].append(sibling.pk)
    version.save(update_fields=['snapshot'])
    state.plan['knowledge_path']['targets'].remove(sibling_id)
    state.save(update_fields=['plan'])

    url = _url(build, 'retention')
    before = auth_client.get(url).json()['blocks']
    assert before[str(block.pk)] == before[str(sibling.pk)]
    assert before[str(sibling.pk)]['state'] == 'rusty'

    _record_knowledge_check(build.project, version, block, timezone.now() - timedelta(hours=1), block_scope=block.pk)
    after = auth_client.get(url).json()['blocks']
    assert after[str(block.pk)]['state'] == 'fresh'
    assert after[str(sibling.pk)] == before[str(sibling.pk)]

    from ai_assistant.services.state.knowledge.learning_knowledge import knowledge_state
    from ai_assistant.services.state.ulp import teaching_state
    _record_knowledge_check(build.project, version, block, timezone.now(), block_scope=block.pk)
    graph = knowledge_state(build.project, state)
    merged = next(node for node in graph['nodes'] if node['id'] == merged_id)
    assert merged['learning_status'] == 'recheck'
    assert merged['block_status'] == {block.pk: 'supported', sibling.pk: 'unassessed'}
    lesson = teaching_state(build.project, build.pk)
    assert lesson['blocks'][sibling.pk]['status'] == 'unassessed'
    assert lesson['blocks'][block.pk]['status'] == 'supported'


def test_prepare_reuses_existing_micro_lesson_quick_checks(auth_client, learned_graph, quick_checks, monkeypatch):
    def unexpected_model_call(*args, **kwargs):
        pytest.fail('A cached quick check should be prepared without invoking the model.')

    monkeypatch.setattr('knowledge_builder.block_recharge_questions.prompts.ask', unexpected_model_call)
    build, (_, fading, rusty, _) = learned_graph
    url = _url(build, 'recharge')
    response = auth_client.post(url, {'action': 'prepare'}, format='json')

    assert response.status_code == 200, response.data
    questions = response.data['questions']
    assert [question['block_id'] for question in questions] == [rusty.pk, fading.pk]
    for question in questions:
        expected = quick_checks[question['block_id']]
        assert question['prompt'] == expected['question']
        assert question['choices'] == [item['label'] for item in expected['options']]
        assert question['correct_index'] == 1
        assert question['explanation'] == expected['explanation']

    single = auth_client.post(url, {'action': 'prepare', 'block_ids': [fading.pk]}, format='json')
    assert single.status_code == 200, single.data
    assert [question['block_id'] for question in single.data['questions']] == [fading.pk]


def test_prepare_uses_fast_question_generation_when_no_question_exists(auth_client, learned_graph, monkeypatch):
    build, (_, block, _, _) = learned_graph
    generated = {
        'block_id': block.pk,
        'prompt': '两笔现金流的金额相同，哪笔现值更大？',
        'choices': ['先收到的现金流', '后收到的现金流'],
        'correct_index': 0,
        'explanation': '折现率为正时，越早收到的现金流现值越大。',
        'choice_feedback': ['', '考虑等待时间对现值的影响。'],
    }
    calls = []

    def generate(name, context, *, operation, **kwargs):
        calls.append((name, operation, [row['block_id'] for row in context['blocks']]))
        return {'questions': [generated]}

    monkeypatch.setattr('knowledge_builder.block_recharge_questions.config.model_provider_configured', lambda operation: True)
    monkeypatch.setattr('knowledge_builder.block_recharge_questions.prompts.ask', generate)
    response = auth_client.post(_url(build, 'recharge'), {'action': 'prepare', 'block_ids': [block.pk]}, format='json')

    assert response.status_code == 200, response.data
    assert calls == [('block_recharge', 'knowledge_builder_block_recharge', [block.pk])]
    assert response.data['questions'] == [{**generated, 'block_title': block.short_title}]


def test_successful_recharge_updates_stability_and_retention(auth_client, learned_graph, quick_checks):
    build, (_, block, _, _) = learned_graph
    url = _url(build, 'recharge')
    before = auth_client.get(_url(build, 'retention')).json()['blocks'][str(block.pk)]
    prepared = auth_client.post(url, {'action': 'prepare', 'block_ids': [block.pk]}, format='json')
    assert prepared.status_code == 200, prepared.data

    payload = {'action': 'complete', 'block_id': block.pk, 'passed': True}
    response = auth_client.post(url, payload, format='json')

    assert response.status_code == 200, response.data
    assert response.data['block_id'] == block.pk
    assert (response.data['retention'], response.data['state']) == (100, 'fresh')
    assert response.data['stability_days'] > before['stability_days']
    assert parse_datetime(response.data['last_reviewed_at']) > parse_datetime(before['last_reviewed_at'])
    assert response.data['next_review_days'] > 0
    assert response.data['streak_days'] == 1

    updated = auth_client.get(_url(build, 'retention')).json()
    assert updated['blocks'][str(block.pk)]['retention'] == 100
    assert updated['blocks'][str(block.pk)]['stability_days'] == response.data['stability_days']
    assert block.pk not in updated['due_block_ids']

    retry = auth_client.post(url, payload, format='json')
    assert retry.status_code == 200, retry.data
    assert retry.data['last_reviewed_at'] == response.data['last_reviewed_at']
    event = ProjectLearningEvent.objects.get(project=build.project, kind='block_recharge', content__block_id=block.pk)
    assert event.content['passed'] is True


def test_failed_recharge_reduces_stability_and_keeps_block_due(auth_client, learned_graph, quick_checks):
    build, (_, block, _, _) = learned_graph
    url = _url(build, 'recharge')
    before = auth_client.get(_url(build, 'retention')).json()['blocks'][str(block.pk)]
    prepared = auth_client.post(url, {'action': 'prepare', 'block_ids': [block.pk]}, format='json')
    assert prepared.status_code == 200, prepared.data

    response = auth_client.post(url, {'action': 'complete', 'block_id': block.pk, 'passed': False}, format='json')

    assert response.status_code == 200, response.data
    assert response.data['stability_days'] < before['stability_days']
    assert response.data['retention'] < 80
    assert response.data['last_reviewed_at'] == before['last_reviewed_at']
    event = ProjectLearningEvent.objects.get(project=build.project, kind='block_recharge', content__block_id=block.pk)
    assert event.content['passed'] is False
    assert block.pk in auth_client.get(_url(build, 'retention')).json()['due_block_ids']


def test_endpoints_require_authentication_and_build_access(auth_client, user, learned_graph):
    build, _ = learned_graph
    api_client = APIClient()
    assert api_client.get(_url(build, 'retention')).status_code in (401, 403)
    assert api_client.post(_url(build, 'recharge'), {'action': 'prepare'}, format='json').status_code in (401, 403)

    other = type(user).objects.create_user(username='other_learner', email='other@example.com')
    auth_client.force_authenticate(user=other)
    assert auth_client.get(_url(build, 'retention')).status_code == 404
    assert auth_client.post(_url(build, 'recharge'), {'action': 'prepare'}, format='json').status_code == 404
