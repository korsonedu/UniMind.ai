import logging

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied

from core.utils import get_content_institution_id
from users.feature_access import has_learning_feature
from users.workspaces.access import active_course_ids, membership_for
from core.interface_language import ui_text
from .messages import notification_text

logger = logging.getLogger(__name__)


def enqueue_notification_email(notification_id: int, using: str):
    transaction.on_commit(lambda: send_notification_email.delay(notification_id), using=using, robust=True)


def _review_recipients(institution):
    workspace = getattr(institution, 'learning_workspace', None)
    if workspace is None:
        try:
            if get_content_institution_id() != institution.pk:
                return
        except PermissionDenied:
            return
        from django.contrib.auth import get_user_model
        legacy = Q(institution=institution, institution_role='student', course_student_status__isnull=True)
        accounts = get_user_model().objects.filter(
            legacy | Q(course_student_status__is_course_student=True),
            is_active=True, is_staff=False, workspace_learner__isnull=True,
        ).iterator()
        for account in accounts:
            if has_learning_feature(account, 'memorix.review'):
                yield account, account
        return

    identities = workspace.learners.filter(user__is_active=True, account__is_active=True).select_related(
        'user', 'account',
    )
    for identity in identities.iterator():
        student = identity.user
        try:
            member = membership_for(student)
            if (member and member.role == 'student' and active_course_ids(member).exists()
                    and has_learning_feature(student, 'memorix.review')):
                yield student, identity.account
        except PermissionDenied:
            continue


@shared_task
def send_due_review_reminders():
    """定期检查学生到期复习题，超过阈值时通知"""
    from users.models_commercial import InstitutionNotificationConfig
    from ai_assistant.services.memory_system import MemorySystem
    from core.email_service import send_email
    from notifications.push import send_push_notification

    configs = InstitutionNotificationConfig.objects.filter(
        enabled=True, institution__is_active=True,
    ).select_related('institution__learning_workspace')

    total_sent = 0
    for config in configs:
        institution = config.institution
        institution_sent = 0
        send_by_email = config.channel == InstitutionNotificationConfig.Channel.EMAIL
        workspace = getattr(institution, 'learning_workspace', None)
        link = f'/workspace/reminder/{workspace.pk}' if workspace else '/xiaoyu'
        for student, account in _review_recipients(institution):
            try:
                due = MemorySystem.query_due_reviews(student, limit=50, institution=institution)
            except PermissionDenied:
                continue
            due_count = due.get('due_count', 0)

            if due_count < config.due_threshold:
                continue

            kp_names = list(set(
                r.get('kp_name', '') for r in due.get('reviews', [])[:5] if r.get('kp_name')
            ))
            language = account.preferred_language or 'zh-CN'
            kp_hint = (', ' if language == 'en' else '、').join(kp_names[:3]) if kp_names else ui_text('多个知识点', language)

            subject = ui_text('UniMind 复习提醒：你有 {0} 道题到期了', language).format(due_count)
            body = ui_text('Hi {0}，\n\n你有 {1} 道到期复习题，涉及 {2}。\n\n打开 UniMind 和小宇对话，他会帮你开始复习。\n\nUniMind.ai', language).format(
                student.nickname or account.get_full_name() or account.username, due_count, kp_hint)

            email_sent = False
            if send_by_email and account.email_notifications and account.email:
                try:
                    email_sent = send_email(account.email, subject, body)
                except Exception:
                    logger.exception('Failed to send a due-review email for student %s', student.pk)

            try:
                push_sent = send_push_notification(student, title=subject, body=body, link=link)
            except Exception:
                logger.exception('Failed to send a due-review browser push for student %s', student.pk)
                push_sent = 0

            if email_sent or push_sent > 0:
                institution_sent += 1

        total_sent += institution_sent
        if institution_sent and send_by_email and institution.contact_email:
            summary_subject = f'UniMind 复习提醒汇总：已向 {institution_sent} 名学员发送'
            summary_body = (
                f'尊敬的 {institution.contact_name}，\n\n'
                f'已向您的机构「{institution.name}」的 {institution_sent} 名学员发送到期复习提醒。\n\n'
                f'UniMind.ai'
            )
            try:
                send_email(institution.contact_email, summary_subject, summary_body)
            except Exception:
                logger.exception('Failed to send the due-review summary for institution %s', institution.pk)

    return f'Sent {total_sent} due review reminders'


@shared_task
def send_notification_email(notification_id: int):
    """为新创建的站内通知发送邮件（收件人开启了 email_notifications）。"""
    from notifications.models import Notification, RETIRED_NOTIFICATION_TYPES
    from core.email_service import send_email

    try:
        notif = Notification.objects.select_related('recipient').get(id=notification_id)
    except Notification.DoesNotExist:
        return f'Notification {notification_id} not found'

    if notif.ntype in RETIRED_NOTIFICATION_TYPES:
        return f'Notification {notification_id} is archived'

    user = notif.recipient
    if not user.email or not getattr(user, 'email_notifications', True):
        return f'User {user.id} email notifications disabled or no email'

    language = user.preferred_language or 'zh-CN'
    title, content = notification_text(notif, language)
    subject = f'UniMind — {title}'
    body = content + '\n\n' + ui_text('— UniMind 通知', language)
    if notif.link:
        link = notif.link
        if link.startswith('/'):
            link = f'{settings.ACCOUNT_UNIMIND_ORIGIN}{link}'
        body += '\n' + ui_text('查看详情：', language) + link

    try:
        if send_email(user.email, subject, body):
            return f'Email sent to {user.email} for notification {notification_id}'
    except Exception as e:
        return f'Failed to send email: {e}'
    return f'Failed to send email for notification {notification_id}'
