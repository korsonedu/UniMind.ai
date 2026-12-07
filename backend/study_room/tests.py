from django.contrib import admin
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APITestCase

from faq_system.models import Answer, Question
from interviews.models import InterviewSession, InterviewTurn, ResumeRecord
from quizzes.models import StudentHealthSnapshot
from school_system.media_serve import _shared_media_denial
from study_room.models import ChatMessage, StudySession
from users.models import Institution, User


class RetiredStudyRoomTests(APITestCase):
    def test_room_routes_no_longer_modify_historical_messages(self):
        user = User.objects.create_user(username='historical-student', is_member=True)
        message = ChatMessage.objects.create(user=user, content='历史自习消息')
        self.client.force_authenticate(user=user)

        self.assertEqual(self.client.get('/api/study/messages/').status_code, 404)
        self.assertEqual(self.client.post(f'/api/study/messages/{message.pk}/undo/').status_code, 404)
        self.assertTrue(ChatMessage.objects.filter(pk=message.pk).exists())

    def test_historical_admin_attachment_permissions_and_account_deletion(self):
        user = User.objects.create_user(username='retired-owner', password='local-retired-smoke-password')
        message = ChatMessage.objects.create(user=user, content='历史自习记录')
        session = StudySession.objects.create(user=user)
        question = Question.objects.create(user=user, content='历史答疑', attachment='qa_attachments/archived.pdf')
        Answer.objects.create(user=user, question=question, content='历史回复')
        institution = Institution.objects.create(name='历史学情机构', slug='archived-health')
        snapshot = StudentHealthSnapshot.objects.create(
            user=user, institution=institution, score=70, level='healthy', snapshot_date=timezone.localdate(),
        )
        interview = InterviewSession.objects.create(user=user)
        turn = InterviewTurn.objects.create(session=interview, speaker='candidate', turn_number=1)
        resume = ResumeRecord.objects.create(user=user)
        for model in (ChatMessage, Question, Answer, StudentHealthSnapshot, InterviewSession, InterviewTurn, ResumeRecord):
            self.assertTrue(admin.site.is_registered(model))

        request = RequestFactory().get('/media/')
        for path in (question.attachment.name, f'chat_images/{"a" * 32}.png'):
            request.user = AnonymousUser()
            self.assertEqual(_shared_media_denial(request, path).status_code, 401)
            request.user = user
            self.assertEqual(_shared_media_denial(request, path).status_code, 403)

        self.client.force_authenticate(user=user)
        self.assertEqual(self.client.get('/api/qa/questions/').status_code, 404)
        response = self.client.post('/api/users/me/delete/', {'password': 'local-retired-smoke-password'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ChatMessage.objects.filter(pk=message.pk).exists())
        self.assertFalse(StudySession.objects.filter(pk=session.pk).exists())
        self.assertFalse(Question.objects.filter(pk=question.pk).exists())
        self.assertFalse(Answer.objects.filter(question_id=question.pk).exists())
        self.assertFalse(StudentHealthSnapshot.objects.filter(pk=snapshot.pk).exists())
        self.assertFalse(InterviewSession.objects.filter(pk=interview.pk).exists())
        self.assertFalse(InterviewTurn.objects.filter(pk=turn.pk).exists())
        self.assertFalse(ResumeRecord.objects.filter(pk=resume.pk).exists())
