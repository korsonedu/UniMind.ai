"""Exercise source grounding through the HTTP and model tool boundaries."""
import asyncio
import json
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ai_assistant.models import (
    AIChatMessage, Bot, Conversation, ConversationProject, ProjectLearning, ProjectSource, ProjectSourceChunk,
)
from ai_assistant.services.facts.workbench_parsers import parse_text_content
from ai_assistant.services.project_learning_tools import PROJECT_LEARNING_NAMES
from ai_assistant.services.runtime.workbench_grounding import (
    RETRIEVAL_LIMIT, WORKBENCH_TOOL_NAMES, WorkbenchGrounding, active_sources, extract_workbench_citations,
)
from ai_engine.service import AIEngine
from courses.models import Course, TranscriptSegment, VideoTranscript
from users.models import AIUsageReservation, Institution, User, WeeklyAIQuotaConfig
from users.models_workspace import Workspace, WorkspaceLearner, WorkspaceMembership

pytestmark = pytest.mark.django_db(transaction=True)


def add_source(project, title, source_type=ProjectSource.Type.TEXT, **kwargs):
    return ProjectSource.objects.create(
        project=project, user=project.user, title=title, source_type=source_type,
        status=kwargs.pop('status', ProjectSource.Status.READY), **kwargs,
    )


def add_chunk(source, index, content, *, anchor='section', label='章节', **kwargs):
    return ProjectSourceChunk.objects.create(
        source=source, chunk_index=index, content=content, anchor_type=anchor, locator_label=label, **kwargs,
    )


@pytest.fixture
def project(user):
    return ConversationProject.objects.create(user=user, name='货币银行学')


@pytest.fixture
def materials(project):
    pdf = add_source(project, '金融教材.pdf', 'pdf', summary='货币乘数与存款派生', unit_count=8)
    pdf_chunk = add_chunk(pdf, 0, '原始存款经过多轮派生存款扩张。', anchor='page', label='P.7', page_number=7)
    slides = add_source(project, '银行学第3章.pptx', 'pptx', unit_count=4)
    slide_chunk = add_chunk(
        slides, 0, '法定准备金率越高，简单货币乘数越小。', anchor='slide', label='Slide 4',
        slide_number=4, heading='存款创造机制',
    )
    course = Course.objects.create(title='准备金演示', author=project.user, is_workbench_companion=True)
    video = add_source(project, '准备金演示.mp4', 'uploaded_media', companion_course=course)
    add_chunk(video, 0, '本节介绍银行资产负债表。', anchor='timestamp', label='00:00', start_seconds=0, end_seconds=50)
    video_chunk = add_chunk(
        video, 1, '以准备金为例演示每一轮可贷金额。', anchor='timestamp', label='02:03',
        start_seconds=123.75, end_seconds=147.25,
    )
    return pdf_chunk, slide_chunk, video_chunk


@pytest.fixture
def bot(settings, monkeypatch):
    settings.UNIMIND_DSH_XIAOYU_ENABLED = False
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 20})
    for target in (
        'ai_assistant.services.title_generator.sync_generate_title',
        'ai_assistant.tasks.generate_conversation_title.delay',
        'ai_assistant.services.trajectory_recorder.record_trajectory',
        'ai_assistant.services.memory_service.extract_memories_async',
        'ai_assistant.services.memory_service.extract_memories_with_mem0',
    ):
        monkeypatch.setattr(target, Mock(return_value=None))
    monkeypatch.setattr('ai_assistant.services.memory_service.build_memory_context', Mock(return_value=('', '')))
    # Simulate an intent router that removes every model tool.
    monkeypatch.setattr('ai_engine.tool_router.route_tools', Mock(return_value=[]))
    return Bot.objects.create(name='工作台小宇', bot_type='planner', is_xiaoyu=True)


def chat_payload(bot, project, **extra):
    return {'bot_id': bot.pk, 'project_id': project.pk, 'message': '请综合资料解释存款创造。',
            'conversation_id': str(uuid4()), 'request_id': str(uuid4()), **extra}


async def stream_events(response):
    return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]


def finish_chat(client, payload, monkeypatch, answer, *, stream=False):
    def model_answer(**kwargs):
        content = answer(**kwargs)
        if stream:
            kwargs['on_message'](content)
            return {'content': content, 'finish_reason': 'completed'}
        return {'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]}

    if stream:
        monkeypatch.setattr(AIEngine, 'call_ai_with_streaming_tools', model_answer)
    else:
        monkeypatch.setattr(AIEngine, 'call_ai_with_tools', model_answer)
        monkeypatch.setattr('ai_assistant.utils._THREAD_POOL.submit', lambda fn, *a, **kw: fn(*a, **kw))
    url = '/api/ai/chat/stream/' if stream else '/api/ai/chat/'
    response = client.post(url, payload, format='json')
    assert response.status_code == 200, getattr(response, 'data', None)
    if stream:
        events = asyncio.run(stream_events(response))
        return next((event for event in events if event.get('done')), events)
    assert response.data == {'status': 'pending'}
    return client.get(f"/api/ai/chat-requests/{payload['request_id']}/").data['response']


@pytest.mark.parametrize('stream', [False, True])
def test_cross_source_citations_in_history_and_done(
    auth_client, bot, project, materials, stream, settings, monkeypatch,
):
    # Workbench SSE also runs when the ordinary chat route uses the DSH runtime.
    settings.UNIMIND_DSH_XIAOYU_ENABLED = stream
    payload = chat_payload(bot, project)
    pdf, slide, video = materials
    content = '教材和视频解释了派生存款与金额变化[S1#C0, S3#C1]。课件给出准备金率关系[S2#C0]。[S1#C0，S9#C0]'

    def answer(messages, tools, tool_executor, **kwargs):
        assert '只用本轮选中的资料' in messages[0]['content']
        grounding = messages[-2]['content']
        for chunk, marker in zip(materials, ('S1#C0', 'S2#C0', 'S3#C1')):
            assert f'[{marker}] ({chunk.source.title} · {chunk.locator_label})' in grounding
            assert chunk.content in grounding
        assert '[S3#C0]' in grounding
        assert {item['function']['name'] for item in tools} == WORKBENCH_TOOL_NAMES
        assert tool_executor._allowed_tool_names == WORKBENCH_TOOL_NAMES
        return content

    done = finish_chat(auth_client, payload, monkeypatch, answer, stream=stream)
    assert done['full_content'] == content
    citations = done['metadata']['workbench_citations']
    assert [(row['cite_key'], row['index'], row['chunk_id']) for row in citations] == [
        ('S1#C0', 1, pdf.pk), ('S3#C1', 2, video.pk), ('S2#C0', 3, slide.pk),
    ]
    assert citations[0] == {
        'cite_key': 'S1#C0', 'index': 1, 'source_id': str(pdf.source_id),
        'source_title': pdf.source.title, 'source_type': 'pdf', 'chunk_id': pdf.pk, 'chunk_index': 0,
        'anchor_type': 'page', 'locator_label': 'P.7', 'heading': '', 'quote': pdf.content,
        'page_number': 7, 'slide_number': None, 'start_seconds': None, 'end_seconds': None, 'companion_url': None,
    }
    assert (citations[1]['start_seconds'], citations[1]['end_seconds'], citations[1]['companion_url']) == (
        123.75, 147.25, f'/course/{video.source.companion_course_id}?project={project.pk}&t=123',
    )
    assert (citations[2]['anchor_type'], citations[2]['slide_number'], citations[2]['heading']) == (
        'slide', 4, '存款创造机制',
    )
    assert AIChatMessage.objects.get(pk=done['message_id']).metadata['workbench_citations'] == citations
    history = auth_client.get('/api/ai/history/', {'conversation_id': payload['conversation_id']}).data
    assert next(row for row in history if row['role'] == 'assistant')['metadata']['workbench_citations'] == citations
    assert ProjectLearning.objects.get(project=project).planning_enabled is False


@pytest.mark.parametrize('selection', ['default', 'explicit', 'empty'])
def test_chat_uses_only_this_turns_selection(auth_client, bot, project, materials, selection, monkeypatch):
    pdf, slide, video = materials
    ProjectSource.objects.filter(pk=slide.source_id).update(is_selected=False)
    conversation = Conversation.objects.create(user=project.user, bot=bot, project=project, conversation_id=uuid4())
    AIChatMessage.objects.create(
        user=project.user, bot=bot, role='assistant', conversation_id=conversation.conversation_id,
        content='上一次对话的引用[S9#C0]。',
    )
    payload = chat_payload(bot, project, conversation_id=str(conversation.conversation_id))
    expected = [pdf, video] if selection == 'default' else []
    if selection == 'explicit':
        # A request can explicitly choose a ready source that is deselected in the project defaults.
        expected = [slide]
    if selection != 'default':
        payload['workbench_source_ids'] = [str(chunk.source_id) for chunk in expected]

    def answer(messages, tool_executor, **kwargs):
        context = '\n'.join(row['content'] for row in messages)
        assert '[S9#C0]' not in context
        for chunk in materials:
            assert (chunk.content in context) == (chunk in expected)
            result = json.loads(tool_executor('search_workbench_sources', {
                'query': chunk.content, 'source_id': str(chunk.source_id),
            }))
            if chunk in expected:
                assert chunk.pk in [match['citation']['chunk_id'] for match in result['chunks']]
            else:
                assert 'error' in result
        hits = json.loads(tool_executor('search_workbench_sources', {'query': '准备金率 原始存款'}))['chunks']
        assert {row['citation']['source_id'] for row in hits} <= {str(chunk.source_id) for chunk in expected}
        return '已按本轮资料回答。'

    assert finish_chat(auth_client, payload, monkeypatch, answer)['metadata']['workbench_citations'] == []
    sent = AIChatMessage.objects.get(conversation_id=conversation.conversation_id, role='user')
    assert sent.metadata.get('workbench_attachments', []) == [
        {'id': str(chunk.source_id), 'title': chunk.source.title, 'source_type': chunk.source.source_type}
        for chunk in expected
    ]


@pytest.mark.parametrize('path', ['/api/ai/chat/', '/api/ai/chat/stream/'])
def test_source_ids_validate_project_ownership_readiness_and_shape(auth_client, bot, project, materials, path):
    sibling = ConversationProject.objects.create(user=project.user, name='其他项目')
    wrong_project = add_source(sibling, '其他项目资料')
    pending = add_source(project, '解析中', status='processing')
    foreign_user = User.objects.create_user(username='foreign-source-owner')
    foreign_project = ConversationProject.objects.create(user=foreign_user, name='私有项目')
    foreign = add_source(foreign_project, '私有来源')
    for raw in ([str(wrong_project.pk)], [str(foreign.pk)], [str(pending.pk)], [str(uuid4())],
                None, str(materials[0].source_id), [1], ['invalid']):
        payload = chat_payload(bot, project, workbench_source_ids=raw)
        response = auth_client.post(path, payload, format='json')
        assert response.status_code == 400 and 'workbench_source_ids' in response.data
        assert not Conversation.objects.filter(conversation_id=payload['conversation_id']).exists()
        assert not AIChatMessage.objects.filter(conversation_id=payload['conversation_id']).exists()
    assert not AIUsageReservation.objects.filter(status='pending').exists()


def test_explicit_source_selection_is_part_of_request_identity(auth_client, bot, project, materials, monkeypatch):
    payload = chat_payload(bot, project, workbench_source_ids=[str(materials[0].source_id)])
    done = finish_chat(auth_client, payload, monkeypatch, lambda **kwargs: '教材说明[S1#C0]。')
    duplicate = auth_client.post('/api/ai/chat/', payload, format='json')
    assert duplicate.data['message_id'] == done['message_id']
    for selection in ([], [str(materials[1].source_id)]):
        conflict = auth_client.post('/api/ai/chat/', {**payload, 'workbench_source_ids': selection}, format='json')
        assert conflict.status_code == 400 and 'request_id' in conflict.data
    assert AIChatMessage.objects.filter(conversation_id=payload['conversation_id']).count() == 2


@pytest.mark.parametrize('stream', [False, True])
def test_ulr_grounding_preserves_selection_tools_and_receipt(
    auth_client, bot, project, materials, settings, tmp_path, monkeypatch, stream,
):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    selected, excluded, video = materials
    companion = video.source.companion_course
    companion.video_file = 'workbench_sources/companion.mp4'
    companion.save(update_fields=['video_file'])
    video.source.file = companion.video_file.name
    video.source.save(update_fields=['file'])
    transcript = VideoTranscript.objects.create(course=companion, asr_status='completed')
    TranscriptSegment.objects.create(transcript=transcript, index=0, start_time=120, end_time=150, text='私有伴学讲稿')
    payload = chat_payload(bot, project, workbench_source_ids=[str(selected.source_id)],
                           course_context={'course_id': companion.pk, 'video_seconds': 125})

    initial_messages = []

    def answer(messages, tools, **kwargs):
        assert selected.content not in messages[0]['content']
        assert all(excluded.content not in row['content'] for row in messages if isinstance(row['content'], str))
        assert '私有伴学讲稿' not in messages[0]['content']
        assert WORKBENCH_TOOL_NAMES <= {tool['function']['name'] for tool in tools}
        if messages[-1]['role'] != 'tool':
            assert messages[-2]['role'] == 'user'
            context = json.loads(messages[-2]['content'].split('\n', 1)[1])
            pinned = json.loads(messages[1]['content'].split('\n', 1)[1])
            assert selected.content in pinned['workbench']
            assert 'workbench' not in context
            assert '私有伴学讲稿' in context['course']
            initial_messages[:] = messages
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'read-source', 'type': 'function', 'function': {
                    'name': 'read_workbench_source_chunks', 'arguments': json.dumps({'source_id': 'S1'}),
                },
            }]}}]}
        assert messages[:-2] == initial_messages
        assert json.loads(messages[-1]['content'])['chunks'][0]['content'] == selected.content
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '原始存款产生派生存款[S1#C0]。'}}]}

    model = Mock(side_effect=answer)
    monkeypatch.setattr(AIEngine, 'call_provider', model)
    recovery_url = f"/api/ai/chat-requests/{payload['request_id']}/"
    if stream:
        response = auth_client.post('/api/ai/chat/stream/', payload, format='json')
        assert response.status_code == 200
        events = asyncio.run(stream_events(response))
        steps = [event for event in events if event.get('call_id') == 'read-source']
        assert [(step['status'], step['label']) for step in steps] == [
            ('running', '查看「金融教材.pdf」'), ('succeeded', '已查看「金融教材.pdf」的 1 个片段'),
        ]
        assert selected.content not in str(steps) and excluded.source.title not in str(steps)
        done = events[-1]
    else:
        monkeypatch.setattr('ai_assistant.utils._THREAD_POOL.submit', lambda fn: fn())
        response = auth_client.post('/api/ai/chat/', payload, format='json')
        assert response.data['status'] == 'pending'
        done = auth_client.get(recovery_url).data['response']

    assert done['engine'] == 'ulr'
    assert done['metadata']['course_context']['video_seconds'] == 125
    citation, = done['metadata']['workbench_citations']
    assert citation['chunk_id'] == selected.pk
    assert auth_client.get(recovery_url).data['response'] == done
    altered = {**payload, 'workbench_source_ids': [str(excluded.source_id)]}
    assert auth_client.post('/api/ai/chat/', altered, format='json').status_code == 400
    selected.source.delete()
    assert auth_client.get(recovery_url).data['status'] == 'failed'
    assert model.call_count == 2


def test_workbench_repairs_final_reply_without_replaying_tools(auth_client, bot, project, materials, settings, tmp_path, monkeypatch):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    selected = materials[0]
    payload = chat_payload(bot, project, workbench_source_ids=[str(selected.source_id)])
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    calls = [('find_learning_tools', {'group': 'authoring'}), ('unknown', {}),
             ('read_workbench_source_chunks', {}), ('read_workbench_source_chunks', {'source_id': 'S1'}),
             ('search_workbench_sources', {'query': '原始存款'})]

    def answer(messages, tools, **kwargs):
        index = model.call_count - 1
        if index == 1:
            assert json.loads(messages[-1]['content'])['group'] == 'authoring'
        if index == 2:
            assert 'read_workbench_source_chunks' in json.loads(messages[-1]['content'])['error']['available']
        if index == 3:
            assert json.loads(messages[-1]['content'])['source_ids'] == ['S1']
        if index < len(calls):
            name, args = calls[index]
            assert name == 'unknown' or name in {tool['function']['name'] for tool in tools}
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': str(index), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)},
            }]}}]}
        if index == len(calls):
            assert kwargs['tool_choice'] == 'none'
            content = '<function_calls><invoke name="unknown"></invoke></function_calls>'
        else:
            assert not tools and selected.content in str(messages)
            content = '原始存款产生派生存款[S1#C0]。'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

    model = Mock(side_effect=answer)
    monkeypatch.setattr(AIEngine, 'call_provider', model)
    response = auth_client.post('/api/ai/chat/stream/', payload, format='json')
    done = asyncio.run(stream_events(response))[-1]
    assert done.get('engine') == 'ulr' and model.call_count == 7
    assert done['metadata']['workbench_citations'][0]['chunk_id'] == selected.pk


def test_large_corpus_search_and_tool_only_citation(auth_client, bot, project, monkeypatch):
    monkeypatch.delenv('AI_EMBEDDING_BASE_URL', raising=False)
    embedding = Mock(side_effect=AssertionError('unconfigured embedding'))
    monkeypatch.setattr('ai_engine.tool_router._call_embedding_api', embedding)
    book = add_source(project, '资料集.pdf', 'pdf', unit_count=25)
    for index in range(25):
        add_chunk(book, index, 'liquidity reserve ' * 65, anchor='page', label=f'P.{index + 1}', page_number=index + 1)
    distant = add_chunk(book, 25, '货币乘数由准备金率决定。', anchor='page', label='P.26', page_number=26)
    add_chunk(book, 26, '债券的reinvestment risk影响投资回报。', anchor='page', label='P.27', page_number=27)
    private = add_source(ConversationProject.objects.create(user=project.user, name='其他项目'), '边界资料')
    add_chunk(private, 0, '货币乘数与准备金率的另一种解释。')
    payload = chat_payload(bot, project, message='liquidity reserve')

    def answer(messages, tool_executor, **kwargs):
        injected = messages[-2]['content']
        assert injected.count('] (资料集.pdf · P.') == RETRIEVAL_LIMIT
        assert '货币乘数' not in injected
        assert distant.pk not in {c['chunk_id'] for c in tool_executor.workbench_grounding.citation_registry.values()}
        chinese = json.loads(tool_executor('search_workbench_sources', {'query': '货币乘数 准备金率'}))
        assert chinese['chunks'][0]['citation']['chunk_id'] == distant.pk
        english = json.loads(tool_executor('search_workbench_sources', {'query': 'REINVESTMENT risk', 'source_id': 'S1'}))
        assert english['chunks'][0]['marker'] == '[S1#C26]'
        contiguous = json.loads(tool_executor('read_workbench_source_chunks', {
            'source_id': str(book.pk), 'start_chunk': 25, 'limit': 1,
        }))
        assert contiguous['next_chunk'] == 26 and contiguous['chunks'][0]['marker'] == '[S1#C25]'
        page = json.loads(tool_executor('read_workbench_source_chunks', {
            'source_id': 'S1', 'locator': {'unit': 'page', 'start': 27, 'end': 27},
        }))
        assert [row['marker'] for row in page['chunks']] == ['[S1#C26]']
        assert 'error' in json.loads(tool_executor('search_workbench_sources', {
            'query': '货币乘数', 'source_id': str(private.pk),
        }))
        assert 'error' in json.loads(tool_executor('read_workbench_source_chunks', {'source_id': str(private.pk)}))
        return '准备金率影响货币乘数[S1#C25]。'

    done = finish_chat(auth_client, payload, monkeypatch, answer)
    assert [row['chunk_id'] for row in done['metadata']['workbench_citations']] == [distant.pk]
    embedding.assert_not_called()


def test_workbench_manifest_reads_chunk_metadata_only(project):
    source = add_source(project, '讲义', summary='资料摘要', unit_count=2)
    add_chunk(source, 0, '第一段正文', heading='存款创造')
    add_chunk(source, 1, '第二段正文', heading='存款创造')
    add_chunk(source, 2, '第三段正文', heading='准备金')
    add_chunk(add_source(project, '未选中', is_selected=False), 0, '未选中正文')
    grounding = WorkbenchGrounding(project, active_sources(project), precise=True)

    with CaptureQueriesContext(connection) as queries:
        manifest = grounding.manifest()

    assert manifest == [{
        'alias': 'S1', 'source_id': str(source.pk), 'title': '讲义', 'type': 'text',
        'unit_count': 2, 'chunk_count': 3, 'headings': ['存款创造', '准备金'],
    }]
    assert len(queries) == 1
    assert '"content"' not in queries[0]['sql'] and '"metadata"' not in queries[0]['sql']
    assert grounding.citation_registry == {}


@pytest.mark.parametrize('padding', [0, 6_100])
def test_ulr_workbench_pins_full_text_before_history_and_updates_selection(
    auth_client, bot, project, materials, settings, tmp_path, monkeypatch, padding,
):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    monkeypatch.setattr('ai_assistant.utils._THREAD_POOL.submit', lambda fn: fn())
    selected, changed, _ = materials
    selected.content += '甲' * padding
    selected.save(update_fields=['content'])
    payload = chat_payload(bot, project, workbench_source_ids=[str(selected.source_id)])

    def stop(content):
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

    def context(messages):
        pinned = messages[1]
        assert pinned['role'] == 'user'
        return json.loads(pinned['content'].split('\n', 1)[1])

    def initial(messages, **kwargs):
        assert selected.content in context(messages)['workbench']
        return stop('教材说明了存款创造的第一步[S1#C0]。')

    def follow_up(messages, tools, **kwargs):
        assert WORKBENCH_TOOL_NAMES <= {tool['function']['name'] for tool in tools}
        assert selected.content in context(messages)['workbench']
        assert messages[2:-2] == [
            {'role': 'user', 'content': payload['message']},
            {'role': 'assistant', 'content': '教材说明了存款创造的第一步。'},
        ]
        readonly = json.loads(messages[-2]['content'].split('\n', 1)[1])
        assert 'workbench' not in readonly
        assert 'workbench_manifest' not in readonly
        return stop('推导从原始存款开始[S1#C0]。')

    def new_selection(messages, **kwargs):
        assert changed.content in context(messages)['workbench']
        assert all(selected.content not in row['content'] for row in messages)
        return stop('课件给出准备金率关系[S1#C0]。')

    def submit(turn):
        response = auth_client.post('/api/ai/chat/', turn, format='json')
        assert response.data['status'] == 'pending'
        saved = auth_client.get(f"/api/ai/chat-requests/{turn['request_id']}/").data
        assert saved['status'] == 'completed', saved
        return saved['response']

    answers = iter((initial, follow_up, new_selection))
    model = Mock(side_effect=lambda messages, **kwargs: next(answers)(messages, **kwargs))
    monkeypatch.setattr(AIEngine, 'call_provider', model)
    submit(payload)
    next_turn = {**payload, 'request_id': str(uuid4()), 'message': '那具体怎么推导？'}
    done = submit(next_turn)
    citation, = done['metadata']['workbench_citations']
    assert citation['chunk_id'] == selected.pk
    changed_turn = {**payload, 'request_id': str(uuid4()), 'message': '现在看这份课件。',
                    'workbench_source_ids': [str(changed.source_id)]}
    done = submit(changed_turn)
    citation, = done['metadata']['workbench_citations']
    assert citation['chunk_id'] == changed.pk
    assert model.call_count == 3
    first, following, changed_call = model.call_args_list
    assert first.args[0][:2] == following.args[0][:2]
    assert first.kwargs['tools'] == following.kwargs['tools']
    assert first.args[0][0] == changed_call.args[0][0]
    assert first.args[0][1] != changed_call.args[0][1]


@pytest.mark.parametrize('total_chars', [6_001, 18_000, 18_001])
def test_static_context_covers_complete_sources_through_18k(project, monkeypatch, total_chars):
    monkeypatch.delenv('AI_EMBEDDING_BASE_URL', raising=False)
    source = add_source(project, '项目讲义', summary='摘' * 600 + '不进资料清单')
    relevant = '法定准备金率影响存款创造。'
    unrelated = '甲' * (total_chars - len(relevant))
    add_chunk(source, 0, unrelated)
    appendix = add_source(project, '项目讲义附录')
    add_chunk(appendix, 0, relevant)
    grounding = WorkbenchGrounding(project, active_sources(project, [source.pk, appendix.pk]), precise=True)

    context = grounding.context('准备金率')
    assert relevant in context
    full = total_chars <= 18_000
    assert grounding.is_full_text() == full
    assert ('[S1#C0]' in context) == full
    assert '不进资料清单' not in context
    if full:
        fresh = WorkbenchGrounding(project, active_sources(project, [appendix.pk, source.pk]), precise=True)
        assert grounding.source_versions == fresh.source_versions
        assert grounding.static_context() == fresh.context('另一个问题') == context
        assert fresh.citation_registry['S2#C0L1']['quote'] == relevant
        assert unrelated in context
        assert [row['content'] for row in grounding.studio_excerpts('准备金率')] == [unrelated, relevant]
    else:
        assert grounding.static_context() == ''


def test_workbench_tool_excerpts_keep_raw_text_and_compact_precise_references(project, monkeypatch):
    monkeypatch.delenv('AI_EMBEDDING_BASE_URL', raising=False)
    source = add_source(project, '项目讲义')
    content = '开头\n' + '甲' * 1700 + '\nreinvestment risk\n' + '乙' * 1500
    chunk = add_chunk(source, 0, content)
    grounding = WorkbenchGrounding(project, active_sources(project), precise=True)

    match, = grounding.search_workbench_sources('reinvestment risk')['chunks']
    assert len(match['content']) == 1_500
    assert match['content'].split('\n')[1] == 'reinvestment risk'
    assert match['references']['[S1#C0L3]'] == {'line': 2}
    assert '[S1#C0L1]' not in match['references']
    assert 'S1#C0L1' not in grounding.citation_registry
    assert 'inline_references' not in match
    assert 'quote' not in match['citation']
    assert json.dumps(match).count('reinvestment risk') == 1
    assert match['citation']['chunk_id'] == chunk.pk
    found, = extract_workbench_citations('见原文[S1#C0L3]', grounding.citation_registry)
    assert (found['line'], found['quote']) == (3, 'reinvestment risk')

    row, = grounding.read_workbench_source_chunks('S1')['chunks']
    assert row['content'] == content
    assert row['references']['[S1#C0L3]'] == {'line': 3}
    assert 'inline_references' not in row


def test_search_tool_caps_results_and_transcript_references_to_visible_excerpts(project, monkeypatch):
    monkeypatch.delenv('AI_EMBEDDING_BASE_URL', raising=False)
    course = Course.objects.create(title='演示', author=project.user, is_workbench_companion=True)
    video = add_source(project, '演示.mp4', 'uploaded_media', companion_course=course)
    parts = ['前' * 1300, '甲' * 1600, 'needle', '后' * 1800]
    for index in range(8):
        add_chunk(
            video, index, ''.join(parts[:2]) + ' ' + ' '.join(parts[2:]), anchor='timestamp',
            start_seconds=0, end_seconds=4, metadata={'segments': [
                {'text': part, 'start_time': number, 'end_time': number + 1}
                for number, part in enumerate(parts)
            ]},
        )
    grounding = WorkbenchGrounding(project, active_sources(project), precise=True)

    rows = grounding.search_workbench_sources('needle')['chunks']
    assert len(rows) == 6
    row = rows[0]
    key = row['marker'][1:-1]
    assert len(row['content']) == 1_500
    assert f'[{key}T1]' not in row['references']
    assert f'{key}T1' not in grounding.citation_registry
    span = row['references'][f'[{key}T3]']
    assert row['content'][span['start_char']:span['end_char']] == 'needle'
    assert 'inline_references' not in row
    citation, = extract_workbench_citations(f'见字幕[{key}T3]', grounding.citation_registry)
    assert (citation['quote'], citation['start_seconds']) == ('needle', 2)


def test_workbench_skips_repeated_embedding_timeouts(project, monkeypatch):
    import httpx

    monkeypatch.setenv('AI_EMBEDDING_BASE_URL', 'http://127.0.0.1:1234/v1')
    add_chunk(add_source(project, '教材'), 0, '存款准备金与货币乘数')
    embedding = Mock(side_effect=httpx.ReadTimeout('timeout'))
    monkeypatch.setattr('ai_engine.tool_router._call_embedding_api', embedding)
    turn = WorkbenchGrounding(project, active_sources(project))
    for query in ('准备金', '货币乘数'):
        assert turn.search_workbench_sources(query)['chunks']
    embedding.assert_called_once()


def test_configured_embeddings_add_semantic_matches(project, monkeypatch):
    monkeypatch.setenv('AI_EMBEDDING_BASE_URL', 'http://127.0.0.1:1234/v1')
    related = add_chunk(add_source(project, '视频讲义'), 0, '资产流动性折价')
    add_chunk(add_source(project, '其他资料'), 0, '国际收支平衡表')
    embedding = Mock(return_value=[[1, 0], [1, 0], [0, 1]])
    monkeypatch.setattr('ai_engine.tool_router._call_embedding_api', embedding)
    turn = WorkbenchGrounding(project, active_sources(project))
    hits = turn.search_workbench_sources('marketability')['chunks']
    assert [row['citation']['chunk_id'] for row in hits] == [related.pk]
    assert embedding.call_args.kwargs['timeout'] == 1.0


@pytest.mark.parametrize(('platform', 'expected'), [
    ('bilibili', 'https://www.bilibili.com/video/BVtest3?p=3&t=120'),
    ('youtube', 'https://www.youtube.com/watch?v=BVtest3&t=120s'),
    ('other', 'https://video.example/lecture'),
])
def test_external_video_citation_links_and_timestamp_read(project, platform, expected):
    video = add_source(project, '外部视频', 'external_video', source_url='https://video.example/lecture',
                       metadata={'platform': platform, 'external_id': 'BVtest3', 'part': 3})
    add_chunk(video, 0, '导言', anchor='timestamp', start_seconds=0, end_seconds=10)
    add_chunk(video, 1, '案例分析', anchor='timestamp', start_seconds=120.9, end_seconds=135.2)
    turn = WorkbenchGrounding(project, active_sources(project))
    results = turn.read_workbench_source_chunks(
        'S1', locator={'unit': 'timestamp', 'start': 130, 'end': 140},
    )
    assert [row['marker'] for row in results['chunks']] == ['[S1#C1]']
    citation, = extract_workbench_citations('案例见这里[S1#C1]。[S1#C0]', turn.citation_registry)
    assert citation['companion_url'] == expected


@pytest.mark.parametrize('planning_enabled', [False, True])
def test_institution_chat_preserves_its_planning_mode(api_client, user, bot, planning_enabled, monkeypatch):
    institution = Institution.objects.create(name='机构', slug='workbench-isolation')
    workspace = Workspace.objects.create(
        institution=institution, service_ends_on=timezone.localdate() + timedelta(days=7), max_students=5,
    )
    WorkspaceMembership.objects.create(workspace=workspace, user=user)
    learner = User.objects.create_user(username='workbench-learner', institution=institution)
    WorkspaceLearner.objects.create(account=user, workspace=workspace, user=learner)
    api_client.force_authenticate(learner)
    project = ConversationProject.objects.create(user=learner, name='机构课业')
    ProjectLearning.objects.create(project=project, planning_enabled=planning_enabled)
    source = add_source(project, '机构来源')
    add_chunk(source, 0, 'INSTITUTION_SOURCE_TEXT')

    def answer(messages, tools, tool_executor, **kwargs):
        assert 'INSTITUTION_SOURCE_TEXT' not in '\n'.join(row['content'] for row in messages)
        assert tool_executor.workbench_grounding is None
        assert {tool['function']['name'] for tool in tools} == (PROJECT_LEARNING_NAMES if planning_enabled else set())
        assert 'error' in json.loads(tool_executor('read_workbench_source_chunks', {'source_id': str(source.pk)}))
        return '机构空间回答。'

    payload = chat_payload(bot, project, workbench_source_ids=[str(source.pk)])
    done = finish_chat(api_client, payload, monkeypatch, answer, stream=planning_enabled)
    assert 'workbench_citations' not in done['metadata']
    url = f'/api/ai/projects/{project.pk}/workbench-overview/'
    assert api_client.get(url).status_code == 403
    assert api_client.post(url).status_code == 403


def test_overview_fast_get_model_post_and_selection_invalidation(auth_client, project, materials, monkeypatch):
    url = f'/api/ai/projects/{project.pk}/workbench-overview/'
    output = {'overview': '三份资料共同解释了存款创造。', 'suggested_questions': [
        '教材和课件对准备金率的解释如何对应？', '视频中的例子体现了什么关系？', '尝试推导简单货币乘数。',
    ]}
    model = Mock(return_value=output)
    monkeypatch.setattr(AIEngine, 'structured_output', model)
    first = auth_client.get(url).data
    assert '货币乘数与存款派生' in first['overview']
    assert len(first['suggested_questions']) == 4
    assert all(chunk.source.title in first['overview'] for chunk in materials)
    model.assert_not_called()

    response = auth_client.post(url)
    assert response.status_code == 200
    assert response.data == {**output, 'source_signature': first['source_signature']}
    model.assert_called_once()
    prompt = model.call_args.kwargs['messages'][-1]['content']
    assert all(chunk.content in prompt for chunk in materials)
    project.refresh_from_db()
    assert project.workbench_overview == response.data
    assert auth_client.get(url).data == auth_client.post(url).data == response.data
    model.assert_called_once()

    slide = materials[1]
    assert auth_client.patch(f'/api/ai/projects/{project.pk}/sources/{slide.source_id}/',
                             {'is_selected': False}, format='json').status_code == 200
    next_overview = auth_client.get(url).data
    assert next_overview['source_signature'] != first['source_signature']
    assert slide.source.title not in next_overview['overview']
    assert auth_client.post(url).data['source_signature'] == next_overview['source_signature']
    assert model.call_count == 2 and slide.content not in model.call_args.kwargs['messages'][-1]['content']

    # Updating a source that stays selected also invalidates its synthesis.
    pdf = materials[0]
    assert auth_client.patch(f'/api/ai/projects/{project.pk}/sources/{pdf.source_id}/',
                             {'title': '新版金融教材.pdf'}, format='json').status_code == 200
    renamed = auth_client.get(url).data
    assert renamed['source_signature'] != next_overview['source_signature']
    assert '新版金融教材.pdf' in renamed['overview']


def test_overview_scope_empty_and_failed_synthesis(auth_client, project, monkeypatch):
    other = User.objects.create_user(username='overview-other')
    foreign_project = ConversationProject.objects.create(user=other, name='私有项目')
    foreign_url = f'/api/ai/projects/{foreign_project.pk}/workbench-overview/'
    model = Mock(return_value={'overview': '无效结果', 'suggested_questions': []})
    monkeypatch.setattr(AIEngine, 'structured_output', model)
    assert auth_client.get(foreign_url).status_code == auth_client.post(foreign_url).status_code == 404

    url = f'/api/ai/projects/{project.pk}/workbench-overview/'
    add_source(project, '仍待处理', status='pending')
    empty = auth_client.get(url).data
    assert empty['overview'] == '' and empty['suggested_questions'] == []
    assert auth_client.post(url).data == empty
    model.assert_not_called()

    add_chunk(add_source(project, '正文'), 0, '已经就绪的文本')
    assert auth_client.post(url).status_code == 502
    project.refresh_from_db()
    assert not project.workbench_overview
    assert '已经就绪的文本' in auth_client.get(url).data['overview']


def test_overview_rejects_synthesis_if_selection_changes_during_generation(auth_client, project, monkeypatch):
    source = add_source(project, '会被取消选择的正文', summary='正文摘要')
    url = f'/api/ai/projects/{project.pk}/workbench-overview/'

    def generate(**kwargs):
        source.is_selected = False
        source.save(update_fields=['is_selected', 'updated_at'])
        return {'overview': '上一版选择的综合概览', 'suggested_questions': ['问题一？', '问题二？', '问题三？']}

    monkeypatch.setattr(AIEngine, 'structured_output', generate)
    assert auth_client.post(url).status_code == 409
    project.refresh_from_db()
    assert project.workbench_overview == {}
    assert auth_client.get(url).data['overview'] == ''


def test_chat_cites_exact_article_line_and_second_subtitle(auth_client, bot, project, materials, monkeypatch):
    article = add_source(project, '原文.md')
    text_chunk, = parse_text_content('# 摘要\n\n\n\n第一行\n引用目标')
    article_chunk = ProjectSourceChunk.objects.create(source=article, chunk_index=0, **text_chunk)
    _, _, video_chunk = materials
    video_chunk.metadata = {'segments': [
        {'start_time': 124.0, 'end_time': 129.0, 'text': '例子的开头'},
        {'start_time': 138.25, 'end_time': 142.0, 'text': '被引用的句子'},
    ]}
    video_chunk.save(update_fields=['metadata'])

    payload = chat_payload(bot, project)
    payload['workbench_source_ids'] = [str(article.pk), str(video_chunk.source_id)]
    # Source aliases follow import order.
    payload['message'] = '结合视频和文章解释。'

    def answer(messages, tools, tool_executor, **kwargs):
        keys = tool_executor.workbench_grounding.aliases
        article_key = f'{keys[article.pk]}#C0L4'
        video_key = f'{keys[video_chunk.source_id]}#C1T2'
        source_text = '\n'.join(row['content'] for row in messages)
        assert f'[{article_key}] 引用目标' in source_text
        assert f'[{video_key}] 被引用的句子' in source_text
        return f'文章的依据[{article_key}]，视频的依据[{video_key}]。[S2#C1T9]'

    done = finish_chat(auth_client, payload, monkeypatch, answer, stream=True)
    article_ref, video_ref = done['metadata']['workbench_citations']
    assert (article_ref['chunk_id'], article_ref['line'], article_ref['chunk_line']) == (article_chunk.pk, 6, 4)
    assert video_ref['start_seconds'] == 138.25

@pytest.mark.parametrize('follow_up', [False, True])
def test_ulr_library_word_summary_recovers_tool_batches_and_keeps_the_saved_document(
    auth_client, bot, project, settings, tmp_path, monkeypatch, follow_up,
):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.extract_memories_async', Mock())

    project.local_folder_id = uuid4()
    project.save(update_fields=['local_folder_id'])
    material = add_source(project, '测试教材')
    other = add_source(project, '测试讲义')
    for source, text in ((material, '准备金原文'), (other, '存款限制说明')):
        for index in range(12):
            add_chunk(source, index, f'{text}第{index}节 ' * 160, label=f'第{index}节')

    def call(name, arguments):
        return {'id': str(uuid4()), 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(arguments, ensure_ascii=False)}}

    file_call = call('project_file', {'action': 'create', 'path': '复习摘要.docx',
                                    'document_blocks': [{'kind': 'paragraph', 'text': '整理正文[S1#C0]'}]})
    lookup_args = {'source_id': 'S1', 'start_chunk': 0, 'limit': 2}

    def model(messages, tools, **kwargs):
        context = json.dumps(messages, ensure_ascii=False)
        assert '测试教材' in context and '测试讲义' in context
        names = {tool['function']['name'] for tool in tools}
        reasoning = ''
        if provider.call_count == 1:
            assert {'find_learning_tools', 'project_file'} <= names
            group = 'workbench' if follow_up else 'resources'
            requested = [file_call, call('find_learning_tools', {'group': group})]
        elif provider.call_count == 2:
            assert 'find_learning_tools' not in names
            assert 'read_workbench_source_chunks' in names
            requested = [call('read_workbench_source_chunks', lookup_args) for _ in range(2)]
            reasoning = '处理中' * 36_000
        else:
            assert provider.call_count == 3
            assert 'verified_source_excerpts' in context and '[S1#C0]' in context
            assert len(context.encode()) < 262_144
            requested = [file_call]
            if follow_up:
                reasoning = '整理完毕' * 26_000
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {
            'tool_calls': requested, 'reasoning_content': reasoning}}]}

    provider = Mock(side_effect=model)
    read = Mock(side_effect=WorkbenchGrounding.read_workbench_source_chunks)
    monkeypatch.setattr(WorkbenchGrounding, 'read_workbench_source_chunks',
                        lambda grounding, *args, **kwargs: read(grounding, *args, **kwargs))
    monkeypatch.setattr(AIEngine, 'call_provider', provider)
    def save_document(user, project_id, folder_id, arguments, *rest):
        import base64
        from docx import Document
        from ai_assistant.services.runtime.project_file_tools import _word_document

        path = tmp_path / '复习摘要_2.docx'
        path.write_bytes(base64.b64decode(_word_document(arguments['document_blocks'])))
        assert Document(path).paragraphs[0].text == '整理正文[S1#C0]'
        return {'saved': True, 'path': path.name}

    write = Mock(side_effect=save_document)
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.execute_project_file', write)
    message = '把刚才的文件接着处理。' if follow_up else '请把资料库的文件凝练总结成一个 docx 文件。'
    payload = chat_payload(bot, project, message=message,
                           project_folder_id=str(project.local_folder_id),
                           workbench_source_ids=[str(material.pk), str(other.pk)])
    response = auth_client.post('/api/ai/chat/stream/', payload, format='json')
    assert response.status_code == 200
    events = asyncio.run(stream_events(response))
    assert events[-1].get('is_error') is not True, (events, provider.call_count)
    receipt = {'project_id': project.pk, 'folder_id': str(project.local_folder_id), 'path': '复习摘要_2.docx'}
    assert events[-1]['metadata']['project_file_receipt'] == receipt
    assert [event['label'] for event in events if event.get('name') == 'project_file'] == [
        '新建「复习摘要.docx」', '已新建「复习摘要_2.docx」',
    ]
    assert AIChatMessage.objects.get(pk=events[-1]['message_id']).metadata['project_file_receipt'] == receipt
    assert [(event['batch_index'], event['batch_size']) for event in events if event.get('status') == 'running'
            and event.get('name') == 'read_workbench_source_chunks'] == [(1, 2), (2, 2)]
    assert provider.call_count == 3
    assert read.call_count == write.call_count == 1


def test_project_document_retry(auth_client, bot, project, settings, tmp_path, monkeypatch):
    import base64
    from io import BytesIO
    from docx import Document
    from ai_engine.service import AICallError
    from ai_assistant.services.runtime import ulr_runtime

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.extract_memories_async', Mock())
    project.local_folder_id = uuid4()
    project.save(update_fields=['local_folder_id'])
    material = add_source(project, '讲义')
    add_chunk(material, 0, '原始存款')
    body = chat_payload(bot, project, message='怎么只有这几道题？请分章补全。',
                        workbench_source_ids=[str(material.pk)], project_folder_id=str(project.local_folder_id))
    start = ulr_runtime.monotonic()
    clock = [start]
    monkeypatch.setattr(ulr_runtime, 'monotonic', lambda: clock[0])
    actions = iter(['create_document', 'append_document', 'timeout', *['append_document'] * 11, 'finalize_document'])
    # Exercise the final-only tool contract at a shortened hard limit, even with ongoing progress.
    monkeypatch.setattr(ulr_runtime, 'FILE_REQUEST_LIMIT', 12)
    parts = iter([1, *range(1, 12)])  # Retry replays the first part, then continues the same draft.

    def model(messages, tools, deadline, **kwargs):
        action = next(actions)
        if action == 'finalize_document':
            assert kwargs['tool_choice'] == 'auto' and len(tools) == 1
            assert tools[0]['function']['parameters']['properties']['action']['enum'] == ['finalize_document']
        else:
            assert WORKBENCH_TOOL_NAMES | {'project_file', 'find_learning_tools'} <= {t['function']['name'] for t in tools}
        if action == 'timeout':
            assert deadline == start + 600 and kwargs['progress_deadline'] > start + 140
            assert kwargs['reasoning_effort'] == 'low'
            raise AICallError('timeout', error_category='attempt_deadline_exceeded')
        args = {'action': action, 'path': '练习.docx'}
        if action == 'append_document':
            if messages[-1]['role'] != 'tool':
                assert 'document_draft' in str(messages) and '第1章' in str(messages)
                assert '"covered_items": ["概念"]' in str(messages)
            part = next(parts)
            args.update(part=part, covered_items=['概念', '概念'], document_blocks=[{'kind': 'heading', 'text': f'第{part}章'}])
        clock[0] += 70 if clock[0] < start + 140 else 1
        call = {'id': str(uuid4()), 'type': 'function', 'function': {
            'name': 'project_file', 'arguments': json.dumps(args)}}
        return {'usage': {'completion_tokens': 120}, 'choices': [
            {'finish_reason': 'tool_calls', 'message': {'tool_calls': [call]}}]}

    monkeypatch.setattr(AIEngine, 'call_provider', model)
    url = '/api/ai/chat/stream/'
    first = asyncio.run(stream_events(auth_client.post(url, body, format='json')))
    assert first[-1]['is_error'] and '超时' in first[-1]['full_content']
    assert [e['label'] for e in first if e.get('status') == 'running'] == ['撰写文档「练习.docx」']
    saved = []

    async def receive(response):
        async for frame in response.streaming_content:
            if not frame.startswith(b'data: '):
                continue
            event = json.loads(frame[6:])
            if event.get('type') == 'project_file_request':
                path = f"/api/ai/projects/{project.pk}/local-folder/operations/{event['operation_id']}/"
                claim = await asyncio.to_thread(auth_client.post, path, {'action': 'claim'}, format='json')
                doc = Document(BytesIO(base64.b64decode(claim.data['command']['docx'])))
                saved.extend(p.text for p in doc.paragraphs)
                result = {'action': 'result', 'result': {'saved': True, 'path': '练习.docx'}}
                assert (await asyncio.to_thread(auth_client.post, path, result, format='json')).status_code == 204
        return event

    done = asyncio.run(receive(auth_client.post(url, body, format='json')))
    assert done.get('metadata', {}).get('project_file_receipt', {}).get('path') == '练习.docx', done
    assert saved == [f'第{i}章' for i in range(1, 12)]


def test_project_file_recovery_after_context_compaction(auth_client, bot, project, settings, tmp_path, monkeypatch):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.extract_memories_async', Mock())
    project.local_folder_id = uuid4()
    project.save(update_fields=['local_folder_id'])
    material = add_source(project, '讲义')
    add_chunk(material, 0, '原始存款')
    body = chat_payload(bot, project, message='把资料总结成 Word 文档',
                        workbench_source_ids=[str(material.pk)], project_folder_id=str(project.local_folder_id))
    listing = '{"action":"list"}'
    calls = iter([listing, '{"action":"create","path":"broken-docx-payload', listing, listing, json.dumps({
        'action': 'create', 'path': '总结.docx', 'document_blocks': [{'kind': 'paragraph', 'text': '原始存款'}]})])
    contexts = []

    def model(messages, **kwargs):
        contexts.append(json.dumps(messages, ensure_ascii=False))
        kwargs['on_reasoning']()
        call = {'id': str(uuid4()), 'type': 'function', 'function': {'name': 'project_file', 'arguments': next(calls)}}
        return {'usage': {'completion_tokens': 100}, 'choices': [{'finish_reason': 'tool_calls', 'message': {
            'tool_calls': [call], 'reasoning_content': '处理中' * 36000 if len(contexts) == 2 else ''}}]}

    def desktop(user, project_id, folder_id, arguments, *rest):
        if arguments['action'] == 'list':
            return {'entries': [{'path': '讲义.pdf', 'kind': 'file'}]}
        return {'saved': True, 'path': arguments['path']}

    execute = Mock(side_effect=desktop)
    monkeypatch.setattr(AIEngine, 'call_provider', model)
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.execute_project_file', execute)
    events = asyncio.run(stream_events(auth_client.post('/api/ai/chat/stream/', body, format='json')))
    assert events[-1].get('metadata', {}).get('project_file_receipt', {}).get('path') == '总结.docx', events[-1]
    assert [call.args[3]['action'] for call in execute.call_args_list] == ['list', 'create']
    assert 'invalid_arguments' in contexts[2] and 'broken-docx-payload' not in contexts[2]
    assert '讲义.pdf' in contexts[3] and '讲义.pdf' in contexts[4]
    stages = [event['stage'] for event in events if event.get('type') == 'thinking_stage']
    assert stages.count('reasoning') == 1 and stages.count('tools') <= 1


def test_project_document_long_draft(auth_client, bot, project, settings, tmp_path, monkeypatch):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.extract_memories_async', Mock())
    project.local_folder_id = uuid4()
    project.save(update_fields=['local_folder_id'])
    body = chat_payload(bot, project, message='把资料总结成 Word 文档', project_folder_id=str(project.local_folder_id))
    path = '总结.docx'
    blocks = [{'kind': 'paragraph', 'text': f'第{i}部分'} for i in range(1, 7)]
    actions = iter([*({'action': 'list', 'path': str(i)} for i in range(4)),
                    {'action': 'create_document', 'path': path}, {'action': 'read', 'path': '资料.pdf'},
                    *({'action': 'append_document', 'path': path, 'part': i, 'document_blocks': [block]}
                      for i, block in enumerate(blocks, 1)),
                    {'action': 'finalize_document', 'path': path}])

    def model(messages, tool_choice, **kwargs):
        if tool_choice == 'none':
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '尚未保存'}}]}
        call = {'id': str(uuid4()), 'type': 'function', 'function': {
            'name': 'project_file', 'arguments': json.dumps(next(actions))}}
        return {'usage': {'completion_tokens': 100},
                'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [call]}}]}

    desktop = Mock(side_effect=[*([{'entries': []}] * 4), {'saved': True, 'path': path}])
    monkeypatch.setattr(AIEngine, 'call_provider', model)
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.execute_project_file', desktop)
    events = asyncio.run(stream_events(auth_client.post('/api/ai/chat/stream/', body, format='json')))
    assert events[-1].get('metadata', {}).get('project_file_receipt', {}).get('path') == path, events[-1]
    assert desktop.call_args.args[3] == {'action': 'create', 'path': path, 'document_blocks': blocks}
    steps = [e for e in events if path in e.get('label', '')]
    assert [(e['status'], e['label']) for e in steps] == [
        ('running', '撰写文档「总结.docx」'), ('running', '保存文档「总结.docx」'), ('succeeded', '已保存文档「总结.docx」'),
    ]
    assert len({e['call_id'] for e in steps}) == 1
    assert all('batch_index' not in e for e in steps)


def test_project_document_resume_reading(auth_client, bot, project, settings, tmp_path, monkeypatch):
    from ai_engine.service import AICallError

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title', Mock())
    monkeypatch.setattr('ai_assistant.services.dsh_xiaoyu.extract_memories_async', Mock())
    project.local_folder_id = uuid4()
    project.save(update_fields=['local_folder_id'])
    material = add_source(project, '讲义')
    for index in range(14):
        add_chunk(material, index, f'第{index}节' * 500)
    body = chat_payload(bot, project, message='把资料总结成 Word 文档',
                        workbench_source_ids=[str(material.pk)], project_folder_id=str(project.local_folder_id))
    path = '总结.docx'

    def model(messages, tool_choice, **kwargs):
        n = provider.call_count
        assert tool_choice != 'none'
        if n <= 12:
            name = 'read_workbench_source_chunks'
            args = {'source_id': 'S1', 'start_chunk': n - 1, 'limit': 1}
        elif n == 13:
            raise AICallError('timeout', error_category='attempt_deadline_exceeded')
        elif n == 14:
            assert 'verified_source_excerpts' in str(messages) and '[S1#C11]' in str(messages)
            assert '"next_unread": 12' in str(messages)
            name = 'project_file'
            args = {'action': 'create_document', 'path': path, 'remaining_work': '核对小结后定稿',
                    'document_blocks': [{'kind': 'paragraph', 'text': '小结'}]}
        elif n == 15:
            return {'usage': {'completion_tokens': 5},
                    'choices': [{'finish_reason': 'stop', 'message': {'content': '已保存'}}]}
        else:
            assert n == 16 and '核对小结后定稿' in str(messages)
            name, args = 'project_file', {'action': 'finalize_document', 'path': path}
        call = {'id': str(uuid4()), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}
        return {'usage': {'completion_tokens': 100},
                'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [call]}}]}

    provider = Mock(side_effect=model)
    desktop = Mock(return_value={'saved': True, 'path': path})
    monkeypatch.setattr(AIEngine, 'call_provider', provider)
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.execute_project_file', desktop)
    url = '/api/ai/chat/stream/'
    first = asyncio.run(stream_events(auth_client.post(url, body, format='json')))
    assert first[-1]['is_error'] and '超时' in first[-1]['full_content'], first[-1]
    desktop.assert_not_called()
    done = asyncio.run(stream_events(auth_client.post(url, body, format='json')))[-1]
    assert done.get('metadata', {}).get('project_file_receipt', {}).get('path') == path, done
    desktop.assert_called_once()


def test_file_read_checkpoint_scope_and_progress(project):
    from ai_assistant.services.runtime.project_file_tools import DocumentDraft, PROGRESS_TTL
    from ai_assistant.services.state.file_task import FileTaskProgress

    source = add_source(project, '资料')
    add_chunk(source, 0, '存款创造')
    workbench = WorkbenchGrounding(project, [source])
    folder = str(uuid4())

    def progress():
        draft = DocumentDraft(project.user, project.pk, folder, 1, [workbench.source_versions])
        return FileTaskProgress(draft.key, workbench, PROGRESS_TTL)

    state = progress()
    result = workbench.read_workbench_source_chunks('S1')
    assert state.observe('search_workbench_sources', {'query': '存款创造'}, result)
    assert not state.observe('search_workbench_sources', {'query': '存款创造'}, result)
    assert state.context()['source_progress']['S1']['read'] == 0
    assert state.observe('read_workbench_source_chunks', {}, result)
    state.checkpoint()
    resumed = progress()
    assert resumed.context()['source_progress']['S1']['read'] == 1
    assert not resumed.observe('read_workbench_source_chunks', {}, result)
    source.updated_at += timedelta(seconds=1)
    assert progress().context() == {}


def test_file_search_recovery_keeps_evidence_and_missing_item_separate(project):
    from ai_assistant.services.state.file_task import FileTaskProgress

    source = add_source(project, '节选')
    add_chunk(source, 0, '裁缝' + '灯前草木。' * 145 + '裁缝而今每日寻得六七分\n银子')
    workbench = WorkbenchGrounding(project, [source])
    key = str(uuid4())
    state = FileTaskProgress(key, workbench, 1800)

    def search(query, item):
        result = workbench.search_workbench_sources(query, 'S1')
        args = {'source_id': 'S1', 'query': query, 'item': item}
        return state.observe('search_workbench_sources', args, result)

    assert not search('灯草', '缺失情节')
    assert search('裁缝 六七分银子', '每日收入')
    assert state.observe('read_workbench_source_chunks', {}, workbench.read_workbench_source_chunks('S1'))
    state.checkpoint()
    state = FileTaskProgress(key, workbench, 1800)
    assert not search('灯草', '缺失情节')
    assert not search('挑灯芯 草木', '缺失情节')
    assert not search('裁缝 六七分银子', '每日收入')
    assert not search('裁缝 六七分银子', '换个名字')
    restored = state.context()
    assert any('六七分\n银子' in row['content'] for row in restored['verified_source_excerpts'])
    assert any(row['item'] == '缺失情节' and row['unresolved'] for row in restored['search_items'])
