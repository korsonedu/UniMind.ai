"""Smoke the shared task path; no separate block progress or client answer keys."""
from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APITestCase

from ai_assistant.models import ConversationProject, ProjectLearning
from ai_assistant.services.learning_knowledge import knowledge_operation
from ai_assistant.services.project_learning import change_learning
from knowledge_builder.models import KnowledgeTreeBuild, TreeModule, TreeAtomPoint, LearningBlock, BlockStep, BlockStepAtom, BlockEdge
from users.models import User


@override_settings(UNIMIND_CONTENT_INSTITUTION_ID='global', USE_MEM0=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class BlockLearningSmoke(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='block_learning')
        self.project = ConversationProject.objects.create(user=self.user, name='折现')
        self.state = ProjectLearning.objects.create(project=self.project, planning_enabled=True)
        self.build = KnowledgeTreeBuild.objects.create(subject='公司理财', created_by=self.user, status='COMPLETED', completed_at=timezone.now())
        self.block = LearningBlock.objects.create(build=self.build, code='B1', short_title='折现', narrative_summary='理解折现')
        following = LearningBlock.objects.create(build=self.build, code='B2', short_title='净现值', narrative_summary='计算净现值')
        BlockEdge.objects.create(build=self.build, from_block=self.block, to_block=following, edge_kind='unidirectional')
        module = TreeModule.objects.create(build=self.build, code='M1', title='估值')
        step = BlockStep.objects.create(block=self.block, step_index=1, step_title='基础')
        for index, name in enumerate(('现金流', '折现率')):
            atom = TreeAtomPoint.objects.create(build=self.build, module=module, code=f'A{index}', name=name,
                goal_statement=f'解释{name}如何影响现值', cognitive_level='理解', goal_type='机制', granularity_minutes=5)
            BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core', position=index)
        self.client.force_authenticate(self.user)
        for target in ('users.feature_access.has_learning_feature', 'quizzes.ai_workflow.has_learning_feature',
                       'ai_assistant.services.learning_tasks.has_learning_feature', 'ai_assistant.services.learning_task_evidence.has_learning_feature'):
            mock = patch(target, return_value=True)
            mock.start()
            self.addCleanup(mock.stop)
        knowledge_operation(self.project, {'action': 'from_build', 'build_id': str(self.build.pk), 'block_ids': [following.pk], 'revision': 0})
        self.state.refresh_from_db()
        change_learning(self.project, {'action': 'accept', 'revision': self.state.revision})
        self.state.refresh_from_db()
        self.url = f'/api/knowledge-builder/{self.build.pk}/blocks/{self.block.pk}/quiz/'

    def test_block_progress_keeps_lesson_and_teaching_evidence(self):
        self.assertEqual(self.client.post(self.url, {}).status_code, 404)
        self.project.learning_events.create(kind='block_quiz_review', content={
            'build_id': str(self.build.pk), 'block_id': self.block.pk,
            'due_at': (timezone.now() + timedelta(days=1)).isoformat(),
        })
        self.project.knowledge_tree_builds.add(self.build)
        block = self.block.pk
        self.project.learning_events.create(kind='ulp_activity', content={
            'unit': f'ulp-live:{self.build.pk}:{self.build.version}', 'action': 'teach',
            'turn': {'block': block}, 'block': block, 'source_refs': {},
            'version_id': self.state.plan['knowledge_path']['version_id'],
            'observation': {'result': 'progress', 'condition': 'no_in_app_hint', 'checked': True},
            'review': {'block': block, 'due_at': timezone.now().isoformat()},
        })
        data = self.client.get(f'/api/ai/projects/{self.project.pk}/learning/').data
        progress = data['stage_progress'][block]
        node = next(n for n in data['knowledge']['nodes'] if block in n['builder_block_ids'])
        self.assertEqual(node['ulp_practice'], [dict(progress['ulp_observation'], block_id=block)])
        self.assertEqual(len(self.project.learning_events.filter(kind='block_quiz_review')), 1)
        self.assertEqual((progress['status'], progress['ulp']), ('initial', 'applied'))
        self.assertTrue(progress['ulp_review_due'])
        self.assertGreater(parse_datetime(progress['review_due_at']), timezone.now())
