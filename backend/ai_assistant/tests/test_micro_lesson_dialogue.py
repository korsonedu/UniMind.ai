"""Exercise the block-bound XiaoYu stream with a synthetic model provider."""
from unittest.mock import patch

import pytest
from rest_framework.exceptions import ValidationError

from ai_assistant.models import AIChatMessage, Bot, ConversationProject, LearningComponentTemplate
from ai_assistant.services.learning_experiments import execute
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
