"""Exercise local-instance routing in an independent Django task process."""

import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
import requests


INSTANCE_TOKEN = 'synthetic_local_codex_instance_token'
PLATFORM_TOKEN = 'synthetic_platform_credential_never_used'
ANSWER = '本机 Codex 完成教研对话。'


def run_task_process(jobs):
    import django
    django.setup()

    from ai_engine.config import effective_llm_config, user_llm_override
    from backoffice.tasks import run_teaching_task
    from courses.models import CourseOutline
    from courses.tasks import generate_outline_task
    from quizzes.models import ContentPipelineTask, ExamQuestionResult
    from quizzes.tasks import run_exam_grading_task
    from users.models_workspace import WorkspaceCourse
    from users.workspaces.tasks import process_course

    assert user_llm_override.get() is None
    assert effective_llm_config()['mode'] == 'local_codex'
    calls = []
    submissions = {
        'submit_grading_result': {'score': 8, 'feedback': '说明时点。', 'analysis': '统一现金流计价时点。',
                                  'memorix_rating': 3},
        'submit_outline': [{'title': '折现', 'timestamp_seconds': 0, 'description': '现金流现值'}],
        'submit_course_knowledge': [{'name': '现值', 'children': ['贴现'], 'source_segment_ids': [jobs['segment']]}],
    }

    def fake_provider(config, **request):
        assert request['headers']['Authorization'] == f'Bearer {INSTANCE_TOKEN}'
        assert config['base_url'] == os.environ['UNIMIND_LOCAL_CODEX_INSTANCE_URL']
        assert config['credential_source'] == 'local_codex'
        body = request['json']
        assert body['model'] == 'codex'
        if len(body.get('tools') or []) == 1 and body['tools'][0]['function']['name'] in submissions:
            function = body['tools'][0]['function']
            name = function['name']
            result = submissions[name]
            arguments = {function['parameters']['required'][0]: result} if isinstance(result, list) else result
            message = {'content': '', 'tool_calls': [{
                'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
            }]}
            finish = 'tool_calls'
        else:
            name = 'teaching.chat'
            message, finish = {'role': 'assistant', 'content': ANSWER}, 'stop'
        calls.append(name)
        response = requests.Response()
        response.status_code = 200
        response.headers['Content-Type'] = 'application/json'
        response._content_consumed = True
        response._content = json.dumps({'choices': [{'finish_reason': finish, 'message': message}]}).encode()
        return response

    def fake_execution(config, *, headers, json, attempt):
        return fake_provider(config, headers=headers, json=json).json()

    with (
        patch('ai_engine.service.post_external_completion', side_effect=fake_provider),
        patch('ai_engine.service.run_codex_execution', side_effect=fake_execution),
        patch('ai_engine.service._session.post', side_effect=AssertionError('Unexpected platform model request')) as platform,
    ):
        run_exam_grading_task.apply(args=(jobs['learner'], jobs['exam']), throw=True)
        generate_outline_task.apply(args=(jobs['course'],), throw=True)
        process_course.apply(args=(jobs['workspace_course'],), throw=True)
        run_teaching_task.apply(args=(jobs['teaching'],), throw=True)
        platform.assert_not_called()

    assert ExamQuestionResult.objects.get(exam_id=jobs['exam'], status='graded').score == 8
    assert CourseOutline.objects.get(course_id=jobs['course'], status='completed').items.get().title == '折现'
    assert WorkspaceCourse.objects.get(pk=jobs['workspace_course'], processing_status='completed').knowledge
    assert ContentPipelineTask.objects.get(pk=jobs['teaching'], status='completed').result['content'] == ANSWER
    assert calls == ['submit_grading_result', 'submit_outline', 'submit_course_knowledge', 'teaching.chat']
    print('instance Codex task process verified')


@pytest.mark.django_db(transaction=True)
def test_celery_process_uses_instance_codex_for_quiz_course_and_teaching_jobs(
    auth_client, user, admin_user, settings, tmp_path,
):
    from django.db import connection, transaction
    from django.utils import timezone
    from rest_framework.test import APIClient

    from ai_assistant.models import Bot
    from ai_assistant.tests.test_ulr_process_smoke import child_database_environment
    from backoffice import teaching, transcripts
    from courses.models import Course, TranscriptSegment, VideoTranscript
    from quizzes.models import KnowledgePoint, Question
    from users.models import CourseStudentStatus, Institution, User
    from users.models_workspace import Workspace, WorkspaceCourse, WorkspaceMembership

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    operator = User.objects.create_superuser(username='instance-other-operator')
    settings.UNIMIND_DIRECTUS_ADMIN_MAP = {str(uuid4()): admin_user.pk, str(uuid4()): operator.pk}
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    point = KnowledgePoint.objects.create(name='现金流时点', subject='金融', level='kp')
    question = Question.objects.create(
        knowledge_point=point, q_type='subjective', subjective_type='short',
        text='怎样比较现金流？', correct_answer='统一现金流计价时点。',
    )
    with patch('quizzes.tasks.run_exam_grading_task.delay') as queue_exam:
        exam = auth_client.post('/api/quizzes/submit-exam/', {
            'answers': [{'question_id': question.pk, 'answer': '先统一计价时点。'}],
        }, format='json')
    assert exam.status_code == 202, exam.data
    queue_exam.assert_called_once_with(user.pk, exam.data['exam_id'], None)

    def course_with_transcript(title, **fields):
        course = Course.objects.create(title=title, **fields)
        transcript = VideoTranscript.objects.create(course=course, asr_status='completed', full_text='现金流的现值。')
        segment = TranscriptSegment.objects.create(transcript=transcript, index=0, text=transcript.full_text,
                                                   start_time=0, end_time=10)
        return course, segment

    course, _ = course_with_transcript('平台课程', is_published=True)
    with patch('courses.services.task_dispatcher.dispatch_outline_generation') as queue_outline, transaction.atomic():
        outline = transcripts.regenerate_outline(SimpleNamespace(user=admin_user), {'id': course.pk})
    assert outline == {'id': course.pk, 'status': 'processing'}
    queue_outline.assert_called_once_with(course.pk)

    institution = Institution.objects.create(name='合成校区', slug='instance-workspace')
    workspace = Workspace.objects.create(institution=institution, service_ends_on=timezone.localdate() + timedelta(days=1),
                                         max_students=3)
    linked_course, segment = course_with_transcript('机构课程', institution=institution)
    link = WorkspaceCourse.objects.create(workspace=workspace, course=linked_course, processing_status='failed')
    workspace_admin = User.objects.create_user(username='instance-workspace-admin')
    WorkspaceMembership.objects.create(user=workspace_admin, workspace=workspace, role='admin')
    workspace_client = APIClient()
    workspace_client.force_authenticate(workspace_admin)
    workspace_path = f'/api/users/workspace/courses/{linked_course.pk}/'
    with patch('users.workspaces.tasks.process_course.delay') as queue_workspace:
        assert auth_client.patch(workspace_path, {'retry': True}, format='json').status_code == 403
        retried = workspace_client.patch(workspace_path, {'retry': True}, format='json')
    assert retried.status_code == 200, retried.data
    queue_workspace.assert_called_once_with(link.pk)

    Bot.objects.create(name='教研助手', bot_type='exam_generator')
    with patch('backoffice.tasks.run_teaching_task.delay') as queue_teaching, transaction.atomic():
        job = teaching.chat(SimpleNamespace(user=admin_user), {
            'message': '请说明你能提供的教学帮助。', 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
        })
    queue_teaching.assert_called_once_with(job['id'])

    database = child_database_environment(connection, tmp_path / 'instance-workers.sqlite3')
    environment = {
        **os.environ, **database,
        'DJANGO_SETTINGS_MODULE': 'school_system.settings',
        'DJANGO_ENV': 'development',
        'DEBUG': 'true',
        'ACCOUNT_DEV_LOCAL_CACHE': 'true',
        'PYTHONPATH': str(settings.BASE_DIR),
        'UNIMIND_LEARNING_RUNTIME': 'ulr',
        'UNIMIND_CONTENT_INSTITUTION_ID': 'global',
        'UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED': 'true',
        'UNIMIND_LOCAL_CODEX_INSTANCE_URL': 'http://127.0.0.1:49161/v1/chat/completions',
        'UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN': INSTANCE_TOKEN,
        'UNIMIND_DIRECTUS_ADMIN_MAP': json.dumps(settings.UNIMIND_DIRECTUS_ADMIN_MAP),
        'LLM_API_KEY': PLATFORM_TOKEN,
        'CELERY_BROKER_URL': 'memory://',
        'CELERY_RESULT_BACKEND': 'cache+memory://',
        'MISCONCEPTION_DIAGNOSIS_ASYNC_ENABLED': 'false',
    }
    jobs = {'learner': user.pk, 'exam': exam.data['exam_id'], 'course': course.pk, 'workspace_course': link.pk,
            'segment': segment.pk, 'teaching': job['id']}
    process = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), json.dumps(jobs)],
        cwd=settings.BASE_DIR, env=environment, capture_output=True, text=True, timeout=25,
    )
    assert INSTANCE_TOKEN not in process.stdout + process.stderr
    assert PLATFORM_TOKEN not in process.stdout + process.stderr
    assert process.returncode == 0, process.stderr
    assert 'instance Codex task process verified' in process.stdout


if __name__ == '__main__':
    run_task_process(json.loads(sys.argv[1]))
