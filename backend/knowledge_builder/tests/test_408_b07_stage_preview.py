import json
from pathlib import Path

import pytest

from ai_assistant.models import ConversationProject
from knowledge_builder.models import (
    AtomMicroLesson,
    BlockStep,
    BlockStepAtom,
    KnowledgeTreeBuild,
    LearningBlock,
    TreeAtomPoint,
    TreeModule,
)
from knowledge_builder.stage_registry import CURRENT_STAGE_PROTOCOL, StageScript, validate_and_normalize_stages


@pytest.fixture
def b07_script():
    return json.loads((Path(__file__).parent / 'fixtures' / '408_b07_binary_tree.v2.json').read_text(encoding='utf-8'))


def test_b07_preview_passes_novice_gate_and_matches_the_tree_counts(b07_script):
    StageScript.model_validate(b07_script)
    script = validate_and_normalize_stages(b07_script, learner_level='novice')
    assert script == b07_script
    stages = script['stages']
    assert [stage['kind'] for stage in stages] == [
        'diagram_anatomy', 'slot_builder', 'scenario_duel', 'balance_sim', 'spot_the_trap',
    ]
    _, builder, duel, simulation, trap = stages
    assert builder['locked_ids'] == ['1']
    assert builder['initial_ids'] == ['2']
    assert builder['warmup']['target_ids'] == ['1', '2', '3', '4', '5', '6', '7']
    assert builder['warmup']['reveal_term'] == '满二叉树'
    assert builder['target_ids'] == ['1', '2', '3', '4', '5']
    assert builder['reveal_term'] == '完全二叉树'
    assert {term['term'] for term in duel['inline_terms']} == {'满二叉树', '完全二叉树'}
    assert [node['id'] for node in duel['canvas_data']['nodes'] if not node.get('occupied', True)] == ['3']
    assert duel['reveal_highlight_ids'] == ['3', 'e13']

    assert simulation['preset_engine'] == 'discrete_states'
    for preset in simulation['presets']:
        child_counts = [sum(edge['source_id'] == node['id'] for edge in preset['edges']) for node in preset['nodes']]
        leaves, single, double = [metric['value'] for metric in preset['params']['metrics']]
        assert [leaves, single, double] == [child_counts.count(children) for children in range(3)]
        assert leaves == double + 1
    assert next(option['label'] for option in trap['transfer_check']['options'] if option['is_correct']) == '11 个'


@pytest.mark.django_db
def test_b07_cached_lesson_is_available_on_first_request_without_generation(b07_script, auth_client, user, monkeypatch):
    def unexpected_model_call(*args, **kwargs):
        pytest.fail('The authored B07 lesson must load without generating a lesson.')

    monkeypatch.setattr('knowledge_builder.prompts.ask', unexpected_model_call)
    project = ConversationProject.objects.create(user=user, name='计算机 408')
    build = KnowledgeTreeBuild.objects.create(
        subject=project.name, project=project, created_by=user, status=KnowledgeTreeBuild.Status.COMPLETED,
    )
    module = TreeModule.objects.create(build=build, code='DATA', title='数据结构', depth=1)
    block = LearningBlock.objects.create(build=build, code='B07', short_title='二叉树性质与存储')
    atom = TreeAtomPoint.objects.create(
        build=build, module=module, code='B07-01', name=block.short_title, granularity_minutes=3,
    )
    step = BlockStep.objects.create(block=block, step_index=1, step_title=block.short_title)
    BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core')

    AtomMicroLesson.objects.create(
        build=build, atom=atom, learner_level='novice', status=AtomMicroLesson.Status.READY,
        stage_script={**b07_script, 'protocol_version': CURRENT_STAGE_PROTOCOL},
    )
    response = auth_client.get(f'/api/knowledge-builder/{build.pk}/atoms/{atom.pk}/micro-lesson/', {'learner_level': 'novice'})
    assert response.status_code == 200, response.data
    assert response.data['exists'] is True
    assert response.data['learner_level'] == 'novice'
    assert response.data['schema_version'] == 'v2'
    assert response.data['protocol_version'] == CURRENT_STAGE_PROTOCOL
    assert response.data['stages'] == b07_script['stages']

    signals_path = f'/api/knowledge-builder/{build.pk}/atoms/{atom.pk}/micro-lesson/stage-signal/'
    signal = {'project_id': project.pk, 'block_id': block.pk, 'lesson_version': response.data['version']}
    assert auth_client.get(signals_path, signal).data['review_status'] == 'unscheduled'
    for index, choices in (
        (2, {'prediction_id': 'neither', 'reason_id': 'skipped'}),
        (3, {'preset_index': 2}),
        (4, {'transfer_option_id': 'eleven', 'trap_segment_id': 'left-only'}),
    ):
        recorded = auth_client.post(
            signals_path, {**signal, 'action': 'complete', 'stage_index': index, 'choices': choices}, format='json',
        )
        assert recorded.status_code == 200, recorded.data
        assert recorded.data['review_status'] == ('scheduled' if index == 4 else 'unscheduled')
