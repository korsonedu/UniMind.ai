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
    KnowledgeTreeBuild,
    LearningBlock,
)


pytestmark = pytest.mark.django_db


def _record_knowledge_check(project, version, block, at, outcome='success', *, block_scope=None, assistance='independent'):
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
            'assistance': assistance, 'quote': answer.content,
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


def test_assisted_and_failed_checks_do_not_refresh_independent_recall(auth_client, learned_graph):
    from ai_assistant.services.state.rsi.rsi_dataset import _criterion_index
    build, (_, _, rusty, _) = learned_graph
    version = LearningKnowledgeVersion.objects.get(pk=build.project.learning.plan['knowledge_path']['version_id'])
    url = _url(build, 'retention')
    before = auth_client.get(url).json()['blocks'][str(rusty.pk)]
    _record_knowledge_check(build.project, version, rusty, timezone.now() - timedelta(minutes=5), assistance='hint')
    _record_knowledge_check(build.project, version, rusty, timezone.now(), outcome='failure')
    assert auth_client.get(url).json()['blocks'][str(rusty.pk)] == before
    refs, = _criterion_index(build.project, timezone.now()).values()
    assert any(ref['kind'] == 'probe' and ref['assistance'] == 'hint' for ref in refs)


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


def test_endpoints_require_authentication_and_build_access(auth_client, user, learned_graph):
    build, _ = learned_graph
    api_client = APIClient()
    assert api_client.get(_url(build, 'retention')).status_code in (401, 403)
    assert auth_client.post(_url(build, 'recharge'), {}).status_code == 404

    other = type(user).objects.create_user(username='other_learner', email='other@example.com')
    auth_client.force_authenticate(user=other)
    assert auth_client.get(_url(build, 'retention')).status_code == 404
    assert auth_client.post(_url(build, 'recharge'), {'action': 'prepare'}, format='json').status_code == 404
