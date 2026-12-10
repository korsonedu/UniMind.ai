import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from ai_assistant.models import ConversationProject, ProjectLearningTask
from quizzes.models import ExamQuestionResult, Question, QuizExam, UserQuestionStatus

from .models import Note, Notebook


pytestmark = pytest.mark.django_db

CAPTURE_URL = '/api/notes/auto-capture/'
KIT_URL = '/api/notes/emergency-kit/'
LLM_CALL = 'notes.emergency_kit._generate_with_llm'


def capture(client, **fields):
    response = client.post(CAPTURE_URL, {
        'kind': 'pitfall_rule',
        'title': '先对照单位',
        'content': '**利率变化用百分点核对。**',
        **fields,
    }, format='json')
    assert response.status_code == 201, response.data
    return response.data


def test_capture_creates_project_book_tags_and_updates_the_same_note(auth_client, user):
    project = ConversationProject.objects.create(user=user, name='金融练习')
    source_url = 'https://example.test/course?t=90'
    capture_fields = {
        'project_id': project.pk,
        'project_name': '考前金融练习',
        'block_code': 'B01',
        'source_url': source_url,
        'dedupe_key': 'session-23:B01',
    }
    original = capture(auth_client, **capture_fields)
    root = Notebook.objects.get(user=user, parent=None, name='自动防坑档案')
    project_book = Notebook.objects.get(user=user, parent=root, name='考前金融练习')
    assert original['notebook'] == project_book.pk
    assert set(original['tags']) == {'auto-captured', '防坑口诀'}
    assert original['capture_project_id'] == project.pk
    assert original['capture_block_code'] == 'B01'
    assert original['capture_source_url'] == source_url

    correction = {
        **capture_fields,
        'kind': 'aha_analogy',
        'title': '百分点像刻度格',
        'content': '从 2% 到 3% 是往右移一格。',
    }
    updated = auth_client.post(CAPTURE_URL, correction, format='json')
    assert updated.status_code == 200, updated.data
    assert updated.data['id'] == original['id']
    assert updated.data['version'] > original['version']
    assert updated.data['title'] == correction['title']
    assert updated.data['content'] == correction['content']
    assert set(updated.data['tags']) == {'auto-captured', '顿悟比喻'}

    repeated = auth_client.post(CAPTURE_URL, correction, format='json')
    assert repeated.status_code == 200, repeated.data
    assert repeated.data['id'] == original['id']
    assert repeated.data['version'] == updated.data['version']
    assert Note.objects.filter(user=user, notebook=project_book).count() == 1

    takeaway = capture(auth_client, kind='block_takeaway', title='复习摘要')
    assert takeaway['notebook'] == root.pk
    assert set(takeaway['tags']) == {'auto-captured', '认知卡片'}
    archive = auth_client.get('/api/notes/items/', {'tag': 'auto-captured'})
    assert archive.status_code == 200, archive.data
    assert {note['id'] for note in archive.data} == {original['id'], takeaway['id']}


def test_capture_keys_are_private_and_foreign_project_is_rejected(auth_client, user):
    other = get_user_model().objects.create_user(username='other-capture-owner')
    other_project = ConversationProject.objects.create(user=other, name='他人的练习')
    first = capture(auth_client, dedupe_key='B01:shared')
    auth_client.force_authenticate(other)
    second = capture(auth_client, dedupe_key='B01:shared', title='另一用户的笔记')
    assert first['id'] != second['id']
    assert first['notebook'] != second['notebook']

    auth_client.force_authenticate(user)
    forbidden = auth_client.post(CAPTURE_URL, {
        'kind': 'video_rescue', 'title': '视频错因', 'content': '私有项目笔记',
        'project_id': other_project.pk,
    }, format='json')
    assert forbidden.status_code == 404, forbidden.data
    assert Note.objects.filter(user=user).count() == 1


@pytest.mark.parametrize('endpoint', [CAPTURE_URL, KIT_URL])
def test_capture_and_generation_require_login(api_client, endpoint):
    response = api_client.post(endpoint, {}, format='json')
    assert response.status_code == 401, response.data


def test_kit_uses_only_requested_personal_notes_and_exports_markdown(auth_client, user):
    project = ConversationProject.objects.create(user=user, name='期末金融')
    pitfall = capture(auth_client, project_id=project.pk)
    analogy = capture(auth_client, project_id=project.pk, kind='aha_analogy',
                      title='把久期当成弹簧', content='弹簧越长，对利率变化越敏感。')
    video_url = '/course/2?t=42'
    rescue = capture(auth_client, project_id=project.pk, kind='video_rescue',
                     title='重看价格反应', content='先问收益率朝哪个方向变化。', source_url=video_url)
    capture(auth_client, title='其他笔记本的自动记录')
    Note.objects.create(user=user, notebook_id=pitfall['notebook'], title='普通手写笔记')
    other = get_user_model().objects.create_user(username='other-kit-owner')
    auth_client.force_authenticate(other)
    capture(auth_client, title='他人私有自动记录')
    auth_client.force_authenticate(user)

    pitfall_source = f'note:{pitfall["id"]}'
    analogy_source = f'note:{analogy["id"]}'
    rescue_source = f'note:{rescue["id"]}'
    pitfall_evidence = '利率变化用百分点核对。'
    analogy_evidence = '弹簧越长，对利率变化越敏感。'
    rescue_evidence = '先问收益率朝哪个方向变化。'
    model_result = {
        'title': '期末金融个人防坑急救包',
        'estimated_minutes': 8,
        'pitfalls': [{'source': pitfall_source, 'evidence': pitfall_evidence,
                      'title': '核对单位', 'body': '利率先换成百分点。'}],
        'analogies': [{'source': analogy_source, 'evidence': analogy_evidence,
                       'title': '久期如同弹簧', 'body': '久期越长越敏感。'}],
        'rescues': [{'source': rescue_source, 'evidence': rescue_evidence,
                     'title': '判断方向', 'body': '先看收益率的方向。'}],
        'self_checks': [
            {'source': pitfall_source, 'evidence': pitfall_evidence,
             'question': '从 2% 到 3% 提高了多少？', 'answer': '1 个百分点。'},
            {'source': analogy_source, 'evidence': analogy_evidence,
             'question': '哪只更敏感？', 'answer': '久期较长的债券。'},
            {'source': rescue_source, 'evidence': rescue_evidence,
             'question': '先看什么方向？', 'answer': '收益率的方向。'},
        ],
    }
    with patch('ai_engine.service.AIEngine.structured_output', return_value=model_result) as generate:
        response = auth_client.post(KIT_URL, {
            'notebook_id': pitfall['notebook'], 'project_id': project.pk, 'focus': 'exam',
        }, format='json')
    assert response.status_code == 200, response.data
    generate.assert_called_once()
    call = generate.call_args.kwargs
    assert call['operation'] == 'notes.emergency_kit'
    materials = json.loads(call['messages'][-1]['content'])
    assert materials['focus'] == 'exam'
    assert {note['title'] for note in materials['notes']} == {pitfall['title'], analogy['title'], rescue['title']}

    kit = response.data
    assert kit['title'] == model_result['title']
    assert kit['estimated_minutes'] == 8
    assert kit['stats'] == {'pitfall_count': 1, 'analogy_count': 1, 'rescue_count': 1}
    sections = {section['id']: section for section in kit['sections']}
    assert sections['pitfalls']['items'][0]['source_note_id'] == pitfall['id']
    assert sections['analogies']['items'][0]['source_note_id'] == analogy['id']
    assert sections['rescues']['items'][0]['source_url'] == video_url
    assert len(sections['self_checks']['items']) == 3
    markdown = kit['markdown']
    for text in (kit['title'], '利率先换成百分点。', '1 个百分点。', '先看收益率的方向。', f'({video_url})'):
        assert text in markdown


def test_kit_uses_recent_uncleared_quiz_errors_without_changing_them(auth_client, user):
    active = Question.objects.create(text='比较两只债券对利率变动的敏感性')
    mastered = Question.objects.create(text='已经掌握的利率换算题')
    another = Question.objects.create(text='另一用户仍未解决的现金流题')
    other_user = get_user_model().objects.create_user(username='other-quiz-owner')
    evidence = {'misconception_diagnosis': {
        'misconception_name': '久期方向判断',
        'error_operation': '把久期更短与价格反应更大相联系。',
        'evidence_level': 'verified_work',
    }}
    status = UserQuestionStatus.objects.create(
        user=user, question=active, wrong_count=3, last_review=timezone.now(), error_metadata=evidence,
    )
    UserQuestionStatus.objects.create(
        user=user, question=mastered, wrong_count=4, is_mastered=True, last_review=timezone.now(),
        error_metadata=evidence,
    )
    UserQuestionStatus.objects.create(
        user=other_user, question=another, wrong_count=3, last_review=timezone.now(), error_metadata=evidence,
    )
    source = f'quiz:{active.pk}'
    evidence_quote = evidence['misconception_diagnosis']['error_operation']
    model_result = {
        'title': '久期防坑急救包',
        'estimated_minutes': 4,
        'pitfalls': [{'source': source, 'evidence': evidence_quote, 'title': '先比较久期', 'body': '久期越长越敏感。'}],
        'analogies': [],
        'rescues': [],
        'self_checks': [{'source': source, 'evidence': evidence_quote, 'question': '久期短的债券反应更大吗？', 'answer': '更小。'}],
    }
    with patch(LLM_CALL, return_value=model_result) as generate:
        response = auth_client.post(KIT_URL, {'focus': 'review'}, format='json')
    assert response.status_code == 200, response.data
    generate.assert_called_once()
    errors = generate.call_args.args[0]['quiz_errors']
    assert len(errors) == 1
    assert active.text in repr(errors)
    assert evidence_quote in repr(errors)
    sections = {section['id']: section for section in response.data['sections']}
    item = sections['pitfalls']['items'][0]
    assert item['source_note_id'] is None
    assert item['source_question_id'] == active.pk
    status.refresh_from_db()
    assert status.wrong_count == 3
    assert status.is_mastered is False
    assert status.error_metadata == evidence


def test_project_kit_only_uses_quiz_errors_from_its_linked_learning_tasks(auth_client, user):
    project = ConversationProject.objects.create(user=user, name='债券定价')
    other_project = ConversationProject.objects.create(user=user, name='现金流')
    project_feedback = '贴现基准应与现金流期限匹配。'

    def add_project_error(target, feedback):
        exam = QuizExam.objects.create(user=user, status='completed')
        ProjectLearningTask.objects.create(
            project=target, exam=exam, stage_id='B01', title='诊断练习', mode='apply',
            question_ids=[], question_snapshot=[],
        )
        return ExamQuestionResult.objects.create(
            exam=exam, status='graded', score=0, max_score=10, user_answer='期限统一用一年',
            feedback=feedback, question_snapshot={'text': '判断该现金流应使用哪一期的利率'},
        )

    exam_result = add_project_error(project, project_feedback)
    add_project_error(other_project, '另一个项目中的错因。')
    source = f'exam:{exam_result.pk}'
    model_result = {
        'title': '债券定价急救包',
        'estimated_minutes': 5,
        'pitfalls': [{'source': source, 'evidence': project_feedback, 'title': '检查期限', 'body': project_feedback}],
        'analogies': [],
        'rescues': [],
        'self_checks': [{'source': source, 'evidence': project_feedback,
                         'question': '如何选贴现基准？', 'answer': project_feedback}],
    }
    with patch(LLM_CALL, return_value=model_result) as generate:
        response = auth_client.post(KIT_URL, {'project_id': project.pk}, format='json')
    assert response.status_code == 200, response.data
    generate.assert_called_once()
    errors = generate.call_args.args[0]['quiz_errors']
    assert len(errors) == 1
    assert project_feedback in repr(errors)
    assert project_feedback in response.data['markdown']
    assert f'(/tests/results/{exam_result.exam_id})' in response.data['markdown']


def test_kit_empty_without_recent_personal_sources_never_calls_llm(auth_client, user):
    old_note = capture(auth_client, title='四十天前的错因')
    old_timestamp = timezone.now() - timedelta(days=40)
    Note.objects.filter(pk=old_note['id']).update(created_at=old_timestamp, updated_at=old_timestamp)
    deleted = capture(auth_client, title='回收站中的错因')
    Note.objects.filter(pk=deleted['id']).update(deleted_at=timezone.now())
    Note.objects.create(user=user, title='近期手写笔记', content='手写的复习计划。')
    other = get_user_model().objects.create_user(username='other-recent-owner')
    auth_client.force_authenticate(other)
    foreign = capture(auth_client, title='他人近期错因')
    auth_client.force_authenticate(user)
    with patch(LLM_CALL) as generate:
        empty = auth_client.post(KIT_URL, {}, format='json')
        forbidden = auth_client.post(KIT_URL, {'notebook_id': foreign['notebook']}, format='json')
    assert empty.status_code == 200, empty.data
    assert empty.data['empty'] is True
    assert empty.data['message'].strip()
    assert forbidden.status_code == 404, forbidden.data
    generate.assert_not_called()


def test_kit_rejects_a_model_result_citing_an_out_of_scope_note(auth_client, user):
    project = ConversationProject.objects.create(user=user, name='我的练习项目')
    allowed = capture(auth_client, project_id=project.pk)
    outside = capture(auth_client, title='项目以外的记录', content='只允许本项目的防坑口诀。')
    model_result = {
        'title': '防坑急救包',
        'estimated_minutes': 5,
        'pitfalls': [{
            'source': f'note:{outside["id"]}', 'evidence': outside['content'],
            'title': '错误引用', 'body': '这条不在指定范围内。',
        }],
        'analogies': [],
        'rescues': [],
        'self_checks': [{
            'source': f'note:{allowed["id"]}', 'evidence': allowed['content'],
            'question': '用什么单位核对利率变化？', 'answer': '百分点。',
        }],
    }
    with patch(LLM_CALL, return_value=model_result):
        response = auth_client.post(KIT_URL, {'project_id': project.pk}, format='json')
    assert response.status_code == 502, response.data
