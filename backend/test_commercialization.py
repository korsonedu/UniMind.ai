"""Tests for account deletion, data export, legal API."""

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APIClient

User = get_user_model()


@pytest.mark.django_db
def test_nickname_save_preserves_newly_verified_email(user):
    from users.serializers import UserSerializer
    profile = UserSerializer(user, data={'nickname': '新昵称'}, partial=True)
    profile.is_valid(raise_exception=True)
    User.objects.filter(pk=user.pk).update(email='new@example.com', email_verified=True)
    profile.save()
    user.refresh_from_db()
    assert (user.nickname, user.email, user.email_verified) == ('新昵称', 'new@example.com', True)


@pytest.mark.django_db
@pytest.mark.django_db
class TestAccountDeletion:
    @pytest.fixture(autouse=True)
    def reset_account_deletion_limit(self):
        key = 'rl:account_delete:127.0.0.1'
        cache.delete(key)
        yield
        cache.delete(key)

    def test_delete_requires_auth(self, api_client):
        resp = api_client.post('/api/users/me/delete/', {'password': 'x'})
        assert resp.status_code in (401, 403)

    def test_delete_requires_password(self, auth_client, user):
        resp = auth_client.post('/api/users/me/delete/', {})
        assert resp.status_code == 400
        assert '密码' in resp.data.get('error', '')

    def test_delete_wrong_password(self, auth_client, user):
        resp = auth_client.post('/api/users/me/delete/', {'password': 'wrong'})
        assert resp.status_code == 400

    def test_delete_success(self, auth_client, user):
        from uuid import uuid4
        from django.utils import timezone
        from ai_assistant.models import Bot, Conversation
        from rest_framework.authtoken.models import Token
        Token.objects.create(user=user)
        conversation = Conversation.objects.create(user=user, bot=Bot.objects.create(name='小宇'),
            conversation_id=uuid4(), title='私人标题')
        receipt = user.ai_reservations.create(request_id=uuid4(), attempt_id=uuid4(), week=timezone.localdate(),
            conversation_id=conversation.conversation_id, status='succeeded', response={'full_content': '私人回答'})

        resp = auth_client.post('/api/users/me/delete/', {'password': 'TestPass123!'})
        assert resp.status_code == 200
        assert resp.data['status'] == 'ok'

        user.refresh_from_db()
        assert not user.is_active
        assert user.email == ''
        assert user.username.startswith('deleted_')
        assert not user.has_usable_password()
        assert Token.objects.filter(user=user).count() == 0
        assert not Conversation.objects.filter(user=user).exists()
        receipt.refresh_from_db()
        assert receipt.status == 'succeeded' and receipt.response == {'deleted': True}


@pytest.mark.django_db
class TestDataExport:
    def test_export_requires_auth(self, api_client):
        resp = api_client.get('/api/users/me/data-export/')
        assert resp.status_code in (401, 403)

    def test_export_returns_json(self, auth_client, user):
        from quizzes.models import Question, UserQuestionStatus
        question = Question.objects.create(text='收藏题', q_type='objective')
        UserQuestionStatus.objects.create(user=user, question=question, is_favorite=True)
        resp = auth_client.get('/api/users/me/data-export/')
        assert resp.status_code == 200
        row, = resp.json()['quiz_history']
        assert row['is_favorite'] and row['reps'] == 0 and row['last_correct'] is None
        assert 'application/json' in resp['Content-Type']
        assert 'attachment' in resp.get('Content-Disposition', '')

    def test_export_contains_profile(self, auth_client, user):
        resp = auth_client.get('/api/users/me/data-export/')
        import json
        data = json.loads(resp.content)
        assert data['profile']['username'] == user.username
        assert 'exported_at' in data['export_info']

    def test_export_rate_limited(self, auth_client, user):
        for _ in range(5):
            auth_client.get('/api/users/me/data-export/')
        resp = auth_client.get('/api/users/me/data-export/')
        assert resp.status_code == 429


@pytest.mark.django_db
@pytest.mark.django_db
class TestLegalAPI:
    def test_list_legal_docs(self, api_client):
        from core.models import LegalDocument
        from datetime import date
        LegalDocument.objects.create(
            doc_type='privacy', version='1.0', title='隐私政策',
            content='<p>隐私政策内容</p>', is_active=True,
            effective_date=date(2026, 6, 1),
        )
        resp = api_client.get('/api/legal/')
        assert resp.status_code == 200
        assert len(resp.data) >= 1

    def test_get_specific_doc(self, api_client):
        from core.models import LegalDocument
        from datetime import date
        LegalDocument.objects.create(
            doc_type='terms', version='1.0', title='用户协议',
            content='<p>协议内容</p>', is_active=True,
            effective_date=date(2026, 6, 1),
        )
        resp = api_client.get('/api/legal/terms/?version=1.0')
        assert resp.status_code == 200
        assert resp.data['version'] == '1.0'
        assert resp.data['doc_type'] == 'terms'

    def test_unavailable_version_returns_404(self, api_client):
        from core.models import LegalDocument
        from datetime import date
        LegalDocument.objects.update_or_create(
            doc_type='terms', version='1.0', defaults={
                'title': '用户协议', 'content': '<p>旧版协议</p>',
                'is_active': False, 'effective_date': date(2026, 6, 1),
            },
        )
        for version in ('1.0', 'unavailable'):
            assert api_client.get('/api/legal/terms/', {'version': version}).status_code == 404
        assert LegalDocument.objects.filter(doc_type='terms', version='1.0').exists()

    def test_latest_terms_describe_current_services(self, api_client):
        response = api_client.get('/api/legal/terms/')
        assert response.status_code == 200
        assert response.data['version'] == '2.3'
        assert '教研助手（工作台）' in response.data['content']
        assert '已停止 AI 问答加量的新销售' in response.data['content']
        assert response.data['reference_translation']['source_version'] == '2.3'
        assert not any(name in response.data['content'] for name in ('在线自习室', '人工的问答服务', '模拟面试'))

    def test_invalid_doc_type(self, api_client):
        resp = api_client.get('/api/legal/invalid/')
        assert resp.status_code == 404


@pytest.mark.django_db
class TestHealthCheck:
    def test_health_ok(self, api_client):
        resp = api_client.get('/health/')
        assert resp.status_code == 200
        body = resp.json()
        assert body['status'] == 'ok'
        assert body['database'] is True
        assert body['cache'] is True
