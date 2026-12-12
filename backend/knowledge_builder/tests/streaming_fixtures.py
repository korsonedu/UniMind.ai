"""Deterministic provider replies for streaming-build tests."""

import json
from unittest.mock import Mock

import pytest

from ai_engine.ai_service import AIService
from knowledge_builder.tasks import materialize_single_block


def seed_reply():
    topics = [
        ('B01', '现值与复利', '如何把未来的钱换算成现在的钱？'),
        ('B02', '折现率', '如何选用与现金流风险对应的折现率？'),
        ('B03', '现金流估算', '哪些现金流属于项目增量？'),
        ('B04', '净现值', '如何将增量现金流折算为净现值？'),
        ('B05', '敏感性分析', '折现率变化会怎样影响投资判断？'),
    ]
    return {
        'blocks': [
            dict(code=code, short_title=title, core_question=question)
            for code, title, question in topics
        ],
        'edges': [
            {'from_block': source, 'to_block': target}
            for source, target in [('B01', 'B02'), ('B01', 'B03'), ('B02', 'B04'), ('B03', 'B04'), ('B02', 'B05')]
        ],
    }


def entry_reply():
    return {
        'steps': [
            {
                'step_title': '先看终值',
                'atom_name': '复利的终值',
                'explanation': '本金 100 元按 10% 计息一年，年末变成 110 元。',
                'key_elements': ['本金', '复利'],
            },
            {
                'step_title': '再看现值',
                'atom_name': '折现的现值',
                'explanation': '将一年后的 110 元除以 1.1，换算回今天的 100 元。',
                'key_elements': ['折现率', '现值'],
            },
        ],
        'hook_summary': '复利把每期利息计入本金，再一起计息。',
        'scenario_decision': {
            'prompt': '100 元按年利率 10% 复利两年，能拿回多少？',
            'options': [
                {'label': '120 元', 'feedback': '120 元只算了每年本金的利息，漏掉了第一年的利息再次计息。', 'is_optimal': False},
                {'label': '121 元', 'feedback': '第二年按 110 元计息，会再赚 11 元。', 'is_optimal': True},
            ],
        },
        'comparison_table': {
            'title': '复利与单利',
            'columns': ['复利', '单利'],
            'rows': [
                {'dimension': '第二年计息基数', 'cells': ['110 元', '100 元']},
                {'dimension': '两年到期金额', 'cells': ['121 元', '120 元']},
            ],
        },
        'key_terms': [{'term': '本金', 'explanation': '本金是最初拿去计息的钱。这里用起初的 100 元计算第一年的利息。'}],
        'quick_check': {
            'question': '年利率为 10% 时，一年后的 110 元值今天多少钱？',
            'options': [
                {'key': 'A', 'label': '100 元', 'feedback': '以 10% 折现一年，110 元除以 1.1 得到 100 元。'},
                {'key': 'B', 'label': '110 元', 'feedback': '110 元是到期收到的金额，还需要按利率折回今天。'},
            ],
            'answer': 'A',
            'explanation': '110 除以 1.1 等于 100。',
        },
    }


@pytest.fixture
def seed_plan():
    return seed_reply()


@pytest.fixture
def entry_lesson():
    return entry_reply()


@pytest.fixture
def calculus_streaming_model(monkeypatch, settings):
    from knowledge_builder.tests.build_fixtures import SemanticFixture

    settings.UNIMIND_KB_ONLINE_AUTO_MOUNT = False
    seed = seed_reply()
    for block, title in zip(seed['blocks'], ('极限', '连续性', '导数', '中值定理', '泰勒展开')):
        block.update(short_title=title, core_question=f'如何理解{title}？')
    entry = entry_reply()
    for index, step in enumerate(entry['steps'], 1):
        step['atom_name'] = f'极限能力{index}'
    replies = {'streaming_seed': seed, 'streaming_entry': entry}
    fixture = SemanticFixture()
    requests = []

    def answer(**kwargs):
        name = kwargs['tool_name']
        assert kwargs['raise_on_error'] is True
        _, _, shared_json = kwargs['system_prompt'].partition('\n共享前置上下文：\n')
        shared = json.loads(shared_json) if shared_json else {}
        local = json.loads(kwargs['user_prompt'].split('\n', 1)[1])
        context = {**shared, **local}
        requests.append((name, context))
        if name == 'block_internals':
            return fixture.block_internals(context)
        if name == 'streaming_entry' and context.get('intent_mode') == 'quick_concept':
            return {key: value for key, value in entry.items() if key != 'quick_check'}
        return replies[name]

    monkeypatch.setattr(AIService, 'structured_output', answer)
    monkeypatch.setattr(materialize_single_block, 'apply_async', Mock())
    return requests


def finish_streaming_build(build, capture_on_commit_callbacks):
    with capture_on_commit_callbacks(execute=True):
        for block in build.blocks.exclude(code='B01').order_by('order'):
            materialize_single_block.run(str(build.pk), block.pk)
    build.refresh_from_db()
