import base64
import json
from datetime import timedelta
from io import BytesIO
from unittest.mock import Mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import OperationalError
from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject
from rest_framework.test import APIClient

from ai_assistant.models import (
    ConversationProject, ProjectQuestionBank, ProjectQuestionItem, ProjectQuestionProgress, ProjectSource,
    ProjectSourceChunk,
)
from ai_assistant.services.facts.workbench_parsers import PDF_NO_TEXT
from ai_assistant.services.runtime.workbench_question_bank import dispatch_question_bank_digitization
from ai_assistant.tasks import digitize_project_question_bank_task
from ai_engine import service as ai_service
from ai_engine.service import AICallError, AIEngine
from users.learning import get_weekly_quota_config, usage_info
from users.models import AIUsageReservation, Institution, User
from users.models_workspace import Workspace, WorkspaceMembership

from .test_workbench_sources_api import signed_in
from .test_workbench_sources_pipeline import _pdf

pytestmark = pytest.mark.django_db
OPTIONS = [{'key': 'A', 'text': '甲'}, {'key': 'B', 'text': '乙'}, {'key': 'C', 'text': '丙'}]


@pytest.fixture
def project(user, settings, tmp_path, weekly_ai_quota):
    settings.MEDIA_ROOT = tmp_path
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    return ConversationProject.objects.create(user=user, name='复习项目')


@pytest.fixture
def bank(project):
    return ProjectQuestionBank.objects.create(project=project, user=project.user, title='原卷题库', status='ready')


def _url(project, bank_id=None, suffix=''):
    root = reverse('project-question-bank-list', args=[project.pk])
    return f'{root}{bank_id}/{suffix}' if bank_id else root


def _picture(fmt='PNG'):
    image = Image.new('RGB', (200, 100), 'white')
    ImageDraw.Draw(image).polygon([(30, 80), (80, 20), (160, 80)], outline='black', width=3)
    file = BytesIO()
    image.save(file, fmt)
    return file.getvalue()


def _vector_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(200, 100)
    stream = DecodedStreamObject()
    stream.set_data(b'2 w 10 10 m 180 80 l S')
    page[NameObject('/Contents')] = writer._add_object(stream)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _upload(client, project, name, data, callbacks):
    url = reverse('project-source-upload', args=[project.pk])
    with callbacks(execute=True):
        response = client.post(url, {'files': [SimpleUploadedFile(name, data)]}, format='multipart')
    assert response.status_code == 201, response.data
    return ProjectSource.objects.get(pk=response.data['sources'][0]['id'])


def _create(client, project, sources, callbacks, answer_sources=()):
    with callbacks(execute=True):
        response = client.post(_url(project), {
            'source_ids': [str(source.pk) for source in sources],
            'answer_source_ids': [str(source.pk) for source in answer_sources],
            'title': '高等数学试卷',
        }, format='json')
    assert response.status_code == 201, response.data
    return response.json()['id']


def _text_source(project, title, *pieces):
    source = ProjectSource.objects.create(
        project=project, user=project.user, source_type='text', title=title, status='ready',
    )
    for index, piece in enumerate(pieces):
        source.chunks.create(chunk_index=index, anchor_type='section', locator_label=f'部分 {index + 1}', content=piece)
    return source


def _entry(number, section='', answer=None, explanation='', rubric=None):
    return {'number_label': number, 'section_title': section, 'correct_answer': answer,
            'explanation': explanation, 'rubric': rubric or []}


def _question(number, prompt, **attrs):
    return {
        **_entry(number, '一、单选题'), 'question_type': 'single_choice', 'prompt': prompt, 'options': OPTIONS,
        'material_stem': '', 'has_figure': False, 'confidence': 0.9, 'source_quote': '',
        **attrs,
    }


def _item(bank, kind='single_choice', correct='A', **attrs):
    return ProjectQuestionItem.objects.create(
        bank=bank, question_type=kind, prompt='题干', correct_answer=correct,
        has_official_answer=correct is not None, options=OPTIONS if 'choice' in kind else [], **attrs,
    )


def _answer(client, bank, item, answer, **extra):
    return client.post(_url(bank.project, bank.pk, f'items/{item.pk}/answer/'),
                       {'answer': answer, **extra}, format='json')


@pytest.mark.parametrize(('suffix', 'fmt'), [
    ('png', 'PNG'), ('jpg', 'JPEG'), ('jpeg', 'JPEG'), ('webp', 'WEBP'),
])
def test_image_upload_and_inline_file(auth_client, project, django_capture_on_commit_callbacks, suffix, fmt):
    source = _upload(auth_client, project, f'试卷.{suffix}', _picture(fmt), django_capture_on_commit_callbacks)
    assert (source.source_type, source.status, source.unit_count) == ('image', 'ready', 1)
    assert source.metadata == {'width': 200, 'height': 100, 'is_scanned': True}
    chunk = source.chunks.get()
    assert (chunk.anchor_type, chunk.locator_label, chunk.page_number, chunk.content) == ('page', 'P.1', 1, '[图片资料 P.1]')
    file = auth_client.get(reverse('project-source-file', args=[project.pk, source.pk]))
    assert file.status_code == 200
    assert file['Content-Type'] == f'image/{fmt.lower()}'
    assert file['Content-Disposition'].startswith('inline;')
    file.close()


def test_invalid_image_is_rejected_by_ingestion(auth_client, project, django_capture_on_commit_callbacks):
    source = _upload(auth_client, project, '试卷.png', b'invalid', django_capture_on_commit_callbacks)
    assert source.status == 'failed'
    assert '图片' in source.error_message
    assert not source.chunks.exists()


@pytest.mark.parametrize('content', ['raster', 'vector', 'blank', 'encrypted'])
def test_pdf_ingestion_distinguishes_visual_pages_from_blank_and_encrypted(
    auth_client, project, django_capture_on_commit_callbacks, content, settings, monkeypatch,
):
    settings.DOC_PARSER_ENDPOINT = 'https://parser.example.test/convert'
    endpoint = Mock(side_effect=AssertionError('Project PDFs require page anchors'))
    monkeypatch.setattr('ai_assistant.services.facts.workbench_parsers._pdf_endpoint_chunks', endpoint)
    if content == 'raster':
        file = BytesIO()
        with Image.open(BytesIO(_picture())) as image:
            image.save(file, 'PDF')
        data = file.getvalue()
    elif content == 'vector':
        data = _vector_pdf()
    else:
        data = _pdf([]) if content == 'blank' else _pdf(['Encrypted'], encrypted=True)
    source = _upload(auth_client, project, '试卷.pdf', data, django_capture_on_commit_callbacks)
    endpoint.assert_not_called()
    if content in ('blank', 'encrypted'):
        assert source.status == 'failed'
        assert source.error_message == PDF_NO_TEXT
        assert not source.chunks.exists()
    else:
        assert source.status == 'ready'
        assert source.unit_count == 1
        assert source.metadata == {'has_scanned_pages': True, 'scanned_pages': [1]}
        chunk = source.chunks.get()
        assert chunk.metadata['is_scanned'] is True
        assert chunk.metadata['needs_vision'] is True
        assert chunk.page_number == 1
        assert chunk.section_node_id == 'page-1'


def test_question_identity_keeps_significant_punctuation():
    from ai_assistant.services.runtime.workbench_question_bank import _matching_labels, _question_text
    assert _matching_labels('', '２．') == _matching_labels('', '第2题')
    assert _matching_labels('', '1.2') != _matching_labels('', '12')
    assert _question_text('x²') != _question_text('x2')


def test_overlap_live_persistence_and_backfill(
    auth_client, project, monkeypatch, django_capture_on_commit_callbacks,
):
    source = _text_source(project, '题目', 'X' * 3100 + '跨片段题', '选项及后续题题干' + 'Y' * 600 + '卷尾解析')
    key = _text_source(project, '独立答案卷', '第2题：乙')
    first = _question('1', '跨片段题的完整题干', material_stem='共用材料 $\\alpha$', source_quote='跨片段题')
    second = _question('２．', '后续题', source_quote='选项及后续题题干')
    another_section = _question('1', '原卷未给答案的题', section_title='二、练习')
    calls = []

    def extract(**kwargs):
        assert kwargs['operation'] == 'assistant.chat.planner.workbench.qbank_extract'
        context = json.loads(kwargs['messages'][1]['content'])
        saved = project.question_banks.get()
        assert saved.status == 'processing'
        assert saved.processed_units == len(calls)
        calls.append(context)
        if len(calls) == 1:
            assert [part['locator'] for part in context['excerpts']] == ['部分 1', '部分 2']
            return {'questions': [first], 'answer_entries': []}
        assert saved.items.filter(prompt=first['prompt']).exists()
        if len(calls) == 2:
            return {
                'questions': [first, second, another_section],
                'answer_entries': [_entry('第1题', '一、单选题', 'ｃ', '卷尾解析'), _entry('99', answer='B')],
            }
        assert context['source_role'] == 'answers'
        # An answer-only file cannot introduce questions.
        return {'questions': [_question('99', '伪题')], 'answer_entries': [_entry('第2题', answer='b')]}

    monkeypatch.setattr(AIEngine, 'structured_output', extract)
    bank_id = _create(auth_client, project, [source], django_capture_on_commit_callbacks, [key])
    detail = auth_client.get(_url(project, bank_id)).json()
    listed = auth_client.get(_url(project)).json()
    assert listed == {
        'project_id': project.pk,
        'banks': [{key: value for key, value in detail.items() if key not in ('items', 'recent_exams')}],
    }
    assert set(listed['banks'][0]) == {
        'id', 'project_id', 'title', 'status', 'error_message', 'source_ids', 'answer_source_ids', 'total_units',
        'processed_units', 'platform_calls', 'question_count', 'answered_count', 'correct_count', 'wrong_count', 'favorite_count',
        'schema_version', 'metadata', 'created_at', 'updated_at',
    }
    assert set(detail['items'][0]) == {
        'id', 'order_index', 'number_label', 'section_title', 'question_type', 'material_stem', 'prompt',
        'options', 'correct_answer', 'has_official_answer', 'explanation', 'rubric', 'has_figure',
        'figure_url', 'figure_caption', 'source_id', 'source_chunk_id', 'source_page', 'source_locator',
        'source_quote', 'confidence', 'is_edited', 'progress',
    }
    assert (detail['status'], detail['total_units'], detail['processed_units'], detail['question_count']) == ('ready', 3, 3, 3)
    combined = ['\n\n'.join(excerpt['text'] for excerpt in call['excerpts']) for call in calls[:2]]
    assert combined[0][-350:] == combined[1][:350]
    assert [item['correct_answer'] for item in detail['items']] == ['C', 'B', None]
    assert [item['has_official_answer'] for item in detail['items']] == [True, True, False]
    assert detail['items'][0]['material_stem'] == '共用材料 $\\alpha$'
    assert detail['items'][0]['explanation'] == '卷尾解析'
    assert detail['items'][1]['source_chunk_id'] == source.chunks.get(chunk_index=1).pk
    assert detail['answer_source_ids'] == [str(key.pk)]
    assert usage_info(project.user)['used'] == 3


@pytest.mark.parametrize('image_source', [False, True])
def test_vision_figure_download_and_cleanup(
    auth_client, project, monkeypatch, django_capture_on_commit_callbacks, image_source,
):
    name, data = ('试卷.png', _picture()) if image_source else ('试卷.pdf', _vector_pdf())
    source = _upload(auth_client, project, name, data, django_capture_on_commit_callbacks)
    dimensions = []

    def vision(**kwargs):
        image_url = kwargs['messages'][1]['content'][1]['image_url']['url']
        assert image_url.startswith('data:image/png;base64,')
        with Image.open(BytesIO(base64.b64decode(image_url.split(',')[1]))) as page:
            dimensions.append(page.size)
            assert page.mode == 'RGB'
        return {'questions': [
            _question('1', '根据配图求 $x+y$', has_figure=True, figure_bbox=[100, 100, 900, 900]),
            _question('2', '根据配图求 $x-y$', has_figure=True, figure_bbox=[900, 0, 100, 1000]),
        ], 'answer_entries': []}

    monkeypatch.setattr(AIEngine, 'structured_output', vision)
    bank_id = _create(auth_client, project, [source], django_capture_on_commit_callbacks)
    detail = auth_client.get(_url(project, bank_id)).json()
    assert detail['status'] == 'ready'
    assert len(dimensions) == 1
    assert detail['question_count'] == 2
    for position, item in enumerate(detail['items']):
        assert item['has_figure'] is True
        assert item['source_page'] == 1
        assert item['figure_caption'] == (source.title if image_source else '原卷第 1 页配图')
        response = auth_client.get(item['figure_url'])
        assert response.status_code == 200
        assert response['Content-Type'] == 'image/png'
        assert response['X-Content-Type-Options'] == 'nosniff'
        assert response['Cache-Control'] == 'private, no-store'
        with Image.open(BytesIO(b''.join(response.streaming_content))) as image:
            assert image.size == (tuple(round(x * 0.8) for x in dimensions[0]) if position == 0 else dimensions[0])
        response.close()
    figures = [item.figure_image for item in ProjectQuestionItem.objects.filter(bank_id=bank_id)]
    if image_source:
        with django_capture_on_commit_callbacks(execute=True):
            source_url = reverse('project-source-detail', args=[project.pk, source.pk])
            assert auth_client.delete(source_url).status_code == 204
        detached = auth_client.get(_url(project, bank_id)).json()
        assert detached['question_count'] == 2
        for item in detached['items']:
            assert not item['has_figure']
            assert item['figure_url'] is None
            assert item['source_chunk_id'] is None
            assert item['source_page'] is None
            assert item['source_locator'] == ''
            assert item['source_quote'] == ''
        for item in detail['items']:
            assert auth_client.get(item['figure_url']).status_code == 404
        assert all(not figure.storage.exists(figure.name) for figure in figures)
    with django_capture_on_commit_callbacks(execute=True):
        assert auth_client.delete(_url(project, bank_id)).status_code == 204
    assert all(not figure.storage.exists(figure.name) for figure in figures)


@pytest.mark.parametrize(('kind', 'reference', 'answer', 'expected', 'correct'), [
    ('single_choice', 'A', ' ａ ', 1.0, True),
    ('multiple_choice', ['A', 'C'], ['ｃ', 'a', 'C'], 1.0, True),
    ('multiple_choice', ['A', 'C'], ['A'], 0.0, False),
    ('true_false', 'F', '错误', 1.0, True),
    ('true_false', 'T', 'true', 1.0, True),
    ('fill_blank', ['Hello world', '北京'], ['ＨＥＬＬＯ　world！', '上 海'], 0.5, False),
    ('fill_blank', ['ABC', '中央财经大学'], ['ａｂｃ！', '中央 财经大学'], 1.0, True),
    ('fill_blank', ['1.5', '-3', '1/2'], ['15', '3', '12'], 0.0, False),
    ('fill_blank', ['1.5', '-3', '1/2'], ['１．５！', '－３', '１／２'], 1.0, True),
])
def test_objective_grading(auth_client, bank, kind, reference, answer, expected, correct):
    item = _item(bank, kind, reference)
    response = _answer(auth_client, bank, item, answer)
    assert response.status_code == 200, response.data
    result = response.json()
    assert result == {
        'item_id': str(item.pk), 'score': expected, 'max_score': 1.0, 'is_correct': correct,
        'grading_method': 'answer_key', 'correct_answer': reference, 'explanation': '',
        'feedback': result['feedback'], 'progress': {
            'last_answer': answer, 'last_score': expected, 'is_correct': correct, 'last_feedback': result['feedback'],
            'last_grading_method': 'answer_key', 'attempt_count': 1, 'wrong_count': int(not correct),
            'is_favorite': False, 'user_note': '', 'last_answered_at': result['progress']['last_answered_at'],
        },
    }
    assert result['progress']['last_answered_at']


@pytest.mark.parametrize('mode', ['ai', 'provider_error', 'invalid_score', 'quota'])
def test_subjective_grading_confirmation_and_fallback(auth_client, bank, monkeypatch, mode):
    rubric = [{'criterion': '指出方向', 'keywords': ['下降']}, {'criterion': '说明原因', 'keywords': ['贴现']}]
    item = _item(bank, 'subjective', '价格下降，贴现率上升。', rubric=rubric)
    if mode == 'quota':
        config = get_weekly_quota_config()
        config.experience_calls = 0
        config.save(update_fields=['experience_calls'])
    mock = Mock(
        return_value={'score': 1.5 if mode == 'invalid_score' else 0.75, 'feedback': 'AI 反馈'},
        side_effect=AICallError('unavailable') if mode == 'provider_error' else None,
    )
    monkeypatch.setattr(AIEngine, 'structured_output', mock)
    response = _answer(auth_client, bank, item, '价格下降')
    assert response.status_code == 200, response.data
    result = response.json()
    expected = (0.75, 'ai_rubric') if mode == 'ai' else (0.5, 'keyword')
    assert (result['score'], result['grading_method']) == expected
    if mode == 'quota':
        mock.assert_not_called()
    else:
        assert mock.call_args.kwargs['operation'] == 'quizzes.grade.workbench_qbank'
    assert usage_info(bank.user)['used'] == int(mode == 'ai')
    assert not AIUsageReservation.objects.filter(user=bank.user, status='pending').exists()


def test_missing_answer_and_self_check(auth_client, bank):
    item = _item(bank, correct=None)
    ungraded = _answer(auth_client, bank, item, None).json()
    assert (ungraded['score'], ungraded['is_correct'], ungraded['grading_method']) == (None, None, 'ungraded')
    assert ungraded['progress']['attempt_count'] == 1
    wrong = _answer(auth_client, bank, item, 'A', self_correct=False).json()
    assert (wrong['score'], wrong['is_correct'], wrong['grading_method']) == (0.0, False, 'self_check')
    assert wrong['progress']['wrong_count'] == 1
    corrected = _answer(auth_client, bank, item, None, self_correct=True).json()
    assert (corrected['is_correct'], corrected['progress']['attempt_count'], corrected['progress']['wrong_count']) == (True, 3, 1)


def test_scoring_change_invalidates_attempt_but_preserves_notes(auth_client, bank):
    item = _item(bank)
    assert _answer(auth_client, bank, item, 'A').status_code == 200
    result = auth_client.patch(f'{_url(bank.project, bank.pk)}items/{item.pk}/', {
        'prompt': '修改题干', 'user_note': '保留',
    }, format='json')
    assert result.status_code == 200
    progress = result.data['progress']
    assert (progress['attempt_count'], progress['last_answered_at'], progress['user_note']) == (0, None, '保留')


def test_item_patch_exam_history_and_reset(auth_client, bank):
    first = _item(bank, number_label='1')
    second = _item(bank, 'fill_blank', ['甲', '乙'], order_index=1)
    third = _item(bank, correct=None, order_index=2)
    url = _url(bank.project, bank.pk)
    initial = auth_client.get(url).json()
    assert initial['items'][0]['progress'] == {
        'last_answer': None, 'is_correct': None, 'last_score': None, 'last_feedback': '', 'last_grading_method': '',
        'attempt_count': 0, 'wrong_count': 0, 'is_favorite': False, 'user_note': '', 'last_answered_at': None,
    }
    edited = auth_client.patch(f'{url}items/{first.pk}/', {
        'prompt': '更新题干', 'correct_answer': 'ｂ', 'is_favorite': True, 'user_note': ' 复习 ',
    }, format='json')
    assert edited.status_code == 200, edited.data
    assert edited.data['is_edited'] and edited.data['correct_answer'] == 'B'
    assert edited.data['prompt'] == '更新题干'
    assert edited.data['progress']['is_favorite'] and edited.data['progress']['user_note'] == ' 复习 '
    assert auth_client.patch(f'{url}items/{first.pk}/', {'correct_answer': 'Z'}, format='json').status_code == 400

    answers = [{'item_id': str(item.pk), 'answer': value}
               for item, value in [(first, 'B'), (second, ['甲', '错']), (third, 'A')]]
    exam = auth_client.post(f'{url}exam-submit/', {'duration_seconds': 600, 'answers': answers}, format='json')
    assert exam.status_code == 201, exam.data
    result = exam.json()
    assert [result[k] for k in ('duration_seconds', 'score', 'max_score', 'correct_count', 'answered_count', 'total_count')] == [
        600, 1.5, 2.0, 1, 3, 3,
    ]
    assert set(result['results'][0]) == {
        'item_id', 'answer', 'correct_answer', 'is_correct', 'score', 'max_score', 'grading_method', 'feedback',
    }
    assert [row['score'] for row in result['results']] == [1.0, 0.5, None]
    assert auth_client.post(f'{url}exam-submit/', {
        'duration_seconds': 600, 'answers': [*answers, answers[0]],
    }, format='json').status_code == 400
    detail = auth_client.get(url).json()
    assert detail['recent_exams'] == [result]
    assert [detail[key] for key in ('answered_count', 'correct_count', 'wrong_count', 'favorite_count')] == [3, 1, 1, 1]
    assert detail['items'][0]['progress']['is_favorite']
    assert ProjectQuestionProgress.objects.filter(bank=bank, attempt_count=1).count() == 3
    reset = auth_client.patch(url, {'action': 'reset_progress'}, format='json')
    assert reset.status_code == 200, reset.data
    assert [reset.data[key] for key in ('answered_count', 'correct_count', 'wrong_count', 'favorite_count')] == [0, 0, 0, 0]
    assert auth_client.get(url).json()['recent_exams'] == []
    assert auth_client.delete(f'{url}items/{first.pk}/').status_code == 204
    assert auth_client.get(url).json()['question_count'] == 2


def test_exam_max_score_includes_unanswered_gradable_questions(auth_client, bank):
    first = _item(bank)
    _item(bank, 'fill_blank', ['1.5'])
    _item(bank, 'subjective', None, rubric=[{'criterion': '指出方向', 'keywords': ['下降']}])
    _item(bank, correct=None)
    exam = auth_client.post(_url(bank.project, bank.pk, 'exam-submit/'), {
        'duration_seconds': 60, 'answers': [{'item_id': str(first.pk), 'answer': 'A'}],
    }, format='json')
    assert exam.status_code == 201, exam.data
    assert [exam.data[k] for k in ('score', 'max_score', 'answered_count', 'total_count')] == [1.0, 3.0, 1, 4]
    assert ProjectQuestionProgress.objects.filter(bank=bank).count() == 1


def test_json_and_markdown_download(auth_client, bank):
    item = _item(bank, number_label='1', section_title='一、单选题', explanation='原文解释', source_page=3, source_locator='P.3')
    url = _url(bank.project, bank.pk, 'export/')
    response = auth_client.get(f'{url}?format=json')
    assert response.status_code == 200
    assert response['Content-Disposition'].startswith('attachment;')
    data = response.json()
    assert set(data) == {'schema_version', 'title', 'exported_at', 'question_count', 'questions'}
    assert data['question_count'] == 1
    assert data['questions'] == [{
        'number_label': '1', 'section_title': '一、单选题', 'question_type': 'single_choice', 'material_stem': '',
        'prompt': item.prompt, 'options': OPTIONS, 'correct_answer': 'A', 'has_official_answer': True,
        'explanation': '原文解释', 'rubric': [], 'source_page': 3, 'source_locator': 'P.3',
    }]
    response = auth_client.get(f'{url}?format=markdown', HTTP_ACCEPT='text/markdown')
    assert response.status_code == 200
    assert response['Content-Type'] == 'text/markdown; charset=utf-8'
    assert response['Content-Disposition'].endswith('.md')
    markdown = response.content.decode()
    assert all(text in markdown for text in ('# 原卷题库', '## 一、单选题', '### 1', '- A. 甲', '答案：A', '解析：原文解释'))
    assert auth_client.get(f'{url}?format=csv').status_code == 400


def test_authorization_and_project_scoped_sources(auth_client, project, bank):
    item = _item(bank)
    another = User.objects.create_user(username='其他用户', email='other-qbank@example.com')
    home = ConversationProject.objects.create(user=another, name='其他人的项目')
    shared = _text_source(home, '外部资料', '外部题目')
    unreachable = auth_client.post(_url(project), {'source_ids': [str(shared.pk)]}, format='json')
    assert unreachable.status_code == 400
    assert not home.question_banks.exists()
    workspace = Workspace.objects.create(
        institution=Institution.objects.create(name='集体空间', slug='qbank-isolated'),
        service_ends_on=timezone.localdate() + timedelta(days=10), max_students=3,
    )
    WorkspaceMembership.objects.create(workspace=workspace, user=project.user, role='admin')
    organization = signed_in(project.user)
    organization.credentials(HTTP_X_UNIMIND_WORKSPACE=str(workspace.pk))
    stranger = APIClient()
    stranger.force_authenticate(user=another)
    for client in (stranger, organization):
        url = _url(project, bank.pk)
        for method, path in [
            ('get', _url(project)), ('post', _url(project)), ('get', url), ('patch', url), ('delete', url),
            ('post', f'{url}items/{item.pk}/answer/'), ('patch', f'{url}items/{item.pk}/'),
            ('delete', f'{url}items/{item.pk}/'), ('get', f'{url}items/{item.pk}/figure/'),
            ('post', f'{url}exam-submit/'), ('get', f'{url}export/?format=markdown'),
        ]:
            assert getattr(client, method)(path).status_code in (403, 404), (method, path)
    org_project = organization.post('/api/ai/projects/', {'name': '机构项目'}, format='json')
    assert org_project.status_code == 201, org_project.data
    assert organization.get(reverse('project-question-bank-list', args=[org_project.data['id']])).status_code == 404
    assert auth_client.get(_url(home, bank.pk)).status_code == 404
    assert ProjectQuestionItem.objects.filter(pk=item.pk).exists()


def test_answer_keys_wait_for_all_questions_and_retry(auth_client, project, monkeypatch, django_capture_on_commit_callbacks):
    first = _text_source(project, '甲卷', '第一卷')
    second = _text_source(project, '乙卷', '答案' + 'X' * 3600, '第二卷')
    extract = Mock(side_effect=[
        {'questions': [_question('1', '哪项正确？'), _question('2', '哪项正确？', options=OPTIONS[:2])],
         'answer_entries': [_entry('2', '其他章节', 'A')]},
        {'questions': [], 'answer_entries': [_entry('1', '一、单选题', 'B', '乙卷解析')]},
        AICallError('interrupted'),
        {'questions': [_question('1', '另一题')], 'answer_entries': []},
    ])
    monkeypatch.setattr(AIEngine, 'structured_output', extract)
    bank_id = _create(auth_client, project, [first, second], django_capture_on_commit_callbacks)
    url = _url(project, bank_id)
    partial = auth_client.get(url).json()
    assert partial['status'] == 'partial' and partial['platform_calls'] == 1
    assert [q['correct_answer'] for q in partial['items']] == [None, None]
    with django_capture_on_commit_callbacks(execute=True):
        assert auth_client.patch(url, {'action': 'retry'}, format='json').status_code == 200
    done = auth_client.get(url).json()
    assert done['status'] == 'ready' and extract.call_count == 4
    assert [q['correct_answer'] for q in done['items']] == [None, None, 'B']
    assert [q['explanation'] for q in done['items']] == ['', '', '乙卷解析']
    assert done['platform_calls'] == usage_info(project.user)['used'] == 3


def test_partial_retry_keeps_existing_practice(auth_client, project, monkeypatch, django_capture_on_commit_callbacks):
    first, second = [_text_source(project, label, label) for label in ['题目 A', '题目 B']]
    extract = Mock(side_effect=[
        {'questions': [_question('1', '题干 A', correct_answer='A')], 'answer_entries': []},
        AICallError('no provider'),
        {'questions': [_question('1', '题干 B')], 'answer_entries': []},
    ])
    monkeypatch.setattr(AIEngine, 'structured_output', extract)
    bank_id = _create(auth_client, project, [first, second], django_capture_on_commit_callbacks)
    url = _url(project, bank_id)
    detail = auth_client.get(url).json()
    assert (detail['status'], detail['processed_units'], detail['question_count']) == ('partial', 2, 1)
    assert '1 个' in detail['error_message']
    item_id = detail['items'][0]['id']
    assert auth_client.post(f'{url}items/{item_id}/answer/', {'answer': 'A'}, format='json').status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        assert auth_client.patch(url, {'action': 'retry'}, format='json').status_code == 200
    detail = auth_client.get(url).json()
    assert (detail['status'], detail['processed_units'], detail['question_count']) == ('ready', 2, 2)
    assert extract.call_count == 3
    assert detail['items'][0]['id'] == item_id
    assert detail['items'][0]['progress']['attempt_count'] == 1
    assert AIUsageReservation.objects.filter(user=project.user, status='released').count() == 1


@pytest.mark.parametrize('mode', ['sync', 'eager', 'async', 'queue_down', 'production_queue_down'])
def test_dispatch_after_commit(project, settings, monkeypatch, django_capture_on_commit_callbacks, mode):
    bank = ProjectQuestionBank.objects.create(project=project, user=project.user, title='空题卷')
    settings.IS_PROD = mode == 'production_queue_down'
    settings.CELERY_TASK_ALWAYS_EAGER = mode == 'eager'
    enqueue = Mock(side_effect=OperationalError('queue down') if 'queue_down' in mode else None)
    monkeypatch.setattr(digitize_project_question_bank_task, 'apply_async', enqueue)
    with django_capture_on_commit_callbacks(execute=True):
        dispatch_question_bank_digitization(bank, sync=mode == 'sync')
        enqueue.assert_not_called()
    if mode in ('sync', 'eager'):
        enqueue.assert_not_called()
    else:
        enqueue.assert_called_once_with(args=(str(bank.pk),), retry=False)
    bank.refresh_from_db()
    assert bank.status == ('pending' if mode == 'async' else 'failed')
    if bank.status == 'failed':
        assert ('队列' if settings.IS_PROD else '未识别到题目') in bank.error_message


@pytest.mark.parametrize(('runtime', 'dsh'), [('ulr', False), ('legacy', False), ('legacy', True)])
def test_structured_output_routes_inline_images_to_the_vision_provider(
    settings, monkeypatch, runtime, dsh,
):
    settings.UNIMIND_LEARNING_RUNTIME = runtime
    settings.UNIMIND_DSH_GENERATION_ENABLED = dsh
    settings.UNIMIND_DSH_TEACHING_ENABLED = False
    monkeypatch.setenv('AI_MODEL_VISION', 'test-vision-model')
    monkeypatch.setenv('AI_VISION_BASE_URL', 'https://vision.example.test/complete')
    monkeypatch.setenv('AI_VISION_API_KEY', 'test-vision-key')
    # A noisy image produces a data URI above the native text request limit.
    image = Image.effect_noise((400, 400), 100).convert('RGB')
    file = BytesIO()
    image.save(file, format='PNG')
    uri = 'data:image/png;base64,' + base64.b64encode(file.getvalue()).decode()
    assert len(uri) > 65536
    messages = [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': uri}}]}]
    provider_response = Mock(status_code=200, headers={'Content-Type': 'application/json'})
    provider_response.json.return_value = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
        'id': 'c1', 'type': 'function', 'function': {'name': 'submit_qbank_extraction', 'arguments': '{"questions":[]}'},
    }]}}]}
    post = Mock(return_value=provider_response)
    monkeypatch.setattr(ai_service._session, 'post', post)
    result = AIEngine.structured_output(
        messages, {'type': 'object', 'properties': {'questions': {'type': 'array'}}, 'required': ['questions']},
        tool_name='submit_qbank_extraction', operation='assistant.chat.planner.workbench.qbank_extract', raise_on_error=True,
    )
    assert result == {'questions': []}
    assert post.call_args.args == ('https://vision.example.test/complete',)
    assert post.call_args.kwargs['json']['model'] == 'test-vision-model'
    assert post.call_args.kwargs['json']['messages'] == messages
    assert post.call_args.kwargs['json'].get('stream', False) == (runtime == 'ulr' or dsh)
