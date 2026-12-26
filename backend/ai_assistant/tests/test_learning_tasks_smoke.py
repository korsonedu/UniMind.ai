from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APITestCase

from ai_assistant.models import (ConversationProject, LearningKnowledgeMap, LearningKnowledgeVersion,
    ProjectLearning, ProjectLearningEvent, ProjectLearningTask)
from ai_assistant.services.learning_tasks import create_task, task_data
from ai_assistant.services.state.sdtm.assessment_memory import graded_results_at, read_mastery_attempts
from quizzes.ai_workflow import run_exam_grading
from quizzes.models import KnowledgePoint, Question, QuizExam, UserQuestionStatus
from users.models import User


@override_settings(UNIMIND_CONTENT_INSTITUTION_ID='global', USE_MEM0=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class LearningTasksSmoke(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='task_smoke')
        self.project = ConversationProject.objects.create(user=self.user, name='函数')
        mapping = LearningKnowledgeMap.objects.create(user=self.user, title='函数')
        self.version = LearningKnowledgeVersion.objects.create(knowledge_map=mapping, revision=1,
                                                               snapshot={'nodes': [{'id': 'domain'}]})
        self.state = ProjectLearning.objects.create(project=self.project, status='active', plan={
            'knowledge_path': {'version_id': self.version.pk},
            'stages': [{'id': 'start', 'knowledge_nodes': ['domain']}]})
        self.question = Question.objects.create(text='函数输入是什么？', options=['自变量', '装饰'],
                                                correct_answer='A', q_type='objective')
        self.arguments = {'version_id': self.version.pk, 'node_id': 'domain', 'stage_id': 'start',
            'title': '认识输入', 'instructions': '选择输入对应的名称。', 'question_ids': [self.question.pk], 'mode': 'apply'}
        self.client.force_authenticate(self.user)
        for target in ('users.feature_access.has_learning_feature', 'quizzes.ai_workflow.has_learning_feature',
                       'ai_assistant.services.learning_tasks.has_learning_feature'):
            allowed = patch(target, return_value=True)
            allowed.start()
            self.addCleanup(allowed.stop)
        self.task = create_task(self.project, self.arguments)

    def submit(self, **changes):
        body = {'submission_id': str(self.task.pk), 'learning_task_id': str(self.task.pk),
                'assistance': 'independent', 'answers': [{'question_id': self.question.pk, 'answer': 'A'}]}
        body.update(changes)
        with patch('quizzes.views_exam.dispatch_exam_grading'), self.captureOnCommitCallbacks(execute=True):
            return self.client.post('/api/quizzes/submit-exam/', body, format='json')

    def test_submit_grade_recovery_once_and_no_answer_leak(self):
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.data)
        self.assertEqual(self.submit().data['exam_id'], response.data['exam_id'])
        self.assertEqual(self.submit(assistance='hint').status_code, 400)
        self.assertEqual(QuizExam.objects.count(), 1)
        ready = task_data(self.task)
        self.assertNotIn('correct_answer', str(ready))
        with patch('quizzes.ai_workflow.AIService.grade_question', side_effect=AssertionError('任务客观题不应调用模型')) as model, \
                patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
            run_exam_grading(self.user.pk, response.data['exam_id'])
            run_exam_grading(self.user.pk, response.data['exam_id'])
            model.assert_not_called()
        self.task.refresh_from_db()
        data = task_data(self.task)
        task_data(self.task)
        self.assertEqual(data['status'], 'completed')
        self.assertIsNotNone(data['review_due_at'])
        self.assertNotIn('results', data['summary'])
        self.assertNotIn('correct_answer', str(data))
        event = ProjectLearningEvent.objects.get(kind='assessment')
        self.assertEqual(event.content['label_source'], 'objective_answer_key')
        self.assertEqual(event.content['outcome'], 'success')
        self.assertEqual(UserQuestionStatus.objects.get(user=self.user, question=self.question).reps, 1)
        from quizzes.memorix.snapshot_trainer import _load_institution_sequences
        self.question.knowledge_point = KnowledgePoint.objects.create(name='后加的考点', level='kp')
        self.question.save(update_fields=['knowledge_point'])
        now = timezone.now()
        attempt, = read_mastery_attempts(self.user, as_of=now)
        self.assertEqual(attempt.knowledge_point_ids, ())
        self.assertEqual(_load_institution_sequences(None, now)[self.user.pk][0][1], (f'q:{self.question.pk}',))
        self.assertEqual(self.submit(learning_task_id=None).status_code, 400)

    def test_assisted_grade_is_weighted_only_in_personal_history(self):
        extra = KnowledgePoint.objects.create(name='函数定义域', level='kp')
        self.question.additional_knowledge_points.add(extra)
        response = self.submit(assistance='hint')
        self.question.additional_knowledge_points.clear()
        with patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
            run_exam_grading(self.user.pk, response.data['exam_id'])
        event = ProjectLearningEvent.objects.get(kind='assessment')
        self.assertEqual((event.content['assistance'], event.content['outcome']), ('hint', 'success'))
        self.assertFalse(UserQuestionStatus.objects.filter(user=self.user).exists())
        now = timezone.now()
        attempt, = read_mastery_attempts(self.user, as_of=now)
        self.assertEqual(attempt.assistance, 'hint')
        self.assertFalse(graded_results_at(now).exists())
        self.assertEqual(attempt.knowledge_point_ids, (extra.pk,))
        self.task.delete()
        self.assertFalse(graded_results_at(now).exists())

    def test_certified_help_overrides_independent_for_mastery_only(self):
        with patch('ai_assistant.services.facts.learning_diagnostics.read_sources',
                   return_value={str(self.task.pk): {'deliveries': {'hint': {}}}}):
            response = self.submit()
        self.assertEqual(self.submit().data['exam_id'], response.data['exam_id'])
        with patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
            run_exam_grading(self.user.pk, response.data['exam_id'])
        self.assertEqual(ProjectLearningEvent.objects.get(kind='assessment').content['assistance'], 'independent')
        from ai_assistant.services.facts.learning_task_evidence import formal_observations
        with patch('ai_assistant.services.learning_task_evidence.has_learning_feature', return_value=True):
            rows, _ = formal_observations(self.project, self.version.pk)
        self.assertEqual(rows[0]['assistance'], 'unknown')
        self.assertFalse(UserQuestionStatus.objects.filter(user=self.user).exists())
        self.assertEqual(read_mastery_attempts(self.user, as_of=timezone.now()), [])

    @patch('ai_assistant.services.learning_task_evidence.has_learning_feature', return_value=True)
    def test_historical_round_keeps_each_rubric_and_deduplicates_across_versions(self, access):
        from ai_assistant.services.facts.learning_tasks import task_states
        from ai_assistant.services.state.knowledge.learning_continuity import formal_observations
        self.version.snapshot['nodes'][0]['prerequisites'] = []
        self.version.save(update_fields=['snapshot'])

        def round_for(version, prompt):
            self.state.plan['knowledge_path']['version_id'] = version.pk
            self.state.save(update_fields=['plan'])
            tasks = [create_task(self.project, {**self.arguments, 'version_id': version.pk, 'question_ids': [],
                'definition': {'prompt': text, 'response_type': 'objective', 'reference_answer': 'A',
                               'options': {'A': '自变量', 'B': '函数值'}, 'criteria': ['按标准答案比对。']}})
                     for text in ('函数输入称为什么？', prompt)]
            self.project.learning_events.create(kind='block_assessment', content={
                'version_id': version.pk, 'node_id': 'domain', 'block_id': 7,
                'items': [{'task_id': str(task.pk), 'membership_type': 'core'} for task in tasks]})
            for task in reversed(tasks):
                self.task = task
                response = self.submit(answers=[{'question_id': 0, 'answer': 'A'}])
                with patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
                    run_exam_grading(self.user.pk, response.data['exam_id'])

        round_for(self.version, '函数中哪些量作为输入？')
        new = LearningKnowledgeVersion.objects.create(knowledge_map=self.version.knowledge_map,
            revision=2, snapshot=self.version.snapshot)
        round_for(new, '哪一个量可以独立变化？')
        rows, verified, _ = formal_observations(self.project, new.pk)
        self.assertEqual((len(verified['events']), verified['repeated_questions']), (4, 1))
        row, = rows
        self.assertEqual(row['version_id'], self.version.pk)
        self.assertTrue(row['question'].startswith('函数输入称为什么？'))
        self.assertIn('第2题', row['rubric'])
        summaries = [t['summary'] for t in task_states(self.project, self.state) if t['summary']]
        self.assertEqual({summary['label_source'] for summary in summaries}, {'objective_answer_key'})

    def test_snapshot_scope_ownership_and_active_plan(self):
        with patch('ai_assistant.services.learning_tasks.has_learning_feature', return_value=False):
            self.assertEqual(task_data(self.task)['status'], 'unavailable')
            self.assertEqual(task_data(self.task)['payload']['questions'], [])
            with self.assertRaises(PermissionDenied):
                create_task(self.project, self.arguments)
        self.question.correct_answer = 'B'
        self.question.save(update_fields=['correct_answer'])
        self.assertEqual(self.submit().status_code, 400)
        self.assertFalse(QuizExam.objects.exists())
        self.state.status = 'paused'
        self.state.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            create_task(self.project, self.arguments)
        other = User.objects.create_user(username='task_other')
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(f'/api/ai/projects/{self.project.pk}/learning/tasks/{self.task.pk}/').status_code, 404)
        with override_settings(UNIMIND_CONTENT_INSTITUTION_ID=123):
            unavailable = task_data(self.task)
            self.assertEqual(unavailable['status'], 'unavailable')
            self.assertEqual(unavailable['payload']['questions'], [])
        self.client.force_authenticate(self.user)
        self.user.delete()
        self.assertFalse(ProjectLearningTask.objects.exists())

    def test_partial_grading_retry_keeps_completed_results_once(self):
        from quizzes.ai_workflow import _grade_answer
        another = Question.objects.create(text='函数的输出是什么？', options=['输入', '函数值'], correct_answer='B')
        self.task = create_task(self.project, {**self.arguments, 'question_ids': [self.question.pk, another.pk]})
        response = self.submit(answers=[{'question_id': self.question.pk, 'answer': 'A'}, {'question_id': another.pk, 'answer': 'B'}])
        exam_id = response.data['exam_id']
        def fail_second(question, answer, **kwargs):
            if question.pk == another.pk:
                raise RuntimeError('synthetic transient failure')
            return _grade_answer(question, answer, **kwargs)
        with patch('quizzes.ai_workflow._grade_answer', side_effect=fail_second), patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
            run_exam_grading(self.user.pk, exam_id)
        self.task.refresh_from_db()
        self.assertEqual(task_data(self.task)['status'], 'partial')
        self.assertEqual(ProjectLearningEvent.objects.filter(kind='assessment').count(), 1)
        with patch('quizzes.views_exam.dispatch_exam_grading'), self.captureOnCommitCallbacks(execute=True):
            retried = self.client.post(f'/api/quizzes/exams/{exam_id}/retry/', {}, format='json')
        self.assertEqual(retried.status_code, 202)
        with patch('quizzes.ai_workflow._queue_experience_verification'), self.captureOnCommitCallbacks(execute=True):
            run_exam_grading(self.user.pk, exam_id)
        self.task.refresh_from_db()
        self.assertEqual(task_data(self.task)['status'], 'completed')
        self.assertEqual(ProjectLearningEvent.objects.filter(kind='assessment').count(), 2)
        self.assertEqual(list(UserQuestionStatus.objects.filter(user=self.user).values_list('reps', flat=True)), [1, 1])
