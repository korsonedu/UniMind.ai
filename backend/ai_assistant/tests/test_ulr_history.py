from uuid import uuid4

import pytest

from ai_assistant.models import AIChatMessage, Bot, Conversation
from ai_assistant.services.runtime.bridge import context_memory
from ai_assistant.services.runtime.ulr_history import (
    history_eviction_count, read_referenced_user_turn, scoped_history_window,
)


@pytest.mark.django_db
def test_scoped_ulr_history_keeps_a_fixed_anchor_for_four_turns(user):
    conversation_id, other_conversation_id = uuid4(), uuid4()
    questions = []

    for turn in range(18):
        current = AIChatMessage.objects.create(
            user=user, conversation_id=conversation_id, role='user', content=f'Question {turn}',
        )
        history, evicted, source = scoped_history_window(user, current, set())
        expected_anchor = 8 if turn == 17 else 4 if turn >= 13 else 0
        assert evicted == bool(expected_anchor)
        assert source is None
        assert [row for row, *_ in history] == [
            message
            for index in range(expected_anchor, turn)
            for message in (
                {'role': 'user', 'content': questions[index].content},
                {'role': 'assistant', 'content': f'Answer {index}'},
            )
        ]
        assert len(history) <= 24
        questions.append(current)
        AIChatMessage.objects.create(
            user=user, conversation_id=other_conversation_id, role='user', content='Other conversation',
        )
        AIChatMessage.objects.create(
            user=user, conversation_id=conversation_id, role='assistant', content=f'Answer {turn}',
        )


@pytest.mark.django_db
def test_ulr_reads_only_explicit_evicted_user_turn_with_current_source_permissions(settings, user, django_user_model):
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

    AIChatMessage.objects.filter(pk=entries[4].pk).update(metadata={'notes_context_used': True})
    assert read_referenced_user_turn(user, source, claims, version) is None


@pytest.mark.parametrize(('roles', 'expected_drop'), [
    (('user', 'assistant') * 12, 8),
    (('user', 'assistant') * 5, 4),
    (('user', 'assistant', 'user', 'assistant', 'assistant', 'user', 'assistant'), 5),
    (('user', 'assistant', 'assistant'), 3),
])
def test_ulr_history_budget_evicts_a_chunk_at_a_user_boundary(roles, expected_drop):
    assert history_eviction_count([{'role': role} for role in roles]) == expected_drop
