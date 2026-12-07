import json
from copy import deepcopy

import pytest

from knowledge_builder.canonical_ir import MotherTreeResult, load_and_validate_canonical_ir
from knowledge_builder.exceptions import InvariantViolationError


@pytest.fixture
def curated_payload():
    return {
        'version': 1,
        'subject': '431 货币银行学',
        'modules': [
            {'code': 'M2', 'parent_code': 'M1', 'title': '计息与折现'},
            {'code': 'M1', 'title': '利率'},
        ],
        'atoms': [
            {'code': 'MBK-0025', 'module_code': 'M2', 'name': '单利与复利',
             'kind': '公式计算', 'core_level': '常考', 'coverage_tier': '通用核心',
             'overview_role': 'intro'},
            {'code': 'MBK-0027', 'module_code': 'M2', 'name': '现值终值与收益资本化',
             'kind': '公式计算', 'covered_concepts': ['现值', '终值']},
            {'code': 'MBK-0031', 'module_code': 'M2', 'name': '分期还款条件', 'kind': '概念'},
            {'code': 'MBK-0032', 'module_code': 'M2', 'name': '等额还款方案', 'kind': '公式计算'},
        ],
        'atom_edges': [
            {'from_atom': 'MBK-0027', 'to_atom': 'MBK-0032', 'edge_strength': 'strong',
             'rationale': '等额还款公式用到逐期现金流折现。'},
        ],
        'blocks': [
            {'code': 'B005a', 'short_title': '计息折现应用', 'core_question': '如何换算不同时点的现金流？'},
            {'code': 'B005b', 'short_title': '贷款还款方案', 'core_question': '如何确定各期还款金额？'},
        ],
        'block_edges': [{'from_block': 'B005a', 'to_block': 'B005b', 'directness_score': 6}],
        'steps': {
            'B005a': [
                {'step_title': '区分计息方式', 'points': ['MBK-0025']},
                {'step_title': '换算现值与终值', 'points': ['MBK-0027']},
            ],
            'B005b': [
                {'step_title': '确定分期条件', 'points': ['MBK-0031']},
                {'step_title': '计算逐期金额', 'points': ['MBK-0032']},
            ],
        },
    }


def test_curated_json_preserves_identifiers_labels_and_exact_interface(curated_payload):
    before = deepcopy(curated_payload)
    result = load_and_validate_canonical_ir(curated_payload)
    assert isinstance(result, MotherTreeResult)
    assert curated_payload == before
    assert result.track == 'canonical'
    assert [module['code'] for module in result.modules] == ['M1', 'M2']
    assert result.modules[1]['path'] == '利率 > 计息与折现'
    point = result.atoms[0]
    assert (point['code'], point['kind'], point['core_level'], point['coverage_tier'], point['overview_role']) == (
        'MBK-0025', '公式计算', '常考', '通用核心', 'intro',
    )
    assert result.plans['B005b']['steps'][1]['step_index'] == 2
    assert result.stats['layers'] == {'B005a': 1, 'B005b': 2}
    assert result.block_edges[0]['hard_constraint_count'] == 1
    assert len(result.interfaces) == 1
    interface = result.interfaces[0]
    assert tuple(interface[key] for key in ('from_block', 'to_block', 'from_atom', 'to_atom', 'target_step_index')) == (
        'B005a', 'B005b', 'MBK-0027', 'MBK-0032', 2,
    )
    assert load_and_validate_canonical_ir(json.dumps(result.to_dict())).to_dict() == result.to_dict()


def test_graft_evidence_on_curated_atom_checks_registry_and_counts_distinct_sources(curated_payload):
    curated_payload['sources'] = [
        {'source_id': 'book-1', 'alias': 'S1', 'title': '教材一', 'source_type': 'pdf', 'cite_keys': ['S1#C0', 'S1#C1']},
        {'source_id': 'book-2', 'alias': 'S2', 'title': '教材二', 'source_type': 'pdf', 'cite_keys': ['S2#C0']},
    ]
    curated_payload['atoms'][0]['evidence_chunk_keys'] = ['S1#C0', 'S1#C1', 'S2#C0']
    assert 'evidence_roles' not in load_and_validate_canonical_ir(curated_payload).atoms[0]
    curated_payload['atoms'][0]['evidence_roles'] = [
        {'cite_key': key, 'role': 'primary'} for key in curated_payload['atoms'][0]['evidence_chunk_keys']
    ]
    result = load_and_validate_canonical_ir(curated_payload)
    assert result.atoms[0]['source_support_count'] == 2
    assert result.atoms[0]['grounding_mode'] == 'canonical'
    curated_payload['atoms'][0]['evidence_chunk_keys'].append('S1#C8')
    with pytest.raises(InvariantViolationError, match=r'MBK-0025: unknown citation keys.*S1#C8'):
        load_and_validate_canonical_ir(curated_payload)


def test_grounded_atom_cannot_omit_evidence(curated_payload):
    curated_payload['atoms'][0]['grounding_mode'] = 'source_grounded'
    with pytest.raises(InvariantViolationError, match='MBK-0025.*evidence_chunk_keys'):
        load_and_validate_canonical_ir(curated_payload)


@pytest.mark.parametrize('invalid_version', [None, True, 2])
def test_rejects_unsupported_version(curated_payload, invalid_version):
    curated_payload['version'] = invalid_version
    with pytest.raises(InvariantViolationError, match='unsupported version'):
        load_and_validate_canonical_ir(curated_payload)


def test_rejects_cyclic_module_parentage(curated_payload):
    curated_payload['modules'][1]['parent_code'] = 'M2'
    with pytest.raises(InvariantViolationError, match='ancestry cycle'):
        load_and_validate_canonical_ir(curated_payload)


def test_rejects_repeated_block_membership(curated_payload):
    curated_payload['steps']['B005b'][0]['points'] = ['MBK-0025']
    with pytest.raises(InvariantViolationError, match='duplicate block membership'):
        load_and_validate_canonical_ir(curated_payload)


def test_rejects_backward_strong_edge_and_accepts_forward_step(curated_payload):
    curated_payload['atom_edges'].append({
        'from_atom': 'MBK-0027', 'to_atom': 'MBK-0025', 'edge_strength': 'strong',
        'rationale': '该题用终值关系计算复利。',
    })
    with pytest.raises(InvariantViolationError, match='backward strong edge'):
        load_and_validate_canonical_ir(curated_payload)
    curated_payload['steps']['B005a'].reverse()
    assert load_and_validate_canonical_ir(curated_payload).plans['B005a']['steps'][0]['core_atoms'] == ['MBK-0027']


def test_rejects_misdirected_macro_edge_with_net_hard_support(curated_payload):
    curated_payload['atom_edges'].append({
        'from_atom': 'MBK-0025', 'to_atom': 'MBK-0031', 'edge_strength': 'strong',
        'rationale': '分期条件必须先明确计息方式。',
    })
    curated_payload['block_edges'] = [{'from_block': 'B005b', 'to_block': 'B005a'}]
    with pytest.raises(InvariantViolationError, match='6C.*net strong evidence'):
        load_and_validate_canonical_ir(curated_payload)


def test_rejects_interfaces_missing_or_anchored_to_wrong_step(curated_payload):
    payload = load_and_validate_canonical_ir(curated_payload).to_dict()
    payload['interfaces'][0]['target_step_index'] = 1
    with pytest.raises(InvariantViolationError, match='misanchored interface'):
        load_and_validate_canonical_ir(payload)
    payload['interfaces'] = []
    with pytest.raises(InvariantViolationError, match='cover every cross-block strong edge'):
        load_and_validate_canonical_ir(payload)


def test_interface_survives_absent_macro_link(curated_payload):
    curated_payload['block_edges'] = []
    result = load_and_validate_canonical_ir(curated_payload)
    assert result.interfaces[0]['target_step_index'] == 2
    assert all(block['is_entry_block'] for block in result.blocks)


def test_offline_block_preserves_contrast_across_steps(curated_payload):
    line = {'from_atom_code': 'MBK-0025', 'to_atom_code': 'MBK-0027', 'kind': 'contrast',
            'reason': '计息规则和现金流折现解决不同问题。'}
    curated_payload['blocks'][0]['intra_lines'] = [line]
    result = load_and_validate_canonical_ir(curated_payload)
    assert result.blocks[0]['intra_lines'] == [line]
    assert all(not step['intra_lines'] for step in result.plans['B005a']['steps'])


@pytest.fixture
def block_first_payload(curated_payload):
    curated_payload['track'] = 'ungrounded'
    curated_payload['atom_edges'] = [{
        'from_atom': 'MBK-0025', 'to_atom': 'MBK-0027', 'edge_strength': 'strong',
        'rationale': '先明确复利方式再建立折现关系。',
    }]
    curated_payload['block_edges'][0]['directness_score'] = 5
    curated_payload['interfaces'] = [{
        'from_block': 'B005a', 'to_block': 'B005b', 'from_atom': 'MBK-0027', 'to_atom': 'MBK-0032',
        'target_step_index': 2, 'interface_role': 'application_transfer',
        'bridge_explanation': '把折现关系应用到逐期还款金额的计算。',
    }]
    return curated_payload


def test_block_first_ir_keeps_explicit_interface_and_local_atom_edge(block_first_payload):
    result = load_and_validate_canonical_ir(block_first_payload)
    assert result.interfaces == block_first_payload['interfaces']
    assert [(edge['from_atom'], edge['to_atom']) for edge in result.atom_edges] == [('MBK-0025', 'MBK-0027')]
    assert result.stats['layers'] == {'B005a': 1, 'B005b': 2}
    assert result.block_edges[0]['hard_constraint_count'] == 0
    assert load_and_validate_canonical_ir(result.to_dict()).to_dict() == result.to_dict()


@pytest.mark.parametrize(('field', 'value'), [
    ('from_atom', 'MBK-0032'),
    ('to_atom', 'MBK-0027'),
    ('target_step_index', 1),
    ('target_step_index', True),
])
def test_block_first_interface_requires_correct_block_membership_and_step(block_first_payload, field, value):
    block_first_payload['interfaces'][0][field] = value
    with pytest.raises(InvariantViolationError, match='misanchored interface'):
        load_and_validate_canonical_ir(block_first_payload)


def test_explicit_interface_requires_a_retained_block_edge(block_first_payload):
    block_first_payload['block_edges'][0]['is_retained'] = False
    with pytest.raises(InvariantViolationError, match='misanchored interface'):
        load_and_validate_canonical_ir(block_first_payload)


def test_explicit_interface_can_follow_either_direction_of_a_bidirectional_edge(block_first_payload):
    edge = block_first_payload['block_edges'][0]
    edge['from_block'], edge['to_block'] = edge['to_block'], edge['from_block']
    with pytest.raises(InvariantViolationError, match='misanchored interface'):
        load_and_validate_canonical_ir(block_first_payload)
    edge['edge_kind'] = 'bidirectional'
    result = load_and_validate_canonical_ir(block_first_payload)
    assert result.interfaces == block_first_payload['interfaces']
    assert result.stats['layers'] == {'B005a': 1, 'B005b': 1}


def test_legacy_interface_coexists_with_a_direct_interface_on_a_new_pair(curated_payload):
    payload = load_and_validate_canonical_ir(curated_payload).to_dict()
    payload['atoms'].append({'code': 'A5', 'module_code': 'M2', 'name': '余额校验', 'kind': '概念'})
    payload['blocks'].append({'code': 'B3', 'short_title': '方案复核', 'core_question': '如何核对余额？'})
    payload['plans']['B3'] = {'steps': [{'step_title': '余额校验', 'core_atoms': ['A5']}]}
    payload['block_edges'].append({'from_block': 'B005b', 'to_block': 'B3'})
    direct_interface = {
        'from_block': 'B005b', 'to_block': 'B3', 'from_atom': 'MBK-0032', 'to_atom': 'A5',
        'target_step_index': 1, 'interface_role': 'application_transfer',
        'bridge_explanation': '按已经算出的逐期还款额，核对期末余额。',
    }
    payload['interfaces'].append(direct_interface)
    result = load_and_validate_canonical_ir(payload)
    assert result.interfaces[-1] == direct_interface
    assert result.stats['layers'] == {'B005a': 1, 'B005b': 2, 'B3': 3}
    payload['interfaces'].pop(0)
    with pytest.raises(InvariantViolationError, match='cover every cross-block strong edge'):
        load_and_validate_canonical_ir(payload)


def test_retained_legacy_block_edge_can_carry_an_extra_step_handoff(curated_payload):
    payload = load_and_validate_canonical_ir(curated_payload).to_dict()
    extra = {
        'from_block': 'B005a', 'to_block': 'B005b', 'from_atom': 'MBK-0025', 'to_atom': 'MBK-0031',
        'target_step_index': 1, 'interface_role': 'application_transfer',
        'bridge_explanation': '把上一步的计量定义用于还款计划。',
    }
    payload['interfaces'].append(extra)
    assert load_and_validate_canonical_ir(payload).interfaces[-1] == extra


def test_block_first_plans_allow_more_than_twenty_atoms_in_one_block(block_first_payload):
    for number in range(5):
        codes = [f'NEW-{number}-{offset}' for offset in range(4)]
        block_first_payload['atoms'].extend(
            {'code': code, 'name': f'细点{code}', 'module_code': 'M2', 'kind': '概念'} for code in codes
        )
        block_first_payload['steps']['B005a'].append({'step_title': f'扩展主题{number}', 'points': codes})
    result = load_and_validate_canonical_ir(block_first_payload)
    assert len(result.blocks[0]['atom_codes']) == 22
    assert len(result.plans['B005a']['steps']) == 7


def test_block_first_atom_names_are_unique_per_block(block_first_payload):
    first, second, third, _ = block_first_payload['atoms']
    third['name'] = first['name']
    assert len(load_and_validate_canonical_ir(block_first_payload).atoms) == 4
    second['name'] = first['name']
    with pytest.raises(InvariantViolationError, match='duplicate atom name'):
        load_and_validate_canonical_ir(block_first_payload)


def test_rejects_more_than_forty_blocks(block_first_payload):
    block_first_payload['blocks'].extend(
        {'code': f'B-{i}', 'short_title': f'块{i}', 'core_question': f'主题{i}？'} for i in range(39)
    )
    with pytest.raises(InvariantViolationError, match='block count exceeds the hard cap of 40'):
        load_and_validate_canonical_ir(block_first_payload)
