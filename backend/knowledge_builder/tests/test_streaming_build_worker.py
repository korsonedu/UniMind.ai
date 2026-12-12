from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.db import connection

from ai_assistant.models import ConversationProject
from knowledge_builder import streaming_seed, tasks
from knowledge_builder.models import KnowledgeTreeBuild, LearningBlock


pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('legacy_argument_style', ['positional', 'keyword'])
def test_paused_build_accepts_legacy_continuation_delivery(legacy_argument_style, monkeypatch):
    token = str(uuid4())
    checkpoint = {'auto_continuation': {'token': token}}
    build = KnowledgeTreeBuild.objects.create(
        subject='中断的旧知识树', status=KnowledgeTreeBuild.Status.PAUSED,
        stop_reason='worker_time_window', checkpoint=checkpoint,
    )
    seed = Mock()
    monkeypatch.setattr(streaming_seed, 'run_streaming_seed', seed)

    if legacy_argument_style == 'positional':
        result = tasks.build_knowledge_tree(str(build.pk), token)
    else:
        result = tasks.build_knowledge_tree(str(build.pk), continuation=token)

    assert result == str(build.pk)
    seed.assert_not_called()
    build.refresh_from_db()
    assert build.status == KnowledgeTreeBuild.Status.PAUSED
    assert build.checkpoint == checkpoint


def test_redelivered_seed_keeps_the_existing_skeleton_and_rotates_ownership(monkeypatch):
    if connection.vendor != 'postgresql':
        pytest.skip('Seed redelivery requires PostgreSQL advisory locks.')
    old_run_id = uuid4()
    requirements = {
        'streaming_cold_start': True, 'intent_mode': 'hands_on',
        'baseline_level': 'advanced', 'custom_note': '保留操作示例',
    }
    learner_signal = {'intent_mode': 'hands_on', 'effective_depth': 'advanced'}
    build = KnowledgeTreeBuild.objects.create(
        subject='流式重试', status=KnowledgeTreeBuild.Status.RUNNING, current_stage='streaming_entry',
        run_id=old_run_id, requirements=requirements, learner_signal=learner_signal, planned_blocks=1,
    )
    entry = LearningBlock.objects.create(
        build=build, code='B01', short_title='入口骨架', is_entry_block=True,
        materialization_status=LearningBlock.MaterializationStatus.SKELETON,
    )

    def seed(claimed, checkpoint, stage):
        stage('streaming_entry')
        assert claimed.requirements == requirements
        assert claimed.learner_signal == learner_signal
        assert claimed.planned_blocks == 1
        assert claimed.blocks.get(code='B01').pk == entry.pk
        assert checkpoint.run_id != old_run_id
        checkpoint.check_owner()
        return claimed

    monkeypatch.setattr(streaming_seed, 'run_streaming_seed', seed)
    tasks.build_knowledge_tree.push_request(delivery_info={'redelivered': True})
    try:
        assert tasks.build_knowledge_tree.run(str(build.pk)) == str(build.pk)
    finally:
        tasks.build_knowledge_tree.pop_request()

    build.refresh_from_db()
    assert build.current_stage == 'streaming_entry'
    assert build.run_id != old_run_id


def test_published_seed_replay_dispatches_alignment_and_blocks(user, monkeypatch):
    project = ConversationProject.objects.create(user=user, name='知识树项目')
    build = KnowledgeTreeBuild.objects.create(
        subject='已经发布的流式入口', status=KnowledgeTreeBuild.Status.STREAMING, project=project, created_by=user,
        requirements={'streaming_cold_start': True},
    )
    entry = LearningBlock.objects.create(build=build, code='B01', short_title='入口', is_entry_block=True)
    seed = Mock()
    align = Mock()
    dispatch = Mock()
    monkeypatch.setattr(streaming_seed, 'run_streaming_seed', seed)
    monkeypatch.setattr(tasks, 'dispatch_project_source_alignment', align)
    monkeypatch.setattr(tasks, '_dispatch_from_worker', dispatch)

    assert tasks.build_knowledge_tree(str(build.pk)) == str(build.pk)

    seed.assert_not_called()
    align.assert_called_once_with(project.pk, build_id=str(build.pk), block_id=entry.pk, using=build._state.db)
    dispatch.assert_called_once_with(build.pk)
