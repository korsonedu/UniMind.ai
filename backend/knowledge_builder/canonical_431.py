"""Read the 431 v3 source tables selected for its published preview."""

import csv
import json
from collections import defaultdict

from .canonical_ir import IR_VERSION


def _csv(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def _composition(root):
    relations = _csv(root / '组成_边.csv')
    memberships = {row['child_id']: row['parent_id'] for row in relations if row['child_type'] == 'leaf'}
    order = {row['child_id']: int(row['组内建议顺序']) for row in relations}
    groups = _csv(root / '组成_分组节点.csv')
    virtual_root = next(row for row in groups if row['level'] == '0')
    return virtual_root['name'], memberships, order, [
        {'code': row['group_id'], 'title': row['name'], 'order': order[row['group_id']],
         'parent_code': '' if row['parent_id'] == virtual_root['group_id'] else row['parent_id']}
        for row in groups if row['level'] != '0'
    ]


def _atoms(root, structure, memberships, order):
    questions = {row['new_id']: row for row in _csv(root / '聚块/数据/碎点_问题句.csv')}
    overviews = {row['点']: row['类型'] for row in _csv(structure / 'G1_总览类型.csv')}
    coverage = {row['new_id']: row['覆盖度'] for row in _csv(structure / '节点_覆盖度.csv')}
    concepts = {row['concept_id']: row['canonical_name'] for row in _csv(root / '数据/概念清单.csv')}
    roles = {'导论型': 'intro', '综合型': 'synthesis', '非总览': 'concrete'}
    atoms = []
    for row in _csv(root / '数据/候选细点清单_v1.csv'):
        code = row['new_id']
        atoms.append({
            'code': code, 'module_code': memberships[code], 'order': order[code],
            'name': row['name'], 'goal_statement': row['goal'], 'kind': row['kind'],
            'granularity_minutes': int(row['minutes']), 'overview_role': roles[overviews[code]],
            'point_question': questions[code]['point_question'], 'parent_question': questions[code]['parent_question'],
            'covered_concepts': [concepts[cid] for cid in json.loads(row['覆盖的概念ids'])],
            'core_level': row['核心度'], 'coverage_tier': coverage[code],
        })
    return atoms


def _atom_edges(root):
    prerequisites = [
        {'from_atom': row['from_id'], 'to_atom': row['to_id'],
         'edge_strength': row['强弱'], 'rationale': row['理由']}
        for row in _csv(root / '前置_边.csv')
    ]
    contrasts = [
        {'from_atom': row['a_id'], 'to_atom': row['b_id'],
         'edge_strength': 'contrast', 'rationale': row['对比点']}
        for row in _csv(root / '对比_对.csv')
    ]
    return prerequisites + contrasts


def _blocks_and_plans(root, shapes):
    blocks, plans = {}, {}
    for row in _csv(root / '块摘要_v3.csv'):
        code = row['块ID']
        blocks[code] = {
            'code': code, 'short_title': row['块标题'], 'core_question': row['块问题'],
            'structure_type': row['结构类型'], 'intra_lines': [], 'is_entry_block': shapes[code]['entry'],
        }
        plans[code] = {'steps': [], 'narrative_summary': row['一段话']}

    membership_field = {'必学': 'core_atoms', '拓展': 'extension_atoms'}
    step_by_atom = {}
    by_block = defaultdict(dict)
    for row in _csv(root / '骨架_v3.csv'):
        index = int(row['步序'])
        steps = by_block[row['块ID']]
        step = steps.setdefault(index, {
            'step_index': index, 'step_title': row['步标题'], 'core_atoms': [],
            'extension_atoms': [], 'intra_lines': [],
        })
        code = row['碎点ID']
        step[membership_field[row['角色']]].append(code)
        step_by_atom[code] = step

    line_kind = {'单向': 'progression', '双向': 'contrast'}
    for row in _csv(root / '块内连线_v3.csv'):
        source, target = row['起点碎点ID'], row['终点碎点ID']
        line = {
            'from_atom_code': source, 'to_atom_code': target,
            'kind': line_kind[row['线型']], 'reason': row['理由'],
        }
        container = step_by_atom[source] if step_by_atom[source] is step_by_atom[target] else blocks[row['块ID']]
        container['intra_lines'].append(line)

    for code, plan in plans.items():
        plan['steps'] = [step for _, step in sorted(by_block[code].items())]
    return list(blocks.values()), plans


def load_431_directory(root):
    if (root / '新树v1').is_dir():
        root = root / '新树v1'
    structure = root / '结构/数据'
    subject, memberships, order, modules = _composition(structure)
    graph = json.loads((root / '聚块/块间/归纳/6C/数据/图数据.json').read_text(encoding='utf-8-sig'))
    version = graph['recommended']
    recommended = graph['versions'][version]
    retained = set(recommended['edge_ids'])
    blocks, plans = _blocks_and_plans(root / '聚块/块内/v3/数据', recommended['shapes'])
    block_kinds = {'单向': 'unidirectional', '双向': 'bidirectional'}
    block_edges = [
        {'from_block': row['from'], 'to_block': row['to'], 'edge_kind': block_kinds[row['kind']],
         'directness_score': row['score'], 'similarity': row['similarity'], 'rationale': row['reason'],
         'is_retained': row['id'] in retained, 'exclusion_reason': row[f'{version}原因'] if row['id'] not in retained else ''}
        for row in graph['edges']
    ]
    return {
        'version': IR_VERSION, 'subject': subject, 'track': 'canonical',
        'modules': modules, 'atoms': _atoms(root, structure, memberships, order),
        'atom_edges': _atom_edges(structure), 'blocks': blocks, 'block_edges': block_edges, 'plans': plans,
    }
