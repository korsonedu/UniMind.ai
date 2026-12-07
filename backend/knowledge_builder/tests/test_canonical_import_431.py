import csv
import json

from django.core.management import call_command
import pytest

from knowledge_builder.models import KnowledgeTreeBuild


@pytest.mark.django_db
def test_import_431_v3_directory_preserves_curated_fields_and_cross_step_lines(tmp_path, user):
    root = tmp_path / '新树v1'
    tables = {
        '结构/数据/组成_分组节点.csv': [
            ['group_id', 'name', 'level', 'parent_id'],
            ['G-00', '431货币银行学', 0, ''],
            ['G-01', '利率理论', 1, 'G-00'],
        ],
        '结构/数据/组成_边.csv': [
            ['parent_id', 'child_id', 'child_type', '组内建议顺序'],
            ['G-00', 'G-01', 'group', 0],
            ['G-01', 'MBK-0001', 'leaf', 0],
            ['G-01', 'MBK-0002', 'leaf', 1],
            ['G-01', 'MBK-0003', 'leaf', 2],
        ],
        '数据/候选细点清单_v1.csv': [
            ['new_id', 'name', 'goal', 'kind', 'minutes', '覆盖的概念ids', '核心度'],
            ['MBK-0001', '名义利率', '说明名义利率的含义', '概念', 4, '["C0001"]', '常考'],
            ['MBK-0002', '实际利率', '说明实际利率的含义', '概念', 4, '[]', '常考'],
            ['MBK-0003', '储蓄实际收益', '计算储蓄的实际收益', '公式计算', 4, '[]', '常考'],
        ],
        '数据/概念清单.csv': [['concept_id', 'canonical_name'], ['C0001', '票面利率']],
        '聚块/数据/碎点_问题句.csv': [
            ['new_id', 'point_question', 'parent_question'],
            ['MBK-0001', '如何读出名义利率？', '如何衡量借贷成本？'],
            ['MBK-0002', '如何读出实际利率？', '如何衡量借贷成本？'],
            ['MBK-0003', '如何计算储蓄实际收益？', '如何把实际利率用于决策？'],
        ],
        '结构/数据/G1_总览类型.csv': [
            ['点', '类型'], ['MBK-0001', '导论型'], ['MBK-0002', '非总览'], ['MBK-0003', '非总览'],
        ],
        '结构/数据/节点_覆盖度.csv': [
            ['new_id', '覆盖度'], ['MBK-0001', '通用核心'], ['MBK-0002', '通用核心'], ['MBK-0003', '通用核心'],
        ],
        '结构/数据/前置_边.csv': [
            ['from_id', 'to_id', '强弱', '理由'],
            ['MBK-0002', 'MBK-0003', 'strong', '知道实际利率才能计算储蓄实际收益。'],
        ],
        '结构/数据/对比_对.csv': [
            ['a_id', 'b_id', '对比点'], ['MBK-0001', 'MBK-0002', '考虑通胀与否。'],
        ],
        '聚块/块内/v3/数据/块摘要_v3.csv': [
            ['块ID', '块标题', '块问题', '结构类型', '一段话'],
            ['B001', '两种利率', '名义利率与实际利率有哪些差异？', '比较', '先认清名义利率，再计算实际利率。'],
            ['B002', '收益计算', '储蓄收益有多少？', '应用', '按实际利率计算储蓄实际收益。'],
        ],
        '聚块/块内/v3/数据/骨架_v3.csv': [
            ['块ID', '步序', '步标题', '碎点ID', '角色'],
            ['B001', 1, '认识名义利率', 'MBK-0001', '必学'],
            ['B001', 2, '换算实际利率', 'MBK-0002', '必学'],
            ['B002', 1, '计算实际收益', 'MBK-0003', '必学'],
        ],
        '聚块/块内/v3/数据/块内连线_v3.csv': [
            ['块ID', '起点碎点ID', '终点碎点ID', '线型', '理由'],
            ['B001', 'MBK-0001', 'MBK-0002', '双向', '考虑通胀与否。'],
        ],
    }
    for name, rows in tables.items():
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open('w', encoding='utf-8-sig', newline='') as stream:
            csv.writer(stream).writerows(rows)
    graph_path = root / '聚块/块间/归纳/6C/数据/图数据.json'
    graph_path.parent.mkdir(parents=True)
    graph_path.write_text(json.dumps({
        'recommended': 'K4', 'edges': [{
            'id': 'E1', 'from': 'B001', 'to': 'B002', 'kind': '单向', 'score': 6,
            'similarity': 0.3, 'reason': '把实际利率用到储蓄收益计算。',
        }],
        'versions': {'K4': {'edge_ids': ['E1'], 'shapes': {'B001': {'entry': True}, 'B002': {'entry': False}}}},
    }), encoding='utf-8')

    call_command('import_canonical_mother_tree', input=tmp_path, owner=user.username)

    build = KnowledgeTreeBuild.objects.get()
    assert build.created_by == user
    assert build.subject == '431货币银行学'
    assert build.status == 'COMPLETED'
    assert build.modules.get().code == 'G-01'
    atom = build.atoms.get(code='MBK-0001')
    assert (atom.point_question, atom.covered_concepts, atom.overview_role) == ('如何读出名义利率？', ['票面利率'], 'intro')
    block = build.blocks.get(code='B001')
    assert block.structure_type == '比较'
    assert block.intra_lines == [{
        'from_atom_code': 'MBK-0001', 'to_atom_code': 'MBK-0002',
        'kind': 'contrast', 'reason': '考虑通胀与否。',
    }]
    assert list(block.steps.values_list('step_title', flat=True)) == ['认识名义利率', '换算实际利率']
    assert set(build.atom_edges.values_list('edge_strength', flat=True)) == {'contrast', 'strong'}
    interface = build.cross_block_interfaces.get()
    assert interface.block_edge == build.block_edges.get()
    assert (interface.from_atom.code, interface.to_atom.code, interface.target_step_index) == ('MBK-0002', 'MBK-0003', 1)
