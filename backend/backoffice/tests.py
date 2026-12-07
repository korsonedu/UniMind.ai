import hashlib
import hmac
import json
import time
import uuid
import tempfile
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from users.login_sessions import LoginSession
from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import DailyPlatformStats, SecurityAuditLog
from courses.models import Course, CourseModule, TranscriptSegment, VideoTranscript
from quizzes.models import KnowledgePoint, Question, UserQuestionStatus
from users.models import User, Institution, LearningProduct, LearningGrant, UserAccessProfile, CourseStudentStatus


class BackofficeTests(TestCase):
    def setUp(self):
        self.actors = [str(uuid.uuid4()), str(uuid.uuid4())]
        self.admins = [User.objects.create_superuser(username=f'operator{i}', password='PreviewOnly123!') for i in range(2)]
        self.student = User.objects.create_user(username='learner', email='learner@example.test', email_verified=True)
        self.config = override_settings(
            UNIMIND_ADMIN_BRIDGE_SECRET='test-bridge-secret-with-more-than-32-characters',
            UNIMIND_DIRECTUS_ADMIN_MAP=dict(zip(self.actors, [user.pk for user in self.admins])),
            UNIMIND_CONTENT_INSTITUTION_ID='global',
            CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
        )
        self.config.enable()
        self.addCleanup(self.config.disable)
        cache.clear()
        self.client = APIClient()

    def call(self, operation, data=None, actor=0, headers=None):
        path = f'/api/backoffice/operations/{operation}/'
        body = json.dumps(data or {}, separators=(',', ':')).encode()
        timestamp, nonce = str(int(time.time())), str(uuid.uuid4())
        canonical = '\n'.join(['v1', 'POST', path, self.actors[actor], timestamp, nonce, hashlib.sha256(body).hexdigest()])
        signature = hmac.new(b'test-bridge-secret-with-more-than-32-characters', canonical.encode(), hashlib.sha256).hexdigest()
        signed = {'HTTP_X_UNIMIND_OPERATOR': self.actors[actor], 'HTTP_X_UNIMIND_TIMESTAMP': timestamp,
                  'HTTP_X_UNIMIND_NONCE': nonce, 'HTTP_X_UNIMIND_SIGNATURE': signature}
        if headers:
            signed.update(headers)
        response = self.client.post(path, body, content_type='application/json', **signed)
        return response, signed

    def test_retired_report_generation_keeps_history_and_read_only_student_detail(self):
        from quizzes.models import ContentPipelineTask

        CourseStudentStatus.objects.create(user=self.student, is_course_student=True)
        historical = ContentPipelineTask.objects.create(
            created_by=self.admins[0], title='历史学情报告', status='completed',
            payload={'kind': 'report'}, result={'report': {'attempted': 2}},
        )
        student = {'student_id': self.student.pk}
        self.assertEqual(self.call('teaching.report', student)[0].status_code, 404)
        self.assertEqual(self.call('teaching.student', student)[0].data['student_id'], self.student.pk)
        detail = self.call('pipeline.detail', {'id': historical.pk})[0]
        self.assertEqual(detail.data['result'], historical.result)
        retry = self.call('pipeline.retry', {'id': historical.pk})[0]
        self.assertEqual(retry.status_code, 400)
        self.assertEqual(ContentPipelineTask.objects.count(), 1)

    @override_settings(UNIMIND_LEARNING_RUNTIME='ulr', UNIMIND_DSH_ENABLED=False)
    def test_legacy_question_task_resumes_from_the_workbench_under_its_owner(self):
        from datetime import timedelta
        from django.utils import timezone
        from quizzes.models import ContentPipelineTask
        from quizzes.tasks import run_adversarial_pipeline_task

        point = KnowledgePoint.objects.create(name='合成旧任务考点')
        payload = {'kp_ids': [point.pk], 'questions_per_kp': 2, 'difficulty': 'easy', 'types': ['subjective:short']}
        source = ContentPipelineTask.objects.create(created_by=self.admins[0], title='合成旧出题任务',
            task_type='ai_generate', status='running', payload=payload)
        data = {'id': source.pk}
        self.assertFalse(self.call('pipeline.detail', data)[0].data['can_resume'])
        ContentPipelineTask.objects.filter(pk=source.pk).update(updated_at=timezone.now() - timedelta(hours=1))
        self.assertTrue(self.call('pipeline.detail', data)[0].data['can_resume'])
        self.assertFalse(self.call('pipeline.detail', data, actor=1)[0].data['can_resume'])

        def retry(actor=0):
            return self.call('pipeline.retry', {**data, 'request_id': str(uuid.uuid4())}, actor=actor)[0]

        with mock.patch.object(run_adversarial_pipeline_task, 'delay') as queue, self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(retry(actor=1).status_code, 400)
            for _ in range(2):
                resumed = retry()
                self.assertEqual((resumed.status_code, resumed.data['id']), (200, source.pk))
        queue.assert_called_once_with(task_id=source.pk, **payload)
        self.assertFalse(self.call('pipeline.detail', data)[0].data['can_resume'])
        source.refresh_from_db()
        self.assertEqual(source.payload, {**payload, 'requires_ulr': True})
        self.assertEqual(ContentPipelineTask.objects.count(), 1)
        self.assertEqual(SecurityAuditLog.objects.filter(event_type='admin_action').count(), 1)

    def test_course_publication_smoke(self):
        CourseStudentStatus.objects.create(user=self.student, is_course_student=True)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Token ' + LoginSession.issue(self.student).key)
        module = CourseModule.objects.create(subject='金融学', name='发布冒烟模块')
        created = self.call('courses.save', {'title': '发布冒烟课程', 'module': module.pk, 'is_published': True,
            'request_id': str(uuid.uuid4())})[0]
        self.assertEqual(created.status_code, 200)
        course = Course.objects.get(pk=created.data['id'])
        self.assertFalse(course.is_published)
        publish = lambda value: self.call('courses.publish', {'id': course.pk,
            'is_published': value, 'request_id': str(uuid.uuid4())})[0]
        self.assertEqual(publish(True).status_code, 400)
        course.video_file = 'institutions/public/publication-smoke.mp4'
        course.save(update_fields=['video_file'])
        self.assertEqual(client.get(f'/api/courses/{course.pk}/').status_code, 404)
        self.assertEqual(client.get('/media/' + course.video_file.name).status_code, 403)
        transcript = VideoTranscript.objects.create(course=course, asr_status='completed', full_text='')
        TranscriptSegment.objects.create(transcript=transcript, start_time=0, end_time=60, text='   ', index=0)
        self.assertEqual(publish(True).status_code, 400)
        self.assertEqual(self.call('courses.list')[0].data['items'][0]['id'], course.pk)
        transcript.full_text = '折现率与现值。'
        transcript.save(update_fields=['full_text'])
        transcript.segments.update(text=transcript.full_text)
        from ai_assistant.services.tool_executor import PlannerToolExecutor
        executor = PlannerToolExecutor(self.student)
        self.assertEqual(executor._handle_search_courses({'query': '发布冒烟'})['courses'], [])
        self.assertEqual(executor._handle_search_asr({'query': '折现'})['segments'], [])
        self.assertEqual(publish(True).status_code, 200)
        self.assertEqual(executor._handle_search_asr({'query': '折现'})['segments'][0]['course_id'], course.pk)
        self.assertEqual(client.get(f'/api/courses/{course.pk}/').status_code, 200)
        with mock.patch('courses.services.task_dispatcher.dispatch_transcription') as dispatch:
            with self.captureOnCommitCallbacks(execute=True):
                result = self.call('courses.transcript.retranscribe', {'id': course.pk,
                    'request_id': str(uuid.uuid4())})[0]
            self.assertEqual(result.status_code, 200)
            dispatch.assert_called_once_with(course.pk, force=True)
        course.refresh_from_db()
        self.assertFalse(course.is_published)
        self.assertEqual(publish(True).status_code, 400)
        self.assertEqual(client.get(f'/api/courses/{course.pk}/').status_code, 404)

    def test_authentication_and_replay(self):
        self.assertEqual(self.client.post('/api/backoffice/operations/meta/', {}, format='json').status_code, 401)
        self.assertEqual(self.call('meta', headers={'HTTP_X_UNIMIND_SIGNATURE': 'forged'})[0].status_code, 401)
        response, headers = self.call('meta')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.call('meta', actor=1)[0].status_code, 200)
        self.assertEqual(self.client.post('/api/backoffice/operations/meta/', '{}', content_type='application/json', **headers).status_code, 401)

    def test_daily_active_users_smoke(self):
        today = timezone.localdate()
        for days, dau in [(0, 3), (1, 12), (30, 0), (31, 7)]:
            DailyPlatformStats.objects.create(date=today - timedelta(days=days), dau=dau)

        path = '/api/backoffice/operations/analytics.daily_active/'
        self.assertEqual(self.client.post(path, {}, format='json').status_code, 401)
        response, _ = self.call('analytics.daily_active')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'items': [
            {'date': str(today - timedelta(days=1)), 'dau': 12},
            {'date': str(today - timedelta(days=30)), 'dau': 0},
        ]})

    def test_bulk_assignment_rejects_cross_institution(self):
        module = CourseModule.objects.create(name='Existing module')
        other = Institution.objects.create(name='Other', slug='other')
        course = Course.objects.create(is_published=True, title='Existing course', institution=other)
        response, _ = self.call('courses.assign', {'module': module.pk, 'courses': [course.pk], 'request_id': str(uuid.uuid4())})
        self.assertEqual(response.status_code, 400)
        course.refresh_from_db()
        self.assertIsNone(course.module_id)

    def test_retired_grant_creation_is_rejected(self):
        product = LearningProduct.objects.create(name='Existing service', duration_days=30)
        payload = {'user': self.student.pk, 'product': product.pk, 'source': 'course', 'request_id': str(uuid.uuid4())}
        first = self.call('grants.create', payload)[0]
        second = self.call('grants.create', payload, actor=1)[0]
        self.assertEqual(first.status_code, 404)
        self.assertEqual(second.status_code, 404)
        self.assertEqual(LearningGrant.objects.count(), 0)

    def test_course_access_is_per_user_not_per_module_or_grant(self):
        CourseStudentStatus.objects.create(user=self.student, is_course_student=True)
        profile = UserAccessProfile.objects.create(user=self.student, blocked_permissions=['unrelated.permission'])
        student_client = APIClient()
        student_client.credentials(HTTP_AUTHORIZATION='Token ' + LoginSession.issue(self.student).key)
        with tempfile.TemporaryDirectory() as directory, override_settings(
            MEDIA_ROOT=directory, OSS_ACCESS_KEY_ID='',
            STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}},
        ):
            module = CourseModule.objects.create(subject='金融学', name='基础模块', is_public=False)
            course = Course.objects.create(is_published=True, title='Video', module=module, video_file=SimpleUploadedFile('lesson.mp4', b'local-fixture-video'))
            self.assertEqual(student_client.get(f'/api/courses/{course.pk}/').status_code, 200)
            media = '/media/' + course.video_file.name
            response = student_client.get(media, HTTP_RANGE='bytes=0-7')
            self.assertEqual(response.status_code, 206)
            response.close()
            areas = self.call('students.detail', {'id': self.student.pk})[0].data['enabled_features']
            denied = self.call('students.access.save', {'id': self.student.pk, 'enabled_features': [key for key in areas if key != 'course.video'], 'request_id': str(uuid.uuid4())})[0]
            self.assertEqual(denied.status_code, 200)
            self.assertEqual(student_client.get('/api/courses/').status_code, 403)
            self.assertEqual(student_client.get(f'/api/courses/{course.pk}/').status_code, 403)
            self.assertEqual(student_client.get(media).status_code, 403)
            features = student_client.get('/api/users/institution/me/features/').data['features']
            self.assertNotIn('course.video', features)
            self.assertIn('ai.assistant', features)
            profile.refresh_from_db()
            self.assertIn('unrelated.permission', profile.blocked_permissions)
            self.call('students.access.save', {'id': self.student.pk, 'enabled_features': areas, 'request_id': str(uuid.uuid4())})
            self.assertEqual(student_client.get(f'/api/courses/{course.pk}/').status_code, 200)
            self.assertEqual(LearningGrant.objects.count(), 0)

    def test_subject_classification_does_not_require_album_or_knowledge_point(self):
        payload = {'subject': '金融学', 'name': '基础', 'request_id': str(uuid.uuid4())}
        module = self.call('modules.save', payload)[0]
        self.assertEqual(module.status_code, 200)
        other = self.call('modules.save', {**payload, 'subject': '经济学', 'request_id': str(uuid.uuid4())})[0]
        self.assertEqual(other.status_code, 200)
        course = self.call('courses.save', {'title': 'New lesson', 'module': module.data['id'], 'request_id': str(uuid.uuid4())})[0]
        self.assertEqual(course.status_code, 200)
        self.assertEqual(course.data['subject_name'], '金融学')
        self.assertIsNone(course.data['album_obj'])
        self.assertIsNone(course.data['knowledge_point'])

    def test_question_management_validates_answers_scope_and_history(self):
        point = KnowledgePoint.objects.create(name='Preview point', level='kp', subject='Finance')
        other = Institution.objects.create(name='Other question owner', slug='question-owner')
        foreign = KnowledgePoint.objects.create(name='Other point', level='kp', institution=other)
        payload = {'text': 'Preview question', 'knowledge_point': point.pk, 'q_type': 'objective',
                   'options': ['First', 'Second'], 'correct_answer': 'C', 'request_id': str(uuid.uuid4())}
        self.assertEqual(self.call('questions.save', payload)[0].status_code, 400)
        payload['correct_answer'] = 'B'
        self.assertEqual(self.call('questions.save', {**payload, 'knowledge_point': foreign.pk})[0].status_code, 400)
        response = self.call('questions.save', payload)[0]
        self.assertEqual(response.status_code, 200, response.data)
        key = response.data['id']
        self.assertEqual(self.call('questions.detail', {'id': key}, actor=1)[0].data['correct_answer'], 'B')
        outsider = Question.objects.create(text='Other question', institution=other)
        response = self.call('questions.assign', {'questions': [key, outsider.pk], 'knowledge_point': point.pk, 'request_id': str(uuid.uuid4())})[0]
        self.assertEqual(response.status_code, 400)
        outsider.refresh_from_db()
        self.assertIsNone(outsider.knowledge_point_id)
        self.assertEqual(self.call('questions.list')[0].data['total'], 1)
        question = Question.objects.get(pk=key)
        Question.objects.filter(pk=key).update(subjective_type='')
        UserQuestionStatus.objects.create(user=self.student, question=question)
        self.assertEqual(self.call('questions.delete', {'id': key, 'request_id': str(uuid.uuid4())})[0].status_code, 400)
        self.assertTrue(Question.objects.filter(pk=key).exists())
        self.assertEqual(self.call('questions.save', {'id': key, 'q_type': 'subjective', 'subjective_type': 'short',
                         'grading_points': 'Preview criterion', 'request_id': str(uuid.uuid4())})[0].status_code, 400)
        self.assertEqual(self.call('questions.save', {'id': key, 'difficulty_level': 'hard', 'request_id': str(uuid.uuid4())})[0].data['difficulty'], 1400)
        self.assertEqual(self.call('questions.save', {'id': key, 'difficulty_level': 'normal', 'request_id': str(uuid.uuid4())})[0].data['difficulty'], 1200)

    def test_catalog_rejects_cycles_protects_references_and_invalidates_cache(self):
        root = KnowledgePoint.objects.create(name='Preview root', level='sub', subject='Finance')
        point = KnowledgePoint.objects.create(name='Preview point', level='kp', parent=root, subject='Finance')
        payload = {'id': root.pk, 'parent': point.pk, 'request_id': str(uuid.uuid4())}
        self.assertEqual(self.call('knowledge.save', payload)[0].status_code, 400)
        root.refresh_from_db()
        self.assertIsNone(root.parent_id)
        keys = ['knowledge_tree:ids:global', 'knowledge_tree:ids:global:subject:Finance', 'knowledge_tree:ids:global:subject:Economics']
        cache.set_many({key: [root.pk] for key in keys})
        with self.captureOnCommitCallbacks(execute=True):
            response = self.call('knowledge.save', {'id': root.pk, 'subject': 'Economics', 'request_id': str(uuid.uuid4())})[0]
        self.assertEqual(response.status_code, 200, response.data)
        point.refresh_from_db()
        self.assertEqual(point.subject, 'Economics')
        self.assertTrue(all(cache.get(key) is None for key in keys))
        self.assertEqual(self.call('knowledge.delete', {'id': root.pk, 'request_id': str(uuid.uuid4())})[0].status_code, 400)
        question = Question.objects.create(text='Referenced', knowledge_point=point)
        self.assertEqual(self.call('knowledge.delete', {'id': point.pk, 'request_id': str(uuid.uuid4())})[0].status_code, 400)
        question.delete()
        self.assertEqual(self.call('knowledge.delete', {'id': point.pk, 'request_id': str(uuid.uuid4())})[0].status_code, 200)

    def transcript_fixture(self, institution=None, asr_status='completed'):
        course = Course.objects.create(is_published=True, title='Transcript course', institution=institution, video_file='transcript-fixture.mp4')
        transcript = VideoTranscript.objects.create(
            course=course, full_text='原第一句\n原第二句', asr_status=asr_status,
            asr_provider='qwen_filetrans')
        segments = [
            TranscriptSegment.objects.create(transcript=transcript, start_time=0, end_time=1.5, text='原第一句', index=0),
            TranscriptSegment.objects.create(transcript=transcript, start_time=1.5, end_time=3, text='原第二句', index=1),
        ]
        return course, transcript, segments

    def test_transcript_get_returns_segments(self):
        course, transcript, segments = self.transcript_fixture()
        response = self.call('courses.transcript.get', {'id': course.pk})[0]
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'completed')
        self.assertEqual(response.data['provider'], 'qwen_filetrans')
        self.assertEqual([item['id'] for item in response.data['segments']], [item.pk for item in segments])
        self.assertEqual([item['text'] for item in response.data['segments']], ['原第一句', '原第二句'])
        self.assertEqual([item['index'] for item in response.data['segments']], [0, 1])
        self.assertEqual(response.data['revision'], 0)
        self.assertEqual(response.data['manual_edited_by_name'], '')
        missing = Course.objects.create(is_published=True, title='No transcript')
        response = self.call('courses.transcript.get', {'id': missing.pk})[0]
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'not_available')
        self.assertEqual(response.data['segments'], [])
        self.assertEqual(response.data['revision'], 0)

    def test_transcript_save_updates_full_text_manual_marker_and_audit(self):
        course, transcript, segments = self.transcript_fixture()
        request_id = str(uuid.uuid4())
        response = self.call('courses.transcript.save', {
            'id': course.pk, 'revision': 0, 'request_id': request_id,
            'segments': [{'id': segments[0].pk, 'text': '修订后的第一句'}],
        })[0]
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['updated'], 1)
        self.assertEqual(response.data['revision'], 1)
        transcript.refresh_from_db()
        segments[0].refresh_from_db()
        segments[1].refresh_from_db()
        self.assertEqual(segments[0].text, '修订后的第一句')
        self.assertEqual(segments[1].text, '原第二句')
        self.assertEqual(transcript.full_text, '修订后的第一句\n原第二句')
        self.assertTrue(transcript.is_manually_edited)
        self.assertEqual(transcript.manual_edited_by_id, self.admins[0].pk)
        self.assertIsNotNone(transcript.manual_edited_at)
        log = SecurityAuditLog.objects.get(request_id=request_id)
        detail = json.loads(log.detail)
        self.assertEqual(detail['operation'], 'courses.transcript.save')
        self.assertEqual(detail['target'], course.pk)
        self.assertEqual(detail['updated'], 1)
        self.assertNotIn('修订后的第一句', log.detail)
        detail_response = self.call('courses.transcript.get', {'id': course.pk})[0]
        self.assertEqual(detail_response.data['manual_edited_by_name'], 'operator0')
        self.assertEqual(detail_response.data['segments'][0]['text'], '修订后的第一句')

    def test_transcript_save_rejects_stale_revision_and_processing(self):
        course, transcript, segments = self.transcript_fixture()
        first = self.call('courses.transcript.save', {
            'id': course.pk, 'revision': 0, 'request_id': str(uuid.uuid4()),
            'segments': [{'id': segments[0].pk, 'text': '第一次修订'}],
        })[0]
        self.assertEqual(first.status_code, 200, first.data)
        stale = self.call('courses.transcript.save', {
            'id': course.pk, 'revision': 0, 'request_id': str(uuid.uuid4()),
            'segments': [{'id': segments[0].pk, 'text': '过期修订'}],
        })[0]
        self.assertEqual(stale.status_code, 400)
        self.assertIn('字幕已被其他人更新，请刷新后重试', str(stale.data))
        segments[0].refresh_from_db()
        self.assertEqual(segments[0].text, '第一次修订')
        VideoTranscript.objects.filter(pk=transcript.pk).update(asr_status='processing')
        busy = self.call('courses.transcript.save', {
            'id': course.pk, 'revision': 1, 'request_id': str(uuid.uuid4()),
            'segments': [{'id': segments[0].pk, 'text': '处理中修订'}],
        })[0]
        self.assertEqual(busy.status_code, 400)
        self.assertIn('字幕正在重新识别', str(busy.data))

    def test_transcript_rejects_cross_institution_course(self):
        other = Institution.objects.create(name='Other transcript owner', slug='transcript-owner')
        course, transcript, segments = self.transcript_fixture(institution=other)
        self.assertEqual(self.call('courses.transcript.get', {'id': course.pk})[0].status_code, 404)
        response = self.call('courses.transcript.save', {
            'id': course.pk, 'revision': 0, 'request_id': str(uuid.uuid4()),
            'segments': [{'id': segments[0].pk, 'text': '越权修订'}],
        })[0]
        self.assertEqual(response.status_code, 404)
        segments[0].refresh_from_db()
        self.assertEqual(segments[0].text, '原第一句')

    def test_student_cannot_call_transcript_operations(self):
        course, transcript, _ = self.transcript_fixture()
        student_client = APIClient()
        student_client.credentials(HTTP_AUTHORIZATION='Token ' + LoginSession.issue(self.student).key)
        for operation, payload in (
            ('courses.transcript.get', {'id': course.pk}),
            ('courses.transcript.save', {'id': course.pk, 'revision': 0, 'segments': [],
                                         'request_id': str(uuid.uuid4())}),
            ('courses.transcript.retranscribe', {'id': course.pk, 'request_id': str(uuid.uuid4())}),
            ('courses.outline.regenerate', {'id': course.pk, 'request_id': str(uuid.uuid4())}),
        ):
            response = student_client.post(f'/api/backoffice/operations/{operation}/', payload, format='json')
            self.assertEqual(response.status_code, 401)
        transcript.refresh_from_db()
        self.assertEqual(transcript.revision, 0)
        self.assertFalse(transcript.is_manually_edited)

    def test_transcript_dispatches_run_after_commit(self):
        course, transcript, _ = self.transcript_fixture()
        with mock.patch('courses.services.task_dispatcher.dispatch_transcription') as transcribe, \
                mock.patch('courses.services.task_dispatcher.dispatch_outline_generation') as outline:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.call('courses.transcript.retranscribe', {
                    'id': course.pk, 'request_id': str(uuid.uuid4())})[0]
            transcribe.assert_called_once_with(course.pk, force=True)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data, {'id': course.pk, 'status': 'pending'})
            with self.captureOnCommitCallbacks(execute=True):
                response = self.call('courses.outline.regenerate', {
                    'id': course.pk, 'request_id': str(uuid.uuid4())})[0]
            outline.assert_called_once_with(course.pk)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data, {'id': course.pk, 'status': 'processing'})
