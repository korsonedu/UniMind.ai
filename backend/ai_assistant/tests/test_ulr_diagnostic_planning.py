"""Exercise learning-path requests sent by the project workspace after a diagnostic."""
import json
from unittest.mock import patch
from uuid import uuid4

from asgiref.sync import async_to_sync
import pytest

from ai_assistant.models import AIChatMessage, Bot, Conversation, ConversationProject, ProjectLearning
from ai_assistant.services.facts.learning_tasks import create_task
from quizzes.ai_workflow import run_exam_grading
from quizzes.models import QuizExam
from users.models import CourseStudentStatus, WeeklyAIQuotaConfig


pytestmark = pytest.mark.django_db(transaction=True)
PLAN_REQUEST = '根据我的摸底结果制定学习路径吧'
DIAGNOSTIC_ANSWER = '商业银行发放贷款时同时增加借款人的存款。'
DIAGNOSTIC_FEEDBACK = '准确指出发放贷款时资产和存款负债同时增加。'


@pytest.fixture
def submitted_diagnostic(auth_client, user, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='货币供给')
    state = ProjectLearning.objects.create(project=project, planning_enabled=True, status='preparing')
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4(), title='货币供给')
    task = create_task(project, {
        'stage_id': '', 'purpose': 'diagnostic', 'title': '货币供给起点小测', 'instructions': '独立解释贷款如何影响存款。',
        'definition': {'prompt': '商业银行发放贷款时，货币供给如何变化？', 'response_type': 'explanation',
                       'criteria': ['说明新增贷款和存款的关系'], 'reference_answer': '贷款增加银行资产和借款人存款。'},
    })
    with patch('quizzes.views_exam.dispatch_exam_grading'):
        response = auth_client.post('/api/quizzes/submit-exam/', {
            'learning_task_id': str(task.pk), 'submission_id': str(task.pk), 'assistance': 'independent',
            'answers': [{'question_id': 0, 'answer': DIAGNOSTIC_ANSWER}],
        }, format='json')
    assert response.status_code == 202, response.data
    task.refresh_from_db()
    assert task.exam_id == response.data['exam_id']
    return state, conversation, task


def grade_diagnostic(user, task):
    with patch('quizzes.ai_workflow.AIService.grade_question', return_value={
        'score': 10, 'feedback': DIAGNOSTIC_FEEDBACK,
    }):
        run_exam_grading(user.pk, task.exam_id)
    task.refresh_from_db()
    assert task.exam.status == 'completed'


def send(auth_client, conversation, message, *, task=None):
    body = {'bot_id': conversation.bot_id, 'conversation_id': str(conversation.conversation_id),
            'request_id': str(uuid4()), 'message': message}
    if task:
        body['learning_activity'] = {'task_id': str(task.pk)}
    response = auth_client.post('/api/ai/chat/stream/', body, format='json')
    assert response.status_code == 200

    async def consume():
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    return async_to_sync(consume)()[-1]


def tool_call(name, arguments):
    return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
        'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
    }]}}]}


@pytest.mark.parametrize('review_changed', [False, True], ids=['saved_review', 'changed_review'])
def test_ulr_plans_from_a_graded_diagnostic(auth_client, user, submitted_diagnostic, review_changed):
    state, conversation, task = submitted_diagnostic
    grade_diagnostic(user, task)
    plan = {'goal': '解释货币供给', 'deadline': None, 'weekly_minutes': 20, 'stages': [{
        'id': 'money-creation', 'title': '贷款与存款创造', 'outcome': '能画出贷款发放前后的银行资产负债表',
        'task': '用一笔贷款演示存款创造，再检查还款的效果', 'prerequisites': [], 'sources': [],
    }]}

    def model(messages, **kwargs):
        question_index = next(index for index in range(len(messages) - 1, 0, -1)
                              if messages[index]['role'] == 'user')
        reference = messages[question_index - 1]
        assert reference['role'] == 'user'
        prompt = reference['content']
        assert '【项目目标学习】' in prompt
        assert kwargs.get('reasoning_effort') != 'none'
        assert '单独调用 plan_learning_project 准备计划' in prompt
        assert '当前项目的学习状态' not in messages[0]['content']
        context = json.loads(prompt[prompt.index('\n{') + 1:])
        pointer = context['learning_snapshot']
        assert pointer == {'project_id': state.project_id, 'title': '货币供给', 'active_stage_id': None,
                           'active_task_id': str(task.pk), 'pending_plan': messages[question_index]['content'] != PLAN_REQUEST,
                           'reminders_enabled': False, 'followup_at': None,
                           'status': 'preparing', 'goal': None, 'stages': [], 'stage_progress': [],
                           'feedback': state.feedback, 'next_action': state.next_action}
        names = {tool['function']['name'] for tool in kwargs['tools'] or []}
        if messages[question_index]['content'] != PLAN_REQUEST:
            assert {'read_learning_project', 'plan_learning_project', 'find_learning_tools'} <= names
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '按 20 分钟安排。'}}]}

        assert context['viewed_activity'] == {'kind': 'task', 'task_id': str(task.pk)}
        review = context['review']
        assert (review['status'], review['task_id'], review['assistance']) == ('completed', str(task.pk), 'independent')
        result, = review['results']
        assert (result['score'], result['max_score'], result['label_source']) == (10, 10, 'model_rubric_grade')
        assert result['answer_excerpt'] == DIAGNOSTIC_ANSWER and result['feedback_excerpt'] == DIAGNOSTIC_FEEDBACK

        receipts = [json.loads(row['content']) for row in messages if row['role'] == 'tool']
        if not receipts:
            assert {'read_learning_project', 'plan_learning_project', 'manage_learning_tasks', 'find_learning_tools'} <= names
            return tool_call('read_learning_project', {})
        if len(receipts) == 1:
            assert 'plan_learning_project' in names
            project = receipts[0]
            assert project['planning_enabled'] and project['status'] == 'preparing'
            activity = project['viewed_activity']
            assert activity['task']['id'] == str(task.pk) and 'results' not in activity
            return tool_call('plan_learning_project', {
                'revision': receipts[0]['revision'], 'plan': plan, 'next_action': '画贷款发放前后的资产负债表',
                'reason': DIAGNOSTIC_FEEDBACK, 'major_change': False, 'require_confirmation': True,
            })
        assert receipts[-1]['phase'] == 'prepared' and receipts[-1]['pending_plan'] is True
        if review_changed:
            task.exam.results.update(feedback='复核时改写了原评语。')
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '学习路径已准备好，请确认。'}}]}

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        final = send(auth_client, conversation, PLAN_REQUEST, task=task)
        assert provider.call_count == 3
        state.refresh_from_db()
        if review_changed:
            assert final['is_error'] and '原任务的评阅或权限已变化' in final['full_content']
            assert not state.pending_plan and state.revision == 0
            assert not state.project.learning_events.filter(kind='plan').exists()
            assert not AIChatMessage.objects.filter(conversation_id=conversation.conversation_id, role='assistant').exists()
            return

        assert final.get('engine') == 'ulr' and not final.get('is_error'), final
        metadata = final['metadata']
        assert metadata['ulr_plan']['pending_plan'] is True
        assert not metadata.get('ulr_task_id')
        cards = {card['payload']['title']: card['payload'] for card in metadata['dsh_cards']}
        assert cards['查看原作答与评阅']['items'][0]['value'] == '10/10'
        path = f'/xiaoyu?project={state.project_id}'
        assert cards['查看原作答与评阅']['cta']['link'] == f'{path}&learning_task={task.pk}'
        assert cards['确认学习路径']['cta']['link'] == f'{path}&learning_view=proposal'
        assert cards['确认学习路径']['items'][0]['label'] == plan['stages'][0]['title']
        assert state.status == 'preparing' and not state.plan and state.pending_plan['plan'] == plan

        # Reproduce the marker already stored by older versions of the runtime.
        answer = AIChatMessage.objects.get(pk=final['message_id'])
        answer.metadata['ulr_task_id'] = str(task.pk)
        answer.save(update_fields=['metadata'])
        followup = send(auth_client, conversation, '按 20 分钟走，帮我安排列出的第一阶段。')
        assert provider.call_count == 4
        assert followup.get('engine') == 'ulr' and not followup.get('is_error'), followup
        assert not followup['metadata'].get('ulr_task_id')


@pytest.mark.parametrize(('status', 'expected'), [
    ('pending', '评阅正在处理中'),
    ('grading', '评阅正在处理中'),
    ('failed', '回到原任务重试评阅'),
    ('unverified', '暂时无法核验这次评阅'),
])
def test_ulr_waits_for_verified_diagnostic_review(auth_client, user, submitted_diagnostic, status, expected):
    state, conversation, task = submitted_diagnostic
    if status == 'unverified':
        grade_diagnostic(user, task)
        task.exam.results.update(max_score=20)
    elif status != 'pending':
        QuizExam.objects.filter(pk=task.exam_id).update(status=status)
    else:
        assert task.exam.status == 'pending'

    with patch('ai_engine.service.AIEngine.call_provider') as provider:
        final = send(auth_client, conversation, PLAN_REQUEST, task=task)
    provider.assert_not_called()
    assert final.get('engine') == 'ulr' and not final.get('is_error'), final
    assert expected in final['full_content'] and final['metadata']['dsh_cards'] == []
    state.refresh_from_db()
    assert state.revision == 0 and not state.plan and not state.pending_plan
