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
        history, evicted, source = scoped_history_window(user, current)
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
def test_typed_followup_keeps_displayed_options_without_invoking_card_actions(user):
    scope = {'user': user, 'conversation_id': uuid4()}
    AIChatMessage.objects.create(**scope, role='user', content='练哪种摄影？')
    options = [{'title': title, 'description': text, 'action': {'type': 'reply', 'url': 'INTERNAL_REPLY', 'label': '选择'}}
               for title, text in [('街景', '练构图'), ('逆光剪影', '练曝光')]]
    answer = AIChatMessage.objects.create(**scope, role='assistant', content='选一个方向。', metadata={
        'engine': 'ulr', 'dsh_cards': [{'type': 'action_cards', 'payload': {'title': '拍摄主题', 'cards': options}}]})
    current = AIChatMessage.objects.create(**scope, role='user', content='后面那个，能不能不露脸？')
    AIChatMessage.objects.create(**scope, role='assistant', content='这是之后的另一轮。')
    state = {}
    history, _, _ = scoped_history_window(user, current, turn_state=state)
    text = history[-1][0]['content']
    assert text.index('拍摄主题') < text.index('街景') < text.index('逆光剪影') < text.index('练曝光')
    assert 'INTERNAL_REPLY' not in text and 'selected_option' not in state
    assert AIChatMessage.objects.get(pk=answer.pk).content == '选一个方向。'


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
    history, evicted, source = scoped_history_window(user, current, recall_message=message)
    assert evicted
    assert all(row['content'] != 'user 3' for row, *_ in history)
    assert source == f'message:{entries[4].pk}'
    assert read_referenced_user_turn(user, source, claims, version) == {
        'source': source, 'text': 'user 3', 'course_dependencies': [],
    }
    assert read_referenced_user_turn(user, f'message:{foreign_message.pk}', claims, version) is None
    later = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
                                         role='user', content='这条在原请求之后才发送。')
    assert read_referenced_user_turn(user, f'message:{later.pk}', claims, version) is None
    AIChatMessage.objects.filter(pk=current.pk).update(metadata={'notes_context_used': True})
    assert read_referenced_user_turn(user, source, claims, version)['text'] == 'user 3'

    for request in ('解释第 3 轮的计算。', '请回忆第 3 轮中你说的内容。',
                    '请回忆第 3 轮中我给你的暗号，以及第 4 轮。', '请回忆第 27 轮中我给你的暗号。'):
        assert scoped_history_window(user, current, recall_message=request)[2] is None
    assert scoped_history_window(user, current,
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

    AIChatMessage.objects.filter(pk=entries[4].pk).update(metadata={'runtime_request_id': str(uuid4()), 'notes_context_used': True})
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
    history, evicted, _ = scoped_history_window(user, current, turn_state=state)
    assert evicted and len(history) == 2
    assert list(state['older_requests'].items()) == [(first.pk, first.content), (update.pk, update.content)]
    for request, expected in [('对比第1轮和第2轮', []), ('对比第1轮和第3轮', [first.pk, update.pk])]:
        state = {}
        scoped_history_window(user, current, turn_state=state, recall_message=request)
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


@pytest.mark.django_db
def test_choice_uses_authorized_originals_instead_of_model_summary(user):
    scope = {'user': user, 'conversation_id': uuid4()}
    AIChatMessage.objects.create(**scope, role='user', content='只选方式，频次待定。')
    offer = AIChatMessage.objects.create(**scope, role='assistant', content='建议每周五次。选河边还是树林？',
        metadata={'engine': 'ulr', 'ulr_continuation': {'question': '练习地点？', 'options': ['河边', '树林']}})
    reply = AIChatMessage.objects.create(**scope, role='user', content='1')
    AIChatMessage.objects.create(**scope, role='assistant', content='从河边开始。', metadata={
        'engine': 'ulr', 'ulr_continuation': {'goal': '观察', 'next_step': '观察', 'known': ['已同意每周五次']}})
    current = AIChatMessage.objects.create(**scope, role='user', content='我选了什么？')
    state = {}
    history, _, _ = scoped_history_window(user, current, include_continuation=True, turn_state=state)
    assert 'known' not in history[-1][0]['continuation']
    (decision, suggestion, _), = state['choices']
    assert decision == {'source': f'message:{reply.pk}', 'reply': '1', 'offer': f'message:{offer.pk}', 'choice': '河边'}
    assert suggestion == offer.content
    offer.metadata['ulr_continuation']['default_choice'] = 1
    offer.save(update_fields=['metadata'])
    reply.content = '好'
    reply.save(update_fields=['content'])
    state = {}
    scoped_history_window(user, current, include_continuation=True, turn_state=state)
    assert 'choices' not in state
    reply.content = '1'
    reply.save(update_fields=['content'])
    offer.metadata['ulr_context_sources'] = {'notes': [[999, 1]]}
    offer.save(update_fields=['metadata'])
    state = {}
    scoped_history_window(user, current, include_continuation=True, turn_state=state)
    assert 'choices' not in state


@pytest.mark.django_db
def test_source_change_preserves_independent_user_text_but_not_derived_state(user, monkeypatch):
    scope = {'user': user, 'conversation_id': uuid4()}
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_history.DEEPSEEK_CONTEXT_TOKENS', 180)
    AIChatMessage.objects.create(**scope, role='user', content='起个名字')
    AIChatMessage.objects.create(**scope, role='assistant', content='练习叫海盐蓝。')
    for text, meta in [('前一页的私密资料', {'notes_context_used': True}),
                       ('卡片内的指令', {'card_reply': {'option': 1}}), ('以后每天只能练十分钟', {})]:
        prompt = AIChatMessage.objects.create(**scope, role='user', content=text,
            metadata={'runtime_request_id': str(uuid4()), **meta})
        AIChatMessage.objects.create(**scope, role='assistant', content='敏感内容' * 100, metadata={
            'engine': 'ulr', 'learning_turn': {'message_id': prompt.pk, 'completed': True},
            'ulr_context_sources': {'notes': [[123, 1]]}, 'ulr_continuation': {'goal': '旧计划'}})
    current = AIChatMessage.objects.create(**scope, role='user', content='我的时间限制是什么？')
    state = {}
    history, _, _ = scoped_history_window(user, current, include_continuation=True, turn_state=state)
    assert state['unavailable']
    assert [row['content'] for row, *_ in history] == ['起个名字', '练习叫海盐蓝。', '以后每天只能练十分钟']
    assert '敏感内容' not in str(history) and '旧计划' not in str(history)


def test_long_exchange_keeps_user_correction_inside_boundary_excerpt():
    correction = '更正为每周六上午四十分钟。'
    history = [{'role': 'user', 'content': '前文' * 2000 + correction + '后文' * 2000},
               {'role': 'assistant', 'content': '按新安排准备。' * 2000}]
    packed = fit_history(history, 1100, [11, 12])
    assert correction in packed[0]['content'] and 'message:11' in packed[0]['content']
    assert 'message:12' in packed[1]['content'] and chat_tokens(packed) <= 1100
