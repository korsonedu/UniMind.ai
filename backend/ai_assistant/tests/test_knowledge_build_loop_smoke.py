from types import SimpleNamespace
from unittest.mock import call, patch
from uuid import uuid4

from django.http import Http404
from django.test import override_settings
from django.utils import timezone
from kombu.exceptions import OperationalError
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from ai_assistant.models import Bot, Conversation, ConversationProject, LearningKnowledgeVersion, ProjectLearning, ProjectSource
from ai_assistant.services.learning_knowledge import knowledge_state, knowledge_operation
from ai_assistant.services.learning_tasks import create_task, task_data
from ai_assistant.services.dsh_cards import build_tool_card, INTERNAL_PATH
from ai_assistant.services.facts.workbench_ingest import process_project_source
from ai_assistant.services.project_learning import activity_snapshot, change_learning
from ai_assistant.views_projects import learning_activity_metadata
from knowledge_builder.models import (
    BlockEdge, BlockStep, BlockStepAtom, KnowledgeTreeBuild, LearningBlock, SourceAlignment, TreeAtomPoint, TreeModule,
)
from knowledge_builder.scale import MAX_BLOCKS_HARD_CAP
from knowledge_builder.source_alignment import sync_project_sources_to_build
from knowledge_builder.tasks import sync_project_source_alignments
from quizzes.ai_workflow import run_exam_grading
from quizzes.models import Question
from users.models import User


ALIGNMENT_TEXT = '# 折现原理\n\n折现原理用于计算未来现金流的现值。'


@override_settings(UNIMIND_CONTENT_INSTITUTION_ID='global', USE_MEM0=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class KnowledgeBuildLoopSmoke(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='graph_loop')
        self.project = ConversationProject.objects.create(user=self.user, name='折现学习')
        self.state = ProjectLearning.objects.create(project=self.project, planning_enabled=True)
        self.build = KnowledgeTreeBuild.objects.create(subject='公司理财', created_by=self.user,
            status='COMPLETED', completed_at=timezone.now())
        self.first = LearningBlock.objects.create(build=self.build, code='B1', short_title='折现', narrative_summary='解释未来现金流如何折算为现值。')
        self.second = LearningBlock.objects.create(build=self.build, code='B2', short_title='净现值', narrative_summary='比较现金流入现值和初始投入。')
        BlockEdge.objects.create(build=self.build, from_block=self.first, to_block=self.second, edge_kind='unidirectional')
        self.url = f'/api/ai/projects/{self.project.pk}/learning/knowledge/'
        self.client.force_authenticate(self.user)
        for target in ('users.feature_access.has_learning_feature', 'quizzes.ai_workflow.has_learning_feature',
                       'ai_assistant.services.learning_tasks.has_learning_feature',
                       'ai_assistant.services.learning_task_evidence.has_learning_feature'):
            mock = patch(target, return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def propose(self):
        self.state.refresh_from_db()
        return self.client.post(self.url, {'action': 'from_build', 'build_id': str(self.build.pk),
            'block_ids': [self.second.pk], 'revision': self.state.revision}, format='json')

    def create_alignment_atom(self):
        api_key = patch('knowledge_builder.source_alignment.config._get_api_key', return_value='')
        api_key.start()
        self.addCleanup(api_key.stop)
        module = TreeModule.objects.create(build=self.build, code='M1', title='估值')
        step = BlockStep.objects.create(block=self.first, step_index=1, step_title='折现原理')
        atom = TreeAtomPoint.objects.create(build=self.build, module=module, code='A1', name='折现原理',
            goal_statement='解释折现原理与未来现金流', goal_type='概念', cognitive_level='理解',
            granularity_minutes=4, key_elements=['折现原理'])
        BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core')
        return atom

    def create_text_source(self):
        return ProjectSource.objects.create(project=self.project, user=self.user,
            title='折现讲义', source_type=ProjectSource.Type.TEXT, metadata={'text': ALIGNMENT_TEXT})

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_from_build_aligns_ready_project_sources_only_after_saving(self):
        atom = self.create_alignment_atom()
        source = self.create_text_source()
        with self.captureOnCommitCallbacks(execute=True):
            published = process_project_source(source.pk)
        self.assertEqual(published.status, ProjectSource.Status.READY)
        self.assertTrue(published.toc_tree)
        self.assertTrue(published.chunks.exists())

        arguments = {'action': 'from_build', 'build_id': str(self.build.pk), 'block_ids': [self.second.pk],
                     'revision': self.state.revision}
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            prepared = knowledge_operation(self.project, arguments, prepare_change=True)
        self.assertEqual(prepared['phase'], 'prepared')
        self.assertFalse(callbacks)
        self.assertFalse(self.build.sources.exists())

        with self.captureOnCommitCallbacks(execute=True):
            proposal = self.propose()
            self.assertFalse(self.build.sources.exists())
        self.assertEqual(proposal.status_code, 200, proposal.data)
        self.assertTrue(proposal.data['pending_plan']['plan'])
        self.build.refresh_from_db()
        self.assertEqual(self.build.primary_source_id, source.pk)
        self.assertTrue(self.build.sources.filter(pk=source.pk).exists())
        matches = SourceAlignment.objects.filter(build=self.build, project_source=source, atom=atom)
        self.assertTrue(matches.filter(source_chunk__source=source).exists())
        alignment_ids = set(matches.values_list('pk', flat=True))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.propose().status_code, 200)
        self.assertEqual(set(matches.values_list('pk', flat=True)), alignment_ids)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_source_publish_aligns_pending_and_active_builds(self):
        atom = self.create_alignment_atom()
        with self.captureOnCommitCallbacks(execute=True):
            proposal = self.propose()
        self.assertEqual(proposal.status_code, 200, proposal.data)
        self.assertFalse(self.build.sources.exists())

        sources_url = f'/api/ai/projects/{self.project.pk}/sources/'
        payload = {'kind': 'text', 'title': '折现讲义', 'content': ALIGNMENT_TEXT,
                   'source_url': 'https://example.org/discounting'}
        with self.captureOnCommitCallbacks(execute=True):
            imported = self.client.post(f'{sources_url}import/', payload, format='json')
        self.assertEqual(imported.status_code, 201, imported.data)
        source_id = imported.data['id']
        alignments = SourceAlignment.objects.filter(build=self.build, project_source_id=source_id, atom=atom)
        old_chunks = set(alignments.values_list('source_chunk_id', flat=True))
        self.assertTrue(old_chunks)
        listed = self.client.get(sources_url)
        self.assertEqual(listed.status_code, 200, listed.data)
        self.assertEqual(listed.data['sources'][0]['status'], ProjectSource.Status.READY)
        self.assertEqual(listed.data['sources'][0]['aligned_atom_count'], 1)

        other_project = ConversationProject.objects.create(user=self.user, name='同一图谱的另一个项目')
        other_source = ProjectSource.objects.create(project=other_project, user=self.user, title='另一项目的讲义',
            source_type=ProjectSource.Type.TEXT, metadata={'text': ALIGNMENT_TEXT})
        with self.captureOnCommitCallbacks(execute=True):
            process_project_source(other_source.pk)
        sync_project_sources_to_build(other_project, self.build)
        self.assertTrue(self.build.source_alignments.filter(project_source=other_source, atom=atom).exists())

        version_id = proposal.data['pending_plan']['plan']['knowledge_path']['version_id']
        pending = self.client.get(self.url, {'version_id': version_id})
        self.assertEqual(pending.status_code, 200, pending.data)
        first_node, second_node = pending.data['nodes']
        anchor, = first_node['project_source_anchors']
        self.assertEqual(anchor, {
            'source_id': source_id, 'source_title': '折现讲义', 'chunk_id': next(iter(old_chunks)), 'locator': '§1 折现原理',
        })
        self.assertNotIn('project_source_anchors', second_node)
        snapshot_nodes = LearningKnowledgeVersion.objects.get(pk=version_id).snapshot['nodes']
        self.assertNotIn('project_source_anchors', snapshot_nodes[0])

        change_learning(self.project, {'action': 'accept', 'revision': proposal.data['revision']})
        with self.captureOnCommitCallbacks(execute=True):
            reimported = self.client.post(f'{sources_url}import/', {
                **payload, 'content': '# 折现原理\n\n折现原理用于把未来现金流折算到现在。',
            }, format='json')
        self.assertEqual(reimported.status_code, 200, reimported.data)
        self.assertEqual(reimported.data['id'], source_id)
        self.assertTrue(alignments.filter(source_chunk__source_id=source_id).exists())
        self.assertFalse(alignments.filter(source_chunk_id__in=old_chunks).exists())
        detail = self.client.get(f'{sources_url}{source_id}/')
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(detail.data['status'], ProjectSource.Status.READY)
        self.assertEqual(detail.data['aligned_atom_count'], 1)

        active = self.client.get(f'/api/ai/projects/{self.project.pk}/learning/')
        self.assertEqual(active.status_code, 200, active.data)
        updated_anchor, = active.data['knowledge']['nodes'][0]['project_source_anchors']
        self.assertEqual(updated_anchor['source_id'], source_id)
        self.assertTrue(alignments.filter(source_chunk_id=updated_anchor['chunk_id']).exists())
        self.assertNotIn(updated_anchor['chunk_id'], old_chunks)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_alignment_callback_failure_does_not_change_ready_status(self):
        source = self.create_text_source()
        with (patch('knowledge_builder.source_alignment.sync_project_sources_to_build', side_effect=RuntimeError('alignment failure')),
              self.assertLogs('django.test', level='ERROR'), self.captureOnCommitCallbacks(execute=True)):
            finished = process_project_source(source.pk)
        self.assertEqual(finished.status, ProjectSource.Status.READY)
        source.refresh_from_db()
        self.assertEqual(source.status, ProjectSource.Status.READY)
        self.assertTrue(source.chunks.exists())

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_alignment_dispatches_only_after_commit_with_database_ids(self):
        source = self.create_text_source()
        with (patch('knowledge_builder.source_alignment.sync_project_sources_to_build') as sync,
              patch.object(sync_project_source_alignments, 'apply_async') as enqueue):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.propose()
                enqueue.assert_not_called()
            self.assertEqual(response.status_code, 200, response.data)
            with self.captureOnCommitCallbacks(execute=True):
                saved = process_project_source(source.pk)
                enqueue.assert_called_once()
            self.assertEqual(saved.status, ProjectSource.Status.READY)
            self.assertEqual(enqueue.call_args_list, [
                call(args=(self.project.pk, str(self.build.pk)), retry=False),
                call(args=(self.project.pk, None), retry=False),
            ])
            sync.assert_not_called()

            change_learning(self.project, {'action': 'reject', 'revision': response.data['revision']})
            sync_project_source_alignments(self.project.pk, str(self.build.pk))
            sync.assert_not_called()

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_alignment_broker_failure_preserves_path_and_ready_source(self):
        source = self.create_text_source()
        with (patch.object(sync_project_source_alignments, 'apply_async', side_effect=OperationalError('broker unavailable')),
              self.assertLogs('knowledge_builder.tasks', level='ERROR') as logs,
              self.captureOnCommitCallbacks(execute=True)):
            response = self.propose()
            self.assertEqual(response.status_code, 200, response.data)
            process_project_source(source.pk)
        self.assertEqual(len(logs.records), 2)
        self.state.refresh_from_db()
        self.assertTrue(self.state.pending_plan.get('plan'))
        source.refresh_from_db()
        self.assertEqual(source.status, ProjectSource.Status.READY)
        self.assertEqual(source.error_message, '')
        self.assertTrue(source.chunks.exists())

    def test_build_metadata_survives_snapshot_and_project_read(self):
        self.first.core_question = '未来的一百元今天值多少？'
        self.first.layer = 2
        self.first.save(update_fields=['core_question', 'layer'])
        module = TreeModule.objects.create(build=self.build, code='M1', title='估值')
        for index, title, role, goal_type, membership in (
            (2, '情境计算', '应用', '实操计算', 'extension'),
            (1, '折现概念', '基础', '概念', 'core'),
        ):
            step = BlockStep.objects.create(block=self.first, step_index=index, step_title=title, step_role=role)
            atom = TreeAtomPoint.objects.create(
                build=self.build, module=module, code=f'A{index}', name=title, goal_statement='解释现值与未来现金流的关系',
                goal_type=goal_type, cognitive_level='理解', granularity_minutes=4,
                key_elements=['时间价值'], common_misconceptions=['把未来值当作现值'],
            )
            BlockStepAtom.objects.create(step=step, atom=atom, membership_type=membership)

        proposal = self.propose()
        self.assertEqual(proposal.status_code, 200, proposal.data)
        plan = proposal.data['pending_plan']['plan']
        version_id = plan['knowledge_path']['version_id']
        node = LearningKnowledgeVersion.objects.get(pk=version_id).snapshot['nodes'][0]
        self.assertEqual(plan['stages'][0]['knowledge_nodes'], [node['id']])
        self.assertEqual(node['core_question'], self.first.core_question)
        self.assertEqual(node['layer'], self.first.layer)
        self.assertEqual([item['step_index'] for item in node['builder_atoms']], [1, 2])
        self.assertEqual([item['difficulty_tier'] for item in node['builder_atoms']], ['L1', 'L3'])
        self.assertEqual(node['builder_atoms'][1]['membership'], 'extension')
        first_step = BlockStep.objects.get(block=self.first, step_index=1)
        first_atom = TreeAtomPoint.objects.get(build=self.build, code='A1')
        self.assertEqual(node['builder_atoms'][0], {
            'id': first_atom.pk, 'code': 'A1', 'title': '折现概念', 'outcome': '解释现值与未来现金流的关系',
            'membership': 'core', 'step': '折现概念', 'block_id': self.first.pk, 'block_code': 'B1',
            'step_id': first_step.pk, 'step_index': 1, 'step_title': '折现概念', 'step_role': '基础',
            'goal_type': '概念', 'cognitive_level': '理解', 'granularity_minutes': 4, 'difficulty_tier': 'L1',
            'key_elements': ['时间价值'], 'common_misconceptions': ['把未来值当作现值'],
        })
        version = self.client.get(self.url, {'version_id': version_id})
        self.assertEqual(version.status_code, 200, version.data)
        self.assertEqual(version.data['nodes'][0], node)
        self.state.refresh_from_db()
        response = self.client.patch(f'/api/ai/projects/{self.project.pk}/learning/',
            {'action': 'accept', 'revision': self.state.revision}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['knowledge']['nodes'][0]['builder_atoms'], node['builder_atoms'])

    def test_tutoring_stage_matches_the_project_plan_and_version(self):
        bot = Bot.objects.create(name='小宇', bot_type='planner')
        conversation = Conversation.objects.create(user=self.user, project=self.project, bot=bot, conversation_id=uuid4())

        def activity(reference):
            request = SimpleNamespace(user=self.user, data={'learning_activity': reference})
            return learning_activity_metadata(request, conversation.conversation_id)['learning_activity']

        proposal = self.propose()
        self.assertEqual(proposal.status_code, 200, proposal.data)
        plan = proposal.data['pending_plan']['plan']
        stage = plan['stages'][1]
        reference = {'stage_id': stage['id'], 'node_id': stage['knowledge_nodes'][0],
                     'version_id': plan['knowledge_path']['version_id']}
        pending_activity = activity(reference)
        self.assertEqual(pending_activity['stage_id'], stage['id'])
        self.assertEqual(pending_activity['node_id'], reference['node_id'])
        self.assertFalse(pending_activity['mainline'])
        with self.assertRaises(Http404):
            activity({**reference, 'stage_id': plan['stages'][0]['id']})

        change_learning(self.project, {'action': 'accept', 'revision': proposal.data['revision']})
        self.assertEqual(activity(reference)['stage_id'], stage['id'])
        self.assertEqual(activity({'stage_id': stage['id']})['kind'], 'stage')
        without_stage = {key: value for key, value in reference.items() if key != 'stage_id'}
        self.assertEqual(activity(without_stage)['stage_id'], stage['id'])
        with self.assertRaises(ValidationError):
            activity({'stage_id': stage['id'], 'node_id': reference['node_id']})

        self.second.narrative_summary = '在同一时点比较未来现金流和初始投入。'
        self.second.save(update_fields=['narrative_summary'])
        revised = self.propose()
        self.assertEqual(revised.status_code, 200, revised.data)
        revised_version = revised.data['pending_plan']['plan']['knowledge_path']['version_id']
        revised_reference = {**reference, 'version_id': revised_version}
        self.assertNotEqual(revised_version, reference['version_id'])
        self.assertEqual(activity(revised_reference)['stage_id'], stage['id'])
        change_learning(self.project, {'action': 'reject', 'revision': revised.data['revision']})
        with self.assertRaises(Http404):
            activity(revised_reference)

    def test_confirm_task_answer_evidence_and_next_node(self):
        builds = knowledge_operation(self.project, {'action': 'builds'})
        self.assertTrue(INTERNAL_PATH.fullmatch(builds['builds'][0]['href']))
        self.assertEqual(build_tool_card('manage_learning_knowledge', builds)['type'], 'data_card')
        response = self.propose()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(INTERNAL_PATH.fullmatch(response.data['href']))
        self.assertEqual(build_tool_card('manage_learning_knowledge', response.data)['payload']['cta']['link'], response.data['href'])
        self.state.refresh_from_db()
        self.assertEqual(self.state.plan, {})
        self.assertEqual(self.state.status, 'preparing')
        plan = self.state.pending_plan['plan']
        self.assertEqual(len(plan['stages']), 2)
        change_learning(self.project, {'action': 'accept', 'revision': self.state.revision})
        self.state.refresh_from_db()
        version_id = plan['knowledge_path']['version_id']
        first_id, second_id = f'kb_{self.first.pk}', f'kb_{self.second.pk}'
        self.assertEqual(knowledge_state(self.project, self.state)['recommendations'][0]['node_id'], first_id)
        for index, answer in enumerate(('A', 'A', 'B', 'A', 'A')):
            question = Question.objects.create(text=f'第 {index} 个不同情境：折现的方向是什么？',
                q_type='objective', options=['未来现金流折成现值', '现值大于未来现金流'], correct_answer='A')
            task = create_task(self.project, {'version_id': version_id, 'node_id': first_id,
                'stage_id': plan['stages'][0]['id'], 'title': '折现检查', 'instructions': '独立作答。',
                'question_ids': [question.pk]})
            with patch('quizzes.views_exam.dispatch_exam_grading'), self.captureOnCommitCallbacks(execute=True):
                submitted = self.client.post('/api/quizzes/submit-exam/', {'submission_id': str(task.pk),
                    'learning_task_id': str(task.pk), 'assistance': 'independent',
                    'answers': [{'question_id': question.pk, 'answer': answer}]}, format='json')
            self.assertEqual(submitted.status_code, 202, submitted.data)
            with patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
                run_exam_grading(self.user.pk, submitted.data['exam_id'])
            current = knowledge_state(self.project, self.state)
            self.assertEqual(current['evidence'][0]['task_id'], str(task.pk))
            node = next(node for node in current['nodes'] if node['id'] == first_id)
            self.assertEqual(node['learning_status'], ('recheck', 'supported', 'review', 'recheck', 'supported')[index])
            self.assertEqual(current['recommendations'][0]['node_id'], second_id if index in (1, 4) else first_id)
        self.assertEqual(current['builder']['build_id'], str(self.build.pk))
        self.assertEqual(node['citation']['source_kind'], 'generated_graph')
        task = create_task(self.project, {'version_id': version_id, 'node_id': first_id,
            'stage_id': plan['stages'][0]['id'], 'title': '开放检查', 'instructions': '请独立作答并说明理由。',
            'definition': {'prompt': '说明现金流折现的计算过程。', 'response_type': 'explanation',
                           'criteria': ['PRIVATE_GRADING_ANSWER'], 'reference_answer': 'PRIVATE_REFERENCE'}})
        visible = task_data(task)
        self.assertEqual(visible['criteria'], [])
        self.assertNotIn('PRIVATE_', str(visible))


    def test_scope_free_chat_conflict_and_reuse(self):
        self.assertEqual(self.propose().status_code, 200)
        first_version = LearningKnowledgeVersion.objects.get()
        self.assertEqual(self.propose().status_code, 200)
        self.assertEqual(LearningKnowledgeVersion.objects.count(), 1)
        self.assertEqual(LearningKnowledgeVersion.objects.get().pk, first_version.pk)
        self.assertEqual(self.client.post(self.url, {'action': 'from_build', 'build_id': str(self.build.pk),
            'block_ids': [self.first.pk], 'revision': 0}, format='json').status_code, 409)
        other = User.objects.create_user(username='private_graph_owner')
        self.build.created_by = other
        self.build.save(update_fields=['created_by'])
        self.assertEqual(self.propose().status_code, 404)
        self.build.created_by = self.user
        self.build.save(update_fields=['created_by'])
        self.state.refresh_from_db()
        self.state.planning_enabled = False
        self.state.save(update_fields=['planning_enabled'])
        self.assertEqual(self.propose().status_code, 400)

    def test_forty_block_graph_adopts_full_prerequisite_closure(self):
        narrative = '先梳理变量及它们的关系，再通过例题解释公式所需的条件。' * 10
        blocks = [self.first, self.second, *LearningBlock.objects.bulk_create([
            LearningBlock(build=self.build, code=f'B{index}', short_title=f'估值主题 {index}',
                          narrative_summary=narrative, order=index, layer=index)
            for index in range(3, MAX_BLOCKS_HARD_CAP + 1)
        ])]
        BlockEdge.objects.bulk_create([
            BlockEdge(build=self.build, from_block=source, to_block=target, edge_kind='unidirectional')
            for source, target in zip(blocks[1:], blocks[2:])
        ])

        for targets in ([blocks[-1]], blocks):
            with self.subTest(target_count=len(targets)):
                self.state.refresh_from_db()
                response = self.client.post(self.url, {
                    'action': 'from_build', 'build_id': str(self.build.pk), 'revision': self.state.revision,
                    'block_ids': [block.pk for block in targets],
                }, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                plan = response.data['pending_plan']['plan']
                stages = plan['stages']
                self.assertEqual(len(stages), 20)
                self.assertEqual([node for stage in stages for node in stage['knowledge_nodes']],
                                 [f'kb_{block.pk}' for block in blocks])
                self.assertEqual(stages[0]['prerequisites'], [])
                for current, previous in zip(stages[1:], stages):
                    self.assertEqual(current['prerequisites'], [previous['id']])
                self.assertCountEqual(plan['knowledge_path']['targets'], [f'kb_{block.pk}' for block in targets])
                accepted = self.client.patch(f'/api/ai/projects/{self.project.pk}/learning/',
                    {'action': 'accept', 'revision': response.data['revision']}, format='json')
                self.assertEqual(accepted.status_code, 200, accepted.data)
                self.assertEqual(len(accepted.data['knowledge']['nodes']), MAX_BLOCKS_HARD_CAP)
                self.assertEqual(accepted.data['knowledge']['nodes'][-1]['outcome'], narrative)
                activity = activity_snapshot(self.project, plan['knowledge_path'])
                self.assertCountEqual(activity['targets'], plan['knowledge_path']['targets'])
                self.assertEqual(len(activity['nodes']), MAX_BLOCKS_HARD_CAP)

    def test_bidirectional_blocks_remain_one_unit(self):
        BlockEdge.objects.filter(build=self.build).update(edge_kind='bidirectional')
        LearningBlock.objects.filter(pk=self.first.pk).update(core_question='为什么折现？', layer=3)
        LearningBlock.objects.filter(pk=self.second.pk).update(core_question='怎样计算净现值？', layer=2)
        response = self.propose()
        self.assertEqual(response.status_code, 200, response.data)
        self.state.refresh_from_db()
        version = LearningKnowledgeVersion.objects.get()
        self.assertEqual(len(version.snapshot['nodes']), 1)
        node = version.snapshot['nodes'][0]
        self.assertEqual(set(node['builder_block_ids']), {self.first.pk, self.second.pk})
        self.assertEqual(node['core_question'], '为什么折现？\n怎样计算净现值？')
        self.assertEqual(node['layer'], 2)
        self.assertEqual(len(self.state.pending_plan['plan']['stages']), 1)
