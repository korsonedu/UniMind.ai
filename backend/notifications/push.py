"""PWA Web Push 发送工具。"""
import json
import logging
import os
from urllib.parse import urlsplit

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

VAPID_PRIVATE_KEY = getattr(settings, 'VAPID_PRIVATE_KEY', os.getenv('VAPID_PRIVATE_KEY', ''))
VAPID_CLAIMS_EMAIL = getattr(settings, 'VAPID_CLAIMS_EMAIL', os.getenv('VAPID_CLAIMS_EMAIL', 'noreply@unimind.ai'))


def is_supported_push_endpoint(endpoint: str) -> bool:
    if not endpoint.isascii() or '\\' in endpoint or any(ord(char) <= 32 or ord(char) == 127 for char in endpoint):
        return False
    try:
        url = urlsplit(endpoint)
        if url.scheme != 'https' or not url.hostname or url.port not in (None, 443):
            return False
    except ValueError:
        return False
    if url.username is not None or url.fragment:
        return False
    return (
        url.hostname in {'fcm.googleapis.com', 'updates.push.services.mozilla.com', 'notify.windows.com'}
        or url.hostname.endswith(('.push.apple.com', '.notify.windows.com'))
    )


class _PushSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs['allow_redirects'] = False
        return super().request(method, url, **kwargs)


def send_push_notification(user, title: str, body: str, link: str = '') -> int:
    """向用户的所有浏览器推送通知。返回成功发送数。"""
    if not VAPID_PRIVATE_KEY:
        logger.warning('VAPID_PRIVATE_KEY not configured, skip push')
        return 0

    from users.models import PushSubscription
    from users.workspaces.identity import account_learner_ids, account_user
    from pywebpush import webpush, WebPushException

    account = account_user(user)
    if not account.is_active:
        return 0
    subs = PushSubscription.objects.filter(user_id__in=account_learner_ids(account))
    payload = json.dumps({'title': title, 'body': body, 'link': link or '/'})

    sent = 0
    with _PushSession() as session:
        for sub in subs:
            if not is_supported_push_endpoint(sub.endpoint):
                continue
            try:
                webpush(
                    subscription_info={
                        'endpoint': sub.endpoint,
                        'keys': {'p256dh': sub.p256dh, 'auth': sub.auth},
                    },
                    data=payload,
                    vapid_private_key=VAPID_PRIVATE_KEY,
                    vapid_claims={'sub': f'mailto:{VAPID_CLAIMS_EMAIL}'},
                    timeout=10,
                    requests_session=session,
                )
                sent += 1
            except WebPushException as exc:
                status = exc.response.status_code if exc.response is not None else None
                logger.warning('Push failed for user %s (status %s)', user.pk, status)
                if status in (404, 410):
                    sub.delete()
            except Exception as exc:
                logger.warning('Push error for user %s (%s)', user.pk, type(exc).__name__)

    return sent
