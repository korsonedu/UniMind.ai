from uuid import uuid4

import pytest

from ai_assistant.models import AIChatMessage
from ai_assistant.services.runtime.ulr_history import history_eviction_count, scoped_history


@pytest.mark.django_db
def test_scoped_ulr_history_keeps_a_fixed_anchor_for_four_turns(user):
    conversation_id, other_conversation_id = uuid4(), uuid4()
    questions = []

    for turn in range(18):
        current = AIChatMessage.objects.create(
            user=user, conversation_id=conversation_id, role='user', content=f'Question {turn}',
        )
        history = scoped_history(user, current, set())
        expected_anchor = 8 if turn == 17 else 4 if turn >= 13 else 0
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


@pytest.mark.parametrize(('roles', 'expected_drop'), [
    (('user', 'assistant') * 12, 8),
    (('user', 'assistant') * 5, 4),
    (('user', 'assistant', 'user', 'assistant', 'assistant', 'user', 'assistant'), 5),
    (('user', 'assistant', 'assistant'), 3),
])
def test_ulr_history_budget_evicts_a_chunk_at_a_user_boundary(roles, expected_drop):
    assert history_eviction_count([{'role': role} for role in roles]) == expected_drop
