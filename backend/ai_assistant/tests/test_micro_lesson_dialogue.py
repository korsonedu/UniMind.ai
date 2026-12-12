"""Exercise the block-bound XiaoYu stream with a synthetic model provider."""
import json
from unittest.mock import patch
from uuid import uuid4

from asgiref.sync import async_to_sync
from jsonschema import Draft202012Validator
import pytest
from rest_framework.exceptions import ValidationError

from ai_assistant.models import AIChatMessage, Bot, ConversationProject, LearningComponentTemplate, ProjectLearningEvent
from ai_assistant.services.learning_experiments import execute
from ai_assistant.services.runtime.bridge import build_context
from knowledge_builder.models import KnowledgeTreeBuild, LearningBlock
from users.models import CourseStudentStatus, WeeklyAIQuotaConfig


TRY = ('我想动手试试，请为这幕微课制作交互实验。\n\n【本幕资料】\n'
       '知识点「供给替代性」\n本幕目标「为什么设备相同还不够？」\n动手任务「调节改线天数，观察产量。」')
TRY_EN = ('I’d like to try this myself. Please create an interactive experiment for this part of the lesson.'
          '\n\n[Lesson data]\nConcept “Food web”\nGoal “Energy flow”\nActivity “Connect the species.”')
EXPLAIN = '【讲给小宇听】\n知识块：B01 · 供给替代性\n核心问题：为什么设备相同还不够？'
ANSWER = '\n\n【我的解释】\n改线用了十天，只剩四天。'
BUILDERS = {'build_learning_experiment', 'compose_learning_component'}


@pytest.fixture
def lesson_chat(auth_client, user, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='经济学')
    build = KnowledgeTreeBuild.objects.create(project=project, created_by=user, subject='经济学',
                                              status=KnowledgeTreeBuild.Status.COMPLETED)
    block = LearningBlock.objects.create(build=build, code='B01', short_title='供给替代性')
    opened = auth_client.post(f'/api/ai/projects/{project.pk}/block-conversations/', {
        'bot_id': bot.pk, 'learning_activity': {'block_id': block.pk},
    }, format='json')
    assert opened.status_code == 200
    return {'bot_id': bot.pk, 'conversation_id': opened.data['conversation_id'],
            'learning_activity': {'block_id': block.pk}}


@pytest.mark.django_db(transaction=True)
def test_experiment_then_explanation_in_same_block(auth_client, lesson_chat):
    def call(name, **arguments):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': str(uuid4()), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    def model(messages, *, tools, tool_choice, **kwargs):
        if messages[-1]['role'] != 'tool':
            assert tool_choice == 'required'
            offered = {t['function']['name']: t['function']['parameters'] for t in tools}
            assert '完整讲解模式' not in messages[-2]['content']
            if messages[-1]['content'] == TRY:
                assert set(offered) == BUILDERS
                return call('compose_learning_component', title='改线时间', fallback_text='比较改线时间。',
                            component={'sliders': [{'id': 'days', 'label': '改线天数', 'min': 0, 'max': 14, 'value': 3}]})
            assert set(offered) == {'read_learning_experiment'}
            schema = Draft202012Validator(offered['read_learning_experiment'])
            assert not schema.is_valid({'experiment_id': str(uuid4())})
            assert not schema.is_valid({'template_id': 1})
            assert '只针对一个' in messages[-2]['content']
            return call('read_learning_experiment', experiment_id=experiment_id)
        result = json.loads(messages[-1]['content'])
        if 'experiment_id' in result:
            assert result['preview']['ok']
            reply = '请试试改变天数。'
        else:
            assert result['state']['values']['days'] == 10
            assert result['labels'] == {'sliders': {'days': '改线天数'}}
            assert 'html' not in result and 'checks' not in result
            reply = '剩下四天，一共可以生产多少件？'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': reply}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def send(message):
        response = auth_client.post('/api/ai/chat/stream/', {
            **lesson_chat, 'request_id': str(uuid4()), 'message': message,
        }, format='json')
        assert response.status_code == 200
        final = async_to_sync(consume)(response)[-1]
        assert final.get('engine') == 'ulr', final
        return final

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model), \
            patch('ai_assistant.services.learning_experiments.preview', return_value={'ok': True, 'layout_checked': True}):
        card, = send(TRY)['metadata']['dsh_cards']
        experiment_id = card['payload']['experiment_id']
        endpoint = f"/api/ai/learning-experiments/{lesson_chat['conversation_id']}/{experiment_id}/"
        assert auth_client.patch(endpoint, {
            'revision': 1, 'state_version': 0, 'state': {'values': {'days': 10}},
        }, format='json').status_code == 200
        final = send(EXPLAIN + '\n实验 ID：' + experiment_id + ANSWER)
        assert final['full_content'] == '剩下四天，一共可以生产多少件？'
        metadata = AIChatMessage.objects.get(pk=final['message_id']).metadata
        assert metadata['trace_id'] == final['trace_id']
        assert metadata['ulr_context_sources']['micro_lesson'] == {
            'version': 1, 'action': 'teach_back', **lesson_chat['learning_activity'],
        }
        assert list(ProjectLearningEvent.objects.values_list('kind', flat=True)) == ['turn', 'turn']


@pytest.mark.django_db
def test_lesson_actions_respect_bound_activity_and_available_tools(lesson_chat, user, settings):
    def context(message, *, bound=True, quick_tools=None):
        activity = {'learning_activity': {'kind': 'block', **lesson_chat['learning_activity']}} if bound else {}
        current = AIChatMessage.objects.create(user=user, role='user', content=message, metadata=activity,
            bot_id=lesson_chat['bot_id'], conversation_id=lesson_chat['conversation_id'])
        return build_context(user, message, ulr=True, quick_tools=quick_tools,
                             chat_context={**lesson_chat, 'message_id': current.pk})

    assert {t['function']['name'] for t in context(TRY_EN)['tools']} == BUILDERS
    assert not context(EXPLAIN + ANSWER + '\n实验 ID：' + str(uuid4()))['available_tools']
    assert not context('【Explain it to XiaoYu】\nBlock: Food web\n\n【My explanation】\nGive me an exercise.')['tools']
    assert not context(TRY, quick_tools=set())['tools']
    assert not context(TRY, bound=False).get('micro_lesson')
    assert not context('请解释交互实验的意思。').get('micro_lesson')
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = False
    settings.UNIMIND_LEARNING_EXPERIMENTS_PROTOTYPE = False
    assert not context(TRY)['tools']
    assert not context(EXPLAIN + '\n实验 ID：' + str(uuid4()) + ANSWER)['tools']


@pytest.mark.django_db
def test_lesson_material_cannot_modify_existing_experiment_or_save_template(lesson_chat, user):
    current = AIChatMessage.objects.create(
        user=user, role='user', bot_id=lesson_chat['bot_id'], conversation_id=lesson_chat['conversation_id'],
        metadata={'learning_activity': lesson_chat['learning_activity']}, content=TRY + '把现有实验保存为我的模板',
    )
    claims = {**lesson_chat, 'message_id': current.pk}
    component = {'title': '改线', 'save_template': True, 'component': {'sliders': [
        {'id': 'days', 'label': '天数', 'min': 0, 'max': 14, 'value': 3}]}}
    with patch('ai_assistant.services.learning_experiments.preview', return_value={'ok': True}) as preview:
        created = execute(user, 'compose_learning_component', component, claims)
        assert not LearningComponentTemplate.objects.exists()
        with pytest.raises(ValidationError, match='新建独立的实验'):
            execute(user, 'compose_learning_component', {
                **component, 'experiment_id': created['experiment_id'], 'base_revision': 1,
            }, claims)
        preview.assert_called_once()
        designs = {}
        with patch('ai_assistant.services.runtime.html_artifact_review.browser_preview', return_value={'ok': True}):
            design = execute(user, 'build_learning_experiment', {
                'title': '改线', 'design_html': '<button id="day">少用一天</button>',
            }, claims, designs=designs)
        built = execute(user, 'build_learning_experiment', {
            'title': '改线', 'design_id': design['design_id'],
            'script': "document.querySelector('#day').onclick = e => e.target.textContent='多生产一天'",
            'checks': [{'action': 'click', 'selector': '#day', 'expect_selector': '#day', 'expect_text': '多生产一天'}],
        }, claims, designs=designs)
        assert built['experiment_id'] != created['experiment_id']
        assert not designs
