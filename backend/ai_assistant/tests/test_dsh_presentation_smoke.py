"""Bounded teaching cards and the existing XiaoYu SSE contract, without model calls."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import json
from unittest.mock import patch

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError

from ai_assistant.services.dsh_cards import build_learning_visual, PRESENTATION_TOOL
from ai_assistant.services.dsh_routing import grouped_tools
from ai_assistant.services.dsh_service import execute_tool, M0_TOOLS
from ai_assistant.services.dsh_xiaoyu import response


EXAMPLES = [
    {'type': 'latex_derivation', 'payload': {'title': '推导', 'steps': [{'latex': r'x<y', 'note': '说明'}]}},
    {'type': 'step_solution', 'payload': {'title': '步骤', 'steps': [{'text': '先移项', 'latex': 'x=1'}]}},
    {'type': 'function_graph', 'payload': {'expressions': [{'label': 'y=x', 'points': [{'x': 0, 'y': 0}, {'x': 1, 'y': 1}]}]}},
    {'type': 'action_cards', 'payload': {'cards': [{'title': '继续', 'description': '', 'icon': 'quiz', 'action': {'type': 'reply', 'url': '继续讲解', 'label': '继续'}}]}},
]


def test_visual_schema_and_navigation_bounds():
    for visual in EXAMPLES:
        assert build_learning_visual(visual) == visual
    invalid = []
    for mode, url in [('input', ''), ('rating', '评分：{rating}')]:
        visual = deepcopy(EXAMPLES[3])
        visual['payload']['cards'][0]['action'].update(reply_mode=mode, url=url)
        assert build_learning_visual(visual) == visual
        # The renderer only displays the first card in input/rating mode.
        for second in [deepcopy(visual['payload']['cards'][0]), {
            'title': '课程', 'description': '', 'icon': 'course',
            'action': {'type': 'navigate', 'url': '/courses', 'label': '课程'}}]:
            mixed = deepcopy(visual)
            mixed['payload']['cards'].append(second)
            invalid.append(mixed)
    for url in ('满意', '第1题评分：{rating}', '评分：5', '{rating}{rating}'):
        visual = deepcopy(EXAMPLES[3])
        visual['payload']['cards'][0]['action'].update(reply_mode='rating', url=url)
        invalid.append(visual)
    for kind, key, value in [(0, 'html', '<script>alert(1)</script>'), (2, 'formula', 'x*x')]:
        visual = deepcopy(EXAMPLES[kind])
        visual['payload'][key] = value
        invalid.append(visual)
    visual = deepcopy(EXAMPLES[2])
    visual['payload']['expressions'][0]['points'][0]['y'] = float('nan')
    invalid.append(visual)
    visual = deepcopy(EXAMPLES[2])
    visual['payload']['expressions'][0]['points'] *= 51
    invalid.append(visual)
    visual = deepcopy(EXAMPLES[0])
    visual['payload']['steps'] = [{'latex': 'x' * 1800}] * 12
    invalid.append(visual)
    for link in ('https://example.com', '//example.com', '/admin', '/course/1?redirect=//example.com'):
        visual = deepcopy(EXAMPLES[3])
        visual['payload']['cards'][0]['action'].update(type='navigate', url=link)
        invalid.append(visual)
    for formula in (r'\href{https://example.com}{x}', '<img src=x onerror=alert(1)>'):
        visual = deepcopy(EXAMPLES[0])
        visual['payload']['steps'][0]['latex'] = formula
        invalid.append(visual)
    for visual in invalid:
        with pytest.raises(ValidationError):
            build_learning_visual(visual)
    visual = deepcopy(EXAMPLES[3])
    visual['payload']['cards'][0]['action'].update(type='navigate', url='/course/1')
    assert build_learning_visual(visual) == visual


@pytest.mark.parametrize(('dimension_header', 'data_column_count'), [
    ('对比维度', 2), (' Dimension ', 2), ('Test', 2), ('Species', 5),
    ("Student's step", 2), ('Student’s step', 2),
])
def test_comparison_table_strips_only_the_extra_dimension_header(dimension_header, data_column_count):
    columns = [f'数据 {i}' for i in range(data_column_count)]
    rows = [{'dimension': '示例', 'cells': [str(i) for i in range(data_column_count)]}]
    visual = {'type': 'comparison_table', 'payload': {
        'title': '对比表', 'columns': [dimension_header, *columns], 'rows': rows,
    }}

    assert build_learning_visual(visual)['payload'] == {'title': '对比表', 'columns': columns, 'rows': rows}
    assert visual['payload']['columns'] == [dimension_header, *columns]


def test_comparison_table_preserves_a_real_data_header_named_species():
    visual = {'type': 'comparison_table', 'payload': {
        'title': '物种对比', 'columns': ['Species', 'Habitat'],
        'rows': [{'dimension': '示例', 'cells': ['lion', 'savanna']}],
    }}
    assert build_learning_visual(visual) == visual


@pytest.mark.parametrize(('first_header', 'cell_counts'), [
    ('真实数据列', [2, 2]), ('对比维度', [2, 3]), ('对比维度', [4, 4]), ("Student's step", [2, 3]),
])
def test_comparison_table_rejects_inconsistent_widths(first_header, cell_counts):
    visual = {'type': 'comparison_table', 'payload': {
        'title': '对比表', 'columns': [first_header, '参考解', '学生答案'],
        'rows': [{'dimension': str(i), 'cells': ['内容'] * width} for i, width in enumerate(cell_counts)],
    }}
    with pytest.raises(ValidationError, match='cells 必须与 columns 等长'):
        build_learning_visual(visual)


def test_discovery_is_not_business_execution():
    assert {'find_learning_tools', 'present_learning_visual'}.isdisjoint(M0_TOOLS)
    selected, groups, initial = grouped_tools([PRESENTATION_TOOL], '解释一下')
    assert initial == '' and set(groups) == {'presentation'}
    assert selected[0]['function']['name'] == 'find_learning_tools'
    with patch('ai_assistant.services.dsh_service.permitted_tools', return_value=[PRESENTATION_TOOL]), \
            patch('ai_assistant.services.dsh_service.memory_snapshot', return_value={'version': 'same'}):
        result = execute_tool(None, 'present_learning_visual', EXAMPLES[0], 'same')
        assert result == {'presented': True, 'visual': EXAMPLES[0]}
        with pytest.raises(PermissionDenied):
            execute_tool(None, 'find_learning_tools', {'group': 'presentation'}, 'same')
        with pytest.raises(PermissionDenied):
            execute_tool(None, 'save_session_note', {}, 'same')


@pytest.mark.parametrize('message', [
    '看附件的函数图。请用文字指出我哪一步错了，不用重画。',
    '请解释这个函数图，不要画，只给我一句提示。',
    'Please give me one hint. A sketch is fine only if it helps.',
    'If useful, draw a sketch. Just give me one hint.',
    'Just give me one hint. Add a diagram if helpful.',
])
def test_drawing_constraints_do_not_promote_visual_tools(message):
    builder = {'type': 'function', 'function': {'name': 'build_learning_experiment'}}
    selected, groups, initial = grouped_tools([PRESENTATION_TOOL, builder], message)
    assert initial == ''
    assert [tool['function']['name'] for tool in selected] == ['find_learning_tools']
    assert groups['presentation']['tools'] == [PRESENTATION_TOOL]


@pytest.mark.parametrize('message', [
    '请画函数图并标注横纵轴',
    '请画函数图并标注横纵轴。If useful, give a numerical example.',
])
def test_explicit_function_plot_keeps_presentation_group(message):
    selected, _, initial = grouped_tools([PRESENTATION_TOOL], message)
    assert initial == 'presentation'
    assert selected[0] == PRESENTATION_TOOL


def test_non_visual_condition_keeps_normal_tool_selection():
    builder = {'type': 'function', 'function': {'name': 'build_learning_experiment'}}
    message = 'Explain the equation; if useful, give a numerical example.'
    selected, _, _ = grouped_tools([builder], message)
    assert selected[0] == builder


def test_sse_steps_preserve_call_ids_failures_and_final_content(settings):
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_SITE_ENABLED = True
    frames = [
        {'type': 'step', 'step': 2},
        {'type': 'tool_status', 'call_id': 'ok', 'name': 'present_learning_visual', 'status': 'running'},
        {'type': 'tool_status', 'call_id': 'bad', 'name': 'search_courses', 'status': 'running'},
        {'type': 'tool_status', 'call_id': 'ok', 'name': 'present_learning_visual', 'status': 'succeeded'},
        {'type': 'text_delta', 'text': '最终正文'},
        {'type': 'done', 'result': {'done': True, 'full_content': '最终正文', 'metadata': {'dsh_cards': [EXAMPLES[0]]}}},
    ]
    async def fixture(_producer, *, closed):
        for frame in frames:
            yield frame
    async def read(result):
        return [json.loads(chunk[6:]) async for chunk in result.streaming_content]
    with patch('ai_assistant.services.dsh_xiaoyu.action_events', fixture):
        events = asyncio.run(read(response(SimpleNamespace(headers={}), None, None, '合成问题')))
    steps = [e for e in events if e.get('type') == 'step']
    assert [(s['call_id'], s['status']) for s in steps] == [('ok', 'running'), ('bad', 'running'), ('ok', 'succeeded'), ('bad', 'failed')]
    assert len({s['run_id'] for s in steps}) == 1 and all(s['round'] == 2 for s in steps)
    assert events[-1]['full_content'] == '最终正文'
    assert events[-1]['metadata']['dsh_cards'] == [EXAMPLES[0]]
    assert not any(e.get('type') == 'text_reset' for e in events[1:])
