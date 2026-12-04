import secrets
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.db import models, transaction
from django.db.models import F
from django.utils import timezone


NATIVE_REFRESH_LIFETIME = timedelta(days=180)


def session_key():
    return secrets.token_hex(32)


def session_expiry():
    return timezone.now() + timedelta(days=30)


class LoginSession(models.Model):
    key = models.CharField(max_length=64, primary_key=True, default=session_key, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='login_sessions')
    expires_at = models.DateTimeField(default=session_expiry)
    last_seen_at = models.DateTimeField(default=timezone.now)
    account_session_version = models.PositiveIntegerField()
    native_refresh_digest = models.CharField(max_length=64, null=True, unique=True)
    native_refresh_expires_at = models.DateTimeField(null=True)

    @classmethod
    def issue(cls, user):
        from .models_workspace import WorkspaceLearner
        if WorkspaceLearner.objects.filter(user=user).exists():
            raise ValueError('Workspace learning identities cannot sign in independently.')
        return cls.objects.create(user=user, account_session_version=user.account_session_version)

    def remember_native_device(self):
        credential = session_key()
        self.native_refresh_digest = sha256(credential.encode()).hexdigest()
        self.native_refresh_expires_at = timezone.now() + NATIVE_REFRESH_LIFETIME
        self.save(update_fields=['native_refresh_digest', 'native_refresh_expires_at'])
        return credential

    @classmethod
    def native_device(cls, credential):
        return cls.objects.filter(native_refresh_digest=sha256(credential.encode()).hexdigest())

    @classmethod
    @transaction.atomic
    def forget_native_device(cls, credential):
        session = cls.native_device(credential).select_for_update().first()
        if session:
            session.delete()

    @classmethod
    @transaction.atomic
    def renew_native_device(cls, credential):
        sessions = cls.native_device(credential).filter(
            user__is_active=True,
            account_session_version=F('user__account_session_version'),
        )
        session = sessions.select_for_update(of=('self',)).first()
        now = timezone.now()
        if not session or session.native_refresh_expires_at <= now:
            return None
        cutoff = now - timedelta(seconds=settings.AUTH_SESSION_IDLE_SECONDS)
        key = session.key
        expiry = session.expires_at
        if expiry <= now or session.last_seen_at <= cutoff:
            # Keep the expired access key invalid while restoring this device.
            key = session_key()
            expiry = session_expiry()
        updated = sessions.filter(pk=session.pk).update(
            key=key, expires_at=expiry, last_seen_at=now,
            native_refresh_expires_at=now + NATIVE_REFRESH_LIFETIME,
        )
        return key if updated else None

    @classmethod
    def resolve(cls, key, *, touch=True):
        now = timezone.now()
        cutoff = now - timedelta(seconds=settings.AUTH_SESSION_IDLE_SECONDS)
        session = cls.objects.select_related('user').filter(
            key=key, expires_at__gt=now, last_seen_at__gt=cutoff,
        ).first() if key else None
        if (session and session.user.is_active
                and session.account_session_version == session.user.account_session_version):
            if touch and session.last_seen_at < now - timedelta(seconds=60):
                updated = cls.objects.filter(pk=key, last_seen_at__gt=cutoff).update(last_seen_at=now)
                if not updated:
                    return None
            return session
        return None
