import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
import pytest
from django.db import connection, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework.exceptions import ValidationError
from ai_assistant.models import AIChatMessage, Bot, Conversation, ConversationProject, ProjectLearning, ProjectLearningEvent
from ai_assistant.services.project_learning import change_learning, current_project, project_context, turn_project_context
from ai_assistant.services.dsh_service import build_context, execute_tool, memory_snapshot
from ai_assistant.services.learning_resources import find_resources, public_text
from ai_assistant.tasks_learning import send_project_learning_followups
from notifications.models import Notification
from users.models import AIUsageReservation, User, CourseStudentStatus


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
                   USE_MEM0=False, UNIMIND_CONTENT_INSTITUTION_ID='global')
class ProjectLearningSmoke(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='goal_learner', is_member=False)
        self.other = User.objects.create_user(username='other_goal_learner', is_member=False)
        self.bot = Bot.objects.create(is_xiaoyu=True, name='小宇', bot_type='planner')
        self.project = ConversationProject.objects.create(user=self.user, name='高中数学', instructions='学会函数概念')
        self.conversation = Conversation.objects.create(user=self.user, bot=self.bot, project=self.project, conversation_id=uuid.uuid4())
        self.message = AIChatMessage.objects.create(user=self.user, bot=self.bot, conversation_id=self.conversation.conversation_id,
            role='user', content='我认为每个输入应该对应唯一的输出。')
        self.state = ProjectLearning.objects.create(project=self.project, planning_enabled=True, last_conversation=self.conversation)
        self.context = {'message_id': self.message.pk, 'conversation_id': str(self.conversation.conversation_id), 'bot_id': self.bot.pk}
        self.plan = {'goal': '理解函数', 'deadline': None, 'weekly_minutes': 120, 'stages': [
            {'id': 'function', 'title': '函数概念', 'outcome': '解释输入与输出的关系', 'task': '解释一个具体例子', 'prerequisites': [], 'sources': []},
            {'id': 'graph', 'title': '函数图像', 'outcome': '从图像解释函数', 'task': '读一张图', 'prerequisites': ['function'], 'sources': []}]}
        self.client.force_authenticate(self.user)
        self.url = f'/api/ai/projects/{self.project.pk}/learning/'

    def make_plan(self):
        return change_learning(self.project, {'action': 'plan', 'revision': 0, 'plan': self.plan, 'next_action': '解释一个具体例子'}, message=self.message)

    def test_planning_and_reminders_are_separate_opt_ins(self):
        created = self.client.post('/api/ai/projects/', {'name': '自由对话'}, format='json')
        self.assertEqual(created.status_code, 201)
        url = f"/api/ai/projects/{created.data['id']}/learning/"
        initial = self.client.get(url).data
        self.assertFalse(initial['planning_enabled'])
        self.assertFalse(initial['reminders_enabled'])
        self.assertEqual(self.client.patch(url, {'action': 'planning', 'enabled': True, 'revision': 0}, format='json').status_code, 400)
        self.conversation.project_id = created.data['id']
        self.conversation.save(update_fields=['project_id'])
        context = build_context(self.user, self.message.content, chat_context=self.context)
        self.assertNotIn('plan_learning_project', [tool['function']['name'] for tool in context['available_tools']])
        self.assertIn('error', execute_tool(self.user, 'plan_learning_project', {'revision': 0, 'plan': self.plan,
            'next_action': '练习', 'reason': '检查', 'major_change': False}, memory_snapshot(self.user)['version'], chat_context=self.context))
        opted_in = self.client.post('/api/ai/projects/', {'name': '考试准备', 'planning_enabled': True}, format='json')
        preferences = self.client.get(f"/api/ai/projects/{opted_in.data['id']}/learning/").data
        self.assertTrue(preferences['planning_enabled'])
        self.assertFalse(preferences['reminders_enabled'])
        plan = self.make_plan()
        self.assertIsNone(plan['followup_at'])
        reminders = {'action': 'reminders', 'enabled': True, 'revision': plan['revision']}
        enabled = self.client.patch(self.url, reminders, format='json').data
        self.assertIsNotNone(enabled['followup_at'])
        disabled = self.client.patch(self.url, {**reminders, 'enabled': False, 'revision': enabled['revision']}, format='json').data
        self.assertEqual(disabled['status'], 'active')
        self.assertEqual(disabled['plan'], plan['plan'])
        self.assertIsNone(disabled['followup_at'])
        ProjectLearning.objects.filter(pk=self.state.pk).update(followup_at=timezone.now())
        self.assertEqual(send_project_learning_followups()['sent'], 0)

    def test_completed_goal_schedules_one_review_and_informs_the_next_project(self):
        CourseStudentStatus.objects.create(user=self.user, is_course_student=True)
        self.make_plan()
        self.client.patch(self.url, {'action': 'reminders', 'enabled': True, 'revision': 1}, format='json')
        review = timezone.now() + timedelta(days=3)
        completed = self.client.patch(self.url, {'action': 'complete', 'outcome': 'achieved', 'revision': 2, 'review_at': review.isoformat()}, format='json')
        self.assertEqual(completed.status_code, 200, completed.data)
        self.assertEqual(completed.data['status'], 'completed')
        self.assertEqual(completed.data['followup_at'], review)

        next_project = ConversationProject.objects.create(user=self.user, name='新的目标')
        ProjectLearning.objects.create(project=next_project, planning_enabled=True)
        next_chat = Conversation.objects.create(user=self.user, bot=self.bot, project=next_project, conversation_id=uuid.uuid4())
        context = project_context(self.user, next_chat.conversation_id)
        self.assertIn('recent_learning_outcomes', context)
        self.assertIn(self.plan['goal'], context)

        ProjectLearning.objects.filter(pk=self.state.pk).update(followup_at=timezone.now())
        self.assertEqual(send_project_learning_followups()['sent'], 1)
        self.assertEqual(send_project_learning_followups()['sent'], 0)
        self.state.refresh_from_db()
        self.assertEqual(self.state.status, 'completed')

    def test_personal_access_project_privacy_and_revision(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.make_plan()
        self.assertEqual(self.client.patch(self.url, {'action': 'pause', 'revision': 0}, format='json').status_code, 409)
        foreign = ConversationProject.objects.create(user=self.other, name='私人目标')
        self.assertEqual(self.client.get(f'/api/ai/projects/{foreign.pk}/learning/').status_code, 404)
        with self.assertRaises(Exception):
            current_project(self.other, self.context)
        self.assertEqual(self.client.patch(self.url, {'action': 'pause', 'revision': 1}, format='json').data['status'], 'paused')

    def test_real_dsh_tool_contract_records_bound_evidence_and_replay(self):
        context = build_context(self.user, '继续这个学习目标', chat_context=self.context)
        self.assertEqual(context['routing']['initial_group'], 'project')
        version = memory_snapshot(self.user)['version']
        result = execute_tool(self.user, 'plan_learning_project', {'revision': 0, 'plan': self.plan,
            'next_action': '解释一个具体例子', 'reason': '先从概念开始', 'major_change': False}, version, chat_context=self.context)
        self.assertNotIn('error', result)
        self.state.refresh_from_db()
        self.assertTrue(self.state.pending_plan)
        accepted = self.client.patch(self.url, {'action': 'accept', 'revision': self.state.revision}, format='json')
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.message = AIChatMessage.objects.create(user=self.user, bot=self.bot, conversation_id=self.conversation.conversation_id,
            role='user', content='每个输入都应该有唯一的输出。')
        self.context['message_id'] = self.message.pk
        arguments = {'revision': accepted.data['revision'], 'observation': '能说出单值对应关系，还需用新例子检验', 'feedback': '已经说清基本条件，下一步看新例子。',
            'assistance': 'independent', 'strategy': '让用户先解释再给变式', 'next_action': '判断另一个关系是否构成函数'}
        result = execute_tool(self.user, 'record_learning_progress', arguments, version, chat_context=self.context)
        self.assertNotIn('error', result)
        again = execute_tool(self.user, 'record_learning_progress', arguments, version, chat_context=self.context)
        self.assertEqual(result['revision'], again['revision'])
        event = ProjectLearningEvent.objects.get(project=self.project, kind='progress')
        self.assertEqual(event.message_id, self.message.pk)
        self.assertEqual(result['events'][0]['source']['text'], self.message.content)

    def test_major_change_needs_actual_user_acceptance(self):
        self.make_plan()
        revised = {**self.plan, 'goal': '系统学习高中数学', 'weekly_minutes': 300}
        result = change_learning(self.project, {'action': 'plan', 'revision': 1, 'plan': revised, 'reason': '扩大目标'}, message=self.message)
        self.assertEqual(result['plan']['goal'], self.plan['goal'])
        self.assertTrue(result['pending_plan'])
        accepted = self.client.patch(self.url, {'action': 'accept', 'revision': 2}, format='json')
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.data['plan']['goal'], revised['goal'])

    def test_followup_without_frontend_is_idempotent_and_pause_cancels(self):
        self.make_plan()
        ProjectLearning.objects.filter(pk=self.state.pk).update(reminders_enabled=True, followup_at=timezone.now() - timedelta(seconds=1), followup_text='上次的函数条件已经说清楚，今天换个例子试试。')
        self.assertEqual(send_project_learning_followups()['sent'], 1)
        self.assertEqual(send_project_learning_followups()['sent'], 0)
        notification = Notification.objects.get(recipient=self.user)
        self.assertIn(f'project={self.project.pk}', notification.link)
        self.assertTrue(AIChatMessage.objects.filter(metadata__learning_followup__project_id=self.project.pk).exists())
        state = self.client.get(self.url).data
        self.client.patch(self.url, {'action': 'pause', 'revision': state['revision']}, format='json')
        self.assertIsNone(ProjectLearning.objects.get(pk=self.state.pk).followup_at)
        self.assertEqual(send_project_learning_followups()['sent'], 0)

    @override_settings(UNIMIND_LEARNING_RUNTIME='ulr')
    def test_switch_requires_successful_reply_for_old_model_plan_and_reminder(self):
        CourseStudentStatus.objects.create(user=self.user, is_course_student=True)
        self.make_plan()
        request_id = uuid.uuid4()
        self.message.metadata = {'runtime_request_id': str(request_id)}
        self.message.save(update_fields=['metadata'])
        receipt = AIUsageReservation.objects.create(user=self.user, request_id=request_id, attempt_id=uuid.uuid4(),
            week=timezone.now().date(), status='released', response={'done': True, 'is_error': True})
        with override_settings(UNIMIND_LEARNING_RUNTIME='legacy', UNIMIND_ULR_PROTOTYPE=False):
            proposed = change_learning(self.project, {'action': 'plan', 'revision': 1,
                'plan': {**self.plan, 'goal': '旧模型提出的新目标'}, 'require_confirmation': True},
                model=True, message=self.message)
        self.assertTrue(proposed['pending_plan'])
        self.assertFalse(self.client.get(self.url).data['pending_plan'])
        response = self.client.patch(self.url, {'action': 'accept', 'revision': 2}, format='json')
        self.assertEqual(response.status_code, 409)
        receipt.response = {}
        receipt.save(update_fields=['response'])
        ProjectLearning.objects.filter(pk=self.state.pk).update(reminders_enabled=True)
        change_learning(self.project, {'action': 'schedule', 'revision': 2, 'followup_text': '失败答复留下的提醒'},
                        model=True, message=self.message)
        ProjectLearning.objects.filter(pk=self.state.pk).update(followup_at=timezone.now())
        self.assertEqual(send_project_learning_followups()['sent'], 0)
        self.assertFalse(Notification.objects.filter(recipient=self.user).exists())

        for response in ({'engine': 'dsh', 'deleted': True}, {'engine': 'dsh', 'done': True, 'message_id': 0}, None):
            if response is None:
                receipt.delete()
            else:
                receipt.status, receipt.response = 'succeeded', response
                receipt.save(update_fields=['status', 'response'])
            ProjectLearning.objects.filter(pk=self.state.pk).update(followup_at=timezone.now(), followup_text='待核对的旧提醒')
            self.assertEqual(send_project_learning_followups()['sent'], 0)
            self.assertFalse(Notification.objects.filter(recipient=self.user).exists())
            self.assertFalse(self.project.learning_events.filter(kind='followup').exists())
            self.state.refresh_from_db()
            self.assertIsNone(self.state.followup_at)

    @override_settings(UNIMIND_LEARNING_RUNTIME='ulr')
    def test_switch_hides_a_pending_legacy_proposal_until_its_reply_succeeds(self):
        self.make_plan()
        request_id = uuid.uuid4()
        self.message.metadata = {'runtime_request_id': str(request_id)}
        self.message.save(update_fields=['metadata'])
        receipt = AIUsageReservation.objects.create(user=self.user, request_id=request_id, attempt_id=uuid.uuid4(),
            week=timezone.now().date(), status='pending')
        goal = '旧模型正在准备的新目标'
        with override_settings(UNIMIND_LEARNING_RUNTIME='legacy', UNIMIND_ULR_PROTOTYPE=False):
            proposed = change_learning(self.project, {'action': 'plan', 'revision': 1,
                'plan': {**self.plan, 'goal': goal}, 'require_confirmation': True}, model=True, message=self.message)
        event_id = proposed['events'][0]['id']
        current = self.client.get(self.url).data
        self.assertEqual(current['plan']['goal'], self.plan['goal'])
        self.assertEqual(current['pending_plan'], {})
        self.assertNotIn(event_id, [event['id'] for event in current['events']])
        for action in ('accept', 'reject'):
            self.assertEqual(self.client.patch(self.url, {'action': action, 'revision': 2}, format='json').status_code, 409)
        receipt.status, receipt.response = 'succeeded', {'engine': 'ulr', 'metadata': {
            'ulr_plan': {'pending_plan': True, 'event_id': event_id + 1}}}
        receipt.save(update_fields=['status', 'response'])
        self.assertEqual(self.client.get(self.url).data['pending_plan'], {})
        receipt.status, receipt.response = 'succeeded', {'engine': 'dsh', 'done': True}
        receipt.save(update_fields=['status', 'response'])
        current = self.client.get(self.url).data
        self.assertEqual(current['pending_plan']['plan']['goal'], goal)
        self.assertIn(event_id, [event['id'] for event in current['events']])
        accepted = self.client.patch(self.url, {'action': 'accept', 'revision': 2}, format='json')
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.assertEqual(accepted.data['plan']['goal'], goal)

    def test_sources_must_be_read_and_private_hosts_are_blocked(self):
        bad = {**self.plan, 'stages': [{**self.plan['stages'][0], 'sources': ['invented']}]}
        with self.assertRaises(ValidationError):
            change_learning(self.project, {'action': 'plan', 'revision': 0, 'plan': bad}, message=self.message)
        with patch('ai_assistant.services.learning_resources.public_text', return_value=('https://example.org/lesson', '<html><title>函数教材</title><p>函数表示对应关系。</p></html>')):
            resource = find_resources(self.project, {'url': 'https://example.org/lesson'})['resource']
        self.assertIn('对应关系', resource['excerpt'])
        with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 443))]):
            with self.assertRaises(ValidationError):
                public_text('https://localhost/private')

    def test_user_reply_invalidates_old_followup_and_project_course_history_remains_visible(self):
        self.make_plan()
        self.message.metadata = {'course_context': {'course_id': 999}}
        self.message.save()
        from ai_assistant.views_projects import save_new_conversation_project
        from types import SimpleNamespace
        save_new_conversation_project(SimpleNamespace(user=self.user, data={'project_id': self.project.pk}), self.bot, self.conversation.conversation_id)
        self.assertIsNone(ProjectLearning.objects.get(pk=self.state.pk).followup_at)
        history = self.client.get('/api/ai/history/', {'bot_id': self.bot.pk})
        self.assertEqual(history.status_code, 200)
        self.assertIn(self.message.pk, [row['id'] for row in history.data])
        self.project.delete()
        self.assertEqual(send_project_learning_followups()['sent'], 0)

    def test_turn_snapshot_stays_stable_after_own_tools_and_rejects_project_move(self):
        from ai_assistant.services.dsh_xiaoyu import task_context
        from rest_framework.exceptions import PermissionDenied
        first = build_context(self.user, self.message.content, chat_context=self.context)
        first['system_prompt'] += task_context(self.user, self.context, self.message.content)
        self.make_plan()
        second = build_context(self.user, self.message.content, chat_context=self.context)
        second['system_prompt'] += task_context(self.user, self.context, self.message.content)
        self.assertEqual(first['student'], second['student'])
        self.assertEqual(first['system_prompt'], second['system_prompt'])
        self.assertEqual(first['permissions_version'], second['permissions_version'])
        new_project = ConversationProject.objects.create(user=self.user, name='另一个目标')
        self.conversation.project = new_project
        self.conversation.save(update_fields=['project'])
        with self.assertRaises(PermissionDenied):
            current_project(self.user, self.context)
        with self.assertRaises(PermissionDenied):
            turn_project_context(self.user, self.context)

    def test_ulr_snapshot_includes_recorded_stage_state_and_guidance(self):
        CourseStudentStatus.objects.create(user=self.user, is_course_student=True)
        self.make_plan()
        self.state.refresh_from_db()
        self.state.current_stage = 'graph'
        self.state.feedback = '横轴变量的标注需要修正。'
        self.state.next_action = '重新标注横轴并读取两点。'
        self.state.save(update_fields=['current_stage', 'feedback', 'next_action'])
        self.project.learning_events.create(kind='progress', content={
            'stage': 'function', 'outcome': 'completed', 'completed': True,
        })
        self.project.learning_events.create(kind='progress', content={
            'stage': 'graph', 'outcome': 'completed', 'completed': True, 'mainline': False,
        })
        self.project.learning_events.create(kind='probe', content={'rubric': 'PRIVATE_RUBRIC'})

        context = build_context(self.user, self.message.content, chat_context=self.context, ulr=True)
        snapshot = context['turn_context']['learning_snapshot']
        self.assertEqual(snapshot['status'], 'active')
        self.assertEqual(snapshot['goal'], self.plan['goal'])
        self.assertEqual(snapshot['active_stage_id'], 'graph')
        self.assertEqual(snapshot['revision'], self.state.revision)
        self.assertEqual(snapshot['weekly_minutes'], 120)
        self.assertEqual(snapshot['stage_task'], '读一张图')
        self.assertEqual(snapshot['stages'], [
            {key: stage[key] for key in ('id', 'title', 'outcome', 'prerequisites')} for stage in self.plan['stages']
        ])
        self.assertEqual(snapshot['stage_progress'], [{'stage': 'function', 'outcome': 'completed', 'completed': True}])
        self.assertEqual(snapshot['feedback'], self.state.feedback)
        self.assertEqual(snapshot['next_action'], self.state.next_action)
        self.assertNotIn('PRIVATE_RUBRIC', str(snapshot))

    def test_context_does_not_repeat_historical_plans(self):
        from ai_assistant.services.project_learning import project_context
        self.make_plan()
        ProjectLearningEvent.objects.create(project=self.project, kind='plan', content={'previous_plan': {'goal': 'HISTORICAL_ONLY' * 2000}})
        context = project_context(self.user, self.conversation.conversation_id)
        self.assertNotIn('HISTORICAL_ONLY', context)
        self.assertLess(len(context.encode()), 10000)

    def test_project_course_turn_can_switch_visible_course_and_return(self):
        from types import SimpleNamespace
        from courses.models import Course, CourseModule, VideoTranscript, TranscriptSegment
        from ai_assistant.services.course_context import prepare_course_context
        from rest_framework.exceptions import NotFound
        module = CourseModule.objects.create(name='公开数学', is_public=True)
        public = Course.objects.create(title='函数课程', module=module, is_published=True)
        private = Course.objects.create(title='未授权课程', is_published=True)
        transcript = VideoTranscript.objects.create(course=public, asr_status='completed')
        TranscriptSegment.objects.create(transcript=transcript, index=0, start_time=0, end_time=60, text='函数的条件')
        request = SimpleNamespace(user=self.user, query_params={}, data={'course_context': {'course_id': public.pk, 'video_seconds': 20}})
        result = prepare_course_context(request, self.bot, self.conversation.conversation_id)
        self.assertEqual(result['video_seconds'], 20)
        self.message.metadata = {'course_context': result}
        self.message.save(update_fields=['metadata'])
        request.data = {}
        self.assertIsNone(prepare_course_context(request, self.bot, self.conversation.conversation_id))
        request.data = {'course_context': {'course_id': private.pk, 'video_seconds': 20}}
        with self.assertRaises(NotFound):
            prepare_course_context(request, self.bot, self.conversation.conversation_id)

    def test_followup_read_response_and_timed_resume_are_separate(self):
        from types import SimpleNamespace
        from ai_assistant.views_projects import save_new_conversation_project
        self.make_plan()
        ProjectLearning.objects.filter(pk=self.state.pk).update(reminders_enabled=True, followup_at=timezone.now() - timedelta(seconds=1))
        send_project_learning_followups()
        delivered = self.client.get(self.url).data['events'][0]
        self.assertEqual(delivered['delivery'], {'saved': True, 'read': False, 'responded': False})
        notification = Notification.objects.get(pk=delivered['content']['notification_id'])
        notification.is_read = True
        notification.save(update_fields=['is_read'])
        reply = AIChatMessage.objects.create(user=self.user, bot=self.bot, conversation_id=self.conversation.conversation_id, role='user', content='我还需要一个提示。')
        turn_project_context(self.user, {**self.context, 'message_id': reply.pk})
        self.assertTrue(self.client.get(self.url).data['events'][0]['delivery']['responded'])
        revision = self.client.get(self.url).data['revision']
        future = (timezone.now() + timedelta(days=7)).isoformat()
        change_learning(self.project, {'action': 'pause', 'revision': revision, 'resume_at': future})
        save_new_conversation_project(SimpleNamespace(user=self.user, data={'project_id': self.project.pk}), self.bot, self.conversation.conversation_id)
        self.assertIsNotNone(ProjectLearning.objects.get(pk=self.state.pk).followup_at)

    def test_new_project_turn_and_manual_pause_reject_late_model_writes(self):
        from types import SimpleNamespace
        from ai_assistant.views_projects import save_new_conversation_project
        from ai_assistant.services.project_learning import LearningConflict
        self.make_plan()
        save_new_conversation_project(SimpleNamespace(user=self.user, data={'project_id': self.project.pk}), self.bot, self.conversation.conversation_id)
        with self.assertRaises(LearningConflict):
            change_learning(self.project, {'action': 'plan', 'revision': 1, 'plan': self.plan}, message=self.message, model=True)
        newer = AIChatMessage.objects.create(user=self.user, bot=self.bot, conversation_id=self.conversation.conversation_id, role='user', content='先暂停。')
        change_learning(self.project, {'action': 'pause', 'revision': 1})
        with self.assertRaises(LearningConflict):
            change_learning(self.project, {'action': 'plan', 'revision': 2, 'plan': self.plan}, message=newer, model=True)
        self.assertEqual(ProjectLearning.objects.get(pk=self.state.pk).status, 'paused')


@pytest.mark.django_db(transaction=True)
def test_followup_yields_to_concurrent_project_turn(auth_client, user, settings):
    if connection.vendor != 'postgresql':
        pytest.skip('Requires PostgreSQL row locks.')
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇', 'bot_type': 'planner'})
    project = ConversationProject.objects.create(user=user, name='合成并发提醒')
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid.uuid4())
    state = ProjectLearning.objects.create(project=project, last_conversation=conversation, status='active',
        planning_enabled=True, reminders_enabled=True, followup_at=timezone.now(), followup_text='复习折现率。',
        current_stage='discount', next_action='复习折现率。', plan={'goal': '复习折现率', 'stages': [
            {'id': 'discount', 'title': '折现率', 'task': '复习折现率。', 'outcome': '解释折现率'}]})
    ready = Event()
    worker_pid = None

    def deliver():
        nonlocal worker_pid
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_backend_pid()')
                worker_pid, = cursor.fetchone()
            ready.set()
            return send_project_learning_followups()
        finally:
            connection.close()

    url = f'/api/ai/projects/{project.pk}/learning/'
    with ThreadPoolExecutor(max_workers=1) as worker:
        with transaction.atomic(), connection.cursor() as cursor:
            # XiaoYu holds the conversation row before it writes a project change.
            Conversation.objects.select_for_update().get(pk=conversation.pk)
            delivery = worker.submit(deliver)
            assert ready.wait(timeout=10)
            deadline = monotonic() + 5
            while not delivery.done() and monotonic() < deadline:
                cursor.execute('SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))', [worker_pid])
                if cursor.fetchone()[0]:
                    break
                sleep(0.02)
            else:
                pytest.fail('The reminder worker did not wait for the conversation.')
            paused = auth_client.patch(url, {'action': 'pause', 'revision': state.revision}, format='json')
            assert paused.status_code == 200, paused.data
        assert delivery.result(timeout=10) == {'sent': 0}

    state.refresh_from_db()
    assert state.status == 'paused' and state.followup_at is None
    assert not Notification.objects.filter(recipient=user, ntype='learning_followup').exists()
    assert not project.learning_events.filter(kind='followup').exists()
    assert not AIChatMessage.objects.filter(conversation_id=conversation.conversation_id).exists()
    resumed = auth_client.patch(url, {'action': 'resume', 'revision': state.revision}, format='json')
    assert resumed.status_code == 200, resumed.data
    ProjectLearning.objects.filter(pk=state.pk).update(followup_at=timezone.now())
    assert send_project_learning_followups() == {'sent': 1}
    assert send_project_learning_followups() == {'sent': 0}
    assert Notification.objects.filter(recipient=user, ntype='learning_followup').count() == 1
    assert project.learning_events.filter(kind='followup').count() == 1
    assert AIChatMessage.objects.filter(conversation_id=conversation.conversation_id, role='assistant').count() == 1
