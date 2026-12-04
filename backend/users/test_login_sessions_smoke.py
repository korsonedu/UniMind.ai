from datetime import timedelta
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token

from users.login_sessions import LoginSession
from users.models import User


@override_settings(
    ACCOUNT_ENABLED=True,
    ACCOUNT_CENTER_ORIGIN='http://testserver',
    ACCOUNT_WEBSITE_ORIGINS=['http://testserver'],
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
)
class LoginSessionSmokeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='session-user', email='session@example.test', password='Pass12345')

    def test_two_password_logins_and_logout_are_independent(self):
        browser, desktop = Client(), Client()
        with patch('ai_assistant.tasks.precompute_user_profile.delay'):
            for client in (browser, desktop):
                response = client.post('/api/users/login/', {'username': self.user.username, 'password': 'Pass12345'})
                self.assertEqual(response.status_code, 200)
        browser_key, desktop_key = [client.cookies['auth_token'].value for client in (browser, desktop)]
        self.assertNotEqual(browser_key, desktop_key)
        self.assertEqual(browser.get('/api/users/me/').status_code, 200)
        self.assertEqual(desktop.post('/api/users/logout/').status_code, 200)
        self.assertIsNone(LoginSession.resolve(desktop_key))
        self.assertEqual(desktop.get('/api/users/me/').status_code, 401)
        self.assertEqual(browser.get('/api/users/me/').status_code, 200)

    @override_settings(AUTH_SESSION_IDLE_SECONDS=1800)
    def test_android_login_survives_a_long_pause_and_renews(self):
        origin = 'http://localhost'
        with patch('ai_assistant.tasks.precompute_user_profile.delay'):
            response = self.client.post('/api/users/login/', {
                'username': self.user.username, 'password': 'Pass12345', 'remember_device': True,
            }, content_type='application/json', HTTP_ORIGIN=origin)
        self.assertEqual(response.status_code, 200)
        token = response.json()['token']
        refresh = {'refresh_token': response.json()['refresh_token']}
        self.client.cookies.clear()
        refresh_options = {'content_type': 'application/json', 'HTTP_ORIGIN': origin}
        refresh_path = '/api/users/native-session/'

        now = timezone.now()
        for days in (1, 120, 240):
            with patch('users.login_sessions.timezone.now', return_value=now + timedelta(days=days)):
                expired = f'Token {token}'
                self.assertEqual(self.client.get('/api/users/me/', HTTP_AUTHORIZATION=expired).status_code, 401)
                renewed = self.client.post(refresh_path, refresh, **refresh_options)
                self.assertEqual(renewed.status_code, 200)
                token = renewed.json()['token']
                self.assertEqual(self.client.get('/api/users/me/', HTTP_AUTHORIZATION=f'Token {token}').status_code, 200)
                self.assertEqual(self.client.get('/api/users/me/', HTTP_AUTHORIZATION=expired).status_code, 401)
        with patch('users.login_sessions.timezone.now', return_value=now + timedelta(days=421)):
            self.assertEqual(self.client.post(refresh_path, refresh, **refresh_options).status_code, 401)

    def test_native_device_credential_is_revoked_by_logout_and_password_change(self):
        options = {'content_type': 'application/json', 'HTTP_ORIGIN': 'http://localhost'}
        path = '/api/users/native-session/'
        for revoke in ('logout', 'password_change'):
            with self.subTest(revoke=revoke):
                session = LoginSession.issue(self.user)
                credential = {'refresh_token': session.remember_native_device()}
                self.assertEqual(self.client.get('/api/users/me/', HTTP_AUTHORIZATION=f"Token {credential['refresh_token']}").status_code, 401)
                if revoke == 'logout':
                    self.assertEqual(self.client.delete(path, credential, **options).status_code, 204)
                    self.assertIsNone(LoginSession.resolve(session.key))
                else:
                    self.user.set_password('FreshPass12345')
                    self.user.save(update_fields=['password'])
                self.assertEqual(self.client.post(path, credential, **options).status_code, 401)

    def test_expiry_password_change_and_legacy_cookie_require_login(self):
        for token in (Token.objects.create(user=self.user), LoginSession.issue(self.user)):
            self.client.cookies['auth_token'] = token.key
            if isinstance(token, LoginSession):
                LoginSession.objects.filter(pk=token.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
            self.assertEqual(self.client.get('/api/users/me/').status_code, 401)
        token = LoginSession.issue(self.user)
        self.user.set_password('FreshPass12345')
        self.user.save(update_fields=['password'])
        self.assertIsNone(LoginSession.resolve(token.key))

    def test_website_logout_and_platform_logout_do_not_restore_each_other(self):
        token = LoginSession.issue(self.user)
        self.client.cookies['auth_token'] = token.key
        website = Client()
        website.force_login(self.user)
        session = website.session
        session.update({'account_user_id': self.user.pk, 'account_session_version': self.user.account_session_version, 'account_audience': 'website'})
        session.save()
        website.cookies['korson_account_session'] = session.session_key
        self.assertEqual(website.post('/account-api/logout/').status_code, 200)
        self.assertEqual(self.client.get('/api/users/me/').status_code, 200)
        self.assertEqual(self.client.post('/api/users/logout/').status_code, 200)
        self.assertIsNone(website.get('/account-api/session/').json()['user'])

    def test_remembered_card_requires_click_and_csrf_then_only_creates_platform_session(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.user)
        session = browser.session
        session.update({'account_user_id': self.user.pk, 'account_session_version': self.user.account_session_version, 'account_audience': 'account'})
        session.save()
        response = browser.get('/accounts/login/?next=/accounts/unimind/')
        self.assertContains(response, 'account-card')
        self.assertFalse(LoginSession.objects.exists())
        self.assertIsNone(browser.get('/account-api/session/').json()['user'])
        self.assertEqual(browser.post('/accounts/unimind/').status_code, 403)
        data = {'csrfmiddlewaretoken': browser.cookies['csrftoken'].value, 'next': '/courses', 'account_id': self.user.pk}
        self.assertEqual(browser.post('/accounts/unimind/', {**data, 'account_id': 0}).status_code, 400)
        response = browser.post('/accounts/unimind/', data)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].endswith('/account-callback?next=%2Fcourses'))
        self.assertIsNotNone(LoginSession.resolve(response.cookies['auth_token'].value))
        self.assertIsNone(browser.get('/account-api/session/').json()['user'])
