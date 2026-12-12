from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from ai_engine.tool_run import compile_provider_tool_schema
from knowledge_builder.stage_dto_adapter import adapt_stage_dto
from knowledge_builder.stage_registry import (
    STAGE_POOL_A, STAGE_POOL_B, normalize_cached_stages, stage_json_schema, validate_generated_stage,
)

ANSWER = {'label': '按定义判断', 'feedback': '先辨认定义的前提。'}
DECOY = {'label': '只看表面特征', 'feedback': '表面现象可能由多种原因导致。'}
CHOOSE = {'correct_option': ANSWER, 'distractor_options': [DECOY]}
DRAW = {'title': '判断状态', 'lead': '从第一个状态开始观察。'}

CASES = {
    'scenario_duel': {
        'prompt': '两次记录都包含校验位，应从哪里判断？',
        'optimal_option': {'icon': '📌', 'title': '先看前提', 'desc': '先看查验范围。'},
        'distractor_options': [{'icon': '📍', 'title': '只看末位', 'desc': '忽略查验范围。'}],
        'reason_gate': {'question': '哪条是判断依据？', 'correct_option': {'label': '查验范围'},
                        'distractor_options': [{'label': '字符数'}]},
        'reveal': {'summary': '查验范围决定能否定位错误。', 'inline_terms': [],
                   'compare_rows': [{'dim': '范围', 'left': '整个帧', 'right': '只查首部'}],
                   'left_title': '全部', 'right_title': '局部'},
        'canvas_flow': [{'label': '读取'}, {'label': '查验', 'highlight_on_reveal': True}],
    },
    'spot_the_trap': {
        'transfer_check': {'prompt': '如何独立判断？', 'correct_option': ANSWER, 'distractor_option': DECOY,
                           'more_distractors': [{'label': '查入栈时间', 'feedback': '时间无法描述出栈规则。'}]},
        'trap_passage': {'lead_segment': '只有栈顶可以出栈。', 'more_lead_segments': ['新项进入栈顶。'],
                         'bug_segment': {'text': '栈底先出栈。', 'fix_note': '刚进入栈顶的项最先出栈。'}},
    },
    'asset_sort': {'prompt': '按所有权归类。', 'buckets': [
        {'title': '资产', 'sub': '持有', 'items': [{'label': '现金', 'wrong_hint': '现金由企业持有。'}]},
        {'title': '负债', 'sub': '待偿还', 'items': [{'label': '应付款项', 'wrong_hint': '企业承担偿付义务。'}]},
    ]},
    'diagram_anatomy': {**DRAW, 'connect_in_order': True, 'parts': [
        {'label': '源头', 'analogy': '从这里读数。', 'related_nodes': ['辅助入口']},
        {'label': '终点', 'analogy': '结果在这里显示。'},
    ]},
    'slot_builder': {
        'layout': 'slots', 'prompt': '选择地址字段。', 'slots': [
            {'label': '首部', 'role': 'locked', 'children': [
                {'label': '源地址', 'role': 'target'}, {'label': '校验位', 'role': 'selected_decoy'},
            ]}, {'label': '目的地址', 'role': 'selected_target'},
        ], 'reveal_term': '地址字段', 'reveal_note': '首部记录来源和目的。', 'wrong_hint': '先关注地址。',
    },
    'step_trace': {**DRAW, 'layout': 'node_edge', 'frames': [
        {'caption': '从队首读取。', 'items': [{'label': '头部', 'tone': 'focus', 'pointer_labels': ['首指针'],
                                          'children': [{'item': {'label': '下一项'}, 'edge_highlight': 'swap'}]}]},
        {'caption': '调整指针。', 'items': [{'label': '头部', 'children': [
            {'item': {'label': '下一项', 'occupied': False}},
        ]}, {'label': '尾部'}]},
    ]},
    'faded_derivation': {**DRAW, **CHOOSE,
                         'lead_steps': [{'label': '数量', 'expr': '2 + 3'}],
                         'gap_step': {'label': '求和', 'expr': '5'},
                         'followup_steps': [{'label': '再加一', 'expr': '5 + 1 = 6'}]},
    'feynman_skeleton': {**DRAW, 'required_blocks': ['写明前提条件。', '推导结果。'],
                         'decoy_blocks': [{'text': '先写人物故事。', 'decoy_reason': '与结论无关。'},
                                          {'text': '跳过中间过程。', 'decoy_reason': '漏掉必要推导。'}],
                         'model_answer_note': '先说明假设，再根据数量计算。'},
    'decision_probe': {**DRAW, **CHOOSE,
                       'clues': [{'title': '上界', 'body': '上界有明确条件。'},
                                 {'title': '例外', 'body': '超出范围时要重新判断。'}]},
    'balance_sim': {'title': '准备率变化', 'subtitle': '只改变准备率。',
                    'metric_labels': ['准备率', '扩张倍数', '存款量'], 'presets': [
                        {'label': '低档', 'values': [10, 10, 100], 'feedback': '扩张最快。', 'flow': ['初始资金', '存款']},
                        {'label': '中档', 'values': [20, 5, 50], 'feedback': '扩张减缓。'},
                        {'label': '高档', 'values': [25, 4, 40], 'feedback': '扩张最慢。'},
                    ]},
}


def _properties(schema):
    if isinstance(schema, dict):
        yield from schema.get('properties', {})
        for value in schema.values():
            yield from _properties(value)
    elif isinstance(schema, list):
        for value in schema:
            yield from _properties(value)


@pytest.mark.parametrize('kind', (*STAGE_POOL_A, *STAGE_POOL_B))
def test_each_generation_dto_round_trips_through_existing_renderer(kind):
    schema = stage_json_schema(kind)
    forbidden = {'id', 'step', 'step_index', 'is_optimal', 'is_correct', 'is_bug', 'is_gap',
                 'is_required', 'clickable', 'initial_preset'}
    assert all(field not in forbidden and not field.endswith(('_id', '_ids')) for field in _properties(schema))
    raw = {'kind': kind, **deepcopy(CASES[kind])}
    Draft202012Validator(schema).validate(raw)
    original = deepcopy(raw)
    render = adapt_stage_dto(raw, atom_id=599)
    assert raw == original
    assert adapt_stage_dto(raw, atom_id=599) == render
    logic_type = '状态变化' if kind == 'diagram_anatomy' else '并列比较'
    assert adapt_stage_dto(raw, atom_id=599, knowledge_logic={'type': logic_type}) == render
    normalized = validate_generated_stage(render, kind)
    cached = normalize_cached_stages({'schema_version': 'v2', 'stage_validation': 'local', 'stages': [normalized]})
    assert cached['stages'] == [normalized]
    raw['id'] = 'manual'
    assert not Draft202012Validator(schema).is_valid(raw)


def _render(kind):
    return adapt_stage_dto({'kind': kind, **CASES[kind]}, atom_id=621)


@pytest.mark.parametrize('logic_type', ['并列比较', '多条件综合判断'])
def test_anatomy_parallel_dimensions_share_one_question_regardless_of_order(logic_type):
    question = '两周内能否转产增供？'
    parts = [
        {'label': '设备', 'analogy': '能否沿用？', 'related_nodes': ['代价', '模具', ' 模具 ']},
        {'label': '代价', 'analogy': '能否负担？', 'related_nodes': ['模具', question]},
        {'label': '增供', 'analogy': '能否按期交货？', 'related_nodes': ['设备', '增供']},
    ]
    logic = {'type': logic_type, 'elements': ['设备', '代价', '增供'], 'relation': '三项共同支持判断'}
    for order in (parts, parts[::-1]):
        raw = {'kind': 'diagram_anatomy', 'title': question, 'lead': '对照三项条件。',
               'parts': order, 'connect_in_order': True}
        original = deepcopy(raw)
        render = adapt_stage_dto(raw, atom_id=599, knowledge_logic=logic)
        assert raw == original
        stage = validate_generated_stage(render, 'diagram_anatomy')
        cached = normalize_cached_stages({'schema_version': 'v2', 'stage_validation': 'local', 'stages': [stage]})
        assert cached['stages'] == [stage]
        assert [part['label'] for part in stage['parts']] == [part['label'] for part in order]
        nodes = {node['id']: node['label'] for node in stage['canvas_data']['nodes']}
        assert sorted(nodes.values()) == sorted([question, '设备', '代价', '增供', '模具'])
        edges = {edge['id']: (nodes[edge['source_id']], nodes[edge['target_id']])
                 for edge in stage['canvas_data']['edges']}
        assert len(edges) == 5
        highlights = nodes | edges
        for part in stage['parts']:
            label = part['label']
            expected = {label, (question, label)}
            if label in ('设备', '代价'):
                expected.update({'模具', (label, '模具')})
            assert {highlights[key] for key in part['highlight_ids']} == expected


def test_parallel_anatomy_rejects_two_explanations_for_the_same_dimension():
    raw = {'kind': 'diagram_anatomy', **DRAW, 'parts': [
        {'label': '代价', 'analogy': '改线要花多少钱？'},
        {'label': ' 代价 ', 'analogy': '改线需要多长时间？'},
    ]}
    with pytest.raises(ValueError, match='并列维度'):
        adapt_stage_dto(raw, atom_id=599, knowledge_logic={'type': '并列比较'})


def test_parallel_anatomy_reuses_explicit_root_part_and_its_explanation():
    raw = {'kind': 'diagram_anatomy', **DRAW, 'parts': [
        {'label': DRAW['title'], 'analogy': '同时看两项。', 'related_nodes': ['设备', '代价']},
        {'label': '设备', 'analogy': '设备是否合用？'},
        {'label': '代价', 'analogy': '是否划算？'},
    ]}
    render = adapt_stage_dto(raw, atom_id=599, knowledge_logic={'type': '多条件综合判断'})
    stage = validate_generated_stage(render, 'diagram_anatomy')
    root, *children = stage['canvas_data']['nodes']
    assert len(children) == 2
    assert stage['parts'][0]['highlight_ids'] == [root['id']]
    assert stage['parts'][0]['analogy'] == '同时看两项。'
    assert [e['source_id'] for e in stage['canvas_data']['edges']] == [root['id'], root['id']]


@pytest.mark.parametrize(('kind', 'group', 'array', 'flag'), [
    ('scenario_duel', None, 'options', 'is_optimal'), ('scenario_duel', 'reason_gate', 'options', 'is_correct'),
    ('spot_the_trap', 'transfer_check', 'options', 'is_correct'), ('decision_probe', None, 'options', 'is_correct'),
    ('faded_derivation', None, 'gap_options', 'is_correct'),
])
def test_answer_arrays_have_one_answer_and_stable_sequential_ids(kind, group, array, flag):
    stage = _render(kind)
    chosen = (stage[group] if group else stage)[array]
    assert sum(option[flag] for option in chosen) == 1
    assert [option['id'] for option in chosen] == [f'opt_{i}' for i in range(1, len(chosen) + 1)]


def test_trap_minimum_survives_strict_provider_schema_projection():
    schema = stage_json_schema('spot_the_trap')
    provider = Draft202012Validator(compile_provider_tool_schema(schema, strict=True))
    local = Draft202012Validator(schema)
    trap = {'kind': 'spot_the_trap', 'title': '出栈规则', 'inline_terms': [], **deepcopy(CASES['spot_the_trap'])}
    trap['transfer_check']['more_distractors'] = []
    trap['trap_passage']['more_lead_segments'] = []
    for validator in (local, provider):
        validator.validate(trap)
        for parent, name in (('trap_passage', 'lead_segment'), ('transfer_check', 'distractor_option')):
            missing = deepcopy(trap)
            del missing[parent][name]
            assert not validator.is_valid(missing)
        for empty in ('', '  '):
            invalid = deepcopy(trap)
            invalid['trap_passage']['bug_segment']['fix_note'] = empty
            assert not validator.is_valid(invalid)
            invalid = deepcopy(trap)
            invalid['transfer_check']['distractor_option']['feedback'] = empty
            assert not validator.is_valid(invalid)
    rendered = validate_generated_stage(adapt_stage_dto(trap, atom_id=759), 'spot_the_trap')
    assert len(rendered['transfer_check']['options']) == len(rendered['trap_passage']['segments']) == 2


def test_trap_and_derivation_have_one_actionable_gap():
    trap = _render('spot_the_trap')
    assert {option['label'] for option in trap['transfer_check']['options']} == {
        ANSWER['label'], DECOY['label'], '查入栈时间',
    }
    segments = trap['trap_passage']['segments']
    assert [row['id'] for row in segments] == ['seg_1', 'seg_2', 'seg_3']
    bug, = [row for row in segments if row['is_bug']]
    assert bug['fix_note'] == CASES['spot_the_trap']['trap_passage']['bug_segment']['fix_note']
    assert all(row['clickable'] for row in segments)
    assert [bool(row.get('is_gap')) for row in _render('faded_derivation')['steps']] == [False, True, False]


def test_nesting_derives_canvas_and_membership_references():
    sort = _render('asset_sort')
    assert [bucket['id'] for bucket in sort['buckets']] == ['b1', 'b2']
    assert {item['label']: item['target_bucket_id'] for item in sort['items']} == {'现金': 'b1', '应付款项': 'b2'}
    diagram = _render('diagram_anatomy')
    canvas = diagram['canvas_data']
    nodes = {node['id'] for node in canvas['nodes']}
    assert all({edge['source_id'], edge['target_id']} <= nodes for edge in canvas['edges'])
    assert set(diagram['parts'][0]['highlight_ids']) == {'node_1', 'node_2', 'edge_1'}
    slot = _render('slot_builder')
    assert slot['slots'][1]['parent_id'] == 'slot_1'
    assert slot['locked_ids'] == ['slot_1']
    assert slot['initial_ids'] == ['slot_3', 'slot_4']
    assert slot['target_ids'] == ['slot_1', 'slot_2', 'slot_4']
    first, second = _render('step_trace')['frames']
    assert first['pointers'] == [{'item_id': 'node_1', 'label': '首指针'}]
    assert first['edges'] == second['edges'] == [{'id': 'edge_1', 'source_id': 'node_1', 'target_id': 'node_2'}]
    assert first['highlights'] == [{'item_id': 'node_1', 'state': 'focus'}, {'item_id': 'edge_1', 'state': 'swap'}]
    assert second['items'][1] == {'id': 'node_2', 'label': '下一项', 'occupied': False}
    assert _render('scenario_duel')['reveal_highlight_ids'] == ['node_2']


def test_balance_and_skeleton_derive_repeated_render_fields():
    balance = _render('balance_sim')
    assert balance['initial_preset'] == 0 and balance['preset_engine'] == 'discrete_states'
    metrics = [preset['params']['metrics'] for preset in balance['presets']]
    assert [[metric['label'] for metric in row] for row in metrics] == [CASES['balance_sim']['metric_labels']] * 3
    assert [metric['value'] for metric in metrics[1]] == [20, 5, 50]
    assert sum(block['is_required'] for block in _render('feynman_skeleton')['blocks']) == 2
