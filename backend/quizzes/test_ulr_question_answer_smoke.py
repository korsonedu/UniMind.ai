from unittest.mock import patch
from uuid import uuid4

import pytest

from quizzes.models import KnowledgePoint, Question


@pytest.mark.django_db
def test_legacy_question_endpoint_does_not_write_or_generate_answers(admin_client, admin_user, user, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_DIRECTUS_ADMIN_MAP = {str(uuid4()): admin_user.pk, str(uuid4()): user.pk}
    point = KnowledgePoint.objects.create(name='合成折现率考点', level='kp')
    payload = {'knowledge_point': point.pk, 'text': '合成参考答案题目', 'q_type': 'subjective'}
    with (
        patch('ai_engine.service.AIEngine.call_provider') as provider,
        patch('ai_assistant.services.dsh_generation.generate') as dsh,
    ):
        response = admin_client.post('/api/quizzes/questions/', payload, format='json')
    assert response.status_code == 405, response.data
    assert not Question.objects.filter(text=payload['text']).exists()
    provider.assert_not_called()
    dsh.assert_not_called()
