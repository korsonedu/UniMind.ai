"""Check that accepted blocks satisfy the canonical and database bounds."""

from types import SimpleNamespace

import pytest

from knowledge_builder.archetypes import get_profile
from knowledge_builder.canonical_ir import normalize_modules, validate_checkpoint_block, validate_graph_storage
from knowledge_builder.exceptions import InvariantViolationError
from knowledge_builder.intake import _normalize_question
from knowledge_builder.source_corpus import build_corpus_from_project_sources, select_build_track


@pytest.fixture
def checkpoint():
    root, module = normalize_modules([
        {'code': 'M', 'title': '故障诊断'},
        {'code': 'M1', 'title': '路由 > 常规', 'parent_code': 'M'},
    ])
    block = {'code': 'B1', 'short_title': '常规路由', 'core_question': '如何定位？', 'module_code': 'M1'}
    atom = {'code': 'B1-A1', 'name': '常规路径', 'module_code': 'M1', 'parent_path': module['path'], 'order': 0}
    atom.update(kind='概念', overview_role='concrete', point_question='什么是常规路径？',
                parent_question='如何定位？', covered_concepts=[], goal_type='概念辨析', cognitive_level='理解',
                goal_statement='说明常规路径', granularity_minutes=4, key_elements=['常规路径'],
                prerequisites_hint=[], common_misconceptions=[])
    generated = {
        'atoms': [atom], 'atom_edges': [], 'interfaces': [],
        'plan': {'narrative_summary': '首先定位常规路径。', 'steps': [{
            'step_title': '定位路径', 'step_role': '核心概念', 'step_index': 1,
            'core_atoms': [atom['code']], 'extension_atoms': [], 'intra_lines': [],
        }]},
    }
    return root, module, block, generated


def _validate(checkpoint):
    _, module, block, generated = checkpoint
    validate_checkpoint_block(generated, block=block, module=module, predecessors=[], chunks=[],
                              profile=get_profile('institution_mechanism_theory'))


def test_checkpoint_accepts_full_ancestry_even_when_title_contains_path_separator(checkpoint):
    assert checkpoint[1]['path'] == '故障诊断 > 路由 > 常规'
    _validate(checkpoint)


@pytest.mark.parametrize('order', [1.0, True, -1, 2_147_483_648])
def test_checkpoint_rejects_invalid_postgresql_atom_order(checkpoint, order):
    checkpoint[3]['atoms'][0]['order'] = order
    with pytest.raises(InvariantViolationError, match=r'B1-A1\.order.*2147483647'):
        _validate(checkpoint)


@pytest.mark.parametrize('field,value', [
    ('name', '长' * 201), ('parent_path', '常规'),
    ('section_paths', [{'source_alias': 'S1', 'heading_path': ['有效', '　 ']}]),
])
def test_checkpoint_rejects_invalid_atom_text_and_heading_path(checkpoint, field, value):
    checkpoint[3]['atoms'][0][field] = value
    with pytest.raises(InvariantViolationError, match=field if field != 'section_paths' else 'heading_path'):
        _validate(checkpoint)


@pytest.mark.parametrize('field,limit', [('step_role', 64), ('step_title', 120)])
def test_checkpoint_uses_step_column_limits(checkpoint, field, limit):
    checkpoint[3]['plan']['steps'][0][field] = '长' * (limit + 1)
    with pytest.raises(InvariantViolationError, match=rf'{field}.*{limit}'):
        _validate(checkpoint)


def test_checkpoint_uses_relation_label_column_limit(checkpoint):
    checkpoint[3]['atom_edges'].append({'relation_label': '长' * 65})
    with pytest.raises(InvariantViolationError, match='relation_label.*64'):
        _validate(checkpoint)


def test_checkpoint_rejects_null_characters_in_nested_jsonb(checkpoint):
    checkpoint[3]['atoms'][0]['key_elements'] = [r'常规路径\u0000']
    _validate(checkpoint)
    checkpoint[3]['atoms'][0]['key_elements'] = ['常规路径\0']
    with pytest.raises(InvariantViolationError, match='null characters in JSON strings'):
        _validate(checkpoint)


@pytest.mark.parametrize('row_index,field,value', [
    (0, 'title', '长' * 201), (0, 'order', 2_147_483_648), (2, 'short_title', '长' * 121),
])
def test_planned_graph_is_checked_against_orm_fields(checkpoint, row_index, field, value):
    root, module, block, _ = checkpoint
    root, module, block = ({**row} for row in (root, module, block))
    (root, module, block)[row_index][field] = value
    if field == 'title':
        root['path'] = value
        module['path'] = f'{value} > {module["title"]}'
    with pytest.raises(InvariantViolationError, match=field):
        validate_graph_storage({'modules': [root, module], 'blocks': [block], 'block_edges': []})


def test_ingestion_strips_and_drops_blank_heading_components():
    source = SimpleNamespace(pk='book', title='教材', source_type='pdf', chunks=[
        SimpleNamespace(chunk_index=0, content='正文', heading_path=[' 章节 ', '', '　 ', '\t小节\n']),
        SimpleNamespace(chunk_index=1, content='正文', heading_path='　 '),
    ])

    corpus = build_corpus_from_project_sources([source])

    assert [chunk.heading_path for chunk in corpus.chunks] == [('章节', '小节'), ()]


def test_diagnostic_answer_prioritizes_exact_option_key_over_another_options_label():
    question = _normalize_question({'stem': '哪一项正确？', 'options': {'A': 'B', 'B': '正确选项'}, 'correct_answer': 'B'})

    assert question['correct_answer'] == 'B'


def test_project_source_duck_typing_and_track_cutoffs():
    def source(pk, chunks, **kwargs):
        return SimpleNamespace(pk=pk, source_type="text", title=f"资料{pk}", chunks=chunks, **kwargs)

    def chunk(index=0, content="资料原文", **kwargs):
        return SimpleNamespace(chunk_index=index, content=content, **kwargs)

    manager = SimpleNamespace(all=lambda: [
        chunk(2, heading_path=["章", "节"], section_node_id="n2", page_number=3),
        chunk(0, heading="旧标题", locator_label="第 1 页", start_seconds=0, end_seconds=12),
        chunk(1, content=" "),
    ])
    corpus = build_corpus_from_project_sources([
        source(4, manager, toc_tree=[{"node_id": "n2", "title": "节"}]),
    ])
    first, second = corpus.chunks
    assert (first.cite_key, first.section_node_id, first.heading_path) == ("S1#C0", "0", ("旧标题",))
    assert (second.cite_key, second.section_node_id, second.heading_path) == ("S1#C2", "n2", ("章", "节"))
    assert first.start_seconds == 0 and second.page_number == 3
    assert list(corpus.chunk_index_map) == ["S1#C0", "S1#C2"]
    assert select_build_track(corpus) == "fast"
    assert select_build_track(corpus, "full") == "full"
    assert select_build_track(build_corpus_from_project_sources([]), "full") == "ungrounded"
    for sources in (
        [source(1, [chunk(i) for i in range(31)])],
        [source(i, [chunk()]) for i in range(3)],
        [source(1, [chunk(content="a" * 25_001)])],
    ):
        assert select_build_track(build_corpus_from_project_sources(sources)) == "full"
    with pytest.raises(InvariantViolationError, match="unsupported requested track"):
        select_build_track(corpus, "invalid")
