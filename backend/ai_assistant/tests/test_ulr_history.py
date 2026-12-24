from uuid import uuid4

import pytest

from ai_engine.config import chat_tokens
from ai_assistant.models import AIChatMessage, Bot, Conversation
from ai_assistant.services.runtime.bridge import context_memory
from ai_assistant.services.runtime.ulr_history import (
    fit_history, read_referenced_user_turn, scoped_history_window,
)


@pytest.mark.django_db
def test_scoped_ulr_history_keeps_the_first_exchange_when_it_fits(user):
    conversation_id, other_conversation_id = uuid4(), uuid4()
    questions = []

    for turn in range(18):
        current = AIChatMessage.objects.create(
            user=user, conversation_id=conversation_id, role='user', content=f'Question {turn}',
        )
        history, evicted, source = scoped_history_window(user, current, set())
        assert not evicted
        assert source is None
        assert [row for row, *_ in history] == [
            message
            for index in range(turn)
            for message in (
                {'role': 'user', 'content': questions[index].content},
                {'role': 'assistant', 'content': f'Answer {index}'},
            )
        ]
        questions.append(current)
        AIChatMessage.objects.create(
            user=user, conversation_id=other_conversation_id, role='user', content='Other conversation',
        )
        AIChatMessage.objects.create(
            user=user, conversation_id=conversation_id, role='assistant', content=f'Answer {turn}',
        )


@pytest.mark.django_db
def test_ulr_reads_only_explicit_evicted_user_turn_with_current_source_permissions(settings, user, django_user_model, monkeypatch):
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_history.DEEPSEEK_CONTEXT_TOKENS', 160)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    bot = Bot.objects.create(name='小宇')
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    foreign_user = django_user_model.objects.create_user(username='unrelated-history')
    message = '请回忆第 3 轮中我给你的课堂暗号和期限标记，逐项原样复述。'
    entries = AIChatMessage.objects.bulk_create([
        AIChatMessage(user=user, bot=bot, conversation_id=room.conversation_id, role=role, content=f'{role} {turn}')
        for turn in range(1, 28) for role in ('user', 'assistant')
    ])
    foreign_message = AIChatMessage.objects.create(user=foreign_user, bot=bot, conversation_id=room.conversation_id,
        role='user', content='A private message from another account.')
    current = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
        role='user', content=message)
    claims = {'message_id': current.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    version = context_memory(user, claims)['version']
    history, evicted, source = scoped_history_window(user, current, set(), recall_message=message)
    assert evicted
    assert all(row['content'] != 'user 3' for row, *_ in history)
    assert source == f'message:{entries[4].pk}'
    assert read_referenced_user_turn(user, source, claims, version) == {
        'source': source, 'text': 'user 3', 'course_dependencies': [],
    }
    assert read_referenced_user_turn(user, f'message:{foreign_message.pk}', claims, version) is None

    for request in ('解释第 3 轮的计算。', '请回忆第 3 轮中你说的内容。',
                    '请回忆第 3 轮中我给你的暗号，以及第 4 轮。', '请回忆第 27 轮中我给你的暗号。'):
        assert scoped_history_window(user, current, set(), recall_message=request)[2] is None
    assert scoped_history_window(user, current, set(),
        recall_message='Please recall what I told you in turn 3.')[2] == source

    from ai_assistant.services.learning_recall import read_learning_source
    long_reply = '前' * 8000 + '第三阶段' + '后' * 5000
    AIChatMessage.objects.filter(pk=entries[5].pk).update(content=long_reply)
    answer = f'message:{entries[5].pk}'
    page = read_learning_source(None, user, answer, topic='第三阶段', current_message=current)
    assert '第三阶段' in page['conversation'][0]['text']
    offset = page['next_offset']
    assert offset > 8000
    tail = read_learning_source(None, user, answer, topic='第三阶段', offset=offset, current_message=current)
    assert tail['conversation'][0]['text'] == long_reply[offset:] and tail['next_offset'] is None

    AIChatMessage.objects.filter(pk=entries[4].pk).update(metadata={'notes_context_used': True})
    assert read_referenced_user_turn(user, source, claims, version) is None


@pytest.mark.django_db
def test_older_request_layer_excludes_revoked_exchanges(user, monkeypatch):
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_history.DEEPSEEK_CONTEXT_TOKENS', 100)
    scope = {'user': user, 'conversation_id': uuid4()}
    first = AIChatMessage.objects.create(**scope, role='user', content='每周 120 分钟')
    AIChatMessage.objects.create(**scope, role='assistant', content='收到')
    withdrawn = AIChatMessage.objects.create(**scope, role='user', content='撤回笔记的问题')
    AIChatMessage.objects.create(**scope, role='assistant', content='笔记内容', metadata={
        'engine': 'ulr', 'learning_turn': {'completed': True, 'message_id': withdrawn.pk},
        'ulr_context_sources': {'notes': [[123, 1]], 'question_answers': []}})
    update = AIChatMessage.objects.create(**scope, role='user', content='改成每周 84 分钟')
    AIChatMessage.objects.create(**scope, role='assistant', content='已修改')
    AIChatMessage.objects.create(**scope, role='user', content='最近一轮')
    AIChatMessage.objects.create(**scope, role='assistant', content='答' * 130)
    current = AIChatMessage.objects.create(**scope, role='user', content='继续')
    state = {}
    history, evicted, _ = scoped_history_window(user, current, set(), turn_state=state)
    assert evicted and len(history) == 2
    assert list(state['older_requests'].items()) == [(first.pk, first.content), (update.pk, update.content)]
    for request, expected in [('对比第1轮和第2轮', []), ('对比第1轮和第3轮', [first.pk, update.pk])]:
        state = {}
        scoped_history_window(user, current, set(), turn_state=state, recall_message=request)
        assert [pk for pk, _ in state.get('comparison', [])[::2]] == expected


def test_history_budget_keeps_complete_recent_turn_and_references_the_omitted_middle():
    history = [{'role': 'user', 'content': '上一轮'}, {'role': 'assistant', 'content': '开头' + '中' * 8000 + '结尾'},
               {'role': 'user', 'content': '甲' * 1200 + '不要提醒'}, {'role': 'assistant', 'content': '乙' * 3000}]
    packed = fit_history(history, 6000, [1, 2, 3, 4])
    assert packed[-2:] == history[-2:]
    assert packed[0] == history[0]
    excerpt = packed[1]['content']
    assert excerpt.startswith('开头') and 'message:2' in excerpt and excerpt.endswith('结尾')
    assert chat_tokens(packed) <= 6000
    assert fit_history(history, 65536) == history
    assert not fit_history(history, 100)


def test_context_compacts_only_repeated_reads_preserving_protocol():
    from ai_assistant.services.runtime.ulr_runtime import compact_repeated_reads
    calls = [{'id': str(i), 'function': {'name': name}} for i, name in enumerate(
        ['read_learning_project'] * 3 + ['plan_learning_project'] * 2)]
    results = ['a' * 500, 'a' * 500, 'b' * 500, 'c' * 500, 'c' * 500]
    messages = [{'role': 'assistant', 'tool_calls': calls}, *[
        {'role': 'tool', 'tool_call_id': str(i), 'content': value} for i, value in enumerate(results)]]
    packed = compact_repeated_reads(messages)
    assert packed[:2] == messages[:2] and packed[3:] == messages[3:]
    assert packed[2] == {'role': 'tool', 'tool_call_id': '1', 'content': '{"same_result_as_tool_call_id": "0"}'}
    assert messages[2]['content'] == results[1]
