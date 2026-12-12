from datetime import timedelta

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ai_assistant.models import ConversationProject, ProjectLearningTask
from knowledge_builder.models import AtomMicroLesson, BlockStep, BlockStepAtom, KnowledgeTreeBuild, LearningBlock, TreeAtomPoint, TreeModule
from knowledge_builder.stage_progress import has_started_atom
from knowledge_builder.stage_signals import LESSON_EVENT, PITFALL_EVENT, REVIEW_EVENT
from notes.models import Note
from quizzes.models import QuizExam

pytestmark = pytest.mark.django_db


@pytest.fixture
def stage_context(auth_client, user):
    project = ConversationProject.objects.create(user=user, name='金融431·货银核心')
    build = KnowledgeTreeBuild.objects.create(
        subject='金融431·货银核心', status=KnowledgeTreeBuild.Status.COMPLETED, created_by=user, project=project,
    )
    module = TreeModule.objects.create(build=build, code='M1', title='货币制度', depth=1)
    atom = TreeAtomPoint.objects.create(
        build=build, module=module, code='A1', name='格雷欣法则', granularity_minutes=4,
    )
    block = LearningBlock.objects.create(build=build, code='B001b', short_title=atom.name)
    step = BlockStep.objects.create(block=block, step_index=1, step_title=atom.name)
    BlockStepAtom.objects.create(step=step, atom=atom, membership_type='core')
    lesson = AtomMicroLesson.objects.create(build=build, atom=atom, version=2, stage_script={
        'schema_version': 'v2',
        'stages': [{
            'kind': 'spot_the_trap',
            'transfer_check': {
                'prompt': '官方汇率一美元兑六元，市场汇率一美元兑七点五元。居民会藏哪种货币？',
                'options': [
                    {'id': 'dollar', 'label': '美元', 'is_correct': True, 'feedback': '美元的市场购买力更高。'},
                    {'id': 'yuan', 'label': '本币', 'is_correct': False, 'feedback': '花美元按官价支付会损失购买力。'},
                ],
            },
            'trap_passage': {'segments': [
                {'id': 'context', 'text': '两种货币按法定汇率同时流通。', 'is_bug': False},
                {'id': 'purity', 'text': '劣币指金属成色低劣的货币。', 'is_bug': True, 'fix_note': '劣币指按官价被高估的货币。'},
            ]},
        }],
    })
    url = f'/api/knowledge-builder/{build.pk}/atoms/{atom.pk}/micro-lesson/stage-signal/'
    context = {'project_id': project.pk, 'block_id': block.pk, 'lesson_version': lesson.version}
    return project, lesson, url, context


def test_stage_signals_find_the_requested_learner_track_version(auth_client, stage_context):
    _, novice, url, context = stage_context
    review = AtomMicroLesson.objects.create(
        build=novice.build, atom=novice.atom, learner_level='review', version=novice.version + 1,
        stage_script={**novice.stage_script, 'stages': []},
    )
    assert auth_client.get(url, context).status_code == 200
    assert auth_client.get(url, {**context, 'lesson_version': review.version}).status_code == 404
    assert auth_client.get(url, {**context, 'lesson_version': review.version + 1}).status_code == 400


def test_pitfall_is_verified_persisted_and_repeat_safe(auth_client, user, stage_context):
    project, _, url, context = stage_context
    payload = {**context, 'action': 'pitfall', 'stage_index': 0, 'source': 'trap', 'item_id': 'purity'}
    assert auth_client.post(url, {**payload, 'item_id': 'context'}, format='json').status_code == 400
    capture = auth_client.post(url, payload, format='json')
    assert capture.status_code == 200, capture.data
    repeated = auth_client.post(url, payload, format='json')
    assert repeated.data == capture.data
    note = Note.objects.get(user=user)
    assert note.notebook.parent.name == '自动防坑档案'
    assert note.capture_project_id == project.pk
    assert note.capture_block_code == 'B001b'
    assert note.capture_kind == Note.CaptureKind.PITFALL
    assert '劣币指按官价被高估的货币' in note.content
    assert list(project.learning_events.values_list('kind', flat=True)) == [PITFALL_EVENT]
    assert auth_client.get(url, context).data['pitfalls'] == capture.data['pitfalls'] == [
        {'id': note.pk, 'title': note.title, 'body': note.content},
    ]
    automatic = auth_client.post('/api/notes/auto-capture/', {
        'kind': 'pitfall_rule', 'title': '留意同一计价单位', 'content': '换算到同一计价单位后比较。',
        'project_id': project.pk,
    }, format='json')
    assert automatic.status_code == 201, automatic.data
    assert automatic.data['notebook'] == note.notebook_id
    assert set(automatic.data['tags']) == set(note.tags.values_list('name', flat=True))


def test_review_uses_72h_then_verifies_a_closed_book_answer(auth_client, stage_context, monkeypatch):
    project, lesson, url, context = stage_context
    completed_step_ids = [lesson.atom.block_assignment.step_id]
    now = timezone.now()
    monkeypatch.setattr('knowledge_builder.stage_signals.timezone.now', lambda: now)

    def graph_progress():
        response = auth_client.get(f'/api/ai/projects/{project.pk}/learning/')
        assert response.status_code == 200, response.data
        assert all(not event['kind'].startswith('stage_') for event in response.data['events'])
        return response.data.get('stage_progress', {}).get(context['block_id'])

    assert graph_progress() is None
    complete = {'action': 'complete', 'stage_index': 0, 'choices': {
        'transfer_option_id': 'dollar', 'trap_segment_id': 'purity',
    }}
    wrong_choice = {**complete, 'choices': {**complete['choices'], 'transfer_option_id': 'yuan'}}
    assert auth_client.post(url, {**context, **wrong_choice}, format='json').status_code == 400
    assert not project.learning_events.exists()
    completed = auth_client.post(url, {**context, **complete}, format='json')
    assert completed.status_code == 200, completed.data
    assert completed.data['review_status'] == 'scheduled'
    due_at = parse_datetime(completed.data['review_due_at'])
    assert due_at == now + timedelta(hours=72)
    assert 'review_question' not in completed.data
    assert auth_client.post(url, {**context, **complete}, format='json').data == completed.data
    assert project.learning_events.filter(kind=LESSON_EVENT).count() == 1
    assert project.learning_events.filter(kind=REVIEW_EVENT).count() == 1
    assert graph_progress() == {'status': 'initial', 'review_due_at': due_at.isoformat(), 'completed_step_ids': completed_step_ids}

    extra = TreeAtomPoint.objects.create(
        build=lesson.build, module=lesson.atom.module, code='A2', name='未学知识点', granularity_minutes=4,
    )
    assignment = BlockStepAtom.objects.create(
        step=lesson.atom.block_assignment.step, atom=extra, membership_type='core',
    )
    assert graph_progress()['status'] == 'partial'
    assignment.delete()

    answer = {**context, 'action': 'answer_review', 'option_id': 'dollar'}
    assert auth_client.post(url, answer, format='json').status_code == 400
    now = due_at
    assert graph_progress() == {'status': 'due', 'review_due_at': now.isoformat(), 'review_atom_id': lesson.atom_id,
                                'completed_step_ids': completed_step_ids}
    due = auth_client.get(url, context).data
    assert due['review_status'] == 'due'
    assert due['review_question']['options'] == [
        {'id': 'dollar', 'label': '美元'}, {'id': 'yuan', 'label': '本币'},
    ]
    assert 'answer' not in due['review_question']
    assert auth_client.post(url, {**answer, 'option_id': 'missing'}, format='json').status_code == 400
    missed = auth_client.post(url, {**answer, 'option_id': 'yuan'}, format='json')
    assert missed.status_code == 200, missed.data
    assert missed.data['review_outcome'] == 'incorrect'
    assert missed.data['review_status'] == 'scheduled'
    now = parse_datetime(missed.data['review_due_at'])
    passed = auth_client.post(url, answer, format='json')
    assert passed.status_code == 200, passed.data
    assert passed.data['review_status'] == 'mastered'
    assert passed.data['review_outcome'] == 'correct'
    assert auth_client.post(url, answer, format='json').data == passed.data
    assert 'review_question' not in passed.data
    assert graph_progress() == {'status': 'mastered', 'completed_step_ids': completed_step_ids}

    # A replaced script may still be open in a tab when it reports progress.
    lesson.version += 1
    lesson.stage_script['stages'][0]['stage_id'] = 'new-transfer'
    lesson.save(update_fields=['version', 'stage_script'])
    old_tab = auth_client.get(url, context)
    assert old_tab.status_code == 200
    assert old_tab.data['review_status'] == 'mastered'
    late_signal = {**context, **complete, 'stage_id': 'old-transfer'}
    assert auth_client.post(url, late_signal, format='json').data == old_tab.data
    assert auth_client.post(url, {**late_signal, 'lesson_version': lesson.version}, format='json').data == old_tab.data
    assert project.learning_events.filter(kind=LESSON_EVENT).count() == 1
    preserved = auth_client.get(url, {**context, 'lesson_version': lesson.version})
    assert preserved.data['review_status'] == 'mastered'
    current_signal = {
        **context, 'action': 'complete', 'choices': complete['choices'],
        'lesson_version': lesson.version, 'stage_id': 'new-transfer',
    }
    assert auth_client.post(url, current_signal, format='json').data == old_tab.data
    assert project.learning_events.filter(kind=LESSON_EVENT).count() == 2
    assert graph_progress() == {'status': 'mastered', 'completed_step_ids': completed_step_ids}
    lesson.delete()
    assert graph_progress() == {'status': 'mastered', 'completed_step_ids': completed_step_ids}


def test_stage_context_requires_owned_project_and_block_assignment(auth_client, user, stage_context, django_user_model):
    _, _, url, context = stage_context
    another = django_user_model.objects.create_user(username='next-user')
    other_project = ConversationProject.objects.create(user=another, name='其他项目')
    unrelated_own_project = ConversationProject.objects.create(user=user, name='我的另一项目')
    for project in (other_project, unrelated_own_project):
        assert auth_client.get(url, {**context, 'project_id': project.pk}).status_code == 404
    assert auth_client.get(url, {**context, 'block_id': context['block_id'] + 1}).status_code == 404
    assert auth_client.get(url, {**context, 'lesson_version': 999}).status_code == 400


def test_open_lesson_records_start_once_for_the_current_user(auth_client, stage_context, django_user_model):
    project, lesson, url, context = stage_context
    another = django_user_model.objects.create_user(username='other-learner')
    assert not has_started_atom(project.user, lesson.build, lesson.atom)
    assert auth_client.get(url, context).status_code == 200
    assert not has_started_atom(project.user, lesson.build, lesson.atom)

    for _ in range(2):
        response = auth_client.post(url, {**context, 'action': 'start'}, format='json')
        assert response.status_code == 200
    event = project.learning_events.get(kind=LESSON_EVENT)
    assert event.content['stages'] == {}
    assert has_started_atom(project.user, lesson.build, lesson.atom)
    assert not has_started_atom(another, lesson.build, lesson.atom)


def _diagram_stage():
    return {
        'kind': 'diagram_anatomy', 'title': '认识久期', 'lead': '对比两只债券', 'layout': 'slots',
        'canvas_data': {'slots': [{'id': 'a', 'label': '短'}, {'id': 'b', 'label': '长'}]},
        'parts': [
            {'id': 'a', 'label': '债券甲', 'highlight_ids': ['a'], 'analogy': '较早收回'},
            {'id': 'b', 'label': '债券乙', 'highlight_ids': ['b'], 'analogy': '较晚收回'},
        ],
    }


def _duel_stage():
    return {
        'kind': 'scenario_duel', 'prompt': '如何判断利率风险？',
        'options': [
            {'id': 'short', 'icon': 'A', 'title': '短久期', 'desc': '较不敏感', 'is_optimal': True},
            {'id': 'long', 'icon': 'B', 'title': '长久期', 'desc': '更敏感', 'is_optimal': False},
        ],
        'reason_gate': {'question': '判断依据是什么？', 'options': [
            {'id': 'wrong', 'label': '只看面值', 'is_correct': False},
            {'id': 'right', 'label': '看现金流时间', 'is_correct': True},
        ]},
        'reveal': {'summary': '比较现金流时间', 'inline_terms': [], 'left_title': '短', 'right_title': '长',
                   'compare_rows': [{'dim': '敏感度', 'left': '低', 'right': '高'}]},
    }


def test_wrong_final_answer_restores_the_actual_completed_step_without_review(auth_client, stage_context):
    project, lesson, url, context = stage_context
    assignment = lesson.atom.block_assignment
    later_step = BlockStep.objects.create(block=assignment.step.block, step_index=2, step_title='利率风险')
    assignment.step = later_step
    assignment.save(update_fields=['step'])
    lesson.stage_script['stages'] = [_diagram_stage(), _duel_stage()]
    lesson.save(update_fields=['stage_script'])
    learning_url = f'/api/ai/projects/{project.pk}/learning/'

    started = auth_client.post(url, {**context, 'action': 'start'}, format='json')
    assert started.status_code == 200, started.data
    assert 'stage_progress' not in auth_client.get(learning_url).data
    response = auth_client.post(url, {**context, 'action': 'complete', 'stage_index': 1,
        'choices': {'prediction_id': 'short', 'reason_id': 'wrong'}}, format='json')
    assert response.status_code == 200, response.data
    assert response.data['review_status'] == 'unscheduled'
    assert response.data['review_due_at'] is None
    assert len(response.data['pitfalls']) == 1
    event = project.learning_events.get(kind=LESSON_EVENT)
    assert event.content['stages']['1']['verified'] is False
    assert event.content['completed_at']
    assert not project.learning_events.filter(kind=REVIEW_EVENT).exists()
    expected = {'status': 'partial', 'completed_step_ids': [later_step.pk]}
    assert auth_client.get(learning_url).data['stage_progress'][context['block_id']] == expected

    # Older clients saved the final answer without recording a separate completion marker.
    event.content.pop('completed_at')
    event.save(update_fields=['content'])
    assert auth_client.get(learning_url).data['stage_progress'][context['block_id']] == expected


def test_final_passive_scene_saves_completion_without_a_review(auth_client, stage_context):
    project, lesson, url, context = stage_context
    lesson.stage_script['stages'] = [_duel_stage(), _diagram_stage()]
    lesson.save(update_fields=['stage_script'])
    learning_url = f'/api/ai/projects/{project.pk}/learning/'
    first = {**context, 'action': 'complete', 'stage_index': 0,
             'choices': {'prediction_id': 'short', 'reason_id': 'wrong'}}
    assert auth_client.post(url, first, format='json').status_code == 200
    assert 'stage_progress' not in auth_client.get(learning_url).data
    final = {**context, 'action': 'complete', 'stage_index': 1, 'choices': {}}
    completed = auth_client.post(url, final, format='json')
    assert completed.status_code == 200, completed.data
    assert completed.data['review_status'] == 'unscheduled'
    assert auth_client.post(url, final, format='json').data == completed.data
    saved = project.learning_events.get(kind=LESSON_EVENT)
    assert saved.content['stages']['1'] == {'verified': False}
    assert auth_client.get(learning_url).data['stage_progress'][context['block_id']] == {
        'status': 'partial', 'completed_step_ids': [lesson.atom.block_assignment.step_id],
    }


def test_atom_start_includes_quick_check_and_submitted_block_assessment(stage_context, django_user_model):
    project, lesson, _, context = stage_context
    user = project.user
    another = django_user_model.objects.create_user(username='other-learner')
    build, atom = lesson.build, lesson.atom
    task = ProjectLearningTask.objects.create(
        project=project, stage_id='stage-1', title=atom.name, mode='apply', question_ids=[], question_snapshot={},
    )
    project.learning_events.create(kind='block_assessment', content={
        'build_id': str(build.pk), 'block_id': context['block_id'],
        'items': [{'atom_id': atom.pk, 'task_id': str(task.pk)}],
    })
    assert not has_started_atom(user, build, atom)
    build.learner_signal = {'quick_check_first_try_misses': [f'B001b:1:{atom.code}@{lesson.version}']}
    assert has_started_atom(user, build, atom)
    assert not has_started_atom(another, build, atom)
    build.learner_signal = {}
    task.exam = QuizExam.objects.create(user=user)
    task.save(update_fields=['exam'])
    assert has_started_atom(user, build, atom)
    assert not has_started_atom(another, build, atom)


def test_stale_lesson_or_frozen_review_source_cannot_be_read(auth_client, stage_context, monkeypatch):
    project, lesson, url, context = stage_context
    now = timezone.now()
    monkeypatch.setattr('knowledge_builder.stage_signals.timezone.now', lambda: now)
    complete = {**context, 'action': 'complete', 'stage_index': 0, 'choices': {
        'transfer_option_id': 'dollar', 'trap_segment_id': 'purity',
    }}
    scheduled = auth_client.post(url, complete, format='json')
    assert scheduled.data['review_status'] == 'scheduled'
    now = parse_datetime(scheduled.data['review_due_at'])
    expired_citation = {'alignment_id': 999, 'source_id': 'removed', 'source_chunk_id': 1}
    lesson.citations = [expired_citation]
    lesson.save(update_fields=['citations'])
    assert auth_client.get(url, context).status_code == 404

    lesson.citations = []
    lesson.save(update_fields=['citations'])
    # A fresh script may load while the due question still comes from superseded source text.
    review = project.learning_events.get(kind=REVIEW_EVENT)
    review.content['citations'] = [expired_citation]
    review.save(update_fields=['content'])
    state = auth_client.get(url, context)
    assert state.data['review_status'] == 'unscheduled'
    assert 'review_question' not in state.data
    progress = auth_client.get(f'/api/ai/projects/{project.pk}/learning/').data['stage_progress']
    assert progress[context['block_id']] == {'status': 'initial', 'completed_step_ids': [lesson.atom.block_assignment.step_id]}
    answer = {**context, 'action': 'answer_review', 'option_id': 'dollar'}
    assert auth_client.post(url, answer, format='json').status_code == 400
    fresh = auth_client.post(url, complete, format='json')
    assert fresh.data['review_status'] == 'scheduled'
    assert parse_datetime(fresh.data['review_due_at']) == now + timedelta(hours=72)
    assert project.learning_events.filter(kind=REVIEW_EVENT).count() == 1


def test_asset_sort_review_filters_keys_and_grades_all_placements(auth_client, stage_context, monkeypatch):
    _, lesson, url, context = stage_context
    now = timezone.now()
    monkeypatch.setattr('knowledge_builder.stage_signals.timezone.now', lambda: now)
    lesson.stage_script = {
        'schema_version': 'v2',
        'stages': [{
            'kind': 'asset_sort', 'prompt': '资产归入哪个层次？',
            'buckets': [
                {'id': 'm0', 'title': '现金', 'sub': '可直接用于支付'},
                {'id': 'm2', 'title': '准货币', 'sub': '须取出或转账才可支付'},
            ],
            'items': [
                {'id': 'cash', 'label': '流通现金', 'target_bucket_id': 'm0', 'wrong_hint': '这是流通中的现金。'},
                {'id': 'time', 'label': '定期储蓄', 'target_bucket_id': 'm2', 'wrong_hint': '须从定存中取出。'},
            ],
        }],
    }
    lesson.save(update_fields=['stage_script'])
    correct = {'cash': 'm0', 'time': 'm2'}
    complete = {**context, 'action': 'complete', 'stage_index': 0, 'choices': {'placements': correct}}
    completed = auth_client.post(url, complete, format='json')
    assert completed.status_code == 200, completed.data
    now = parse_datetime(completed.data['review_due_at'])
    review = auth_client.get(url, context)
    assert review.data['review_question']['items'] == [
        {'id': 'cash', 'label': '流通现金'}, {'id': 'time', 'label': '定期储蓄'},
    ]
    answer = {**context, 'action': 'answer_review'}
    assert auth_client.post(url, {**answer, 'placements': {'cash': 'm0'}}, format='json').status_code == 400
    result = auth_client.post(url, {**answer, 'placements': correct}, format='json')
    assert result.data['review_status'] == 'mastered'


@pytest.mark.parametrize('kind', ['faded_derivation', 'decision_probe'])
def test_new_choice_stage_verifies_completion_and_archives_the_wrong_answer(auth_client, stage_context, kind):
    project, lesson, url, context = stage_context
    options = [
        {'id': 'right', 'label': '先核对证据', 'is_correct': True, 'feedback': '相关线索已经齐全。'},
        {'id': 'wrong', 'label': '直接下结论', 'is_correct': False, 'feedback': '先把两条信息合起来看。'},
    ]
    stage = {'kind': kind, 'title': '补齐判断过程', 'lead': '用手头的两条信息做判断。'}
    if kind == 'faded_derivation':
        stage.update(steps=[{'label': '关键一步', 'expr': '先核对证据', 'is_gap': True}], gap_options=options)
    else:
        stage.update(clues=[{'title': '第一条', 'body': '先查看位置。'}, {'title': '第二条', 'body': '再查看顺序。'}],
                     options=options, inline_terms=[
                         {'term': '先核对证据', 'definition': '结合位置和顺序做判断。'},
                         {'term': '直接下结论', 'definition': '还没核对信息就给出选择。'},
                     ])
    lesson.stage_script['stages'] = [stage]
    lesson.save(update_fields=['stage_script'])

    signal = {**context, 'stage_index': 0}
    pitfall = {**signal, 'action': 'pitfall', 'source': 'answer', 'item_id': 'wrong'}
    assert auth_client.post(url, {**pitfall, 'item_id': 'right'}, format='json').status_code == 400
    recorded = auth_client.post(url, pitfall, format='json')
    assert recorded.status_code == 200, recorded.data
    assert recorded.data['pitfalls'][0]['body'] == options[1]['feedback']
    assert auth_client.post(url, pitfall, format='json').data == recorded.data
    assert project.learning_events.filter(kind=PITFALL_EVENT).count() == 1

    complete = {**signal, 'action': 'complete', 'choices': {'answer_id': 'wrong'}}
    assert auth_client.post(url, complete, format='json').status_code == 400
    assert auth_client.post(url, {**complete, 'choices': {'answer_id': 'right'}}, format='json').status_code == 200
    assert project.learning_events.get(kind=LESSON_EVENT).content['stages'] == {
        '0': {'answer_id': 'right', 'verified': True},
    }


def test_skeleton_signal_verifies_all_required_blocks_and_archives_a_decoy(auth_client, stage_context):
    project, lesson, url, context = stage_context
    lesson.stage_script['stages'] = [{
        'kind': 'feynman_skeleton', 'title': '组装论证', 'lead': '把共同条件和结论拼到一起。',
        'blocks': [
            {'id': 'premise', 'text': '先说明成立条件。', 'is_required': True},
            {'id': 'inference', 'text': '由条件推得结论。', 'is_required': True},
            {'id': 'decoy', 'text': '叙述作者的生平。', 'is_required': False, 'decoy_reason': '作者生平与当前论证无关。'},
            {'id': 'other', 'text': '改做下一道试题。', 'is_required': False},
        ],
        'model_answer_note': '答案应包含成立条件和由此得到的结论。',
    }]
    lesson.save(update_fields=['stage_script'])
    signal = {**context, 'stage_index': 0}
    pitfall = {**signal, 'action': 'pitfall', 'source': 'decoy', 'item_id': 'decoy'}
    assert auth_client.post(url, {**pitfall, 'item_id': 'premise'}, format='json').status_code == 400
    recorded = auth_client.post(url, pitfall, format='json')
    assert recorded.status_code == 200, recorded.data
    assert recorded.data['pitfalls'][0]['body'] == '作者生平与当前论证无关。'

    complete = {**signal, 'action': 'complete'}
    for blocks in (['premise'], ['premise', 'premise'], ['premise', 'decoy']):
        assert auth_client.post(url, {**complete, 'choices': {'block_ids': blocks}}, format='json').status_code == 400
    blocks = ['inference', 'premise']
    assert auth_client.post(url, {**complete, 'choices': {'block_ids': blocks}}, format='json').status_code == 200
    assert project.learning_events.get(kind=LESSON_EVENT).content['stages'] == {
        '0': {'block_ids': blocks, 'verified': True},
    }


def test_interest_reading_and_interactions_count_as_exploration_without_review(auth_client, stage_context):
    project, lesson, url, context = stage_context
    build, block = lesson.build, lesson.atom.block_assignment.step.block
    learning = f'/api/ai/projects/{project.pk}/learning/'
    read = {**context, 'action': 'explore'}
    assert auth_client.post(url, read, format='json').status_code == 400
    build.requirements = {'intent_mode': 'quick_concept'}
    build.save(update_fields=['requirements'])
    second = BlockStep.objects.create(block=block, step_index=2, step_title='延伸阅读')
    other = TreeAtomPoint.objects.create(
        build=build, module=lesson.atom.module, code='A2', name='市场比价', granularity_minutes=3,
    )
    BlockStepAtom.objects.create(step=second, atom=other, membership_type='core')
    reading = AtomMicroLesson.objects.create(build=build, atom=other, version=1,
        stage_script={'schema_version': 'v2', 'stages': [_diagram_stage()], 'prefer_micro_lesson_view': True})
    assert auth_client.post(url, read, format='json').status_code == 400
    assert auth_client.post(url, {**context, 'action': 'start'}, format='json').status_code == 200
    assert auth_client.get(learning).data['stage_progress'][block.pk] == {'status': 'exploring'}
    complete = {**context, 'action': 'complete', 'stage_index': 0,
                'choices': {'transfer_option_id': 'dollar', 'trap_segment_id': 'purity'}}
    result = auth_client.post(url, complete, format='json')
    assert result.data['review_status'] == 'unscheduled'
    assert result.data['review_due_at'] is None
    assert len(result.data['pitfalls']) == 1
    first_id = lesson.atom.block_assignment.step_id
    assert auth_client.get(learning).data['stage_progress'][block.pk] == {
        'status': 'exploring', 'completed_step_ids': [first_id],
    }
    second_url = f'/api/knowledge-builder/{build.pk}/atoms/{other.pk}/micro-lesson/stage-signal/'
    for _ in range(2):
        response = auth_client.post(second_url, {**read, 'lesson_version': reading.version}, format='json')
        assert response.status_code == 200, response.data
    assert auth_client.get(learning).data['stage_progress'][block.pk] == {
        'status': 'explored', 'completed_step_ids': [first_id, second.pk],
    }
    assert not project.learning_events.filter(kind=REVIEW_EVENT).exists()
    assert project.learning_events.filter(kind=LESSON_EVENT).count() == 2
    assert not ProjectLearningTask.objects.filter(project=project).exists()


def test_interest_suppresses_preexisting_review_without_deleting_it(auth_client, stage_context):
    project, lesson, url, context = stage_context
    complete = {**context, 'action': 'complete', 'stage_index': 0,
                'choices': {'transfer_option_id': 'dollar', 'trap_segment_id': 'purity'}}
    assert auth_client.post(url, complete, format='json').data['review_status'] == 'scheduled'
    lesson.build.requirements = {'intent_mode': 'quick_concept'}
    lesson.build.save(update_fields=['requirements'])
    assert auth_client.get(url, context).data['review_status'] == 'unscheduled'
    assert project.learning_events.filter(kind=REVIEW_EVENT).exists()
    state = auth_client.get(f'/api/ai/projects/{project.pk}/learning/').data['stage_progress'][context['block_id']]
    assert state == {'status': 'explored', 'completed_step_ids': [lesson.atom.block_assignment.step_id]}
