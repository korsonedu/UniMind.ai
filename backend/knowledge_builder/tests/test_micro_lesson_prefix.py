"""Byte-level prefix checks through the micro-lesson request path."""

import json
from time import monotonic
from types import SimpleNamespace

from ai_assistant.models import ProjectSource, ProjectSourceChunk
from ai_engine.service import AIEngine
from knowledge_builder import micro_lesson_service, prompts
from knowledge_builder.models import SourceAlignment
from knowledge_builder.schemas import schema_for


_PROMPT = 'atom_micro_lesson'
_PLAN_PROMPT = 'atom_micro_lesson_plan'
_BLOCK_MARKER = '\n\nBlock 共享上下文：\n'
_ATOM_MARKER = '\n\nAtom 上下文：\n'
_INPUT_MARKER = '输入数据如下：\n'


def _alignment(source, chunk_id, alignment_id, text, *, atom_id=None):
    return SourceAlignment(
        pk=alignment_id, project_source=source, atom_id=atom_id,
        source_chunk=ProjectSourceChunk(pk=chunk_id, source=source, content=text),
        locator=f'第三章条目 {alignment_id}', section_title='网络协议',
    )


def _context():
    return {
        'subject': '计算机网络',
        'archetype': 'institution_mechanism_theory',
        'block_title': '连接管理',
        'block_topic': '区分连接状态及其变化',
        'block_outline': ['区分双方的状态', '判断状态转换条件'],
        'block_source_excerpts': [],
        'atom': {
            'name': '连接建立',
            'code': 'A1',
            'goal_statement': '说出建立连接时的确认条件。',
            'goal_type': '机制分析',
            'key_elements': ['确认报文', '接收方状态'],
            'common_misconceptions': ['以为双方状态始终相同。'],
        },
        'learner_level': 'novice',
        'difficulty_tier': 'L2',
        'difficulty_label': '核心应用',
        'style': 'balanced',
        'prerequisite_atoms': ['报文', '通信端点'],
        'grounding_mode': 'source_excerpts',
        'source_excerpts': [],
    }


def _plan():
    return {
        'knowledge_logic': {
            'type': '状态变化', 'elements': ['请求发出', '接收确认'],
            'relation': '各端按收到的报文更新自己的连接状态。',
        },
        'stage_plan': [
            {'kind': 'decision_probe', 'action': '识别', 'goal': '识别确认发生的时机。', 'experiment': ''},
            {'kind': 'scenario_duel', 'action': '应用', 'goal': '用具体情境判断哪一端已确认。', 'experiment': ''},
            {'kind': 'decision_probe', 'action': '推断', 'goal': '指出能够核对状态的线索。', 'experiment': ''},
        ],
    }


def _compact_sorted_json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'), sort_keys=True)


def test_atoms_in_same_block_share_identical_global_and_block_bytes():
    source = ProjectSource(title='网络原理', source_type=ProjectSource.Type.TEXT)
    shared_alignments = [
        _alignment(source, 10, 30, '收到确认的一端更新自己的状态。'),
        _alignment(source, 2, 13, '连接状态由通信双方分别维护。'),
        _alignment(source, 2, 11, '连接状态由通信双方分别维护。'),
    ]
    atom_alignments = [
        _alignment(source, 5, 41, '确认报文包含对应的确认号。', atom_id=1),
        _alignment(source, 4, 40, '发起端先发送请求，再等待确认。', atom_id=1),
    ]
    _, shared_excerpts, atom_excerpts = micro_lesson_service._generation_evidence(
        [*atom_alignments, *shared_alignments],
    )
    _, other_shared_excerpts, other_atom_excerpts = micro_lesson_service._generation_evidence(
        list(reversed(shared_alignments)),
    )
    context = _context()
    context.update(block_source_excerpts=shared_excerpts, source_excerpts=atom_excerpts)
    other = {
        **dict(reversed(list(context.items()))),
        'atom': {'name': '连接关闭', 'code': 'A2', 'goal_statement': '说出关闭连接的步骤。'},
        'block_source_excerpts': [dict(reversed(list(row.items()))) for row in other_shared_excerpts],
        'source_excerpts': other_atom_excerpts,
    }

    system, _ = prompts.render_messages(_PROMPT, context)
    other_system, _ = prompts.render_messages(_PROMPT, other)
    shared, atom = system.split(_ATOM_MARKER, 1)
    other_shared, other_atom = other_system.split(_ATOM_MARKER, 1)
    _, block = shared.split(_BLOCK_MARKER, 1)

    assert shared.encode('utf-8') == other_shared.encode('utf-8')
    assert atom.encode('utf-8') != other_atom.encode('utf-8')
    block_data = json.loads(block)
    assert block == _compact_sorted_json(block_data)
    assert atom == _compact_sorted_json(json.loads(atom))
    assert block_data['subject'] == context['subject']
    assert block_data['block_topic'] == context['block_topic']
    assert block_data['block_outline'] == context['block_outline']
    assert [row['locator'] for row in block_data['block_source_excerpts']] == [
        '第三章条目 11', '第三章条目 13', '第三章条目 30',
    ]
    assert json.loads(atom)['atom'] == context['atom']
    assert json.loads(other_atom)['atom'] == other['atom']
    assert [row['locator'] for row in json.loads(atom)['source_excerpts']] == [
        '第三章条目 40', '第三章条目 41',
    ]


def _decision_probe():
    return {
        'kind': 'decision_probe',
        'title': '连接建立',
        'lead': '端点甲向端点乙发出请求。',
        'clues': [
            {'title': '请求', 'body': '端点乙已经收到请求。'},
            {'title': '确认', 'body': '端点甲尚未收到确认。'},
        ],
        'correct_option': {'label': '甲还在等待确认', 'feedback': '甲只有拿到确认才能更新状态。'},
        'distractor_options': [{'label': '甲已经确认', 'feedback': '请求发出时还没有确认。'}],
    }


def _scenario_duel():
    return {
        'kind': 'scenario_duel',
        'prompt': '端点乙收到请求，端点甲尚未收到确认。甲在哪个状态？',
        'optimal_option': {'icon': '📌', 'title': '等待确认', 'desc': '甲已经发出请求。'},
        'distractor_options': [{'icon': '📍', 'title': '已经确认', 'desc': '甲还没有收到报文。'}],
        'reason_gate': {
            'question': '判断甲的状态要看哪条线索？',
            'correct_option': {'label': '甲收到的报文'},
            'distractor_options': [{'label': '乙收到的报文'}],
        },
        'reveal': {
            'summary': '端点甲通过收到的确认更新自己的连接状态。',
            'inline_terms': [],
            'compare_rows': [{'dim': '状态', 'left': '等待确认', 'right': '已更新状态'}],
            'left_title': '收到确认前',
            'right_title': '收到确认后',
        },
    }


def test_previous_stage_supplies_case_values_and_clues_without_the_answer_key():
    summary = micro_lesson_service._previous_stage_summary({
        'kind': 'balance_sim', 'title': '两周内能交货吗？', 'subtitle': '改线期间停产。',
        'presets': [
            {'label': f'改线{days}天', 'params': {'metrics': [
                {'label': '生产天数', 'value': 14 - days}, {'label': '日产量', 'value': 200},
                {'label': '交货量', 'value': 200 * (14 - days)},
            ]}, 'feedback': '按期交付' if days <= 8 else '来不及'}
            for days in (3, 7, 10)
        ],
    })
    assert '改线10天（生产天数=4，日产量=200，交货量=800）' in summary
    assert '来不及' not in summary
    probe = _decision_probe()
    summary = micro_lesson_service._previous_stage_summary(probe)
    assert all(clue['body'] in summary for clue in probe['clues'])
    assert probe['correct_option']['feedback'] not in summary


def test_stages_and_stage_retry_reuse_one_byte_identical_provider_prefix(monkeypatch):
    context = _context()
    plan = _plan()
    hook = '各端根据自己收到的确认更新状态。'
    requests = []
    calls = []
    prefixes = []
    build_prefix = prompts.micro_lesson_prompt_prefix

    def record_prefix(payload):
        prefix = build_prefix(payload)
        prefixes.append(prefix)
        return prefix

    def reply(name, result):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'call', 'type': 'function', 'function': {
                'name': name, 'arguments': json.dumps(result, ensure_ascii=False),
            },
        }]}}]}

    def mock_provider(messages, *, tools, **kwargs):
        assert [row['role'] for row in messages] == ['system', 'user']
        system, user = (row['content'] for row in messages)
        _, tail_json = user.split(_INPUT_MARKER, 1)
        tail = json.loads(tail_json)
        tool, = tools
        name = tool['function']['name']
        requests.append(name)
        if name == _PLAN_PROMPT:
            assert 'stage_plan' not in tail
            assert tail['atom'] == context['atom']
            return reply(name, plan)
        dto = _scenario_duel() if tail['stage_kind'] == 'scenario_duel' else _decision_probe()
        result = {'stage': dto}
        if tail['stage_index'] == 0:
            result.update(hook_summary=hook, pitfalls=['以为发送请求后就已经收到确认。'])
        elif tail['stage_index'] == 1 and 'repair_feedback' not in tail:
            del dto['prompt']

        calls.append((system, tail, tools))
        return reply(name, result)

    monkeypatch.setattr(prompts, 'micro_lesson_prompt_prefix', record_prefix)
    monkeypatch.setattr(micro_lesson_service.config, 'model_provider_configured', lambda operation: True)
    monkeypatch.setattr(AIEngine, 'call_provider', mock_provider)
    lesson, failure_reason = micro_lesson_service._generate_v2_lesson(
        context, SimpleNamespace(pk=12), monotonic() + 5,
    )

    assert not failure_reason
    assert requests == [_PLAN_PROMPT, _PROMPT, _PROMPT, _PROMPT, _PROMPT]
    assert [row['kind'] for row in lesson['stages']] == [row['kind'] for row in plan['stage_plan']]
    prefix, = prefixes
    assert len(calls) == 4
    assert all(system.encode('utf-8') == prefix.encode('utf-8') for system, _, _ in calls)
    assert hook not in prefix
    assert 'invalid_stage_structure' not in prefix
    shared, atom = prefix.split(_ATOM_MARKER, 1)
    _, block = shared.split(_BLOCK_MARKER, 1)
    assert {
        'knowledge_logic', 'stage_plan', 'stage_index', 'stage_kind', 'stage_goal',
        'lesson_hook', 'previous_stage_summary', 'repair_feedback',
    }.isdisjoint(json.loads(block).keys() | json.loads(atom).keys())
    assert [tail['stage_index'] for _, tail, _ in calls] == [0, 1, 1, 2]
    for _, tail, tools in calls:
        index = tail['stage_index']
        assert tail['stage_kind'] == plan['stage_plan'][index]['kind']
        assert tail['stage_goal'] == plan['stage_plan'][index]['goal']
        assert tail['stage_plan'] == plan['stage_plan']
        assert tail['knowledge_logic'] == plan['knowledge_logic']
        assert tail.get('lesson_hook') == (hook if index else None)
        if index:
            assert tail['previous_stage_summary'].strip()
        else:
            assert 'previous_stage_summary' not in tail
        tool, = tools
        assert tool['function']['name'] == _PROMPT
        assert tool['function']['parameters'] == schema_for(_PROMPT, tail)
    assert ['repair_feedback' in tail for _, tail, _ in calls] == [False, False, True, False]
    assert calls[1][1]['previous_stage_summary'] == calls[2][1]['previous_stage_summary']
    assert calls[1][1]['previous_stage_summary'] != calls[3][1]['previous_stage_summary']
