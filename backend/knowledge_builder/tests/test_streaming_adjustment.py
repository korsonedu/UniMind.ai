from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError

from ai_assistant.models import Bot, Conversation, ConversationProject, ProjectLearning, ProjectLearningEvent
from ai_assistant.services.state.knowledge.knowledge_build_path import sync_streaming_project_path
from knowledge_builder import tasks
from knowledge_builder.incremental_graft import adjust_knowledge_graph
from knowledge_builder.models import BlockEdge, KnowledgeTreeBuild, LearningBlock, TreeModule


def _build(user, project=None):
    build = KnowledgeTreeBuild.objects.create(
        subject='检索增强生成', created_by=user, project=project, status='STREAMING',
        requirements={'streaming_cold_start': True}, planned_blocks=5, completed_blocks=3,
        priority_block_codes=['B03', 'B05'],
    )
    blocks = {}
    for index, (title, state, layer) in enumerate([
        ('入口直觉', 'ready', 1), ('提示设计', 'ready', 2), ('多智能体', 'ready', 2),
        ('RAG', 'skeleton', 2), ('评估反馈', 'skeleton', 3),
    ], 1):
        code = f'B{index:02d}'
        blocks[code] = LearningBlock.objects.create(
            build=build, code=code, short_title=title, core_question=title, narrative_summary=title,
            layer=layer, order=index - 1, is_entry_block=index == 1, materialization_status=state,
        )
        TreeModule.objects.create(build=build, code=code, title=title, path=title, order=index - 1)
    for parent, child in [('B01', 'B02'), ('B01', 'B03'), ('B01', 'B04'), ('B04', 'B05')]:
        BlockEdge.objects.create(build=build, from_block=blocks[parent], to_block=blocks[child], edge_kind='unidirectional')
    return build, blocks


@pytest.mark.django_db
def test_adjust_replaces_unstarted_branches_and_preserves_live_path(user, monkeypatch, django_capture_on_commit_callbacks):
    project = ConversationProject.objects.create(name='检索增强生成', user=user)
    build, blocks = _build(user, project)
    sync_streaming_project_path(build)
    state = ProjectLearning.objects.get(project=project)
    version_id = state.plan['knowledge_path']['version_id']
    state.current_stage = f"kb_stage_{blocks['B02'].pk}"
    state.save(update_fields=['current_stage'])
    progress = ProjectLearningEvent.objects.create(project=project, kind='progress', content={'stage': state.current_stage})
    conversation = Conversation.objects.create(
        project=project, user=user, bot=Bot.objects.create(name='小宇'), conversation_id=uuid4(),
        knowledge_block_id=blocks['B02'].pk, block_stage_id=state.current_stage, block_version_id=version_id,
    )
    calls = []
    monkeypatch.setattr(tasks, 'dispatch_next_skeleton_blocks', calls.append)

    def model(name, payload, operation):
        assert name == 'adjust_streaming_graph'
        assert {row['code'] for row in payload['blocks'] if row['locked']} == {'B01', 'B02'}
        return {'action': 'edit', 'rename_blocks': [], 'links': [], 'remove_codes': ['B03', 'B04'], 'new_blocks': [
            {'ref': 'N1', 'short_title': '建立索引', 'core_question': '怎样切分并索引？', 'after': ['B01'], 'before': []},
            {'ref': 'N2', 'short_title': '检索排序', 'core_question': '怎样找出相关文档？', 'after': ['N1'], 'before': []},
            {'ref': 'N3', 'short_title': '生成回答', 'core_question': '怎样引用证据？', 'after': ['N2'], 'before': ['B05']},
        ]}

    with django_capture_on_commit_callbacks(execute=True):
        adjusted = adjust_knowledge_graph(build, '删掉多智能体，把 RAG 拆细成 3 块', user=user, ask_fn=model)
    assert calls == [str(build.pk)]
    assert (adjusted.planned_blocks, adjusted.completed_blocks, adjusted.version) == (6, 2, 2)
    assert adjusted.priority_block_codes == ['B05']
    assert dict(build.blocks.values_list('code', 'pk'))['B02'] == conversation.knowledge_block_id
    assert set(build.blocks.values_list('code', flat=True)) == {'B01', 'B02', 'B05', 'B06', 'B07', 'B08'}
    assert set(build.block_edges.values_list('from_block__code', 'to_block__code')) == {
        ('B01', 'B02'), ('B01', 'B06'), ('B06', 'B07'), ('B07', 'B08'), ('B08', 'B05'),
    }
    blocks['B05'].refresh_from_db()
    assert blocks['B05'].layer == 5
    progress.refresh_from_db()
    conversation.refresh_from_db()
    state.refresh_from_db()
    assert conversation.block_version_id == state.plan['knowledge_path']['version_id'] == version_id
    assert progress.content['stage'] == state.current_stage == conversation.block_stage_id
    assert {stage['id'] for stage in state.plan['stages']} == {f"kb_stage_{blocks[code].pk}" for code in ['B01', 'B02']}


@pytest.mark.django_db
def test_adjust_rechecks_if_targeted_block_started_during_planning(user, monkeypatch):
    project = ConversationProject.objects.create(name='检索增强生成', user=user)
    build, blocks = _build(user, project)
    calls = []
    monkeypatch.setattr(tasks, 'dispatch_next_skeleton_blocks', calls.append)

    def model(name, payload, operation):
        Conversation.objects.create(
            project=project, user=user, bot=Bot.objects.create(name='小宇'), conversation_id=uuid4(),
            knowledge_block_id=blocks['B02'].pk,
        )
        return {'action': 'edit', 'rename_blocks': [], 'links': [], 'remove_codes': ['B02'], 'new_blocks': []}

    with pytest.raises(ValidationError, match='正在使用'):
        adjust_knowledge_graph(build, '删掉提示设计', user=user, ask_fn=model)
    build.refresh_from_db()
    assert build.version == 1 and calls == []
    assert build.blocks.filter(pk=blocks['B02'].pk).exists()
    assert Conversation.objects.filter(knowledge_block_id=blocks['B02'].pk).exists()


@pytest.mark.django_db
def test_adjust_can_rename_and_reorder_existing_blocks_without_replacing_them(user):
    build, blocks = _build(user)
    blocks['B04'].materialization_status = LearningBlock.MaterializationStatus.READY
    blocks['B04'].save(update_fields=['materialization_status'])
    instruction = '把入口的名字改得直白一点，先讲提示设计再进入 RAG，其他地方照旧。'

    def model(name, payload, operation):
        assert payload['instruction'] == instruction
        return {
            'action': 'edit', 'remove_codes': [], 'new_blocks': [],
            'rename_blocks': [{'code': 'B01', 'short_title': '从检索到回答'}],
            'links': [
                {'from_block': 'B01', 'to_block': 'B04', 'present': False},
                {'from_block': 'B02', 'to_block': 'B04', 'present': True},
            ],
        }

    adjusted = adjust_knowledge_graph(build, instruction, user=user, ask_fn=model)
    assert adjusted.pk == build.pk
    assert dict(build.blocks.values_list('code', 'pk')) == {code: block.pk for code, block in blocks.items()}
    blocks['B01'].refresh_from_db()
    assert blocks['B01'].short_title == '从检索到回答'
    assert blocks['B01'].narrative_summary == '入口直觉'
    blocks['B04'].refresh_from_db()
    assert blocks['B04'].materialization_status == LearningBlock.MaterializationStatus.READY
    assert list(blocks['B04'].incoming_edges.values_list('from_block__code', flat=True)) == ['B02']
