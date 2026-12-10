from uuid import uuid4

from rest_framework.test import APITestCase

from ai_assistant.models import AIChatMessage, Bot, Conversation, ConversationProject, LearningKnowledgeMap, LearningKnowledgeVersion, ProjectLearning
from ai_assistant.services.state.knowledge.knowledge_build_path import sync_streaming_project_path
from ai_assistant.views_projects import learning_activity_metadata
from knowledge_builder.models import BlockEdge, BlockStep, KnowledgeTreeBuild, LearningBlock
from users.models import User


class ProjectBlockConversationsTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='block_learner')
        self.bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
        self.project = ConversationProject.objects.create(user=self.user, name='函数')
        self.build = KnowledgeTreeBuild.objects.create(project=self.project, created_by=self.user,
            subject='函数', status=KnowledgeTreeBuild.Status.COMPLETED)
        self.block = LearningBlock.objects.create(build=self.build, code='B1', short_title='定义域')
        self.client.force_authenticate(self.user)

    def open_block(self, project, block, **kwargs):
        return self.client.post(f'/api/ai/projects/{project.pk}/block-conversations/', {
            'bot_id': self.bot.pk, 'learning_activity': {'block_id': block.pk}, **kwargs,
        }, format='json')

    def test_zero_message_conversation_is_persisted_and_reopened(self):
        created = self.open_block(self.project, self.block)
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.data['title'], 'B1 · 定义域')
        self.assertEqual(created.data['learning_activity'], {'block_id': self.block.pk})
        reopened = self.open_block(self.project, self.block)
        self.assertEqual(reopened.data['conversation_id'], created.data['conversation_id'])

        second = LearningBlock.objects.create(build=self.build, code='B2', short_title='值域')
        self.assertNotEqual(self.open_block(self.project, second).data['conversation_id'], created.data['conversation_id'])
        rows = self.client.get('/api/ai/conversations/', {'bot_id': self.bot.pk, 'block_bound': 1}).data
        self.assertEqual({row['learning_activity']['block_id'] for row in rows}, {self.block.pk, second.pk})
        self.assertEqual(Conversation.objects.filter(project=self.project).count(), 2)

        another = ConversationProject.objects.create(user=self.user, name='其他项目')
        self.assertEqual(self.open_block(another, self.block).status_code, 404)
        response = self.client.patch(f"/api/ai/conversations/{created.data['conversation_id']}/", {
            'project_id': another.pk,
        }, format='json')
        self.assertEqual(response.status_code, 400)

        self.bot.is_xiaoyu = False
        self.bot.save(update_fields=['is_xiaoyu'])
        self.bot = Bot.objects.create(name='新版小宇', is_xiaoyu=True)
        self.assertEqual(self.open_block(self.project, self.block).status_code, 400)

    def test_adopted_block_reuses_historical_conversation_and_resolves_block_context(self):
        project = ConversationProject.objects.create(user=self.user, name='知识图谱')
        knowledge_map = LearningKnowledgeMap.objects.create(user=self.user, title='函数')
        version = LearningKnowledgeVersion.objects.create(knowledge_map=knowledge_map, revision=1, snapshot={
            'builder': {'build_id': str(self.build.pk)}, 'nodes': [{'id': 'node-1', 'builder_block_ids': [self.block.pk]}],
        })
        ProjectLearning.objects.create(project=project, plan={'knowledge_path': {'version_id': version.pk}, 'stages': [
            {'id': 'stage-1', 'knowledge_nodes': ['node-1']},
        ]})
        legacy = Conversation.objects.create(project=project, user=self.user, bot=self.bot, conversation_id=uuid4(), title='定义域')
        AIChatMessage.objects.create(user=self.user, bot=self.bot, conversation_id=legacy.conversation_id,
            role='user', content='为什么根号下不能是负数？')
        created = self.open_block(project, self.block, conversation_id=str(legacy.conversation_id))
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.data['conversation_id'], str(legacy.conversation_id))
        self.assertEqual(created.data['message_count'], 1)
        self.assertEqual(created.data['learning_activity'], {'block_id': self.block.pk, 'stage_id': 'stage-1', 'version_id': version.pk})

        BlockStep.objects.create(block=self.block, step_index=1, step_title='定义域识别', step_role='foundation')
        request = type('Request', (), {'user': self.user, 'data': {}})
        activity = learning_activity_metadata(request, legacy.conversation_id)['learning_activity']
        self.assertEqual(activity['kind'], 'block')
        self.assertEqual(activity['content']['steps'][0]['step_title'], '定义域识别')

    def test_ready_streaming_block_keeps_its_conversation_and_stage_as_the_path_grows(self):
        self.build.status = KnowledgeTreeBuild.Status.STREAMING
        self.build.save(update_fields=['status'])
        BlockStep.objects.create(block=self.block, step_index=1, step_title='定义域识别', step_role='foundation')
        next_block = LearningBlock.objects.create(build=self.build, code='B2', short_title='值域',
            layer=2, materialization_status=LearningBlock.MaterializationStatus.SKELETON)
        BlockEdge.objects.create(build=self.build, from_block=self.block, to_block=next_block, edge_kind='unidirectional')
        previous_plan = {'goal': '阅读函数史', 'stages': []}
        state = ProjectLearning.objects.create(project=self.project, plan=previous_plan)
        sync_streaming_project_path(self.build)
        state.refresh_from_db()
        self.assertEqual(state.status, 'active')
        self.assertEqual(self.project.learning_events.get(kind='plan').content['previous_plan'], previous_plan)
        version_id = state.plan['knowledge_path']['version_id']
        stage_id = state.current_stage
        self.assertEqual(self.open_block(self.project, next_block).status_code, 404)
        another = ConversationProject.objects.create(user=self.user, name='其他项目')
        self.assertEqual(self.open_block(another, self.block).status_code, 404)

        opened = self.open_block(self.project, self.block)
        self.assertEqual(opened.status_code, 200, opened.data)
        self.assertEqual(opened.data['learning_activity'], {'block_id': self.block.pk, 'stage_id': stage_id, 'version_id': version_id})
        request = type('Request', (), {'user': self.user, 'data': {}})
        activity = learning_activity_metadata(request, opened.data['conversation_id'])['learning_activity']
        self.assertEqual(activity['content']['steps'][0]['step_title'], '定义域识别')
        state.feedback = '掌握了定义域'
        state.save(update_fields=['feedback'])

        next_block.materialization_status = LearningBlock.MaterializationStatus.READY
        next_block.save(update_fields=['materialization_status'])
        self.build.status = KnowledgeTreeBuild.Status.COMPLETED
        self.build.save(update_fields=['status'])
        sync_streaming_project_path(self.build)
        state.refresh_from_db()
        self.assertEqual(state.plan['knowledge_path']['version_id'], version_id)
        self.assertEqual(state.current_stage, stage_id)
        self.assertEqual(state.feedback, '掌握了定义域')
        self.assertEqual(state.plan['stages'][1]['prerequisites'], [stage_id])
        reopened = self.open_block(self.project, self.block)
        self.assertEqual(reopened.data['conversation_id'], opened.data['conversation_id'])
        self.assertEqual(reopened.data['learning_activity'], opened.data['learning_activity'])
