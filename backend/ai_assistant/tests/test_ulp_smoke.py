"""End-to-end smoke checks for the opt-in teaching unit."""
from datetime import datetime, timedelta

from django.utils import timezone
from rest_framework.test import APITestCase

from ai_assistant.models import ConversationProject, ProjectSource, ProjectSourceChunk
from users.models import CourseStudentStatus, Institution, User
from users.models_workspace import Workspace, WorkspaceMembership
from users.workspaces.identity import select_learner


class UnitSmoke(APITestCase):
    queue = '/api/ai/ulp/reviews/'

    def start(self, user):
        self.client.force_authenticate(user)
        self.project = ConversationProject.objects.create(user=user, name='试教')
        self.url = f'/api/ai/projects/{self.project.pk}/learning/ulp/'
        self.state = self.client.get(self.url).data

    def act(self, action, **kwargs):
        data = {'action': action, 'revision': self.state['revision'], 'material': self.state['index'],
                'unit': self.state['unit'], **kwargs}
        response = self.client.post(self.url, data, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.state = response.data

    def test_scaffold_revision_and_fresh_material(self):
        user = User.objects.create_user(username='learner')
        CourseStudentStatus.objects.create(user=user, is_course_student=True)
        self.start(user)
        self.assertNotIn('reflection', self.state)
        self.assertEqual(self.client.get(self.url + '?material=1').status_code, 400)
        self.act('draft', report='初稿')
        self.assertEqual(self.client.get(self.url).data['draft']['report'], '初稿')
        self.act('help', support='hint', report='初稿')
        self.assertEqual(self.state['draft']['report'], '初稿')
        stale = {'unit': self.state['unit'], 'material': 0, 'revision': 0, 'action': 'draft'}
        self.assertEqual(self.client.post(self.url, stale, format='json').status_code, 409)
        self.act('submit', report='修订', answers=['18', '18'], self_reported='independent')
        self.assertTrue(self.state['attempts'][0]['assisted'])
        self.assertEqual(self.state['next']['module'], 'contrast')
        self.act('submit', report='二稿', answers=['18', '0'], self_reported='independent')
        self.assertEqual(self.state['next']['module'], 'transfer')
        first, revised = self.client.get(self.url).data['attempts']
        self.assertEqual(revised['previous'], first['id'])
        self.assertTrue(revised['assisted'])
        self.state = self.client.get(self.url + '?material=1').data
        self.assertTrue(self.state['report_first'])
        self.act('seal', report='总量与人数变化方向不同')
        changed = {**stale, 'material': 1, 'revision': self.state['revision'], 'report': '另一个版本'}
        self.assertEqual(self.client.post(self.url, changed, format='json').status_code, 400)
        self.act('submit', answers=['50', '-10'], report=self.state['sealed'], self_reported='independent')
        self.assertFalse(self.state['attempts'][0]['assisted'])
        self.assertEqual(self.state['next']['module'], 'verify')
        self.assertEqual(self.client.get(self.url).data['index'], 1)
        self.state = self.client.get(self.url + '?material=2').data
        self.act('help', support='reference', reference=1)
        self.act('seal', report='第三份')
        self.act('submit', report='第三份', answers=['-10', '20'], self_reported='independent')
        self.assertTrue(self.state['attempts'][0]['assisted'])
        self.assertFalse(self.project.learning_tasks.exists())
        outsider = User.objects.create_user(username='outsider')
        CourseStudentStatus.objects.create(user=outsider, is_course_student=True)
        self.client.force_authenticate(outsider)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_reading_binds_quote_to_selected_project_revision(self):
        user = User.objects.create_user(username='reader')
        CourseStudentStatus.objects.create(user=user, is_course_student=True)
        self.start(user)
        source = ProjectSource.objects.create(project=self.project, user=user, source_type='text', title='资料', status='ready')
        chunk = ProjectSourceChunk.objects.create(source=source, chunk_index=0, content='这次调查有三十人参加。')
        url = self.url + f'?chunk={chunk.pk}'
        self.state = self.client.get(url).data
        self.act('submit', chunk=chunk.pk, report='样本较小', answers=['三百人'])
        self.assertFalse(self.state['attempts'][0]['checks'][0]['correct'])
        self.act('submit', chunk=chunk.pk, report='样本较小', answers=['三十人'])
        self.assertEqual(self.state['next']['module'], 'verify')
        from ai_assistant.services.state.rsi.rsi_dataset import ulp_replay
        index = ulp_replay(self.project, timezone.now())['criterion_index']
        quotes = [ref for refs in index.values() for ref in refs if ref['kind'] == 'quote']
        self.assertEqual([ref['correct'] for ref in quotes], [False, True])
        self.assertNotIn('三十人', str(index))
        chunk.content = '换版'
        chunk.save()
        self.assertEqual(self.client.get(url).data['attempts'], [])
        self.assertEqual(ulp_replay(self.project, timezone.now())['criterion_index'], {})
        source.is_selected = False
        source.save()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_automatic_workspace_review_stays_on_original(self):
        def space(name):
            return Workspace.objects.create(institution=Institution.objects.create(name=name, slug=name),
                service_ends_on=timezone.localdate() + timedelta(days=1), max_students=2)

        def learner(name, workspace, role):
            user = User.objects.create_user(username=name)
            from users.workspaces.testing import grant_workspace_service
            member = WorkspaceMembership.objects.create(user=user, workspace=workspace, role=role)
            if role != 'admin':
                grant_workspace_service(member)
            return select_learner(user, workspace.pk)

        workspace = space('first')
        student = learner('student', workspace, 'student')
        admin = learner('reviewer', workspace, 'admin')
        self.start(student)
        self.assertEqual(self.client.get(self.queue).status_code, 403)
        self.act('draft', report='仅草稿')
        self.client.force_authenticate(admin)
        self.assertEqual(self.client.get(self.queue).data['items'], [])
        self.client.force_authenticate(student)
        self.act('submit', report='送审', answers=['18', '0'])
        self.assertIsNone(self.state['attempts'][0]['assisted'])
        self.client.force_authenticate(learner('other', space('second'), 'admin'))
        self.assertEqual(self.client.get(self.queue).data['items'], [])
        self.client.force_authenticate(admin)
        item, = self.client.get(self.queue).data['items']
        self.assertEqual(item['report'], '送审')
        payload = {'attempt': item['id'], 'quote': '送审', 'evidence': 'causality', 'decision': 'pending', 'note': '核对可比条件'}
        self.assertEqual(self.client.post(self.queue, payload, format='json').status_code, 200)
        self.assertEqual(self.client.get(self.queue).data['items'][0]['earlier']['note'], payload['note'])
        self.client.force_authenticate(student)
        self.state = self.client.get(self.url).data
        self.assertIn('考试周', self.state['next']['cue'])
        self.act('submit', report='新版本', answers=['18', '0'])
        self.client.force_authenticate(admin)
        self.assertEqual([row['report'] for row in self.client.get(self.queue, {'queue': 'new'}).data['items']], ['新版本'])
        self.assertEqual([row['id'] for row in self.client.get(self.queue, {'queue': 'later'}).data['items']], [item['id']])
        payload.update(decision='pass', note='建议可行')
        self.assertEqual(self.client.post(self.queue, payload, format='json').status_code, 200)
        self.assertEqual(self.client.post(self.queue, payload, format='json').status_code, 404)
        self.assertEqual([item['report'] for item in self.client.get(self.queue).data['items']], ['新版本'])
        self.client.force_authenticate(student)
        first, second = self.client.get(self.url).data['attempts']
        self.assertEqual(first['review']['earlier']['note'], '核对可比条件')
        self.assertEqual(first['review']['note'], '建议可行')
        self.assertIsNone(second['review'])
        from ai_assistant.services.state.rsi.rsi_dataset import ulp_replay
        from ai_assistant.services.decision.ulp import next_activity
        self.assertEqual(next_activity(first['checks'], None, first['review'])['module'], 'contrast')
        passed = {'evidence': 'pass', 'decision': 'pass'}
        self.assertEqual(next_activity(first['checks'], None, passed)['module'], 'transfer')
        self.assertEqual(next_activity(first['checks'], False, passed)['module'], 'complete')
        index = ulp_replay(self.project, timezone.now())['criterion_index']
        decisions = [ref for refs in index.values() for ref in refs if ref.get('field') == 'decision']
        self.assertEqual([(row['event_id'], row['verdict']) for row in decisions],
                         [(first['id'], 'pass'), (second['id'], None)])


class GraphTeachingSmoke(APITestCase):
    def test_teaching_prompt(self):
        from ai_assistant.services.runtime.workbench_grounding import workbench_prompt
        prompt = workbench_prompt('ulp_teach.txt')
        for term in ('小宇', 'last_observation', 'result', 'focus', 'criterion', 'evidence_quote'):
            self.assertIn(term, prompt)
        self.assertNotIn('from django', prompt)

    def test_feedback_and_followup_are_independent_but_verification_needs_a_task(self):
        from unittest.mock import patch
        from ai_assistant.services.runtime.ulp_teach import TeachingUnavailable, _normalize_turn, propose_turn

        explanation = dict(module='explain', prompt='', message='用总数作分母。', feedback='none')
        self.assertEqual(_normalize_turn(explanation.copy(), {})['feedback'], 'end')
        exercise = {**explanation, 'module': 'verify', 'prompt': '求占比'}
        self.assertEqual(_normalize_turn(exercise.copy(), {}), exercise)

        context = {'request': 'reply', 'current': 1, 'candidates': [{'id': 1}], 'allowed': ['contrast', 'verify', 'feedback'], 'bridges': [],
                   'recent': [], 'recheck': None}
        answer = {'module': 'contrast', 'block': 1, 'followup': 'none', 'message': '同样是十人，分母不同，占比不同。',
                  'prompt': '', 'aid': 'none', 'feedback': 'end', 'result': 'unobserved', 'focus': '',
                  'variation': '分母', 'criterion': '正确选择分母', 'bridge_id': 0, 'retention_goal': '', 'evidence_quote': ''}
        with patch('ai_assistant.services.runtime.ulp_teach.model_provider_configured', return_value=True), \
                patch('ai_engine.service.AIEngine.structured_output', return_value=answer):
            self.assertEqual(propose_turn(context)['prompt'], '')
            answer['prompt'] = '那换成二十人呢？'
            self.assertEqual(propose_turn(context)['prompt'], '')
            answer['followup'] = 'requested'
            self.assertEqual(propose_turn(context)['prompt'], answer['prompt'])
            answer['module'] = 'verify'
            self.assertEqual(propose_turn(context)['prompt'], answer['prompt'])
            answer['prompt'] = ''
            with self.assertRaises(TeachingUnavailable):
                propose_turn(context)
            context['pending_task'] = {'module': 'produce', 'prompt': '复述一遍。'}
            answer.update(task_relation='answer', followup='none', prompt='那换成二十人呢？')
            feedback = propose_turn(context)
            self.assertEqual((feedback['module'], feedback['message'], feedback['prompt']),
                             ('feedback', answer['message'], ''))
            answer['followup'] = 'agreed'
            self.assertEqual(propose_turn(context)['prompt'], answer['prompt'])

    def test_optional_review_cannot_crowd_out_the_current_request(self):
        from unittest.mock import patch
        from ai_assistant.services.runtime.ulp_teach import propose_turn

        context = dict(request='reply', student='只解释半影', candidates=[{'id': 1}], allowed=['explain'],
                       bridges=[], recheck={'prompt': '旧题' * 20000, 'criterion': '旧标准'})
        answer = dict(block=1, module='explain', followup='none', message='半影是部分遮光区。', prompt='', aid='none',
                      feedback='after', result='unobserved', focus='', variation='', criterion='', bridge_id=0,
                      retention_goal='', evidence_quote='')
        with patch('ai_assistant.services.runtime.ulp_teach.model_provider_configured', return_value=True), \
                patch('ai_assistant.services.runtime.ulp_teach.chat_input_budget', return_value=16000), \
                patch('ai_engine.service.AIEngine.structured_output', return_value=answer) as generate:
            used = {}
            propose_turn(context, used=used, review_refs={'1': ['old', 'version', 'quote']})
            self.assertFalse(used)
            generate.assert_called_once()
            sent = generate.call_args.kwargs['messages'][-1]['content']
            self.assertIn('只解释半影', sent)
            self.assertNotIn('旧题', sent)
            self.assertNotIn('practice_relation', generate.call_args.kwargs['schema']['properties'])
            check = dict(observation={'focus': '能判断光源方向'}, source_refs={'2': ['visible', 'v', 'digest']})
            history = [dict(text='长文' * 20000, intent='reply', turn={})]
            propose_turn(context, history=history, used=used, previous_check=check)
            sent = generate.call_args.kwargs['messages'][-1]['content']
            self.assertIn('能判断光源方向', sent)
            self.assertNotIn('长文', sent)
            self.assertEqual(used, check['source_refs'])
            history[0].update(turn=dict(message='两盏灯只遮住一盏。', criterion='隐藏标准'),
                              source_refs={'3': ['lesson', 'v', 'digest']})
            propose_turn(context, history=history, used=used)
            sent = generate.call_args.kwargs['messages'][-1]['content']
            self.assertIn('两盏灯只遮住一盏', sent)
            self.assertIn('student_omitted', sent)
            self.assertNotIn('长文', sent)
            self.assertNotIn('隐藏标准', sent)
            self.assertIn('3', used)
            history[0]['withheld'] = True
            propose_turn(context, history=history, used={})
            self.assertNotIn('两盏灯只遮住一盏', generate.call_args.kwargs['messages'][-1]['content'])

    def test_complete_dialogue_is_not_a_grade_or_an_incomplete_tool_call(self):
        from unittest.mock import patch
        from ai_assistant.services.runtime.ulp_teach import TeachingUnavailable, propose_turn
        context = {'request': 'reply', 'current': 1, 'candidates': [{'id': 1}], 'allowed': ['feedback'],
                   'pending_task': {'module': 'verify', 'prompt': '原题'}, 'bridges': [], 'recheck': None}
        reply = {'finish_reason': 'stop', 'message': {'content': 'May I see your reservation?'}}
        with patch('ai_assistant.services.runtime.ulp_teach.model_provider_configured', return_value=True), \
                patch('ai_assistant.services.ulr_config.standalone_ulr', return_value=True), \
                patch('ai_engine.service.AIEngine.call_provider', return_value={'choices': [reply]}):
            result = propose_turn(context)
            self.assertEqual(result['result'], 'unobserved')
            self.assertTrue(result['interrupted'])
            self.assertEqual(result['criterion_status'], 'unchecked')
            context.update(pending_task=None, recheck={'prompt': '旧题', 'criterion': '核对'})
            self.assertEqual(propose_turn(context)['practice_relation'], 'no_practice')
            reply['finish_reason'] = 'length'
            with self.assertRaises(TeachingUnavailable):
                propose_turn(context)
            reply['finish_reason'] = 'stop'
            reply['message']['content'] = '{"module": "verify"'
            with self.assertRaises(TeachingUnavailable):
                propose_turn(context)

    def test_work_is_scoped_to_student_and_visible_help(self):
        from ai_assistant.services.runtime.ulp_teach import _normalize_turn
        from ai_assistant.services.decision.ulp import observation, schedule_review, teaching_context

        text = '以40为分母，14÷40=45%'
        task = dict(block=1, module='verify', aid='none', prompt='图册占比是多少？', criterion='14÷40=35%')
        state = dict(history=[dict(turn=task, intent='try')], goal='占比', requirements={}, reviews={},
                     blocks={1: dict(points=[], pitfalls=[], parents=[], children=[])}, bridges={})
        ctx = teaching_context(state, 1, 'reply', text, None)
        method = dict(action='选择分母', quote='以40为分母', basis='attempt', help_quote='', result='progress')
        calc = dict(action='计算占比', quote='14÷40=45%', basis='attempt', help_quote='', result='gap')
        answer = dict(criterion_status='valid', task_relation='answer', result='gap', focus='除法', evidence_quote=text)

        def observe(*parts):
            reply = _normalize_turn(dict(answer, work=list(parts)), ctx)
            return observation(state, 'reply', reply, text)

        mixed = observe(method, calc)
        self.assertFalse(mixed['checked'])
        self.assertIsNone(schedule_review(state, 1, mixed, timezone.now()))
        self.assertEqual([p['result'] for p in mixed['work']], ['progress', 'gap'])
        self.assertEqual(teaching_context(state, 1, 'reply', '继续', mixed)['last_observation'], mixed)
        self.assertIsNone(observe({**calc, 'quote': '14÷40=35%'}))
        self.assertIsNone(observe({'quote': text}))
        copied = {**method, 'basis': 'provided', 'help_quote': '以40为分母'}
        # An internal criterion or current feedback is not visible prior help.
        self.assertEqual(observe({**copied, 'help_quote': task['criterion']})['condition'], 'unknown')
        task['message'] = '以40为分母，自己算。'
        self.assertIsNone(observe(copied))
        assisted = observe(copied, calc)
        self.assertEqual(assisted['condition'], 'assisted')
        self.assertFalse(assisted['checked'])

    def test_pause_preserves_task_and_observations_need_student_evidence(self):
        from ai_assistant.services.decision.ulp import observation, teach
        from ai_assistant.views_ulp import teaching_page
        task = {'block': 1, 'module': 'verify', 'aid': 'none', 'prompt': '哪个更大？', 'criterion': '比较面积'}
        state = {'history': [{'paused_task': task, 'turn': {'block': 1, 'module': 'pause', 'prompt': ''}}]}
        state.update(unit='test', revision=2, blocks={1: {'source': '提示', 'parents': [], 'children': []}})
        page = teaching_page(state, 1).data
        self.assertIsNone(page['source'])
        self.assertEqual(page['history'], [])
        self.assertEqual(teach(state, {'module': 'resume'}, {}), task)
        answer = {'result': 'progress', 'evidence_quote': '左边', 'focus': '比较面积', 'criterion_status': 'valid'}
        self.assertIsNone(observation(state, 'reply', answer, '先不答'))
        self.assertTrue(observation(state, 'reply', answer, '我选左边')['checked'])
        invalid = {**answer, 'task_relation': 'answer', 'criterion_status': 'invalid', 'result': 'gap'}
        self.assertIsNone(observation(state, 'reply', invalid, '我选左边'))

    def test_hint_pause_resume_and_source_withdrawal(self):
        from unittest.mock import patch
        from ai_assistant.services.facts.ulp import write_event
        from ai_assistant.services.runtime.ulp_teach import commit_teaching, plan_teaching, teaching_content
        from ai_assistant.services.runtime.ulp_review import review_explanation
        from ai_assistant.services.state.project_state import LearningConflict
        from ai_assistant.services.state.ulp import teaching_history, teaching_state
        from knowledge_builder.models import BlockEdge, KnowledgeTreeBuild, SourceAlignment

        user = User.objects.create_user(username='lesson_context')
        project = ConversationProject.objects.create(user=user, name='练习')
        build = KnowledgeTreeBuild.objects.create(project=project, created_by=user, subject='占比', status='COMPLETED')
        block = build.blocks.create(code='A', short_title='整体')
        parent = build.blocks.create(code='B', short_title='分数')
        BlockEdge.objects.create(build=build, from_block=parent, to_block=block, edge_kind='unidirectional')
        source = ProjectSource.objects.create(project=project, user=user, source_type='text', title='日志', status='ready')
        chunk = ProjectSourceChunk.objects.create(source=source, chunk_index=0, content='原始记录')
        SourceAlignment.objects.create(build=build, block=block, project_source=source, source_chunk=chunk,
                                       excerpt_quote=chunk.content, is_verified=True)
        task = {'block': block.pk, 'module': 'verify', 'message': '原始记录', 'prompt': '确定分母', 'aid': 'none'}
        data = {'unit': teaching_state(project, build.pk)['unit'], 'block': block.pk, 'intent': 'reply', 'text': '我想自己做'}
        write_event(project, 'ulp_activity', {**data, 'action': 'teach', 'turn': task, 'source_refs': {}})
        for text, module, relation in [('先用别的例子讲分数', 'explain', 'help'), ('提示一下', 'explain', 'help'),
                                       ('先停', 'pause', 'aside'), ('继续原题', 'resume', 'aside')]:
            state = teaching_state(project, build.pk)
            proposal = {**task, 'module': module, 'task_relation': relation, 'prompt': '', 'variation': '',
                        'feedback': 'end', 'result': 'unobserved', 'message': '结合原始记录。'}
            if text == '先用别的例子讲分数':
                proposal.update(block=parent.pk, aid='partial')
            with patch('ai_assistant.services.runtime.ulp_teach.propose_turn', return_value=proposal), \
                    patch('ai_engine.service.AIEngine.structured_output', return_value={'edits': []}) as check:
                plan = plan_teaching(project, state, {**data, 'text': text})
                if proposal['block'] == parent.pk:
                    self.assertIn('current_task', check.call_args.kwargs['messages'][-1]['content'])
            event = commit_teaching(project, state, state, {**data, 'text': text}, plan, text, timezone.now())
            self.assertEqual(plan[0]['pending_task']['prompt'], task['prompt'])
            self.assertEqual(event.content['turn']['block'], block.pk)
            self.assertIsNone(event.content['observation'])
        self.assertEqual(event.content['turn'], {**task, 'aid': 'partial'})
        state = teaching_state(project, build.pk)
        solution = {**proposal, 'module': 'explain', 'task_relation': 'solution', 'message': '分母是总数。'}
        data = {**data, 'text': '直接讲答案'}
        check = {'edits': [{'before': '总数', 'after': '同一范围内的总数'}]}
        with patch('ai_assistant.services.runtime.ulp_teach.propose_turn', return_value=solution), \
                patch('ai_engine.service.AIEngine.structured_output', return_value=check):
            plan = plan_teaching(project, state, data)
        self.assertEqual(teaching_content(plan[2]), '分母是同一范围内的总数。')
        event = commit_teaching(project, state, state, data, plan, 'solution', timezone.now())
        self.assertNotIn('paused_task', event.content)
        self.assertEqual(event.content['turn']['aid'], 'demo')
        self.assertIsNone(event.content['observation'])
        self.assertEqual(event.content['content_check'], 'corrected')
        self.assertEqual(event.content['turn'], plan[2])
        state = teaching_state(project, build.pk)
        state['used_sources'] = state['source_refs']
        source.is_selected = False
        source.save(update_fields=['is_selected'])
        with patch('ai_engine.service.AIEngine.structured_output') as review:
            with self.assertRaises(LearningConflict):
                review_explanation(project, state, plan[0], solution)
            review.assert_not_called()
        state = teaching_state(project, build.pk)
        self.assertNotIn('原始记录', str(state['history'][-1]))
        history = teaching_history(project, state)
        self.assertEqual(next(history)['text'], '直接讲答案')
        self.assertEqual(next(history)['text'], '继续原题')

    def test_review_keeps_student_conditions_and_visible_corrections(self):
        import json
        from unittest.mock import patch
        from ai_assistant.services.runtime.ulp_review import review_explanation

        state = dict(unit='ulp-live:1:v', revision=2, blocks={1: dict(title='方差', source=None)},
                     used_sources={}, source_refs={})
        task = dict(block=1, message='数据为 1、2、3。', prompt='求方差。', criterion='隐藏答案')
        context = dict(current=1, student='现在除以几？', pending_task=task,
                       recent=[dict(student='', teacher=dict(block=1, message='先看三个数。')),
                               dict(student='视作总体。', teacher=task),
                               dict(student='帮我算均值', teacher=dict(block=1, message='均值为2。'))],
                       project_dialogue=[dict(role='user', content='改成样本，要求无偏估计。')])
        draft = dict(block=1, module='explain', prompt='', message='除以2。', result='unobserved')
        with patch('ai_assistant.services.runtime.ulp_review.teaching_state', return_value=state), \
                patch('ai_engine.service.AIEngine.structured_output', return_value={'edits': []}) as check:
            review_explanation(None, state, context, draft)
        schema = check.call_args.kwargs['schema']
        self.assertIn('discard_assessment', schema['properties'])
        self.assertNotIn('discard_assessment', schema['required'])
        packet = json.loads(check.call_args.kwargs['messages'][-1]['content'])
        self.assertEqual(packet['earlier'][0], dict(role='assistant', content='先看三个数。'))
        self.assertEqual(packet['earlier'][1], dict(role='user', content='视作总体。'))
        self.assertEqual(packet['previous'], '均值为2。')
        self.assertEqual(packet['pending_task'], '数据为 1、2、3。\n求方差。')
        self.assertEqual(packet['project_dialogue'], context['project_dialogue'])
        self.assertNotIn('隐藏答案', str(packet))

    def test_only_complete_exact_answers_can_skip_review(self):
        from ai_assistant.services.runtime.ulp_arithmetic import arithmetic_evidence, calculation, matches_answer

        self.assertTrue(matches_answer(calculation('（0.1＋0.2）×10＝？'), '(0.1+0.2)×10 = 0.3×10 = 3。'))
        problem = calculation('5/12+7/18=?')
        self.assertTrue(matches_answer(problem, '29/36'))
        self.assertEqual(arithmetic_evidence(problem[1]), dict(fraction='29/36', decimal_prefix='0.80', repeating_digits='5'))
        for question, answer in [('1+2=?', '1+2=4=3'), ('1+2=?', '2+1=3'), ('1+2=?', '3，因为…'),
                                 ('1/3=?', '0.33'), ('1/0=?', '0'), ('2**3=?', '8'), ('1+2', '3')]:
            self.assertFalse(matches_answer(calculation(question), answer))

    def test_calculation_does_not_bypass_an_active_task_or_publish_a_known_error_on_timeout(self):
        from unittest.mock import patch
        from ai_assistant.services.runtime.ulp_review import review_explanation
        from ai_assistant.services.runtime.ulr_structured import StructuredProviderFailure

        state = dict(unit='ulp-live:1:v', revision=2, blocks={1: dict(title='计算', source=None)},
                     used_sources={}, source_refs={})
        context = dict(request='reply', current=1, student='7×8=?', pending_task=None)
        draft = dict(block=1, module='explain', prompt='', message='56', result='unobserved', arithmetic_mode='exact_base10')
        with patch('ai_assistant.services.runtime.ulp_review.teaching_state', return_value=state), \
                patch('ai_engine.service.AIEngine.structured_output', side_effect=StructuredProviderFailure('timeout')) as check:
            self.assertEqual(review_explanation(None, state, context, draft)['content_check'], 'calculated')
            check.assert_not_called()
            result = review_explanation(None, state, context, {**draft, 'message': '57'})
            self.assertIn('56', result['message'])
            self.assertEqual(result['content_check'], 'unchecked')
            check.side_effect = None
            check.return_value = {'edits': []}
            self.assertIn('56', review_explanation(None, state, context, {**draft, 'message': '57'})['message'])
            other = {**draft, 'arithmetic_mode': 'other_or_unsure', 'message': '10'}
            binary = review_explanation(None, state, {**context, 'student': '1+1=?'}, other)
            self.assertEqual(binary['message'], '10')
            check.side_effect = StructuredProviderFailure('timeout')
            context['pending_task'] = dict(prompt='只给提示')
            self.assertEqual(review_explanation(None, state, context, draft)['content_check'], 'unchecked')

    def test_explanation_edits_must_match_the_original_once(self):
        from ai_assistant.services.runtime.ulp_review import _apply_edits

        edits = [dict(before='甲', after='乙'), dict(before='乙', after='丙')]
        self.assertEqual(_apply_edits('甲和乙', edits), '乙和丙')
        self.assertIsNone(_apply_edits('甲和甲乙', edits))
        self.assertIsNone(_apply_edits('只有甲', edits))
        self.assertIsNone(_apply_edits('甲乙', edits + [dict(before='甲乙', after='丁')]))

    def test_review_cannot_promote_or_grade_an_unchecked_answer(self):
        from unittest.mock import patch
        from ai_assistant.services.runtime.ulp_review import review_explanation
        from ai_assistant.services.runtime.ulr_structured import StructuredProviderFailure

        state = dict(unit='ulp-live:1:v', revision=2, blocks={1: dict(title='史料', source=None)},
                     history=[], used_sources={}, source_refs={})
        context = dict(current=1, student='请替我写一段分析。', pending_task=None)
        draft = dict(block=1, module='feedback', prompt='', message='史料不足以证明因果。',
                     result='gap', focus='误认因果', evidence_quote='替我写一段分析')
        with patch('ai_assistant.services.runtime.ulp_review.teaching_state', return_value=state), \
                patch('ai_engine.service.AIEngine.structured_output') as check:
            check.return_value = {'edits': [], 'discard_assessment': True}
            self.assertEqual(review_explanation(None, state, context, draft)['result'], 'unobserved')
            check.side_effect = StructuredProviderFailure('timeout')
            result = review_explanation(None, state, context, draft)
            self.assertEqual((result['message'], result['result'], result['content_check']),
                             (draft['message'], 'unobserved', 'unchecked'))

    def test_progress_uses_only_visible_evidence(self):
        from knowledge_builder.models import KnowledgeTreeBuild, SourceAlignment
        from ai_assistant.services.state.ulp import block_evidence, teaching_progress, teaching_state

        user = User.objects.create_user(username='scope')
        project = ConversationProject.objects.create(user=user, name='记录')
        build = KnowledgeTreeBuild.objects.create(project=project, created_by=user, subject='观察', status='COMPLETED')
        block = build.blocks.create(code='A', short_title='观察').pk
        source = ProjectSource.objects.create(project=project, user=user, source_type='text', title='日志', status='ready')
        chunk = ProjectSourceChunk.objects.create(source=source, chunk_index=0, content='清晨，树影在右侧。')
        SourceAlignment.objects.create(build=build, block_id=block, project_source=source, source_chunk=chunk,
                                       excerpt_quote='树影在右侧', is_verified=True)
        state = teaching_state(project, build.pk)
        data = dict(unit=state['unit'], action='teach', block=block, intent='reply', text='左边',
                    turn=dict(module='feedback', block=block, prompt=''))
        project.learning_events.create(kind='ulp_activity', content=dict(data, source_refs={},
            observation=dict(result='gap', condition='assisted', checked=False)))
        attempt = project.learning_events.create(kind='ulp_activity', content=dict(data, source_refs=state['source_refs'],
            observation=dict(result='progress', condition='no_in_app_hint', checked=True)))
        self.assertEqual(teaching_progress(project, build.pk, None)[block]['ulp'], 'applied')
        # A guided attempt and another request for help cannot erase a completed variation.
        project.learning_events.create(kind='ulp_activity', content=dict(data, source_refs={},
            observation=dict(result='progress', condition='assisted', checked=False)))
        project.learning_events.create(kind='ulp_activity', content=dict(data, source_refs={}, intent='show',
            observation=dict(result='help', condition='assisted')))
        state = teaching_state(project, build.pk)
        evidence = block_evidence(project, state, block)
        self.assertEqual(evidence['observation']['result'], 'progress')
        self.assertEqual(evidence['observation']['condition'], 'assisted')
        self.assertEqual(evidence['previous_check']['source_refs'], state['source_refs'])
        progress = teaching_progress(project, build.pk, None)[block]
        self.assertEqual(progress['ulp'], 'applied')
        self.assertEqual(progress['ulp_observation']['event_id'], attempt.pk)
        source.is_selected = False
        source.save(update_fields=['is_selected'])
        state = teaching_state(project, build.pk)
        evidence = block_evidence(project, state, block)
        self.assertFalse(evidence['previous_check'])
        self.assertEqual(evidence['observation']['condition'], 'assisted')
        self.assertEqual(teaching_progress(project, build.pk, None)[block]['ulp'], 'practice')
        attempt.content.update(conversation_id='removed', source_refs={})
        attempt.save(update_fields=['content'])
        self.assertEqual(teaching_progress(project, build.pk, None)[block]['ulp'], 'practice')
        self.assertFalse(block_evidence(project, teaching_state(project, build.pk), block)['previous_check'])
        for result, expected in [('progress', 'applied'), ('gap', 'practice')]:
            project.learning_events.create(kind='ulp_activity', content=dict(data, source_refs={},
                observation=dict(result=result, condition='no_in_app_hint', checked=True)))
            self.assertEqual(teaching_progress(project, build.pk, None)[block]['ulp'], expected)

    def test_graph_teaching(self):
        from unittest.mock import patch
        from knowledge_builder.models import KnowledgeTreeBuild, BlockEdge
        from users.learning import set_weekly_quota_config
        set_weekly_quota_config(experience_calls=2, course_calls=4)
        user = User.objects.create_user(username='graphlearner')
        CourseStudentStatus.objects.create(user=user, is_course_student=True)
        self.client.force_authenticate(user)
        project = ConversationProject.objects.create(user=user, name='观察')
        build = KnowledgeTreeBuild.objects.create(project=project, created_by=user, subject='观察', status='COMPLETED')
        a, b = [build.blocks.create(code=title, short_title=title, narrative_summary=title, core_question=title + '？')
                for title in ('光源', '阴影')]
        BlockEdge.objects.create(build=build, from_block=a, to_block=b, edge_kind='unidirectional')
        url = f'/api/ai/projects/{project.pk}/learning/ulp/teach/{build.pk}/'
        page = self.client.get(url + f'?block={b.pk}').data
        self.assertEqual(page['parents'][0]['id'], a.pk)
        self.assertIsNone(page['turn'])
        self.assertEqual(page['block'], b.pk)
        payload = {'unit': page['unit'], 'revision': page['revision'], 'block': b.pk, 'intent': 'open'}
        with patch('ai_assistant.services.runtime.ulp_teach.model_provider_configured', return_value=False):
            self.assertEqual(self.client.post(url, payload, format='json').status_code, 503)
            self.assertEqual(self.client.get(url).data['revision'], 0)
        with patch('ai_assistant.services.runtime.ulp_teach.propose_turn',
                   return_value={'block': b.pk, 'module': 'explain', 'message': '固定光源，移动物体。',
                                 'prompt': '影子怎么变？', 'variation': '距离', 'aid': 'demo',
                                 'feedback': 'step', 'result': 'unobserved', 'focus': ''}):
            page = self.client.post(url, payload, format='json').data
            self.assertEqual(page['turn']['aid'], 'demo')
            self.assertEqual(self.client.post(url, payload, format='json').status_code, 409)
            self.assertEqual(self.client.get(url).data['turn'], page['turn'])

        with patch('ai_assistant.services.runtime.ulp_teach.propose_turn') as generate, \
                patch('ai_engine.service.AIEngine.structured_output',
                      return_value={'edits': [], 'discard_assessment': False}) as check:
            generate.return_value = {'block': a.pk, 'module': 'contrast', 'message': '比较两种光源。',
                                     'prompt': '哪个更大？', 'variation': '面积', 'aid': 'partial',
                                     'feedback': 'step', 'result': 'gap', 'focus': '混淆了光源大小与距离',
                                     'evidence_quote': '光源变大了'}
            reply = {**payload, 'intent': 'reply', 'text': '光源变大了', 'revision': page['revision']}
            page = self.client.post(url, reply, format='json').data
            self.assertEqual(page['block'], a.pk)
            self.assertNotIn('result', page['turn'])
            check.assert_called_once()
            self.assertIn('discard_assessment', check.call_args.kwargs['schema']['required'])
            generate.return_value = {**generate.return_value, 'block': b.pk, 'result': 'unobserved', 'focus': ''}
            self.client.post(url, {**payload, 'revision': page['revision']}, format='json')
            context = generate.call_args.args[0]
            self.assertEqual(context['last_observation']['condition'], 'assisted')
            self.assertEqual(context['last_observation']['result'], 'gap')
            self.assertIn('verify', context['allowed'])
            self.assertIn('explain', context['allowed'])

        from ai_assistant.models import AIChatMessage, Bot, Conversation
        from ai_assistant.services.runtime.ulp_teach import plan_chat_teaching
        bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
        connect = {**payload, 'bot_id': bot.pk, 'revision': self.client.get(url).data['revision']}
        chat = self.client.post(url, connect, format='json').data
        self.assertEqual(self.client.post(url, connect, format='json').data, chat)
        messages = list(AIChatMessage.objects.filter(conversation_id=chat['conversation_id']).order_by('pk'))
        self.assertEqual([m.role for m in messages], ['assistant', 'user', 'assistant', 'assistant'])
        self.assertEqual(messages[1].content, '光源变大了')
        self.assertEqual(messages[-1].metadata['ulp']['revision'], connect['revision'])
        self.assertNotIn('focus', messages[2].metadata['ulp'])
        conversation = Conversation.objects.get(conversation_id=chat['conversation_id'])
        question = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=conversation.conversation_id,
                                                role='user', content='请做一个交互实验。')
        with patch('ai_assistant.services.runtime.ulp_teach.propose_turn', return_value={'module': 'agent'}):
            self.assertIsNone(plan_chat_teaching(conversation, messages[-1].metadata['ulp'], question, 'reply'))
        self.assertEqual(self.client.get(url).data['revision'], connect['revision'])

    def test_resume_stays_on_task_when_another_block_is_due(self):
        from unittest.mock import patch
        from knowledge_builder.models import KnowledgeTreeBuild
        from ai_assistant.services.state.ulp import teaching_state

        user = User.objects.create_user(username='resume')
        CourseStudentStatus.objects.create(user=user, is_course_student=True)
        self.client.force_authenticate(user)
        project = ConversationProject.objects.create(user=user, name='写作')
        build = KnowledgeTreeBuild.objects.create(project=project, created_by=user, subject='写作', status='COMPLETED')
        old, current = [build.blocks.create(code=c, short_title=c).pk for c in ('旧题', '初稿')]
        unit = teaching_state(project, build.pk)['unit']
        due = timezone.now() + timedelta(hours=1)
        draft = dict(block=current, module='produce', message='继续初稿', prompt='写一句建议。')
        event = project.learning_events.create(kind='ulp_activity', content=dict(
            action='teach', intent='reply', text='继续', unit=unit, block=old, turn=draft,
            review=dict(block=old, due_at=due.isoformat(), criterion='复查标准', prompt='旧题')))
        from ai_assistant.services.state.ulp import teaching_progress
        progress = teaching_progress(project, build.pk, None)
        self.assertEqual(progress[current]['ulp_resume'], {'unit': unit, 'revision': event.pk})
        self.assertNotIn('ulp_resume', progress.get(old, {}))
        url = f'/api/ai/projects/{project.pk}/learning/ulp/teach/{build.pk}/'
        with patch('ai_assistant.services.decision.ulp.timezone.now', return_value=due + timedelta(days=1)), \
                patch('users.learning.reserve_ai_call') as reserve:
            page = self.client.get(url).data
            self.assertEqual((page['block'], page['turn']), (current, draft))
            self.assertEqual(self.client.get(url, {'block': old}).data['block'], old)
            response = self.client.post(url, dict(unit=unit, revision=event.pk, block=current, intent='open'), format='json')
            self.assertEqual(response.data['turn'], draft)
            reserve.assert_not_called()

    def test_delayed_transfer(self):
        from unittest.mock import patch
        from knowledge_builder.models import KnowledgeTreeBuild
        from ai_assistant.services.decision.ulp import observation, schedule_review, teach, teaching_context
        from ai_assistant.services.state.ulp import teaching_progress, teaching_state
        from ai_assistant.views_ulp import teaching_page

        user = User.objects.create_user(username='returning')
        goal = '以后每次拍照都要会判断光源方向'
        project = ConversationProject.objects.create(user=user, name=goal)
        build = KnowledgeTreeBuild.objects.create(project=project, created_by=user, subject=goal, status='COMPLETED')
        block = build.blocks.create(code='A', short_title='光源').pk
        state = teaching_state(project, build.pk)
        task = {'module': 'verify', 'block': block, 'criterion': '影子在右侧，光源应在左侧',
                'retention_goal': goal, 'aid': 'none', 'prompt': '影子在右侧，光来自哪里？'}
        state['history'] = [{'turn': task}]

        def review_for(text, proposal, at):
            return schedule_review(state, user.pk, observation(state, 'reply', proposal, text), at)

        reply = {'result': 'progress', 'focus': '光源方向', 'evidence_quote': '左边', 'criterion_status': 'valid'}
        now = timezone.now()
        self.assertIsNone(review_for('不知道', reply, now))
        for status in ('unchecked', 'invalid', None):
            self.assertIsNone(review_for('左边', {**reply, 'criterion_status': status}, now))
        review = review_for('左边', reply, now)
        data = {'unit': state['unit'], 'block': block, 'action': 'teach', 'intent': 'reply', 'text': '左边',
                'turn': {'block': block, 'module': 'feedback', 'prompt': ''}, 'review': review}
        data['observation'] = {'result': 'progress', 'condition': 'no_in_app_hint', 'checked': True}
        project.learning_events.create(kind='ulp_activity', content=data)
        self.assertEqual(teaching_progress(project, build.pk, None)[block]['ulp'], 'applied')
        state = teaching_state(project, build.pk)
        self.assertIsNotNone(teaching_page(state).data['turn'])
        later = datetime.fromisoformat(review['due_at']) + timedelta(hours=1)
        with patch('ai_assistant.services.decision.ulp.timezone.now', return_value=later):
            progress = teaching_progress(project, build.pk, None)[block]
            self.assertEqual(progress['ulp'], 'applied')
            self.assertTrue(progress['ulp_review_due'])
            self.assertEqual(teaching_page(state).data['turn'], data['turn'])
            opened = teaching_context(state, block, 'open', '', None)
            self.assertIn('explain', opened['allowed'])
            self.assertIsNone(opened['recheck'])
            context = teaching_context(state, block, 'try', '', None)
            self.assertEqual(context['allowed'], ['verify'])
            turn = teach(state, {**task, 'variation': '换方向', 'prompt': '影子在左侧呢？', 'message': '再看看。',
                                 'feedback': 'after', 'bridge_id': 0, 'criterion': '影子在左侧，光源应在右侧'}, context)
            self.assertEqual(turn['criterion'], '影子在左侧，光源应在右侧')
            self.assertEqual(turn['recheck_of'], review['last_at'])
            chat = teaching_context(state, block, 'reply', '换一道方向题', None)
            self.assertIn('feedback', chat['allowed'])
            self.assertNotIn('recheck_of', teach(state, {**turn, 'bridge_id': 0, 'practice_relation': 'different_skill'}, chat))
            self.assertIn('recheck_of', teach(state, {**turn, 'bridge_id': 0, 'practice_relation': 'same_skill'}, chat))
            state['history'].append({'turn': turn, 'text': ''})
            self.assertIsNone(teaching_context(state, block, 'reply', '提示一下', None)['recheck'])
            page = teaching_page(state).data
            self.assertEqual(page['history'], [])
            self.assertNotIn('criterion', page['turn'])
            self.assertIsNone(review_for('提示一下', reply, later))
            updated = review_for('右边', {**reply, 'evidence_quote': '右边'}, later)
            self.assertGreater(updated['due_at'], later.isoformat())
            # An explicit end of scheduling clears the earlier date, not the work.
            project.learning_events.create(kind='ulp_activity',
                content={**data, 'review': {**updated, 'due_at': None}})
            progress = teaching_progress(project, build.pk, None)[block]
            self.assertEqual(progress['ulp'], 'applied')
            self.assertNotIn('ulp_review_due', progress)
