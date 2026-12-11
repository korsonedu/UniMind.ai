from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from ai_assistant.models import LearningMemoryGrant


@pytest.mark.django_db
def test_bearer_grant_lifetime_and_last_use(settings, auth_client, monkeypatch):
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    start = timezone.now()
    monkeypatch.setattr(timezone, 'now', lambda: start)
    grants_url = '/api/ai/learning-memory/grants/'
    client = APIClient()

    def create(**options):
        return auth_client.post(grants_url, {'name': 'Agent', **options}, format='json')

    def rpc(grant, method='ping', **params):
        return client.post('/api/ai/learning-memory/mcp/', {
            'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params,
        }, format='json', HTTP_AUTHORIZATION=f"Bearer {grant['token']}")

    assert create().data['expires_at'] == start + timedelta(days=90)
    for days in (30, 90, 365):
        assert create(expires_in_days=days).data['expires_at'] == start + timedelta(days=days)
    assert create(expires_in_days=7).status_code == 400
    expiring = create(expires_in_days=30).data
    permanent = create(expires_in_days=None, can_write=True, share_notes=True).data
    assert permanent['expires_at'] is None
    row = LearningMemoryGrant.objects.get(pk=permanent['id'])
    assert row.last_used_at is None

    assert rpc(permanent).status_code == 200
    row.refresh_from_db()
    assert row.last_used_at == start
    monkeypatch.setattr(timezone, 'now', lambda: start + timedelta(minutes=5))
    assert rpc(permanent).status_code == 200
    row.refresh_from_db()
    assert row.last_used_at == start

    later = start + timedelta(days=30)
    monkeypatch.setattr(timezone, 'now', lambda: later)
    assert rpc(expiring).status_code == 401
    assert LearningMemoryGrant.objects.get(pk=expiring['id']).last_used_at is None
    assert 'result' in rpc(permanent, 'tools/call', name='record_learning_checkpoint',
                           arguments={'text': '继续学习', 'request_id': str(uuid4())}).json()
    assert 'result' in rpc(permanent, 'tools/call', name='save_learning_note', arguments={
        'mode': 'create', 'title': '复习', 'content': '复习记录', 'request_id': str(uuid4()),
    }).json()
    rows = {item['id']: item for item in auth_client.get(grants_url).data}
    assert expiring['id'] not in rows
    assert rows[permanent['id']]['expires_at'] is None
    assert rows[permanent['id']]['last_used_at'] == later
