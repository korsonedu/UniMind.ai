"""Offline checks of the single planning call and its reusable contract."""
import json
from time import monotonic

import pytest

from ai_engine.service import AIEngine
from ai_engine.tool_run import provider_tool_schema_can_close
from knowledge_builder import prompts
from knowledge_builder.exceptions import AIResponseError
from knowledge_builder.schemas import schema_for
from knowledge_builder.stage_dto_adapter import STAGE_GENERATION_MODELS


def _plan():
    return {
        'knowledge_logic': {
            'type': '多条件综合判断',
            'elements': ['工艺', '改线费用', '新增供给'],
            'relation': '三个条件共同决定能否形成竞争约束。',
        },
        'stage_plan': [
            {'kind': 'diagram_anatomy', 'action': '区分', 'goal': '分别观察三个条件。', 'experiment': ''},
            {'kind': 'decision_probe', 'action': '综合判断', 'goal': '根据两家工厂的资料判断谁能按期交货。',
             'experiment': '把改线时间从 0 天调到 14 天，比较日产 200 件时两周内能交多少货。'},
        ],
    }


def test_planner_offers_every_teaching_tool_once_with_a_shared_block_prefix(monkeypatch):
    context = {
        'subject': '产业经济学', 'block_title': '市场边界',
        'block_source_excerpts': [{'locator': '第一章', 'text': '考虑供给来源。'}],
        'intent_mode': 'quick_concept', 'learner_level': 'novice',
        'atom': {'name': '供给替代性', 'goal_statement': '判断竞争约束。'},
    }
    deadline = monotonic() + 10
    calls = []

    def provider(messages, *, tools, **options):
        calls.append((messages, tools, options))
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'plan', 'type': 'function', 'function': {
                'name': 'atom_micro_lesson_plan', 'arguments': json.dumps(_plan(), ensure_ascii=False),
            },
        }]}}]}

    monkeypatch.setattr(AIEngine, 'call_provider', provider)
    plan = prompts.plan_micro_lesson(context, operation='knowledge_builder_micro_lesson', deadline=deadline)
    assert plan == _plan()
    (messages, [tool], options), = calls
    assert options['deadline'] == deadline
    assert options['operation'] == 'knowledge_builder_micro_lesson'
    assert tool['function']['name'] == 'atom_micro_lesson_plan'
    schema = tool['function']['parameters']
    assert provider_tool_schema_can_close(schema)
    item = schema['properties']['stage_plan']['items']
    assert item['properties']['kind']['enum'] == list(STAGE_GENERATION_MODELS)
    system, request = (row['content'] for row in messages)
    directory = [row for row in system.splitlines() if row.partition(' ')[0] in STAGE_GENERATION_MODELS]
    assert sorted(row.partition(' ')[0] for row in directory) == sorted(STAGE_GENERATION_MODELS)
    assert all(len(row.split('｜')) == 6 for row in directory)
    assert '学习证据' not in system
    peer, _ = prompts.render_messages('atom_micro_lesson_plan', {
        **context, 'learner_level': 'review', 'atom': {'name': '需求替代性'},
        'block_source_excerpts': [{'text': '考虑供给来源。', 'locator': '第一章'}],
    })
    assert system == peer
    assert '市场边界' in system and '市场边界' not in request
    assert '判断竞争约束。' not in system and '判断竞争约束。' in request
    assert 'stage_plan' not in request


@pytest.mark.parametrize('field, value', [
    ('kind', 'custom_sandbox'), ('kind', 'build_learning_experiment'),
    ('action', ' '), ('goal', ''), ('goal', '待补充'), ('goal', '题' * 161),
    ('experiment', ' '), ('experiment', '<script>alert(1)</script>'),
    ('experiment', '请去 https://example.com 阅读资料。'), ('experiment', '调用 compose_learning_component'),
    ('experiment', '题' * 241), ('answer', '额外的答案'),
])
def test_invalid_plan_stops_after_one_request(monkeypatch, field, value):
    calls = []

    def invalid(**kwargs):
        calls.append(kwargs['tool_name'])
        reply = _plan()
        reply['stage_plan'][0][field] = value
        return reply

    monkeypatch.setattr(prompts.AIService, 'structured_output', invalid)
    with pytest.raises(AIResponseError):
        prompts.plan_micro_lesson({}, operation='knowledge_builder_micro_lesson', deadline=monotonic() + 1)
    assert calls == ['atom_micro_lesson_plan']


@pytest.mark.parametrize('count', [0, 4])
def test_saved_and_fresh_plans_have_the_same_stage_limits(count):
    plan = _plan()
    plan['stage_plan'] = plan['stage_plan'][:1] * count
    with pytest.raises(AIResponseError):
        prompts.validate_micro_lesson_plan(plan)


def test_only_planning_exposes_the_tool_catalog():
    stage_context = {**_plan(), 'stage_kind': 'decision_probe', 'stage_index': 1,
                     'lesson_hook': '三者共同影响结果。', 'previous_stage_summary': '两家都具备改线条件。'}
    system, tail = prompts.render_messages('atom_micro_lesson', stage_context)
    assert '核心认知动作' not in system
    assert json.loads(tail.split('\n', 1)[1]) == stage_context
    schema = schema_for('atom_micro_lesson', stage_context)
    assert schema['required'] == ['stage']
    assert schema['properties']['stage']['properties']['kind']['enum'] == ['decision_probe']
