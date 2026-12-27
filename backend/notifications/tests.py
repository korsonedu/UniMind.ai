from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from courses.models import Course

from notifications.tasks_reminder import send_due_review_reminders
from school_system.celery import app
from users.models import CourseStudentStatus, Institution, UserAccessProfile
from users.models_workspace import Workspace, WorkspaceCourse, WorkspaceEnrollment, WorkspaceInvite, WorkspaceMembership
from users.workspaces.identity import select_learner
from users.models_commercial import InstitutionNotificationConfig


class NotificationTaskDiscoveryTests(SimpleTestCase):
    def test_default_worker_registers_notification_email(self):
        app.loader.import_default_modules()
        self.assertIn('notifications.tasks_reminder.send_notification_email', app.tasks)


class DueReviewReminderSmokeTests(TestCase):
    def test_counts_unique_recipients_per_institution_and_preserves_push_only(self):
        groups = (
            ('first', 'email', ('both', 'unreachable')),
            ('second', 'email', ('push-fallback', 'email-only')),
            ('third', 'web_push', ('browser-only',)),
        )
        today = timezone.localdate()
        accounts_by_learner = {}
        for slug, channel, names in groups:
            institution = Institution.objects.create(
                name=slug, slug=slug, contact_email=f'{slug}@example.invalid',
            )
            InstitutionNotificationConfig.objects.create(institution=institution, channel=channel, enabled=True)
            if slug == 'second':
                platform_scope = institution.pk
                for name in names:
                    account = get_user_model().objects.create_user(username=name, email=f'{name}@example.invalid')
                    CourseStudentStatus.objects.create(user=account, is_course_student=True)
                    accounts_by_learner[account.pk] = account.username
                continue
            workspace = Workspace.objects.create(institution=institution, service_ends_on=today, max_students=10)
            course = Course.objects.create(institution=institution, title=slug, is_published=True)
            WorkspaceCourse.objects.create(workspace=workspace, course=course)
            owner = get_user_model().objects.create_user(username=f'{slug}-admin')
            invite = WorkspaceInvite.objects.create(workspace=workspace, created_by=owner, expires_on=today,
                                                     service_ends_on=today, max_uses=10)
            invite.courses.add(course)
            for name in (*names, f'{slug}-expired', f'{slug}-paused', f'{slug}-no-course', f'{slug}-blocked'):
                account = get_user_model().objects.create_user(username=name, email=f'{name}@example.invalid')
                member = WorkspaceMembership.objects.create(user=account, workspace=workspace)
                grant = WorkspaceEnrollment.objects.create(membership=member, invite=invite, service_ends_on=today)
                student = select_learner(account, workspace.pk)
                accounts_by_learner[student.pk] = name
                if name.endswith('-paused'):
                    member.is_active = False
                    member.save(update_fields=['is_active'])
                if name.endswith('-blocked'):
                    UserAccessProfile.objects.create(user=student, blocked_permissions=['memorix.review'])
                if name.endswith('-expired'):
                    grant.service_ends_on = today - timedelta(days=1)
                    grant.save()
                if not name.endswith('-no-course'):
                    grant.courses.add(course)
            get_user_model().objects.create_user(username=f'{slug}-old-member',
                email=f'{slug}-old@example.invalid', institution=institution, is_member=True)

        def email_result(recipient, *_):
            return recipient not in {'unreachable@example.invalid', 'push-fallback@example.invalid'}

        def push_result(student, **_):
            return 2 if accounts_by_learner[student.pk] in {'both', 'push-fallback', 'browser-only'} else 0

        with self.settings(UNIMIND_CONTENT_INSTITUTION_ID=str(platform_scope)), \
                patch('ai_assistant.services.memory_system.MemorySystem.query_due_reviews', return_value={'due_count': 5, 'reviews': [{'question_id': 1}]}), \
                patch('ai_assistant.services.memory_system.MemorySystem.query_practice_questions', return_value={'questions': [{'id': 1}]}), \
                patch('core.email_service.send_email', side_effect=email_result) as email, \
                patch('notifications.push.send_push_notification', side_effect=push_result) as push:
            self.assertEqual(send_due_review_reminders(), 'Sent 4 due review reminders')

        sent_emails = {call.args[0]: call.args[1] for call in email.call_args_list}
        self.assertIn('1 名学员', sent_emails['first@example.invalid'])
        self.assertIn('2 名学员', sent_emails['second@example.invalid'])
        self.assertNotIn('browser-only@example.invalid', sent_emails)
        self.assertNotIn('third@example.invalid', sent_emails)
        self.assertEqual({accounts_by_learner[call.args[0].pk] for call in push.call_args_list},
                         {'both', 'unreachable', 'push-fallback', 'email-only', 'browser-only'})
        self.assertEqual(push.call_count, 5)
