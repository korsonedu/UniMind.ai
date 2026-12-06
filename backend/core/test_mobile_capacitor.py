"""Native account session rotation."""

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from users.login_sessions import LoginSession
from users.models import User


class NativeSessionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='native', password='OldPass12345')
        self.session = LoginSession.issue(self.user)
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.session.key}')

    def test_password_rotates_all_sessions(self):
        other_session = LoginSession.issue(self.user)
        response = self.client.patch('/api/users/me/password/', {
            'old_password': 'OldPass12345', 'new_password': 'NewPass12345',
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {'status', 'token'})
        self.assertEqual(response.json()['status'], 'ok')
        self.assertEqual(response['Cache-Control'], 'no-store')
        new_key = response.json()['token']
        self.assertEqual(response.cookies['auth_token'].value, new_key)
        self.assertIsNone(LoginSession.resolve(self.session.key))
        self.assertIsNone(LoginSession.resolve(other_session.key))
        self.assertEqual(LoginSession.resolve(new_key).user_id, self.user.pk)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('NewPass12345'))
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/users/me/').status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {new_key}')
        self.assertEqual(self.client.get('/api/users/me/').status_code, 200)
