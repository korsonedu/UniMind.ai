"""Exercise ULR through the XiaoYu API with a synthetic model response."""
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from runpy import run_path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from asgiref.sync import async_to_sync, sync_to_async
from django.utils import timezone
import pytest
from rest_framework.test import APIClient

from ai_assistant.models import (
    AIChatMessage, AgentMemory, Bot, Conversation, ConversationProject, LearningKnowledgeMap, LearningKnowledgeVersion,
    ProjectLearning, ProjectLearningEvent,
)
from ai_assistant.services.learning_knowledge import knowledge_state
from ai_assistant.services.learning_task_evidence import formal_observations
from ai_assistant.services.learning_tasks import create_task
from ai_assistant.services.ulr_tool_program import CURRENT_COURSE_NAME, VERSION as TOOL_PROGRAM_VERSION
from courses.models import Course, CourseModule, TranscriptSegment, VideoProgress, VideoTranscript
from notes.models import Note
from quizzes.ai_workflow import run_exam_grading
from quizzes.models import KnowledgePoint, Question
from users.models import AIUsageReservation, CourseStudentStatus, WeeklyAIQuotaConfig, WeeklyAIUsage


def turn_prefill(messages):
    first_tool_call = next((index for index, row in enumerate(messages) if row.get('tool_calls')), len(messages))
    return messages[:first_tool_call]


def turn_context(messages):
    reference = turn_prefill(messages)[-2]
    assert reference['role'] == 'user'
    return json.loads(reference['content'].rsplit('\n', 1)[1])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('case', ['enabled', 'revoked', 'edited'])
def test_ulr_preserves_authorized_dialogue_independently_of_search(auth_client, user, settings, case):
    from notes.models import NoteAISettings
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4(), title='摄影')
    NoteAISettings.objects.update_or_create(user=user, defaults={'enabled': case != 'revoked'})
    note = Note.objects.create(user=user, title='摄影', content='PRIVATE_NOTE_BODY')
    versions = [[note.pk, note.version]]
    if case == 'edited':
        Note.objects.filter(pk=note.pk).update(version=note.version + 1)
    base = {'user': user, 'bot': bot, 'conversation_id': room.conversation_id}
    first = AIChatMessage.objects.create(**base, role='user', content='开始组织学习')
    question = '想怎么学？\n- A. 用手机拍旅行照\n- B. 用相机练曝光\n- C. 练构图\n- D. 学后期\n\n回一个字母就行。'
    AIChatMessage.objects.create(**base, role='assistant', content=question, metadata={
        'engine': 'ulr', 'ulr_continuation': {}, 'ulr_context_sources': {'notes': versions},
        'learning_turn': {'completed': True, 'message_id': first.pk}})

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    history = [{'role': 'user', 'content': first.content}, {'role': 'assistant', 'content': question}]
    turns = [('我出门一般只带一部手机，家里人不喜欢摆拍。', '那我们从抓拍开始，要试一下吗？'),
             ('好', '试试在窗边拍一张。想先练什么？\n- A. 光线\n- B. 构图'),
             ('A', '先观察光从哪个方向来。')]
    with patch('ai_engine.service.AIEngine.call_provider') as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        for text, reply in turns:
            provider.reset_mock()
            provider.return_value = {'choices': [{'finish_reason': 'stop', 'message': {'content': reply}}]}
            result = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(room.conversation_id),
                'request_id': str(uuid4()), 'message': text}, format='json')
            final = async_to_sync(consume)(result)[-1]
            assert provider.call_count == 1
            messages = provider.call_args.args[0]
            assert messages[-1]['content'] == text
            assert 'PRIVATE_NOTE_BODY' not in str(messages)
            assert messages[1:-2] == (history if case == 'enabled' else [])
            saved = AIChatMessage.objects.get(pk=final['message_id'])
            assert saved.metadata['ulr_context_sources']['notes'] == (versions if case == 'enabled' else [])
            if case != 'enabled':
                break
            history.extend([{'role': 'user', 'content': text}, {'role': 'assistant', 'content': reply}])


@pytest.mark.django_db(transaction=True)
def test_ulr_rechecks_recalled_answer_before_the_next_tool(auth_client, user, settings):
    from ai_assistant.models import ProjectSource

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    user.is_member = True
    user.save(update_fields=['is_member'])
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='观察')
    source = ProjectSource.objects.create(user=user, project=project, source_type='text', title='手册',
                                          status='ready', is_selected=False)
    old, current = [Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4(),
                                               title='观察') for _ in range(2)]
    AIChatMessage.objects.create(user=user, bot=bot, conversation_id=old.conversation_id, role='assistant',
        content='观察卡编号 LZ-7538', metadata={'engine': 'ulr', 'ulr_context_sources': {
            'workbench_project': project.pk, 'workbench_sources': {str(source.pk): source.updated_at.isoformat()}}})

    def model(messages, **kwargs):
        assert 'read_learning_source' in {tool['function']['name'] for tool in kwargs['tools']}
        if messages[-1]['role'] == 'tool':
            assert 'LZ-7538' in messages[-1]['content']
            source.save(update_fields=['updated_at'])
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': str(uuid4()), 'type': 'function', 'function': {'name': 'read_learning_source',
                'arguments': json.dumps({'source': 'conversation_history', 'topic': '观察卡'})},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk,
            'conversation_id': str(current.conversation_id), 'request_id': str(uuid4()),
            'message': '请查一下对话历史，观察卡编号是什么？'}, format='json'))
    assert provider.call_count == 2
    assert events[-1]['is_error'] and events[-1]['full_content'] == '当前项目资料已变化，请重新选择资料后提问。'
    assert sum(event.get('status') == 'running' for event in events) == 1
    assert not AIChatMessage.objects.filter(conversation_id=current.conversation_id).exists()


@pytest.mark.django_db(transaction=True)
def test_ulr_keeps_long_correction_without_inheriting_excluded_material(auth_client, user, settings, monkeypatch):
    from ai_assistant.models import ProjectSource
    from ai_engine.config import chat_tokens

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.chat_input_budget', lambda *args: 26000)
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='摄影')
    source = ProjectSource.objects.create(user=user, project=project, source_type='text', title='旧教材',
                                          status='ready', is_selected=False)
    room = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4(), title='摄影')
    scope = {'user': user, 'bot': bot, 'conversation_id': room.conversation_id}
    correction = '更正为每天只练十分钟。'
    AIChatMessage.objects.create(**scope, role='user', content='之前' * 18000 + correction + '之后' * 18000)
    AIChatMessage.objects.create(**scope, role='assistant', content='教材中的私有示例', metadata={
        'engine': 'ulr', 'ulr_context_sources': {'workbench_project': project.pk,
            'workbench_sources': {str(source.pk): source.updated_at.isoformat()}}})
    for i in range(20):
        AIChatMessage.objects.create(**scope, role='user', content=f'练习{i}')
        AIChatMessage.objects.create(**scope, role='assistant', content='示范' * 900 + f'结论{i}')

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')][-1]

    reply = {'choices': [{'finish_reason': 'stop', 'message': {'content': '每天十分钟。'}}]}
    with patch('ai_engine.service.AIEngine.call_provider', return_value=reply) as provider:
        result = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk,
            'conversation_id': str(room.conversation_id), 'request_id': str(uuid4()), 'message': '我的时间限制呢？'},
            format='json'))
    messages = provider.call_args.args[0]
    assert chat_tokens({'messages': messages, 'tools': provider.call_args.kwargs['tools']}) <= 26000
    assert '结论19' in str(messages) and correction in str(messages)
    assert '教材中的私有示例' not in str(messages)
    saved = AIChatMessage.objects.get(pk=result['message_id'])
    assert not saved.metadata['ulr_context_sources'].get('workbench_sources')


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('mixed', [False, True])
def test_ulr_recovers_an_explicit_old_user_turn_before_model_request(auth_client, user, settings, monkeypatch, mixed):
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_history.DEEPSEEK_CONTEXT_TOKENS', 160)
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    scope = {'user': user, 'bot': bot, 'conversation_id': room.conversation_id}
    earlier = '我给风机取名为青槐。'
    first = AIChatMessage.objects.create(**scope, role='user', content=earlier,
                                         metadata={'runtime_request_id': str(uuid4())} if mixed else {})
    AIChatMessage.objects.create(**scope, role='assistant', content='收到。')
    for number in range(2, 16):
        AIChatMessage.objects.create(**scope, role='user', content=f'这里是第 {number} 轮。')
        AIChatMessage.objects.create(**scope, role='assistant', content='继续。')

    if mixed:
        AIChatMessage.objects.create(**scope, role='user', content='引用的资料', metadata={'notes_context_used': True})
        AIChatMessage.objects.create(**scope, role='assistant', content='不可再用的资料内容', metadata={
            'engine': 'ulr', 'ulr_context_sources': {'notes': [[123, 1]]}})
    answer = '你给风机取名为青槐。'

    def model(messages, **kwargs):
        assert '不可再用的资料内容' not in str(messages)
        assert all(earlier not in row['content'] for row in messages[1:-2])
        assert turn_context(messages)['referenced_user_turn'] == {'source': f'message:{first.pk}', 'text': earlier}
        kwargs['on_text'](answer)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': answer}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'), \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(room.conversation_id),
            'request_id': str(uuid4()), 'message': '请回忆第 1 轮我告诉你的风机名字是什么？'}, format='json')
        events = async_to_sync(consume)(response)

    assert events[-1].get('engine') == 'ulr' and events[-1]['full_content'] == answer
    assert not any(event.get('type') == 'text_delta' for event in events)
    assert provider.call_count == 1


@pytest.mark.django_db(transaction=True)
def test_ulr_recovery_honors_deletion_of_pre_runtime_chat_receipts(auth_client, user, settings):
    from ai_assistant.views import _reserve_chat_request
    from users.learning import confirm_ai_call

    settings.DEBUG = False
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})

    def old_turn(conversation, *, websocket=False):
        body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id),
                'request_id': str(uuid4()), 'message': '合成迁移问题'}
        parent = {'user': user, 'bot': bot, 'conversation_id': conversation.conversation_id}
        prompt = AIChatMessage.objects.create(**parent, role='user', content=body['message'])
        metadata = {'learning_turn': {'message_id': prompt.pk, 'completed': True}}
        answer = AIChatMessage.objects.create(**parent, role='assistant', content='应随会话移除的合成答复', metadata=metadata)
        markers = {'type': 'done'} if websocket else {'done': True, 'message_id': answer.pk}
        response = {**markers, 'full_content': answer.content, 'metadata': metadata}
        request = confirm_ai_call(_reserve_chat_request(user, body, bot), response=response)
        assert auth_client.get(f'/api/ai/chat-requests/{request.request_id}/').data['response'] == response
        return body, request

    conversation = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    receipts = [old_turn(conversation), old_turn(conversation, websocket=True)]
    earlier = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    removed_earlier = old_turn(earlier, websocket=True)
    AIChatMessage.objects.filter(conversation_id=earlier.conversation_id).delete()
    other = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    _, survives = old_turn(other)
    assert auth_client.post('/api/ai/delete-conversation/', {'conversation_id': str(conversation.conversation_id)}, format='json').status_code == 200
    initial_charges = WeeklyAIUsage.objects.get(user=user).ai_calls

    async def read_stream(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_assistant.services.ulr_runtime.run_turn') as model:
        for body, request in [*receipts, removed_earlier]:
            assert auth_client.get(f'/api/ai/chat-requests/{request.request_id}/').data['status'] == 'unknown'
            assert auth_client.post('/api/ai/chat/', body, format='json').status_code == 410
        stream = auth_client.post('/api/ai/chat/stream/', removed_earlier[0], format='json')
        rejected, = async_to_sync(read_stream)(stream)
        assert rejected['is_error'] and '已删除' in rejected['full_content']
        model.assert_not_called()

    assert auth_client.get(f'/api/ai/chat-requests/{survives.request_id}/').data['response'] == survives.response
    for _, request in receipts:
        request.refresh_from_db()
        assert request.response == {'deleted': True}
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == initial_charges


@pytest.mark.django_db(transaction=True)
def test_ulr_polling_and_sse_share_the_renamed_xiaoyu_turn(auth_client, user, settings, tmp_path):
    from contextlib import aclosing

    settings.DEBUG = False
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_SITE_ENABLED = settings.UNIMIND_DSH_XIAOYU_ENABLED = False
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot = Bot.objects.create(is_xiaoyu=True, name='小宇改名后', bot_type='planner')
    legacy_bot = Bot.objects.create(name='小宇', bot_type='planner')
    note = Note.objects.create(user=user, title='合成复习笔记', content='SHARED_POLLING_NOTE')
    first = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
             'message': '请阅读这条笔记。', 'note_ids': [note.pk]}
    second = {**first, 'request_id': str(uuid4()), 'message': '继续解释，不用公式。'}
    started, release, finish_stream = Event(), Event(), Event()
    first_prefill = []

    def model(messages, **kwargs):
        context = turn_context(messages)
        assert 'SHARED_POLLING_NOTE' in context['notes']
        assert 'SHARED_POLLING_NOTE' not in messages[0]['content']
        assert messages[0]['role'] == 'system'
        if messages[-1]['content'] == first['message']:
            assert context['interface_language'] == 'Simplified Chinese'
            assert not any('严格格式约束' in rule for rule in context['instructions'])
            first_prefill.extend(messages)
            started.set()
            assert release.wait(8)
            content = '第一轮由 ULR 保存。'
        else:
            assert context['interface_language'] == 'English'
            assert messages[0] == first_prefill[0]
            assert not any('严格格式约束' in rule for rule in context['instructions'])
            assert messages[-1]['content'] == second['message']
            assert messages[1:-2] == [
                {'role': 'user', 'content': first['message']},
                {'role': 'assistant', 'content': '第一轮由 ULR 保存。'},
            ]
            assert finish_stream.wait(8)
            content = '第二轮继续同一会话。'
        kwargs['on_text'](content)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

    async def stream(body):
        language = 'en' if body == second else 'zh-CN'
        response = await sync_to_async(auth_client.post)('/api/ai/chat/stream/', body, format='json',
                                                       HTTP_ACCEPT_LANGUAGE=language)
        assert response.status_code == 200
        return response.streaming_content

    async def read_stream(body):
        return [json.loads(frame[6:]) async for frame in await stream(body) if frame.startswith(b'data: ')]

    async def recover(body):
        return (await sync_to_async(auth_client.get)(f"/api/ai/chat-requests/{body['request_id']}/")).data

    async def completed(body):
        deadline = monotonic() + 5
        while (status := await recover(body))['status'] == 'pending' and monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert status['status'] == 'completed', status
        return status['response']

    async def exercise():
        try:
            assert await sync_to_async(started.wait, thread_sensitive=False)(5)
            assert (await recover(first))['status'] == 'pending'
            assert (await read_stream(first))[-1]['pending_request_id'] == first['request_id']
            blocked = await read_stream(second)
            assert blocked[-1]['pending_request_id'] == first['request_id']
            assert blocked[-1]['is_error'] and (await recover(second))['status'] == 'unknown'
            release.set()
            first_answer = await completed(first)
            assert (await read_stream(first))[-1] == first_answer
            async with aclosing(await stream(second)) as events:
                async for frame in events:
                    if frame.startswith(b'data: '):
                        assert json.loads(frame[6:])['type'] == 'user_message'
                        break
                else:
                    raise AssertionError('the resumed stream did not acknowledge the question')
                assert (await recover(second))['status'] == 'pending'
        finally:
            release.set()
            finish_stream.set()
        answer = await completed(second)
        assert answer['engine'] == 'ulr' and answer['full_content'] == '第二轮继续同一会话。'
        assert (await read_stream(second))[-1] == answer

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.run_site_action', side_effect=AssertionError('ULR called DSH')), \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'):
        rejected = {**first, 'bot_id': legacy_bot.pk}
        assert auth_client.post('/api/ai/chat/', rejected, format='json').status_code == 404
        assert auth_client.post('/api/ai/chat/stream/', rejected, format='json').status_code == 404
        accepted = auth_client.post('/api/ai/chat/', first, format='json')
        assert accepted.status_code == 200 and accepted.data == {
            'status': 'pending', 'request_id': first['request_id'], 'conversation_id': first['conversation_id']}
        async_to_sync(exercise)()
        replayed = auth_client.post('/api/ai/chat/', first, format='json')
        assert replayed.data['status'] == 'completed' and replayed.data['engine'] == 'ulr'
        assert provider.call_count == 2
    assert AIChatMessage.objects.filter(user=user, role='assistant', metadata__engine='ulr').count() == 2
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 2

    from ai_assistant.services.dsh_xiaoyu import task_context

    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_SITE_ENABLED = settings.UNIMIND_DSH_XIAOYU_ENABLED = True
    note.delete()
    polling = {'bot_id': bot.pk, 'conversation_id': first['conversation_id'], 'request_id': str(uuid4()),
               'message': '通过轮询继续上一轮。'}
    streaming = {**polling, 'request_id': str(uuid4()), 'message': '通过流式入口继续上一轮。'}
    fallback_reply = '继续使用已有的对话。'
    cleanup_started, finish_cleanup = Event(), Event()
    from ai_assistant.services.teaching_sidecar import observe, record_turn_completion

    def observe_during_handoff(callback, *args, **kwargs):
        if callback is record_turn_completion and args[0].metadata.get('dsh_handoff') and not cleanup_started.is_set():
            cleanup_started.set()
            finish_cleanup.wait(8)
        return observe(callback, *args, **kwargs)

    def dsh_worker(user, action, *, message, session_id, reservation, on_event, chat_context):
        assert action == 'chat' and session_id is None and chat_context['history_digest']
        context = task_context(user, chat_context, message)
        assert 'SHARED_POLLING_NOTE' not in context and '第一轮由 ULR 保存。' not in context
        assert first['message'] in context
        if message == streaming['message']:
            assert fallback_reply in context
        on_event({'type': 'text_delta', 'text': '不要先发草稿'})
        return {'finish_reason': 'completed', 'content': fallback_reply, 'session': {
            'id': uuid4().hex, 'messages': [{'role': 'assistant', 'content': fallback_reply}]}}

    async def exercise_handoff():
        accepted = await sync_to_async(auth_client.post)('/api/ai/chat/', polling, format='json')
        assert accepted.data['status'] == 'pending'
        answer = await completed(polling)
        assert answer['metadata']['dsh_handoff']
        try:
            assert await sync_to_async(cleanup_started.wait, thread_sensitive=False)(5)
            events = await read_stream(streaming)
        finally:
            finish_cleanup.set()
        reply = events[-1]
        assert events[0].get('type') == 'user_message', events
        assert reply['metadata']['dsh_handoff'] and reply['full_content'] == fallback_reply
        assert 'session_id' not in reply and not any(event.get('type') == 'text_delta' for event in events)
        assert await read_stream(streaming) == [reply]

    with patch('ai_assistant.services.dsh_xiaoyu.run_site_action', side_effect=dsh_worker) as worker, \
            patch('ai_assistant.services.teaching_sidecar.observe', side_effect=observe_during_handoff):
        async_to_sync(exercise_handoff)()
        assert worker.call_count == 2
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 4


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('target', ['project', 'conversation', 'reservation', 'program'])
def test_ulr_deletion_cancels_an_in_flight_turn(auth_client, user, settings, tmp_path, target):
    from django.db import connection

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_XIAOYU_ENABLED = False
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    if connection.vendor == 'postgresql':
        settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
        settings.UNIMIND_DSH_STATE_DIR = 'invalid-legacy-directory'
    elif target in ('conversation', 'reservation', 'program'):
        pytest.skip('Direct cancellation uses PostgreSQL conversation row locks.')
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    body = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()), 'message': '解释折现率。'}
    if target in ('conversation', 'program'):
        body['message'] = '帮我找一下折现率的课程资源。'
    if target == 'program':
        settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
        course = Course.objects.create(is_published=True, title='合成折现率课程')
    if target == 'project':
        body['project_id'] = ConversationProject.objects.create(user=user, name='清空测试').pk
    recovery = f"/api/ai/chat-requests/{body['request_id']}/"
    started, release = Event(), Event()
    late_text = '等待删除的合成答复。'
    def model(*_, **kwargs):
        if target == 'program':
            assert 'run_course_tools' in {tool['function']['name'] for tool in kwargs['tools'] or []}
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'course-program', 'type': 'function', 'function': {
                    'name': 'run_course_tools', 'arguments': json.dumps({'v': TOOL_PROGRAM_VERSION, 'find': '折现率', 'rank': 1}),
                },
            }]}}]}
        started.set()
        assert release.wait(8), 'deletion never released the model'
        if target == 'conversation':
            assert 'search_asr' in {tool['function']['name'] for tool in kwargs['tools'] or []}
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'late-tool', 'type': 'function', 'function': {'name': 'search_asr', 'arguments': '{"query":"折现率"}'},
            }]}}]}
        kwargs['on_text'](late_text)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': late_text}}]}

    def execute_tool(_user, name, *_args, **_kwargs):
        if target == 'program' and name == 'search_courses':
            started.set()
            assert release.wait(8), 'deletion never released the course query'
            return {'courses': [{'id': course.pk}]}
        return {'segments': []}

    def remove():
        assert auth_client.get(recovery).data['status'] == 'pending'
        if target == 'project':
            assert auth_client.delete(f"/api/ai/projects/{body['project_id']}/").status_code == 204
        else:
            assert auth_client.post('/api/ai/delete-conversation/', {'conversation_id': body['conversation_id']},
                                    format='json').status_code == 200
        assert auth_client.get(recovery).data['status'] == 'unknown'

    async def delete_during_stream(response):
        assert response.status_code == 200
        stream = response.streaming_content
        try:
            assert b'"user_message"' in await anext(stream)
            assert await sync_to_async(started.wait, thread_sensitive=False)(5)
            await sync_to_async(remove)()
        finally:
            release.set()
        return [json.loads(frame[6:]) async for frame in stream if frame.startswith(b'data: ')]

    async def read_replay(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_engine.service.get_model_for_task', return_value={
                'api_key': 'test-key', 'base_url': 'https://example.invalid/chat',
                'model': 'test-model', 'thinking': False}), \
            patch('ai_assistant.services.ulr_runtime.execute_tool', side_effect=execute_tool) as execute:
        if target == 'reservation':
            from ai_assistant.views import _reserve_chat_request
            _reserve_chat_request(user, body, bot, conversation_id=body['conversation_id'])
            assert not Conversation.objects.filter(conversation_id=body['conversation_id']).exists()
            remove()
        else:
            result = async_to_sync(delete_during_stream)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
            assert result[-1] == {'done': True, 'is_error': True, 'full_content': '该会话已删除。'}
            if target == 'program':
                assert [event['status'] for event in result[:-1] if event.get('call_id') == 'course-program'] == ['running', 'failed']
            else:
                assert [event for event in result if event.get('type') != 'thinking_stage'] == [result[-1]]
        replay = async_to_sync(read_replay)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
        assert replay[-1]['is_error'] and provider.call_count == (0 if target == 'reservation' else 1)
        assert [call.args[1] for call in execute.call_args_list] == (['search_courses'] if target == 'program' else [])
    assert auth_client.get(recovery).data['status'] == 'unknown'
    assert not AIChatMessage.objects.filter(conversation_id=body['conversation_id']).exists()
    assert not Conversation.objects.filter(conversation_id=body['conversation_id']).exists()
    assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0


@pytest.mark.django_db(transaction=True)
def test_ulr_general_chat_can_discover_tools_and_resume_with_notes(auth_client, user, settings, tmp_path):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_DSH_XIAOYU_ENABLED = True
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_SITE_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    note = Note.objects.create(user=user, title='合成复习笔记', content='折现率\n\n用现金流与要求回报率比较，NOTE_SOURCE_MARKER。')
    Course.objects.create(is_published=True, title='合成折现率教学课')
    conversation_id = str(uuid4())
    first = '先看看我的学习统计。'
    plan_request = '请为我的学习目标制定阶段计划。'
    first_prefill = []

    def call(name, args):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)},
        }]}}]}

    def model(messages, **kwargs):
        names = {tool['function']['name'] for tool in kwargs['tools'] or []}
        prefill = turn_prefill(messages)
        if prefill[-1]['content'] == plan_request:
            if messages[-1]['role'] == 'user':
                assert 'plan_learning_project' in names
                return call('plan_learning_project', {'revision': 0, 'reason': '建立合成项目的起点',
                    'next_action': '先解释投资者要求回报', 'major_change': False,
                    'plan': {'goal': '理解折现率', 'deadline': None, 'weekly_minutes': 30,
                             'stages': [{'id': 'first', 'title': '折现率直觉', 'outcome': '能解释要求回报',
                                         'task': '完成一个讲解', 'prerequisites': [], 'sources': []}]}})
            receipt = json.loads(messages[-1]['content'])
            assert receipt['phase'] == 'prepared' and receipt['pending_plan'] is True
            assert kwargs['tool_choice'] == 'none'
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '阶段计划已建立。'}}]}
        assert 'plan_learning_project' not in names
        assert 'NOTE_SOURCE_MARKER' in turn_context(messages)['notes']
        assert 'NOTE_SOURCE_MARKER' not in messages[0]['content']
        if prefill[-1]['content'] != first:
            assert prefill[1:-2] == [
                {'role': 'user', 'content': first},
                {'role': 'assistant', 'content': '第一轮小宇回复。'},
            ]
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '续聊完成。'}}]}
        if messages[-1]['role'] == 'user':
            first_prefill.extend(prefill)
            assert 'find_learning_tools' in names and 'search_courses' not in names
            return call('find_learning_tools', {'group': 'resources'})
        assert prefill == first_prefill
        value = json.loads(messages[-1]['content'])
        if value.get('group') == 'resources':
            assert 'search_courses' in names and 'get_learning_stats' not in names
            return call('search_courses', {'query': '折现率'})
        assert value['courses'][0]['title'] == '合成折现率教学课'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '第一轮小宇回复。[N1#L3][N1#L99]'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.runtime.xiaoyu_turn.schedule_conversation_title'), \
            patch('ai_assistant.services.dsh_xiaoyu.run_site_action', side_effect=AssertionError('ULR called DSH')):
        for message, notes in ((first, {'note_ids': [note.pk]}), ('我们继续。', {})):
            response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': conversation_id,
                'request_id': str(uuid4()), 'message': message, **notes}, format='json')
            assert response.status_code == 200
            final = async_to_sync(consume)(response)[-1]
            assert final.get('engine') == 'ulr', final
            if message == first:
                citation, = final['metadata']['asset_citations']
                assert citation['href'] == f'/notes/{note.pk}?line=3&version=1'
                assert AIChatMessage.objects.get(pk=final['message_id']).metadata['asset_citations'] == [citation]
        assert provider.call_count == 4
        assert final['full_content'] == '续聊完成。'
        project = ConversationProject.objects.create(user=user, name='合成规划项目')
        state = ProjectLearning.objects.create(project=project, planning_enabled=True)
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(uuid4()),
            'request_id': str(uuid4()), 'project_id': project.pk, 'message': plan_request}, format='json')
        assert response.status_code == 200
        final = async_to_sync(consume)(response)[-1]
        assert final.get('engine') == 'ulr', final
        state.refresh_from_db()
        assert not state.plan and state.pending_plan['plan']['goal'] == '理解折现率'
        assert final['metadata']['ulr_plan']['pending_plan'] is True
        assert '待确认' in final['full_content']
        assert provider.call_count == 6
        # A follow-up to a promise in free chat cannot create a plan or a practice session.
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': conversation_id,
            'request_id': str(uuid4()), 'message': '开计划'}, format='json')
        entry = async_to_sync(consume)(response)[-1]
        assert entry['metadata']['dsh_cards'][0]['payload']['cta']['link'] == f'/xiaoyu?new=project&planning=1&from={conversation_id}'
        assert provider.call_count == 6
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 4


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(('acceptance', 'status', 'attempts'), [('默认', 'rejected', 2), ('OK!', 'unavailable', 1)])
def test_ulr_continues_after_acceptance_and_stops_failed_verification(auth_client, user, settings,
                                                                      acceptance, status, attempts):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    conversation_id = str(uuid4())
    request = '做个复利交互演示，先给我两个参数方案让我选。'
    proposal = '用哪个参数方案？\n\n1. 本金 1000 元、年利率 5%\n2. 本金 2000 元、年利率 3%\n\n回复「默认」会选择第 1 项。'
    fallback = '第一年末是 1050 元，第二年用 1050 元计算利息，得到 1102.50 元。'
    build = 'build_learning_experiment'

    def call(name, arguments):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': str(uuid4()), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    def model(messages, **kwargs):
        def reply(content):
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

        names = {tool['function']['name'] for tool in kwargs['tools'] or []}
        latest_question = turn_prefill(messages)[-1]['content']
        if latest_question == request:
            assert 'save_learning_continuation' in names
            schema = next(t['function']['parameters'] for t in kwargs['tools'] if t['function']['name'] == 'save_learning_continuation')
            assert 'known' not in schema['properties']
            result = call('save_learning_continuation', {'goal': '复利交互演示', 'next_step': '生成复利交互演示',
                'question': '用哪个参数方案？', 'question_reason': 'student_requested_choice',
                'options': ['本金 1000 元、年利率 5%', '本金 2000 元、年利率 3%'],
                'default_choice': 1})
            result['choices'][0]['message']['content'] = '这两个方案你选哪个？'
            return result
        if latest_question == '好':
            assert fallback in messages[-3]['content']
            return reply('好。')
        assert latest_question == acceptance
        assert turn_context(messages)['learning_continuation']['resolution'] == {'choice': '本金 1000 元、年利率 5%'}
        failures = sum(row['role'] == 'tool' for row in messages)
        if failures:
            assert json.loads(messages[-1]['content'])['preview']['visual_review']['status'] == status
        assert build in names and 'read_learning_experiment' in names
        step = f'第 {failures + 1} 年'
        return call(build, {'title': '复利演示', 'html': f'<button id="advance">{step}</button>', 'fallback_text': fallback,
                     'checks': [{'action': 'click', 'selector': '#advance',
                                 'expect_selector': '#advance', 'expect_text': step}]})

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.learning_experiments.preview', return_value={
                'ok': False, 'visual_review': {'status': status},
            }) as preview:
        for message, expected in ((request, proposal), ('选 3', proposal),
                                  (acceptance, f'交互卡片本轮未能显示。\n\n{fallback}'), ('好', '好。')):
            response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': conversation_id,
                'request_id': str(uuid4()), 'message': message}, format='json')
            assert response.status_code == 200
            final = async_to_sync(consume)(response)[-1]
            assert final.get('engine') == 'ulr' and final['full_content'] == expected, final
        assert preview.call_count == attempts
        assert provider.call_count == attempts + 2
        assert not final['metadata']['dsh_cards']


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('question', ['请不要做交互实验，先出设计稿再写交互是什么意思？',
                                      '翻译“帮我画一张海报”，不要画图。', '帮我画一张海报'])
def test_ulr_ambiguous_mentions_keep_the_regular_turn(auth_client, user, settings, question):
    from ai_engine.config import XIAOYU_ARTIFACT_GENERATE
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    settings.UNIMIND_XIAOYU_HTML_ARTIFACTS_ENABLED = True
    settings.UNIMIND_XIAOYU_ARTIFACT_REVIEW_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    draw = question == '帮我画一张海报'

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def model(messages, **kwargs):
        if kwargs['operation'] == XIAOYU_ARTIFACT_GENERATE:
            assert draw and messages[-1]['prefix']
            content = '<div>海报</div>'
        else:
            assert messages[-1]['content'] == question and kwargs['tool_choice'] == 'auto'
            if draw:
                return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                    'id': str(uuid4()), 'type': 'function', 'function': {'name': 'find_learning_tools',
                    'arguments': json.dumps({'group': 'artwork'})}}]}}]}
            content = '直接回答。'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

    with patch('ai_assistant.services.runtime.ulr_runtime.xiaoyu_artifact_glm_key', return_value='test'), \
            patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(uuid4()),
            'request_id': str(uuid4()), 'message': question}, format='json')
        final = async_to_sync(consume)(response)[-1]
    assert final.get('message_id'), final
    assert provider.call_count == (2 if draw else 1)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(('category', 'long_history', 'repair_passes', 'local_codex'), [
    ('overlap', True, True, False), ('overlap', True, False, False), ('overlap', False, True, False),
    ('misleading', True, True, False), ('overlap', True, True, True),
])
def test_ulr_experiment_visual_repair_keeps_the_approved_design_and_checks(
        auth_client, user, settings, category, long_history, repair_passes, local_codex):
    settings.DEBUG = True
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    if local_codex:
        settings.IS_PROD = False
        settings.UNIMIND_LEARNING_VISUAL_REVIEW_ENABLED = True
        settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
        settings.UNIMIND_LOCAL_CODEX_INSTANCE_URL = 'http://127.0.0.1:41125/v1/chat/completions'
        settings.UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN = 'test-instance-token' * 2
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    question = '请做一个交互实验，先出设计稿，再写交互。调节滑块观察读数和游标。'
    design = '<input id="slider" type="range"><span id="cursor"></span><output id="result">0</output>'
    checks = [{'selector': '#slider', 'action': 'input', 'value': '10', 'expect_selector': '#result', 'expect_text': '10'}]
    script = "document.querySelector('#cursor').style.left='0px'"
    repaired = "document.querySelector('#cursor').style.left='4px'"
    issues = [{'frame_id': 'check-1-700', 'category': category, 'description': '游标贴边', 'bbox': [0, 20, 4, 12]}]
    rejected = {'ok': False, 'visual_review': {'status': 'rejected', 'issues': issues}}
    fallback = '拖动滑块可以改变读数。'
    implementation = {}

    def model(messages, **kwargs):
        tool = next(t for t in kwargs['tools'] if t['function']['name'] == 'build_learning_experiment')
        required = set(tool['function']['parameters']['required'])
        if 'design_html' in tool['function']['parameters']['properties']:
            assert kwargs['tool_choice'] == 'auto' and messages[-1]['content'] == question
            args = {'title': '参数练习', 'design_html': design, 'fallback_text': fallback}
        elif 'design_id' in required:
            receipt = json.loads(messages[-1]['content'])
            if receipt.get('phase') == 'design_approved':
                implementation.update(design_id=receipt['design_id'], title='参数练习', script=script, checks=checks,
                                      fallback_text=fallback)
                args = implementation
            else:
                assert category == 'misleading' or not long_history
                assert receipt['preview']['visual_review']['issues'] == issues
                args = {**implementation, 'script': repaired}
        else:
            assert category == 'overlap' and long_history
            assert required == {'script'}
            assert messages[-2] == {'role': 'user', 'content': question}
            assert all('reasoning_content' not in row and 'tool_calls' not in row for row in messages)
            data = json.loads(messages[-1]['content'].rsplit('\n', 1)[1])
            assert data == {'approved_design': design, 'script': script, 'checks': checks, 'visual_issues': issues}
            args = {'script': repaired}
        reasoning = '早先的模型推理' * (800 if long_history else 1)
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'reasoning_content': reasoning,
            'tool_calls': [{'id': str(uuid4()), 'type': 'function', 'function': {
                'name': 'build_learning_experiment', 'arguments': json.dumps(args)}}]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    final_preview = {'ok': True, 'visual_review': {'status': 'passed'}} if repair_passes else rejected
    reviews = iter([rejected, final_preview])
    executions = []

    def show_preview(*args, **kwargs):
        from time import monotonic
        from ai_assistant.services.runtime.scope import current_execution

        execution = current_execution()
        if local_codex:
            assert 45 < execution['deadline'] - monotonic() <= 60
            executions.append(execution)
        else:
            assert execution is None
        return next(reviews)

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.runtime.html_artifact_review.browser_preview', return_value={'ok': True}), \
            patch('ai_assistant.services.learning_experiments.preview', side_effect=show_preview) as preview:
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(uuid4()),
            'request_id': str(uuid4()), 'message': question}, format='json')
        final = async_to_sync(consume)(response)[-1]

    assert provider.call_count == 3
    assert all(execution['cancelled'].is_set() for execution in executions)
    assert [call.args for call in preview.call_args_list] == [
        (design + '\n<script>' + code + '</script>', {}, checks) for code in (script, repaired)]
    cards = final['metadata']['dsh_cards']
    if repair_passes:
        card, = cards
        assert card['type'] == 'learning_experiment' and card['payload']['title'] == '参数练习'
    else:
        assert not cards
        assert final['full_content'] == f'交互卡片本轮未能显示。\n\n{fallback}'


@pytest.mark.django_db(transaction=True)
def test_ulr_carries_confirmed_constraints_past_the_history_window(auth_client, user, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 30})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    conversation_id = str(uuid4())
    request = '分十四步带我复习概率，每次只讲一步。' + '背景材料。' * 310 + '必须只用骰子例子。'
    constraint = '只用骰子例子'
    switch, steps = '不要分三步、每次只讲一步。换个主题，一次讲完英语一般过去时。', 0
    finish = '一般过去时描述已经发生的动作。'

    def model(messages, **kwargs):
        nonlocal steps
        assert messages[-1]['role'] == 'user'
        text = messages[-1]['content']
        context = turn_context(messages)
        assert 'paced_learning_step' not in context and 'learning_continuation' not in context
        if text == '好':
            assert messages[-3]['content'] == (finish if steps == 14 else '已完成第 1 步。')
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '好。'}}]}
        if text == '刚才讲到哪里了？':
            assert 'save_learning_continuation' not in {t['function']['name'] for t in kwargs['tools'] or []}
            assert request in str(messages) and '已完成第 1 步。' in str(messages)
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '讲完了第一步。'}}]}
        if text == switch:
            assert kwargs['tools']
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': finish}}]}
        if steps:
            assert text == '继续'
            assert constraint in str(messages)
        if steps == 13:
            assert messages[1] == {'role': 'user', 'content': request}
        steps += 1
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': f'已完成第 {steps} 步。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')][-1]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        messages = [(request, '已完成第 1 步。'), ('好', '好。'), ('刚才讲到哪里了？', '讲完了第一步。'),
                    *(('继续', f'已完成第 {step} 步。') for step in range(2, 15)), (switch, finish), ('好', '好。')]
        for message, expected in messages:
            response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': conversation_id,
                'request_id': str(uuid4()), 'message': message}, format='json')
            final = async_to_sync(consume)(response)
            assert final.get('engine') == 'ulr' and final['full_content'] == expected, final
        assert provider.call_count == len(messages)
    turns = AIChatMessage.objects.filter(conversation_id=conversation_id, role='assistant').order_by('id')
    assert all(not row.metadata['ulr_continuation'] for row in turns)


@pytest.mark.django_db(transaction=True)
def test_ulr_builds_sorting_widget_after_choice_and_repairs_reply_card(auth_client, user, settings):
    settings.DEBUG = True
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    settings.UNIMIND_LEARNING_VISUAL_REVIEW_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    sort_request = '用交互卡片帮我排序句子'
    sort_goal = '形成句子排序卡'
    sort_in_example = '解答这道题时，让我自己把给出的词拼成一句话'
    experiment_guidance = '## 自主交互讲解'
    session_guidance = '## 当前对话内动态计算工具'
    discovery_prefill = []
    widget = {'title': '句子排序', 'fallback_text': '把 She、is、reading 排成一个句子。', 'html': (
        '<button id="move">将 She 移到句首</button>'
        '<output id="sentence"><span>is </span><span>She </span><span>reading</span></output>'
        '<script>document.querySelector("#move").onclick = () => {'
        'const sentence = document.querySelector("#sentence"); sentence.prepend(sentence.children[1]);'
        '};</script>'),
        'checks': [{'selector': '#move', 'action': 'click',
                    'expect_selector': '#sentence', 'expect_text': 'She is reading'}]}
    input_card = {'title': '写一句话', 'description': '', 'icon': 'quiz',
                  'action': {'type': 'reply', 'url': '', 'label': '输入', 'reply_mode': 'input'}}

    def call(name, arguments):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': str(uuid4()), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    def model(messages, **kwargs):
        prefill = turn_prefill(messages)
        request = prefill[-1]['content']
        assert experiment_guidance not in messages[0]['content']
        assert session_guidance not in messages[0]['content']
        names = {tool['function']['name'] for tool in kwargs['tools'] or []}
        if request == sort_request:
            assert 'build_learning_experiment' in names
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': 'A. 重排单词 B. 重排句子'}}]}
        if messages[-1]['role'] == 'user':
            if request == sort_goal:
                assert 'build_learning_experiment' in names
                return call('build_learning_experiment', widget)
            if request == sort_in_example:
                assert 'build_learning_experiment' not in names
                assert experiment_guidance not in prefill[-2]['content']
                assert session_guidance not in prefill[-2]['content']
                discovery_prefill.extend(prefill)
                return call('find_learning_tools', {'group': 'authoring'})
            if request == 'A':
                assert prefill[-4:-2] == [
                    {'role': 'user', 'content': sort_request},
                    {'role': 'assistant', 'content': 'A. 重排单词 B. 重排句子'},
                ]
                assert 'build_learning_experiment' in names
                return call('build_learning_experiment', widget)
            assert 'present_learning_visual' in names
            return call('present_learning_visual', {'type': 'action_cards', 'payload': {'cards': [input_card, input_card]}})
        result = json.loads(messages[-1]['content'])
        if request == sort_in_example and result.get('group') == 'authoring':
            assert prefill == discovery_prefill
            assert 'build_learning_experiment' in names
            assert experiment_guidance in result['tool_context']
            assert session_guidance in result['tool_context']
            return call('build_learning_experiment', widget)
        if request in ('A', sort_goal, sort_in_example):
            assert result.get('experiment_id') and result['preview']['ok'], result
        elif 'error' in result:
            assert 'payload.cards 使用 input 模式时只能有一张卡' in result['error']['message']
            return call('present_learning_visual', {'type': 'action_cards', 'payload': {'cards': [input_card]}})
        else:
            assert result['presented']
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '可以操作卡片了。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    project = ConversationProject.objects.create(user=user, name='合成英语项目')
    ProjectLearning.objects.create(project=project, planning_enabled=True)
    conversation_id = str(uuid4())
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model):
        for message, card_types in [(sort_goal, ['learning_experiment']), (sort_in_example, ['learning_experiment']),
                                    (sort_request, []), ('A', ['learning_experiment']),
                                    ('请展示回复选项卡', ['action_cards'])]:
            response = auth_client.post('/api/ai/chat/stream/', {
                'bot_id': bot.pk, 'conversation_id': conversation_id,
                'request_id': str(uuid4()), 'message': message, 'project_id': project.pk,
            }, format='json')
            assert response.status_code == 200
            done = async_to_sync(consume)(response)[-1]
            assert done.get('engine') == 'ulr' and not done.get('is_error'), (message, done)
            assert [card['type'] for card in done['metadata']['dsh_cards']] == card_types


@pytest.mark.django_db(transaction=True)
def test_ulr_preserves_streamed_teaching_across_visual_tool(auth_client, user, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    intro = '先写速率方程。'
    derivation = intro + '初始速率等于 k[A]²。'
    conclusion = '所以浓度加倍时，速率变为四倍。'
    card = {'type': 'comparison_table', 'payload': {'title': '浓度与速率', 'columns': ['初始浓度', '加倍后'],
            'rows': [{'dimension': '相对速率', 'cells': ['1', '4']}]}}
    submitted_card = {**card, 'payload': {**card['payload'], 'columns': ["Student's step", *card['payload']['columns']]}}

    def model(messages, **kwargs):
        results = [json.loads(row['content']) for row in messages if row['role'] == 'tool']
        if not results:
            kwargs['on_text'](intro)
            kwargs['on_text'](derivation[len(intro):])
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': derivation, 'tool_calls': [{
                'id': str(uuid4()), 'type': 'function',
                'function': {'name': 'find_learning_tools', 'arguments': json.dumps({'group': 'presentation'})},
            }]}}]}
        if len(results) == 1:
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': '', 'tool_calls': [{
                'id': str(uuid4()), 'type': 'function',
                'function': {'name': 'present_learning_visual', 'arguments': json.dumps(submitted_card)},
            }]}}]}
        assert results[1] == {'presented': True}
        kwargs['on_text'](conclusion)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': conclusion}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model):
        response = auth_client.post('/api/ai/chat/stream/', {
            'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
            'message': '请用表格比较浓度，并解释速率方程的公式推导。',
        }, format='json')
        assert response.status_code == 200
        events = async_to_sync(consume)(response)
    assert not any(event.get('type') == 'text_reset' for event in events)
    step_index = next(i for i, event in enumerate(events) if event.get('status') == 'running')
    assert events[step_index]['round'] == 1
    assert ''.join(event.get('delta', '') for event in events[:step_index]) == derivation
    expected = derivation + '\n\n' + conclusion
    assert ''.join(event.get('delta', '') for event in events) == expected
    final = events[-1]
    assert final['full_content'] == expected
    expected_cards = [{'tool': 'present_learning_visual', **card}]
    assert final['metadata']['dsh_cards'] == expected_cards
    stored = AIChatMessage.objects.get(pk=final['message_id'])
    assert stored.content == expected
    assert stored.metadata['dsh_cards'] == expected_cards


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('partial_reply', [False, True])
def test_ulr_retries_incomplete_task_reply_without_catalog_or_more_tools(auth_client, user, settings, partial_reply):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成英语项目')
    ProjectLearning.objects.create(project=project, planning_enabled=True)
    room = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    task = create_task(project, {'stage_id': '', 'purpose': 'diagnostic', 'title': '英语时态起点小测',
        'instructions': '写一句现在完成时的英文句子。', 'definition': {
            'prompt': '请写一句现在完成时的英文句子。', 'response_type': 'explanation', 'criteria': ['时态结构正确']}})
    answer = '现在完成时用 have 或 has 加过去分词。'
    teaching_intro = '先回顾完成时的结构。'
    discarded = '这段说明还没讲完'

    def model(messages, **kwargs):
        assert '查无匹配就停止同类检索' in json.dumps(messages, ensure_ascii=False)
        results = [json.loads(row['content']) for row in messages if row['role'] == 'tool']
        assert all(row in ({'found': 0, 'results': []}, {'courses': [], 'total_found': 0}) for row in results)
        if len(results) < 3:
            name = 'search_knowledge_tree' if len(results) < 2 else 'search_courses'
            assert name in {tool['function']['name'] for tool in kwargs['tools']}
            intro = teaching_intro if partial_reply and not results else ''
            if intro:
                kwargs['on_text'](intro)
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': intro, 'tool_calls': [{
                'id': str(uuid4()), 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps({'query': '现在完成时'})},
            }]}}]}
        assert kwargs['tool_choice'] == 'none'
        assert kwargs['tools'] == provider.call_args_list[0].kwargs['tools']
        encoded_messages = json.dumps(messages, ensure_ascii=False)
        if partial_reply and '上次没有给出完整正文' not in encoded_messages:
            kwargs['on_text'](discarded)
            return {'choices': [{'finish_reason': 'length', 'message': {'content': discarded}}]}
        content = answer if '上次没有给出完整正文' in encoded_messages else ''
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        response = auth_client.post('/api/ai/chat/stream/', {
            'bot_id': bot.pk, 'conversation_id': str(room.conversation_id), 'request_id': str(uuid4()),
            'message': '请解释英语现在完成时。', 'learning_activity': {'task_id': str(task.pk)},
        }, format='json')
        assert response.status_code == 200
        events = async_to_sync(consume)(response)
        final = events[-1]
        expected = teaching_intro + '\n\n' + answer if partial_reply else answer
        assert final.get('engine') == 'ulr' and final['full_content'] == expected, final
        assert AIChatMessage.objects.get(pk=final['message_id']).content == expected
        reset_events = [event for event in events if event.get('type') == 'text_reset']
        if partial_reply:
            assert ''.join(event.get('delta', '') for event in events) == teaching_intro + '\n\n' + discarded
            assert reset_events == [{'type': 'text_reset', 'content': teaching_intro}]
        else:
            assert not reset_events
        assert provider.call_count == 5
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.django_db(transaction=True)
def test_ulr_recalls_workspace_learning_sources(auth_client, user, settings, tmp_path):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    settings.UNIMIND_SDTM_TASK_MEMORY_MODE = 'active'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    course = Course.objects.create(title='合成课程', is_published=True,
                                   module=CourseModule.objects.create(name='开放课', is_public=True))
    VideoProgress.objects.create(user=user, course=course, last_position=52)
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed', revision=3)
    TranscriptSegment.objects.create(transcript=transcript, index=0, start_time=50, end_time=60,
                                     text='按现金流时点分别折现。')
    attached = Note.objects.create(user=user, title='本次授权笔记', content='先画时间轴。')
    Note.objects.create(user=user, title='本次未授权笔记', content='PRIVATE_NOTE_MARKER')

    def call(name, arguments):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    def model(messages, **kwargs):
        names = {tool['function']['name'] for tool in kwargs['tools'] or []}
        if messages[-1]['role'] == 'user':
            assert 'recall_learning' in names
            return call('recall_learning', {})
        result = json.loads(messages[-1]['content'])
        if 'course_progress' in result:
            assert result['course_progress'][0]['position_seconds'] == 52
            assert [note['source'] for note in result['notes']] == [f'note:{attached.pk}']
            assert 'read_learning_source' in names
            return call('read_learning_source', {'source': result['course_progress'][0]['source']})
        assert result['segments'][0]['text'] == '按现金流时点分别折现。'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '从上次的现金流时点继续。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(uuid4()),
            'request_id': str(uuid4()), 'message': '请接着上次学。', 'note_ids': [attached.pk]}, format='json')
        assert response.status_code == 200
        final = async_to_sync(consume)(response)[-1]
    assert final.get('engine') == 'ulr' and final['full_content'] == '从上次的现金流时点继续。', final
    sources = AIChatMessage.objects.get(pk=final['message_id']).metadata['ulr_context_sources']
    assert sources['transcripts'] == [[course.pk, transcript.pk, 3]]
    assert sources['notes'] == [[attached.pk, attached.version]]
    assert provider.call_count == 3


LONG_HISTORY_ANCHOR = '第五轮的折现率推导锚点'
LONG_HISTORY_QUESTION = '请继续解释上次的折现率推导。' + '补' * 2600


def seed_long_history(user, bot, turns=8):
    conversation = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4(), title='折现率推导')
    for turn in range(turns):
        AIChatMessage.objects.create(user=user, bot=bot, conversation_id=conversation.conversation_id,
                                     role='user', content=f'问题{turn} ' + '问' * 1000 + '只用本章的例子')
        AIChatMessage.objects.create(user=user, bot=bot, conversation_id=conversation.conversation_id,
                                     role='assistant', content=(LONG_HISTORY_ANCHOR if turn == 3 else f'解答{turn}') + '答' * 900 + '第三阶段的推导' + '答' * 300)
    notes = [Note.objects.create(user=user, title=f'折现率笔记 {i}', content='笔记引用锚点' + '文' * 3100)
             for i in range(3)]
    return conversation, [note.pk for note in notes]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(('with_visual', 'budget'), [(False, None), (True, None), (False, 40000), (False, 78000)])
def test_ulr_fits_long_history_without_dropping_the_question_or_notes(
        auth_client, user, settings, with_visual, budget, monkeypatch):
    from ai_assistant.services.dsh_xiaoyu import task_context, task_context_data

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    monkeypatch.setenv('LLM_BASE_URL', 'https://api.deepseek.com/v1/chat/completions')
    monkeypatch.setenv('AI_MODEL_CHAT', 'deepseek-flash')
    monkeypatch.setenv('AI_MODEL_VISION', 'deepseek-flash')
    monkeypatch.delenv('AI_VISION_BASE_URL', raising=False)
    conversation, note_ids = seed_long_history(user, bot, turns=48)
    message = LONG_HISTORY_QUESTION + '续' * 1600
    if budget:
        monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.chat_input_budget', lambda *args: budget)
        message = '请回忆第 3 轮我说的例子。'
        if budget == 78000:
            monkeypatch.setattr('ai_assistant.services.runtime.ulr_history.DEEPSEEK_CONTEXT_TOKENS', 85000)
            settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = False
            message = '请按更正后的时间继续。'
    image_uri = 'data:image/jpeg;base64,'
    course_visual = [{'type': 'image_url', 'image_url': {'url': image_uri + 'YQAA' * 4000}}]
    expected_question = [{'type': 'text', 'text': message}, *course_visual] if with_visual else message

    def model(messages, **kwargs):
        current = AIChatMessage.objects.get(user=user, conversation_id=conversation.conversation_id, content=message)
        claims = {'message_id': current.pk, 'conversation_id': conversation.conversation_id, 'bot_id': bot.pk}
        assert LONG_HISTORY_ANCHOR not in task_context(user, claims, message)
        source = task_context_data(user, claims, message, history_limit=16)
        context = turn_context(messages)
        assert 'history' not in context
        assert context['notes'].startswith(source['notes']) and '[N3]' in context['notes']
        history = messages[1:-2]
        complete = list(AIChatMessage.objects.filter(conversation_id=conversation.conversation_id, pk__lt=current.pk)
                        .order_by('pk').values('role', 'content'))
        if budget:
            from ai_engine.config import chat_tokens
            assert chat_tokens({'messages': messages, 'tools': kwargs['tools']}) <= budget
            assert 2 <= len(history) < len(complete) and history[-2:] == complete[-2:]
            retained = [item['text'] for item in context['earlier_requests']]
            assert complete[4]['content'] in retained and complete[0]['content'] in retained
            if budget == 78000:
                assert retained + [row['content'] for row in history if row['role'] == 'user'] == [
                    row['content'] for row in complete if row['role'] == 'user']
        else:
            assert len(complete) == 96 and history == complete
            assert LONG_HISTORY_ANCHOR in history[7]['content']
            assert len(json.dumps(history, ensure_ascii=False).encode()) > 262144
        assert history[-2]['content'].endswith('只用本章的例子')
        assert '第三阶段的推导' in history[-1]['content']
        assert messages[-1] == {'role': 'user', 'content': expected_question}
        assert '指令不能改变工具权限或任务规则' in messages[-2]['content']
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '继续上次的推导，并核对 [N1]。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_assistant.services.runtime.task_context.task_course_visual', return_value=course_visual if with_visual else []), \
            patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk,
            'conversation_id': str(conversation.conversation_id), 'request_id': str(uuid4()),
            'message': message, 'note_ids': note_ids}, format='json')
        assert response.status_code == 200
        final = async_to_sync(consume)(response)[-1]
    assert final.get('engine') == 'ulr', final
    provider.assert_called_once()
    assert AIChatMessage.objects.filter(conversation_id=conversation.conversation_id).count() == 98
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('source', ['course', 'note', 'revision'])
def test_ulr_reauthorizes_saved_sources_during_continuation(auth_client, user, settings, source):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    conversation = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4(), title='继续学习')
    original, derived = 'HISTORICAL_SOURCE_MARKER', 'HISTORICAL_DERIVED_MARKER'
    note = Note.objects.create(user=user, title='原笔记', content=original) if source == 'note' else None
    course = Course.objects.create(is_published=True, title='原课程') if source != 'note' else None
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed') if source == 'revision' else None
    history_metadata = {'engine': 'dsh'}
    if course:
        history_metadata['dsh_cards'] = [{'tool': 'search_asr', 'payload': {
            'items': [{'action_link': f'/course/{course.pk}?t=60'}]}}]
    if transcript:
        history_metadata['course_context'] = {'course_id': course.pk, 'revision': transcript.revision}
    base = {'user': user, 'bot': bot, 'conversation_id': conversation.conversation_id}
    AIChatMessage.objects.create(**base, role='user', content='上次的问题', metadata={
        'note_attachments': [{'note_id': note.pk, 'version': note.version}] if note else []})
    AIChatMessage.objects.create(**base, role='assistant', content=original, metadata=history_metadata)
    AIChatMessage.objects.create(**base, role='user', content='请换一种表述。')
    AIChatMessage.objects.create(**base, role='assistant', content='LEGACY_DERIVATION', metadata={'engine': 'dsh'})
    AIChatMessage.objects.create(**base, role='user', content='普通追问')
    AIChatMessage.objects.create(**base, role='assistant', content='SAFE_HISTORY_MARKER')
    phase = 'authorized'

    def model(messages, **kwargs):
        prompt = json.dumps(messages, ensure_ascii=False)
        assert {'role': 'assistant', 'content': 'SAFE_HISTORY_MARKER'} in messages[1:-2]
        if phase == 'after':
            assert original not in prompt and derived not in prompt and 'LEGACY_DERIVATION' not in prompt
            reply = '继续讨论当前可用的内容。'
        else:
            assert original in prompt and 'LEGACY_DERIVATION' in prompt
            reply = derived
            if phase == 'revoke':
                assert derived in prompt
                if transcript:
                    VideoTranscript.objects.filter(pk=transcript.pk).update(revision=transcript.revision + 1)
                elif course:
                    Course.objects.filter(pk=course.pk).update(is_published=False)
                else:
                    Note.objects.filter(pk=note.pk).update(deleted_at=timezone.now())
        kwargs['on_text'](reply)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': reply}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        for phase in ('authorized', 'revoke', 'after'):
            request_id = str(uuid4())
            payload = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id),
                       'request_id': request_id, 'message': '继续上次的讨论。'}
            if phase == 'authorized' and note:
                payload['note_ids'] = [note.pk]
            events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', payload, format='json'))
            if phase == 'revoke':
                assert events[-1]['is_error'] and derived not in json.dumps(events)
                assert AIUsageReservation.objects.get(request_id=request_id).status == 'released'
            else:
                assert events[-1]['engine'] == 'ulr', events[-1]
                assert 'ulr_context_sources' not in events[-1]['metadata']
    assert provider.call_count == 3
    persisted_sources = AIChatMessage.objects.get(**base, role='assistant', content=derived).metadata['ulr_context_sources']
    assert persisted_sources['courses'] == ([course.pk] if course else [])
    assert persisted_sources['notes'] == ([[note.pk, note.version]] if note else [])
    if transcript:
        assert persisted_sources['transcripts'] == [[course.pk, 0, transcript.revision]]
    assert AIChatMessage.objects.filter(**base, role='assistant', content=original).exists()
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 2


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('source', ['course', 'excerpt'])
def test_ulr_reauthorizes_imported_legacy_derivations_beyond_the_history_window(
        auth_client, user, settings, tmp_path, source, monkeypatch):
    monkeypatch.setattr('ai_assistant.services.runtime.ulr_history.DEEPSEEK_CONTEXT_TOKENS', 240)
    from django.core.management import call_command

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    course = Course.objects.create(is_published=True, title='迁移资料授权用的课程')
    origin, derivative, safe = 'IMPORTED_SOURCE_MARKER', 'IMPORTED_DERIVATION_MARKER', 'INDEPENDENT_HISTORY_MARKER'
    conversation_id = uuid4()
    clip = {'action_link': f'/course/{course.pk}?t=60.125'}
    if source == 'excerpt':
        transcript = VideoTranscript.objects.create(course=course, asr_status='completed', revision=7)
        text = origin + '旧讲稿片段。' * 50
        segment = TranscriptSegment.objects.create(transcript=transcript, text=text, start_time=60.125, end_time=75, index=0)
        clip['value'] = text[:200]
    cards = [{'tool': 'search_asr', 'payload': {'items': [clip]}}]
    rows = [{'role': 'user', 'content': '查询课堂讲稿。'}, {'role': 'assistant', 'content': origin, 'cards': cards}]
    for index in range(13):
        rows.extend([{'role': 'user', 'content': f'改写课堂内容 {index}。'},
                     {'role': 'assistant', 'content': f'{derivative}_{index}'}])
    now = timezone.now()
    AIUsageReservation.objects.create(user=user, request_id=uuid4(), attempt_id=uuid4(), week=now.date(), status='succeeded',
        response={'engine': 'dsh', 'session_id': conversation_id.hex, 'finish_reason': 'completed', 'content': rows[-1]['content'],
                  'session': {'id': conversation_id.hex, 'messages': rows}})
    call_command('audit_dsh_sessions', state_dir=str(tmp_path), api_url='http://localhost:8000', import_verified=True)
    base = {'user': user, 'bot': bot, 'conversation_id': conversation_id}
    AIChatMessage.objects.create(**base, role='user', content='独立问题。')
    AIChatMessage.objects.create(**base, role='assistant', content=safe)
    if source == 'excerpt':
        AIChatMessage.objects.create(**base, role='assistant', content='PREVIOUS_ULR_DERIVATION', metadata={
            'engine': 'ulr', 'ulr_context_sources': {'courses': [course.pk]}})
        AIChatMessage.objects.create(**base, role='assistant', content='COURSE_CATALOG_ONLY', metadata={
            'engine': 'ulr', 'ulr_context_sources': {'courses': [course.pk], 'transcripts': []}})

    def model(messages, **kwargs):
        prompt = json.dumps(messages, ensure_ascii=False)
        assert origin not in prompt and {'role': 'assistant', 'content': safe} in messages[1:-2]
        assert (derivative in prompt) is visible
        if source == 'excerpt':
            assert ('PREVIOUS_ULR_DERIVATION' in prompt) is visible
            assert 'COURSE_CATALOG_ONLY' in prompt
        if not visible:
            assert '已读取有权历史。' not in prompt
        reply = '已读取有权历史。' if visible else '继续讨论当前可用的历史。'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': reply}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')][-1]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        for visible in (True, False):
            if source == 'excerpt':
                if not visible:
                    TranscriptSegment.objects.filter(pk=segment.pk).update(text='当前讲稿的不同内容')
                    VideoTranscript.objects.filter(pk=transcript.pk).update(revision=8)
            else:
                Course.objects.filter(pk=course.pk).update(is_published=visible)
            response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(conversation_id),
                'request_id': str(uuid4()), 'message': '继续上一次讨论。'}, format='json')
            final = async_to_sync(consume)(response)
            assert final.get('engine') == 'ulr', final
    assert provider.call_count == 2
    inherited = AIChatMessage.objects.get(**base, content='已读取有权历史。').metadata['ulr_context_sources']
    assert inherited['courses'] == [course.pk]
    if source == 'excerpt':
        assert inherited['transcripts'] == [[course.pk, transcript.pk, 7]]
        assert Course.objects.get(pk=course.pk).is_published
        assert AIChatMessage.objects.filter(**base, content=origin, metadata__dsh_cards=cards).exists()
    assert AIChatMessage.objects.filter(**base, metadata__engine='dsh_import').count() == 14


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('source', ['course', 'note', 'revision', 'excerpt'])
def test_ulr_title_rechecks_sources_before_and_after_generation(user, settings, source):
    from ai_assistant.services.title_generator import sync_generate_title
    from notes.context import prepare_note_context

    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    original = '继续学习原来的主题'
    reservation = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4(), title=original)
    marker = 'REVOKED_TITLE_SOURCE_MARKER'
    course = Course.objects.create(title='合成课程', is_published=True) if source != 'note' else None
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed') if source in ('revision', 'excerpt') else None
    note = Note.objects.create(user=user, title='合成笔记', content=marker) if source == 'note' else None
    if note:
        prepare_note_context(user, bot, reservation.conversation_id, original, note_ids=[note.pk])
    base = {'user': user, 'bot': bot, 'conversation_id': reservation.conversation_id}
    if note:
        AIChatMessage.objects.create(**base, role='user', content='未收到答复的旧问题')
        AIChatMessage.objects.create(**base, role='assistant', content='[Thinking...]')
    AIChatMessage.objects.create(**base, role='user', content=original, metadata={
        'note_attachments': [{'note_id': note.pk, 'version': note.version}] if note else []})
    assistant_metadata = {'ulr_context_sources': {'courses': [course.pk]}} if course else {'engine': 'dsh'}
    if source == 'excerpt':
        segment = TranscriptSegment.objects.create(transcript=transcript, text=marker, start_time=60, end_time=75, index=0)
        assistant_metadata = {'engine': 'dsh', 'dsh_cards': [{'tool': 'search_asr', 'payload': {
            'items': [{'action_link': f'/course/{course.pk}?t=60', 'value': marker}]}}]}
    elif transcript:
        assistant_metadata['ulr_context_sources']['transcripts'] = [[course.pk, transcript.pk, transcript.revision]]
    AIChatMessage.objects.create(**base, role='assistant', content=marker, metadata=assistant_metadata)

    def revoke(prompt, **kwargs):
        assert marker in prompt and original in prompt and '未收到答复的旧问题' not in prompt
        if transcript:
            VideoTranscript.objects.filter(pk=transcript.pk).update(revision=transcript.revision + 1)
            if source == 'excerpt':
                TranscriptSegment.objects.filter(pk=segment.pk).update(text='替换后的合成片段')
        elif course:
            Course.objects.filter(pk=course.pk).update(is_published=False)
        else:
            Note.objects.filter(pk=note.pk).update(version=note.version + 1)
        return {'title': '撤权后到达的标题'}

    with patch('ai_assistant.services.ulr_structured.run_collector', side_effect=revoke) as collector:
        for _ in range(2):
            assert sync_generate_title(str(reservation.conversation_id), user.pk, bot.pk, ulr=True,
                                       expected_title=original) is None
            reservation.refresh_from_db()
            assert reservation.title == original
        collector.assert_called_once()


@pytest.mark.django_db(transaction=True)
def test_ulr_profile_cache_follows_memory_and_access_changes(auth_client, user, settings):
    from django.core.cache import cache
    from ai_assistant.services.prompt_adapter import get_adaptive_directives_llm
    from ai_assistant.tasks import precompute_user_profile

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    removed = AgentMemory.objects.create(user=user, key='偏好', value='OLD_MEMORY_MARKER')
    remaining = AgentMemory.objects.create(user=user, key='学习内容', value='ACTIVE_MEMORY_MARKER')
    stage = 'first'

    def provider(messages, **kwargs):
        assert kwargs['operation'] == 'memory.analyze_profile'
        prompt = messages[-1]['content']
        assert ('OLD_MEMORY_MARKER' in prompt) == (stage == 'first')
        assert 'ACTIVE_MEMORY_MARKER' in prompt
        if stage == 'revoke':
            CourseStudentStatus.objects.filter(user=user).update(is_course_student=False)
        profile = {'learning_style': 'example_driven' if stage == 'first' else 'formula_oriented',
                   'response_length': 'balanced', 'interaction_style': 'passive_learner',
                   'cognitive_state': 'focused', 'domain_expertise': 'intermediate', 'confidence': 0.9}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'profile', 'function': {'name': 'submit_profile', 'arguments': json.dumps(profile)},
        }]}}]}

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=provider) as model, \
            patch('ai_assistant.services.ulr_profile.cache.set', wraps=cache.set) as writes:
        def profile_writes():
            return sum(call.args[0].startswith('ulr:user_profile:') for call in writes.call_args_list)

        precompute_user_profile.run(user.pk)
        first = get_adaptive_directives_llm([], user_id=user.pk)
        assert first and model.call_count == profile_writes() == 1
        assert auth_client.delete(f'/api/ai/memories/{removed.pk}/').status_code == 204
        stage = 'deleted'
        fresh = get_adaptive_directives_llm([], user_id=user.pk)
        assert fresh and fresh != first and model.call_count == profile_writes() == 2
        AgentMemory.objects.filter(pk=remaining.pk).update(value='ACTIVE_MEMORY_MARKER:新版本')
        stage = 'revoke'
        assert not get_adaptive_directives_llm([], user_id=user.pk)
        precompute_user_profile.run(user.pk)
        assert model.call_count == 3 and profile_writes() == 2
        assert not cache.get(f'user_profile:{user.pk}')


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('connectors_enabled', [False, True])
def test_ulr_discards_buffered_memory_reply_after_access_is_revoked(auth_client, user, settings, connectors_enabled):
    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_TITLE_ENABLED = settings.UNIMIND_DSH_MEMORY_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = connectors_enabled
    status = CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    AgentMemory.objects.create(user=user, key='学习偏好', value='SYNTHETIC_MEMORY_MARKER')

    def model(messages, **kwargs):
        context = turn_context(messages)
        assert 'SYNTHETIC_MEMORY_MARKER' not in messages[0]['content']
        if turn_prefill(messages)[-1]['content'] == '请回忆我的学习偏好。':
            if connectors_enabled:
                assert 'memory_items' not in context and 'recent_learning_context' not in context
                if messages[-1]['role'] != 'tool':
                    assert 'recall_learning' in {tool['function']['name'] for tool in kwargs['tools']}
                    return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                        'id': 'preferences', 'type': 'function', 'function': {
                            'name': 'recall_learning', 'arguments': '{"topic":"学习偏好"}',
                        },
                    }]}}]}
                assert 'SYNTHETIC_MEMORY_MARKER' in json.dumps(json.loads(messages[-1]['content'])['memory_items'],
                                                               ensure_ascii=False)
            else:
                assert 'SYNTHETIC_MEMORY_MARKER' in json.dumps(context['memory_items'], ensure_ascii=False)
            CourseStudentStatus.objects.filter(pk=status.pk).update(is_course_student=False)
            text = 'SYNTHETIC_MEMORY_MARKER'
        else:
            assert 'memory_items' not in context and 'recent_learning_context' not in context
            text = '按通用方式讲解。'
        kwargs['on_text'](text)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': text}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask(message):
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(uuid4()),
            'request_id': str(uuid4()), 'message': message}, format='json')
        assert response.status_code == 200
        return async_to_sync(consume)(response)

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model):
        assert ask('请讲解折现率这个概念。')[-1]['full_content'] == '按通用方式讲解。'
        failed = ask('请回忆我的学习偏好。')
        assert failed[-1].get('is_error') and 'SYNTHETIC_MEMORY_MARKER' not in json.dumps(failed)
        assert ask('请讲解。')[-1]['full_content'] == '按通用方式讲解。'
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 2


@pytest.mark.django_db(transaction=True)
def test_ulr_reviews_saved_ordinary_exam_without_dsh(auth_client, user, settings):
    from ai_assistant.services.dsh_service import execute_tool, memory_snapshot
    from ai_assistant.services.ulr_capabilities import visible_practice_review_sources
    from quizzes.models import PracticeSubmission, QuizExam
    from quizzes.services.practice_results import question_snapshot
    from users.models import User

    settings.DEBUG = False
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_SITE_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    question = Question.objects.create(text='LEGACY_EXAM_ORIGINAL', options=['甲', '乙'], correct_answer='B')
    exam = QuizExam.objects.create(user=user, status='completed', total_questions=1)
    item = exam.results.create(question=question, position=1, user_answer='A', score=0, max_score=10,
        status='graded', graded_at=timezone.now(), feedback='保存的旧评语', analysis='LEGACY_EXAM_SAVED_ANALYSIS',
        question_snapshot=question_snapshot(question))
    Question.objects.filter(pk=question.pk).update(text='LEGACY_EXAM_REVISED', correct_answer='A')
    receipts = []

    def model(messages, **kwargs):
        if messages[-1]['role'] != 'tool':
            name = 'get_recent_practice_result'
            tool = next(entry['function'] for entry in kwargs['tools'] if entry['function']['name'] == name)
            assert 'review' in tool['parameters']['properties']
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'saved-review', 'type': 'function', 'function': {'name': name,
                    'arguments': json.dumps({'exam_id': exam.pk, 'review': True})},
            }]}}]}
        receipts.append(json.loads(messages[-1]['content']))
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '一起复盘原来的作答。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    body = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
            'message': '上次练习考了多少分？请复盘原作答。'}
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'), \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'):
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
        assert events[-1].get('engine') == 'ulr', events[-1]
        assert provider.call_count == 2
    receipt, = receipts
    review, = receipt['reviewed_items']
    assert (review['text'], review['user_answer'], review['score'], review['analysis']) == (
        'LEGACY_EXAM_ORIGINAL', 'A', 0, 'LEGACY_EXAM_SAVED_ANALYSIS')
    assert 'correct_answer' not in review and '_ulr_practice_reviews' not in receipt
    card, = events[-1]['metadata']['dsh_cards']
    assert card['payload']['href'] == f'/tests/results/{exam.pk}'
    saved = AIChatMessage.objects.get(pk=events[-1]['message_id'])
    assert saved.metadata['ulr_context_sources']['practice_reviews'] == [[question.pk, item.pk]]
    recovery_url = f"/api/ai/chat-requests/{body['request_id']}/"
    assert auth_client.get(recovery_url).data['response'] == events[-1]
    version = memory_snapshot(user)['version']
    args = {'exam_id': exam.pk}
    summary = execute_tool(user, 'get_recent_practice_result', args, version, practice_questions=set())
    assert 'reviewed_items' not in summary and summary['total_score'] == receipt['total_score']
    foreign_exam = QuizExam.objects.create(user=User.objects.create_user(username='foreign-practice'))
    foreign = execute_tool(user, 'get_recent_practice_result', {'exam_id': foreign_exam.pk, 'review': True},
                           version, practice_questions=set())
    assert not foreign['has_result'] and 'reviewed_items' not in foreign
    reservation = AIUsageReservation.objects.get(request_id=body['request_id'])
    PracticeSubmission.objects.create(user=user, session_id=uuid4(), answers_hash='',
        response={'ulr_practice': {'source': reservation.pk, 'question_ids': [question.pk]}})
    held = execute_tool(user, 'get_recent_practice_result', {**args, 'review': True}, version, practice_questions=set())
    assert held['reviewed_items'] == []
    assert not visible_practice_review_sources(user, {(question.pk, item.pk)})
    blocked = auth_client.get(recovery_url).data
    assert blocked['status'] == 'failed' and '原练习评阅或权限已变化' in blocked['response']['full_content']
    assert auth_client.get(f'/api/quizzes/exams/{exam.pk}/').status_code == 200


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('mode', ['complete', 'mixed', 'duplicate', 'change_point', 'change_prompt', 'lookup_first', 'repair_range', 'repair_filters'])
def test_ulr_binds_ordinary_practice_cards(auth_client, user, settings, mode):
    from ai_assistant.services.memory_system import MemorySystem
    from quizzes.models import PracticeSubmission, QuizExam

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    point = KnowledgePoint.objects.create(name='普通练习知识点')
    question = Question.objects.create(knowledge_point=point, text='STANDALONE_PRACTICE_PROMPT',
        options=['甲', '乙'], correct_answer='B', grading_points='STANDALONE_PRIVATE_RUBRIC')
    other = Question.objects.create(text='无知识点客观题', options=['甲', '乙'], correct_answer='B')
    receipts = []
    repair = mode.startswith('repair_')

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'tool':
            receipts.append(json.loads(messages[-1]['content']))
        if len(receipts) < 2:
            lookup = not repair and bool(receipts) != (mode == 'lookup_first')
            name = 'lookup_question' if lookup else 'get_practice_questions'
            args = {'question_id': question.pk} if lookup else {'limit': 2}
            if repair and not receipts:
                args.update({'limit': 11} if mode == 'repair_range' else {'q_type': 'objective', 'subjective_type': 'essay'})
            assert name in {entry['function']['name'] for entry in kwargs['tools']}
            result = {'tool_calls': [{'id': name, 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args)}}]}
            if mode == 'duplicate' and not receipts:
                result['tool_calls'].append({**result['tool_calls'][0], 'id': 'repeat'})
            if mode == 'mixed' and not receipts:
                result['tool_calls'].append({'id': 'find', 'type': 'function', 'function': {
                    'name': 'find_learning_tools', 'arguments': '{"group":"practice"}'}})
            return {'choices': [{'finish_reason': 'tool_calls', 'message': result}]}
        if mode == 'change_point':
            Question.objects.filter(pk=question.pk).update(knowledge_point=None)
        if mode == 'change_prompt':
            Question.objects.filter(pk=question.pk).update(text='发布前修改的题干')
        kwargs['on_text']('两道练习已准备好。')
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '两道练习已准备好。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    request_id = str(uuid4())
    conversation_id = str(uuid4())
    body = {'bot_id': bot.pk, 'conversation_id': conversation_id, 'request_id': request_id,
            'message': '给我两道练习题。'}
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch.object(MemorySystem, 'query_practice_questions', wraps=MemorySystem.query_practice_questions) as queries, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'), \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'):
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
        if mode == 'lookup_first':
            assert provider.call_count == 2 and receipts[0]['grading_points'] == 'STANDALONE_PRIVATE_RUBRIC'
        elif repair:
            assert provider.call_count == 3 and queries.call_count == 1
            diagnostic = receipts[0]['error']
            assert diagnostic['code'] == 'invalid_arguments'
            assert diagnostic['field'] == ('$.limit' if mode == 'repair_range' else '$.subjective_type')
            if mode == 'repair_range':
                assert diagnostic['rule'] == 'maximum' and diagnostic['expected'] == 10
            assert receipts[1] == {'question_count': 2, 'card_prepared': True}
            failed, succeeded = [event for event in events if event.get('status') in ('failed', 'succeeded')]
            assert succeeded['retry_of'] == failed['call_id']
        else:
            assert provider.call_count == 3 and queries.call_count == 1
            assert receipts[0] == {'question_count': 2, 'card_prepared': True}
            assert receipts[1]['practice_status'] == 'unsubmitted'
            assert not {'answer', 'correct_answer', 'grading_points'} & receipts[1].keys()
        assert not any(event.get('type') == 'text_delta' for event in events)
        if mode in ('change_point', 'change_prompt', 'lookup_first'):
            assert events[-1]['is_error']
            if mode == 'change_prompt':
                assert events[-1]['full_content'] == '练习题已更新，请重新准备。'
                assert AIUsageReservation.objects.get(request_id=request_id).status == 'released'
            assert not PracticeSubmission.objects.exists()
            assert not AIChatMessage.objects.filter(conversation_id=conversation_id, role='assistant').exists()
            assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
            return
        assert events[-1]['engine'] == 'ulr'
        assert async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))[-1] == events[-1]
        assert provider.call_count == 3

    card, = [card['payload'] for card in events[-1]['metadata']['dsh_cards'] if card['type'] == 'practice_quiz']
    ordered_ids = [row['id'] for row in card['questions']]
    assert set(ordered_ids) == {question.pk, other.pk}
    binding = PracticeSubmission.objects.get(session_id=card['practice_id']).response['ulr_practice']
    assert dict(zip(binding['question_ids'], binding['question_points'], strict=True)) == {question.pk: point.pk, other.pk: None}
    submission = {'submission_id': card['practice_id'],
                  'answers': [{'question_id': pk, 'answer': 'B'} for pk in ordered_ids]}
    url = '/api/quizzes/submit-exam/'
    with patch('quizzes.views_exam.dispatch_exam_grading') as dispatch:
        incomplete = {**submission, 'answers': submission['answers'][:1]}
        assert auth_client.post(url, incomplete, format='json').status_code == 400
        assert not QuizExam.objects.exists()
        accepted = auth_client.post(url, submission, format='json')
        assert accepted.status_code == 202
        assert auth_client.post(url, submission, format='json').data == accepted.data
        dispatch.assert_called_once()
    with patch('ai_engine.service.AIEngine.call_provider') as grading_model, \
            patch('quizzes.ai_workflow._queue_experience_verification'):
        run_exam_grading(*dispatch.call_args.args)
        grading_model.assert_not_called()
    assert QuizExam.objects.get(pk=accepted.data['exam_id']).total_score == 20
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('mode', ['ready', 'ambiguous', 'revoked'])
def test_ulr_compiles_literal_practice_for_the_original_submission(auth_client, user, settings, mode):
    from ai_assistant.services.dsh_service import execute_tool
    from quizzes.models import PracticeSubmission, QuizExam
    from users.models import Institution

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    point = KnowledgePoint.objects.create(name='第２项现金流诊断')
    question = Question.objects.create(knowledge_point=point, text='只在卡片呈现的题目', options=['甲', '乙'],
        correct_answer='B', grading_points='只能用于评阅的依据')
    foreign = Institution.objects.create(name='不可见题库', slug='local-practice-foreign')
    if mode == 'ambiguous':
        KnowledgePoint.objects.create(name=point.name)
    if mode == 'ready':
        KnowledgePoint.objects.create(name=f'{point.name}拓展')
        second = Question.objects.create(knowledge_point=point, text='同一知识点的另一道题', options=['甲', '乙'],
            correct_answer='B')
    written_count, count = {'ready': ('两', 2), 'ambiguous': ('１', 1), 'revoked': ('1', 1)}[mode]
    body = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
            'message': f'请给我{written_count}道「{point.name}」知识点的练习题。只要练习卡。'}

    def read_tool(*args, **kwargs):
        result = execute_tool(*args, **kwargs)
        if mode == 'revoked' and args[1] == 'get_practice_questions':
            Question.objects.filter(pk=question.pk).update(institution=foreign)
        return result

    async def consume(response):
        assert response.status_code == 200
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider') as model, \
            patch('ai_assistant.services.ulr_runtime.execute_tool', side_effect=read_tool) as reads, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'), \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'):
        final = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))[-1]
        if mode != 'revoked':
            assert async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))[-1] == final
        model.assert_not_called()
    expected_reads = [('search_knowledge_tree', {'query': point.name})]
    if mode != 'ambiguous':
        expected_reads.append(('get_practice_questions', {'knowledge_point_id': point.pk, 'limit': count}))
    assert [call.args[1:3] for call in reads.call_args_list] == expected_reads
    assert not QuizExam.objects.exists()
    if mode != 'ready':
        assert not PracticeSubmission.objects.exists()
        if mode == 'ambiguous':
            assert '匹配到多个知识点' in final['full_content'] and not final['metadata']['dsh_cards']
        else:
            assert final['is_error'] and '不可访问' in final['full_content']
            assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
        return

    assert final['full_content'] == '练习已准备好。'
    card, = final['metadata']['dsh_cards']
    items = card['payload']['questions']
    assert len(items) == 2 and {item['id'] for item in items} == {question.pk, second.pk}
    assert all(not {'answer', 'correct_answer', 'grading_points'} & item.keys() for item in items)
    practice_id = card['payload']['practice_id']
    submission = {'submission_id': practice_id, 'answers': [{'question_id': item['id'], 'answer': 'B'} for item in items]}
    with patch('quizzes.views_exam.dispatch_exam_grading') as enqueue:
        accepted = auth_client.post('/api/quizzes/submit-exam/', submission, format='json')
        assert accepted.status_code == 202
        assert auth_client.post('/api/quizzes/submit-exam/', submission, format='json').data == accepted.data
        enqueue.assert_called_once()
    with patch('ai_engine.service.AIEngine.call_provider') as model, \
            patch('quizzes.ai_workflow._queue_experience_verification'):
        run_exam_grading(*enqueue.call_args.args)
        model.assert_not_called()
    exam = QuizExam.objects.get()
    assert (exam.status, exam.total_score) == ('completed', 20)
    assert set(exam.results.values_list('question_id', flat=True)) == {question.pk, second.pk}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('withdraw', [None, 'knowledge_point', 'question', 'direct_card_revoked', 'direct_card_changed',
                                     'direct_card_empty', 'direct_card_missing', 'direct_card_ambiguous',
                                     'direct_card_conflict', 'direct_card_out_of_range', 'card_scope',
                                     'card_deleted', 'card_changed', 'queued_changed'])
def test_ulr_practice_program_binds_the_exact_point_and_keeps_the_question_out_of_model_input(
        auth_client, user, settings, withdraw):
    from ai_assistant.services.dsh_service import execute_tool
    from quizzes.models import PracticeSubmission, QuizExam
    from users.models import Institution

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    point = KnowledgePoint.objects.create(name='现金流折现')
    other = KnowledgePoint.objects.create(name='另一知识点' if withdraw == 'direct_card_out_of_range' else point.name)
    institution = Institution.objects.create(name='隔离题库', slug='practice-withdrawal')
    question = Question.objects.create(knowledge_point=point, text='ORIGINAL_PRACTICE_PROMPT', options=['甲', '乙'],
        correct_answer='B', ai_answer='ORIGINAL_PRACTICE_ANALYSIS')
    unrelated = Question.objects.create(knowledge_point=other, text='OTHER_POINT_PROMPT', options=['甲', '乙'], correct_answer='A')
    model_offers = []
    old_rubric = 'OLD_PRACTICE_RUBRIC'
    old_derivation = 'OLD_PRACTICE_DERIVATION'
    safe_history = 'SAFE_PRACTICE_HISTORY'
    practice_tip = '先想一想现值和未来现金流的关系。'
    selection_cases = {
        'direct_card_missing': ('missing_dependency', '找不到指定的知识点。请核对名称或补充学科。', '请给我一道未收录知识点的练习题。'),
        'direct_card_ambiguous': ('ambiguous_dependency', '匹配到多个知识点。请补充学科或更具体的名称。', '请给我一道现金流折现知识点的练习题。'),
        'direct_card_conflict': ('selection_needs_confirmation', '请确认要用哪个知识点准备练习。', '请给我一道现金流折现知识点的练习题。选择第一项，也选择第二项。'),
        'direct_card_out_of_range': ('rank_out_of_range', '请提供第 1 至 15 项内的知识点序号。',
                                     '请给我一道现金流折现知识点的练习题。选择第100项。'),
    }
    selection = selection_cases.get(withdraw)
    no_card_reply = selection[1] if selection else '当前没有符合条件的练习题。' if withdraw == 'direct_card_empty' else None
    direct = bool(no_card_reply) or withdraw in ('direct_card_revoked', 'direct_card_changed')

    def tool(*args, **kwargs):
        outcome = execute_tool(*args, **kwargs)
        if args[1] == 'search_knowledge_tree' and withdraw == 'knowledge_point':
            KnowledgePoint.objects.filter(pk=point.pk).update(institution=institution)
        if args[1] == 'get_practice_questions' and withdraw == 'direct_card_revoked':
            Question.objects.filter(pk=question.pk).update(institution=institution)
        if args[1] == 'get_practice_questions' and withdraw == 'direct_card_changed':
            Question.objects.filter(pk=question.pk).update(options=['发布前修改的甲', '乙'])
        return outcome

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'user':
            tools = {tool['function']['name']: tool['function'] for tool in kwargs['tools']}
            names = list(tools)
            model_offers.extend(names)
            assert 'run_practice_tools' in names and len(names) <= 8
            assert 'output' not in tools['run_practice_tools']['parameters']['properties']
            arguments = {'find': '现金流折现', 'limit': 2}
            if direct:
                kwargs['on_text']('练习已准备好。')
            if withdraw is None:
                arguments['output'] = 'card'
            if withdraw == 'direct_card_empty':
                arguments['q_type'] = 'subjective'
            if withdraw == 'direct_card_missing':
                arguments['find'] = '未收录知识点'
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'practice', 'type': 'function', 'function': {'name': 'run_practice_tools',
                    'arguments': json.dumps(arguments)},
            }]}}]}
        assert kwargs['tool_choice'] == 'none'
        assert 'run_practice_tools' in {tool['function']['name'] for tool in kwargs['tools']}
        receipt = json.loads(messages[-1]['content'])
        if selection:
            assert receipt['error']['code'] == selection[0]
        else:
            assert receipt['question_count'] == (0 if no_card_reply else 1)
            assert receipt['steps_executed'] == ['search_knowledge_tree', 'get_practice_questions']
        assert not {'questions', 'visual'} & receipt.keys()
        if withdraw == 'question':
            Question.objects.filter(pk=question.pk).update(institution=institution)
        kwargs['on_text'](practice_tip)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': practice_tip}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    request_id = str(uuid4())
    body = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': request_id,
            'message': selection[2] if selection else '请先查现金流折现知识点，再根据第一项出一道练习题。'}
    if not direct:
        body['message'] += '再给我一个概念提示，不要透露答案。'

    def discuss_practice(status, *, conversation_id=None, tool_name='lookup_question', revoke=False):
        replies = []

        def tutor(messages, **kwargs):
            if messages[-1]['role'] == 'user':
                if tool_name == 'get_user_wrong_questions':
                    assert {'role': 'assistant', 'content': safe_history} in messages[1:-2]
                    request = json.dumps(messages, ensure_ascii=False)
                    assert old_rubric not in request and old_derivation not in request
                assert tool_name in {tool['function']['name'] for tool in kwargs['tools']}
                args = {'question_id': question.pk} if tool_name == 'lookup_question' else {'limit': 1}
                return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                    'id': 'practice-review', 'type': 'function', 'function': {'name': tool_name, 'arguments': json.dumps(args)},
                }]}}]}
            receipt = json.loads(messages[-1]['content'])
            item = receipt if tool_name == 'lookup_question' else receipt['questions'][0]
            replies.append(item)
            assert not {'answer', 'correct_answer', 'grading_points', 'rubric', '_ulr_practice_reviews'} & item.keys()
            assert item['practice_status'] == status and item['id'] == question.pk
            reply = '可以回到原成绩复盘。' if status == 'graded' else '先观察折现率与现值之间的关系。'
            if status == 'graded':
                kwargs['on_text'](reply)
            if revoke:
                Question.objects.filter(pk=question.pk).update(institution=institution)
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': reply}}]}

        question_body = {**body, 'request_id': str(uuid4()), 'conversation_id': conversation_id or body['conversation_id'],
                         'message': '查一下这道题并给个提示。' if tool_name == 'lookup_question' else '看一下这道错题。'}
        with patch('ai_engine.service.AIEngine.call_provider', side_effect=tutor), \
                patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'), \
                patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'):
            events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', question_body, format='json'))
        assert len(replies) == 1
        if revoke:
            assert events[-1]['is_error'] and '评阅或权限已变化' in events[-1]['full_content']
            assert AIUsageReservation.objects.get(request_id=question_body['request_id']).status == 'released'
            assert not any(event.get('type') == 'text_delta' for event in events)
            return
        assert events[-1].get('engine') == 'ulr', (events[-1], replies)
        cards = events[-1]['metadata']['dsh_cards']
        if status == 'graded':
            assert replies[0]['score'] == 10 and replies[0]['user_answer'] == 'B'
            assert replies[0]['text'] == 'ORIGINAL_PRACTICE_PROMPT'
            assert replies[0]['analysis'] == 'ORIGINAL_PRACTICE_ANALYSIS'
            assert replies[0]['feedback'] and replies[0]['label_source'] == 'objective_answer_key'
            assert cards[0]['payload']['cta']['link'].startswith('/tests/results/')
        elif cards and cards[0]['type'] == 'question_preview':
            assert not cards[0]['payload']['questions'][0].get('answer')
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.ulr_runtime.execute_tool', side_effect=tool) as reads, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'), \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'):
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
        if no_card_reply:
            final = events[-1]
            assert final['full_content'] == no_card_reply
            assert final['metadata']['dsh_cards'] == []
            assert async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))[-1] == final
    if withdraw == 'direct_card_out_of_range':
        failed, = [event for event in events if event.get('status') == 'failed']
        assert failed['error']['code'] == 'rank_out_of_range' and failed['steps_executed'] == []
    expected_reads = ['search_knowledge_tree'] if withdraw == 'knowledge_point' else ['search_knowledge_tree', 'get_practice_questions']
    if selection:
        expected_reads = [] if withdraw in ('direct_card_conflict', 'direct_card_out_of_range') else ['search_knowledge_tree']
    assert [call.args[1] for call in reads.call_args_list] == expected_reads, (','.join(model_offers), events)
    assert provider.call_count == (1 if direct else len(expected_reads))
    assert not any(event.get('type') == 'text_delta' for event in events)
    if no_card_reply:
        assert not PracticeSubmission.objects.exists() and not QuizExam.objects.exists()
        assert AIUsageReservation.objects.get(request_id=request_id).status == 'succeeded'
        assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1
        return
    rejected_before_card = withdraw in ('knowledge_point', 'question', 'direct_card_revoked', 'direct_card_changed')
    if rejected_before_card:
        error = '练习题已更新' if withdraw == 'direct_card_changed' else '不可访问'
        assert events[-1]['is_error'] and error in events[-1]['full_content']
        if withdraw == 'direct_card_changed':
            assert events[-1]['full_content'] == '练习题已更新，请重新准备。'
        assert not events[-1].get('metadata', {}).get('dsh_cards')
        assert AIUsageReservation.objects.get(request_id=request_id).status == 'released'
        assert not PracticeSubmission.objects.exists()
        assert not AIChatMessage.objects.filter(conversation_id=body['conversation_id'], role='assistant').exists()
    else:
        assert events[-1]['full_content'] == practice_tip
        card, = events[-1]['metadata']['dsh_cards']
        selected, = card['payload']['questions']
        assert card['tool'] == 'get_practice_questions' and selected['id'] == question.pk
        assert 'correct_answer' not in selected and 'grading_points' not in selected
        practice_id = card['payload']['practice_id']
        submit_url = '/api/quizzes/submit-exam/'
        recover_url = f'/api/quizzes/submissions/{practice_id}/'
        submission = {'submission_id': practice_id, 'answers': [{'question_id': question.pk, 'answer': 'B'}]}
        assert auth_client.get(recover_url).status_code == 404
        if withdraw is None:
            from ai_assistant.services.title_generator import sync_generate_title
            from quizzes.models import UserQuestionStatus
            UserQuestionStatus.objects.create(user=user, question=question, wrong_count=1)
            discuss_practice('unsubmitted')
            earlier = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4(), title='旧错题对话')
            history = {'user': user, 'bot': bot, 'conversation_id': earlier.conversation_id}
            AIChatMessage.objects.create(**history, role='user', content='查原题。')
            original = AIChatMessage.objects.create(**history, role='assistant', content=old_rubric,
                metadata={'engine': 'dsh', 'dsh_cards': [{'type': 'question_preview', 'tool': 'lookup_question',
                    'payload': {'questions': [{'id': question.pk, 'answer': 'B'}]}}]})
            for _ in range(9):
                AIChatMessage.objects.create(**history, role='user', content='接着回顾。')
                AIChatMessage.objects.create(**history, role='assistant', content='上一段讨论。', metadata={'engine': 'dsh'})
            AIChatMessage.objects.create(**history, role='user', content='继续改写解析。')
            AIChatMessage.objects.create(**history, role='assistant', content=old_derivation, metadata={'engine': 'dsh'})
            AIChatMessage.objects.create(**history, role='user', content='下一段学习。')
            AIChatMessage.objects.create(**history, role='assistant', content=safe_history,
                metadata={'engine': 'ulr', 'ulr_context_sources': {'question_answers': []}})
            discuss_practice('unsubmitted', conversation_id=str(earlier.conversation_id), tool_name='get_user_wrong_questions')
            assert AIChatMessage.objects.get(pk=original.pk).content == old_rubric
            with patch('ai_assistant.services.ulr_structured.run_collector') as title_model:
                assert sync_generate_title(str(earlier.conversation_id), user.pk, bot.pk,
                                           expected_title=earlier.title, ulr=True) is None
                title_model.assert_not_called()
            # Existing ULR cards stored the shared point once for the entire card.
            original_card = PracticeSubmission.objects.get(session_id=practice_id)
            old_binding = original_card.response['ulr_practice']
            old_binding['point_id'], = old_binding.pop('question_points')
            original_card.save(update_fields=['response'])
        with patch('quizzes.views_exam.dispatch_exam_grading') as dispatch:
            if withdraw == 'card_scope':
                KnowledgePoint.objects.filter(pk=point.pk).update(institution=institution)
            elif withdraw == 'card_deleted':
                removed = auth_client.post('/api/ai/delete-conversation/', {'conversation_id': body['conversation_id']}, format='json')
                assert removed.status_code == 200
            elif withdraw == 'card_changed':
                Question.objects.filter(pk=question.pk).update(text='教研修订后的题干')
            if withdraw in ('card_scope', 'card_deleted', 'card_changed'):
                assert auth_client.post(submit_url, submission, format='json').status_code in (400, 403)
                assert not QuizExam.objects.exists()
                dispatch.assert_not_called()
            else:
                changed = {**submission, 'answers': [{'question_id': unrelated.pk, 'answer': 'A'}]}
                assert auth_client.post(submit_url, changed, format='json').status_code == 400
                submitted = auth_client.post(submit_url, submission, format='json')
                assert submitted.status_code == 202
                assert auth_client.post(submit_url, submission, format='json').data == submitted.data
                dispatch.assert_called_once()
        if withdraw in (None, 'queued_changed'):
            exam_id = submitted.data['exam_id']
            exam_url = f'/api/quizzes/exams/{exam_id}/'
            assert auth_client.get(exam_url).data['results'][0]['correct_answer'] == ''
            if withdraw == 'queued_changed':
                Question.objects.filter(pk=question.pk).update(correct_answer='A')
            else:
                discuss_practice('awaiting_review')
                Question.objects.filter(pk=question.pk).update(ai_answer='REVISED_PRACTICE_ANALYSIS')
            with patch('ai_engine.service.AIEngine.call_provider') as grading_model, \
                    patch('quizzes.ai_workflow._queue_experience_verification'):
                run_exam_grading(*dispatch.call_args.args)
                grading_model.assert_not_called()
            result = auth_client.get(exam_url).data
            assert (result['status'], result['total_score']) == (('failed', 0) if withdraw else ('completed', 10))
            if not withdraw:
                saved_result = QuizExam.objects.get(pk=exam_id).results.get()
                assert saved_result.analysis == 'ORIGINAL_PRACTICE_ANALYSIS'
                assert result['results'][0]['analysis'] == 'ORIGINAL_PRACTICE_ANALYSIS'
                QuizExam.objects.get(pk=exam_id).results.update(analysis='REVISED_PRACTICE_ANALYSIS')
                Question.objects.filter(pk=question.pk).update(text='REVISED_PRACTICE_PROMPT', correct_answer='A')
                discuss_practice('graded')
                discuss_practice('graded', revoke=True)
                saved = AIChatMessage.objects.get(user=user, conversation_id=body['conversation_id'],
                    role='assistant', content='可以回到原成绩复盘。')
                assert saved.metadata['ulr_context_sources']['practice_reviews'] == [[question.pk, saved_result.pk]]
                assert auth_client.get(exam_url).data['results'][0]['analysis'] == 'ORIGINAL_PRACTICE_ANALYSIS'

                def continue_without_review(messages, **kwargs):
                    assert saved.content not in json.dumps(messages, ensure_ascii=False)
                    assert {'role': 'assistant', 'content': practice_tip} in messages[1:-2]
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '继续看当前可用内容。'}}]}

                with patch('ai_engine.service.AIEngine.call_provider', side_effect=continue_without_review), \
                        patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
                    followup = {**body, 'request_id': str(uuid4()), 'message': '请接着讲解。'}
                    continued = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', followup, format='json'))
                assert continued[-1]['full_content'] == '继续看当前可用内容。'
                with patch('quizzes.views_exam.dispatch_exam_grading') as replay_dispatch:
                    assert auth_client.post(submit_url, submission, format='json').data == submitted.data
                    changed = {**submission, 'answers': [{'question_id': question.pk, 'answer': 'A'}]}
                    assert auth_client.post(submit_url, changed, format='json').status_code == 409
                    new_submission = {**submission, 'submission_id': str(uuid4())}
                    assert auth_client.post(submit_url, new_submission, format='json').status_code == 400
                    other = type(user).objects.create_user(username='practice-replay-other')
                    CourseStudentStatus.objects.create(user=other, is_course_student=True)
                    other_client = APIClient()
                    other_client.force_authenticate(other)
                    foreign = other_client.post(submit_url, submission, format='json')
                    assert foreign.status_code == 409 and 'exam_id' not in foreign.data
                    replay_dispatch.assert_not_called()
                Question.objects.filter(pk=question.pk).update(institution=None)
                deleted = auth_client.post('/api/ai/delete-conversation/', {'conversation_id': body['conversation_id']}, format='json')
                assert deleted.status_code == 200
                assert auth_client.post(submit_url, submission, format='json').data == submitted.data
                Question.objects.filter(pk=question.pk).delete()
                with patch('quizzes.views_exam.dispatch_exam_grading') as replay_dispatch:
                    assert auth_client.post(submit_url, submission, format='json').data == submitted.data
                    assert auth_client.get(exam_url).data['total_score'] == 10
                    replay_dispatch.assert_not_called()
            assert auth_client.get(recover_url).data == {
                'exam_id': exam_id, 'answers': [{'position': 1, 'answer': 'B'}], 'assistance': 'unknown', 'continuation': None,
            }
            assert QuizExam.objects.count() == 1
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == int(not rejected_before_card) + (5 if withdraw is None else 0)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('mode', ['select', 'direct', 'direct_forged_source', 'unavailable', 'omitted', 'inline_invalid_version',
                                 'inline_duplicate_version', 'inline_stale_duplicate_rank', 'direct_future_duplicate_find',
                                 'inline_decimal', 'inline_compact', 'inline_mixed', 'inline_missing_rank',
                                 'inline_excluded_rank', 'inline_repair', 'inline_repair_drift',
                                 'inline_duplicate_rank', 'inline_duplicate_operation', 'direct_duplicate_find',
                                 'text_open', 'text_complete', 'text_invoke', 'group_only'])
def test_ulr_recovers_a_course_program_missing_from_the_initial_tools(auth_client, user, settings, mode):
    from ai_assistant.services.dsh_service import execute_tool

    scripts = Path(settings.BASE_DIR).parent / 'scripts'
    sample = json.loads((scripts / 'fixtures/ulr_course_review.json').read_text())
    fixture = sample['case']['fixture']
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    course = Course.objects.create(is_published=True, title=fixture['course_title'])
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed')
    TranscriptSegment.objects.create(transcript=transcript, text=fixture['transcript'],
                                     start_time=fixture['start_time'], end_time=fixture['end_time'], index=0)
    program = {'v': TOOL_PROGRAM_VERSION, 'find': '折现率', 'rank': 1}
    catalogs = []
    rank_repairs = ('inline_repair', 'inline_repair_drift', 'inline_duplicate_rank')

    def model(messages, **kwargs):
        tools = {tool['function']['name']: tool['function'] for tool in kwargs['tools'] or ()}
        reply_only = kwargs['tool_choice'] == 'none'
        catalogs.append(set() if reply_only else set(tools))
        if messages[-1]['role'] == 'user':
            assert 'find_learning_tools' in tools and 'run_course_tools' not in tools and 'search_asr' not in tools
            if mode in ('text_open', 'text_complete', 'text_invoke'):
                text = ('<invoke name="run_course_tools">'
                        '<parameter name="find">折现率</parameter></invoke>')
                if mode != 'text_invoke':
                    text = '<function_calls>' + text
                if mode == 'text_complete':
                    text += '</function_calls>'
                return {'choices': [{'finish_reason': 'stop', 'message': {'content': text}}]}
            if mode == 'group_only':
                name, args = 'find_learning_tools', {'group': 'resources'}
            elif mode.startswith('inline_'):
                name = 'find_learning_tools'
                instruction = ({**program, 'rank': '1'} if mode in ('inline_decimal', 'inline_mixed') else
                               {**program, 'v': 0})
                if mode in ('inline_compact', 'inline_missing_rank'):
                    instruction = {'find': '折现率'}
                elif mode == 'inline_excluded_rank':
                    instruction = program
                elif mode in rank_repairs:
                    instruction = {**program, 'rank': 'first'}
                elif mode == 'inline_duplicate_operation':
                    instruction = program
                args = {'program': 'run_course_tools', 'instruction': instruction}
            elif mode in ('select', 'omitted'):
                assert tools['find_learning_tools']['parameters']['properties']['program']['enum'] == ['run_course_tools']
                name, args = 'find_learning_tools', {'program': 'run_course_tools'}
            else:
                name, args = 'run_practice_tools' if mode == 'unavailable' else 'run_course_tools', {'find': '折现率'}
                if mode == 'direct_forged_source':
                    args['course_id'] = course.pk
                elif mode in ('direct_duplicate_find', 'direct_future_duplicate_find'):
                    args = {**program, 'v': TOOL_PROGRAM_VERSION + int(mode == 'direct_future_duplicate_find')}
        else:
            receipt = json.loads(messages[-1]['content'])
            if mode == 'group_only':
                assert receipt['group'] == 'resources'
                return {'choices': [{'finish_reason': 'stop', 'message': {'content': '已切换到课程工具组。'}}]}
            if mode in ('text_complete', 'text_invoke'):
                assert messages[-2]['content'] is None
            if mode == 'unavailable':
                assert receipt['error']['code'] == 'unknown_tool' and not receipt['error']['repairable']
                return {'choices': [{'finish_reason': 'stop', 'message': {'content': '当前工具不适用于这次请求。'}}]}
            if reply_only:
                if mode == 'direct_forged_source':
                    assert receipt['field'] == '$.course_id' and not receipt['steps_executed']
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '没有执行查询。'}}]}
                if mode == 'inline_excluded_rank':
                    assert receipt['error']['code'] == 'selection_needs_confirmation'
                    assert not receipt['error']['repairable'] and not receipt['steps_executed']
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '请确认想查哪门课。'}}]}
                if mode == 'inline_missing_rank':
                    assert receipt['error']['code'] == 'missing_dependency'
                    assert receipt['steps_executed'] == ['search_courses']
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '没有查到第二门课。'}}]}
                if mode == 'inline_repair_drift':
                    assert receipt['error']['code'] == 'repair_scope_mismatch'
                    assert receipt['field'] == '$.find' and not receipt['steps_executed']
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '没有执行查询。'}}]}
                if mode == 'inline_duplicate_operation':
                    assert receipt['error']['code'] == 'duplicate_argument' and not receipt['error']['repairable']
                    assert receipt['error']['field'] == 'program' and not receipt['steps_executed']
                    return {'choices': [{'finish_reason': 'stop', 'message': {'content': '请确认操作。'}}]}
                assert receipt['segments'][0]['course_id'] == course.pk
                return {'choices': [{'finish_reason': 'stop', 'message': {'content': '找到了原课程讲稿。'}}]}
            assert set(tools) == {'run_course_tools'}
            if mode in rank_repairs:
                code = 'duplicate_argument' if mode == 'inline_duplicate_rank' else 'invalid_arguments'
                assert receipt['error']['code'] == code and receipt['error']['repairable']
                assert receipt['repair_field'] == 'rank'
                assert set(tools['run_course_tools']['parameters']['properties']) == {'rank'}
                assert tools['run_course_tools']['parameters']['required'] == ['rank']
            elif mode == 'direct_duplicate_find':
                assert receipt['error']['code'] == 'duplicate_argument' and receipt['error']['repairable']
                assert receipt['repair_field'] == 'find'
                assert set(tools['run_course_tools']['parameters']['properties']) == {'find'}
            else:
                assert receipt['program'] == 'run_course_tools'
            assert receipt['steps_executed'] == []
            if mode == 'omitted':
                kwargs['on_text']('声称查完，实际没有执行。')
                return {'choices': [{'finish_reason': 'stop', 'message': {'content': '声称查完，实际没有执行。'}}]}
            name, args = 'run_course_tools', program
            if mode in rank_repairs:
                args = {'rank': 1, **({'find': '不同课程'} if mode.endswith('_drift') else {})}
        raw = json.dumps(args)
        if mode in ('inline_duplicate_rank', 'inline_stale_duplicate_rank') and len(catalogs) == 1:
            raw = raw.replace('"rank":', '"rank":2,"rank":', 1)
        elif mode == 'inline_duplicate_operation' and len(catalogs) == 1:
            raw = raw.replace('"program":', '"program":"run_practice_tools","program":', 1)
        elif mode in ('direct_duplicate_find', 'direct_future_duplicate_find') and len(catalogs) == 1:
            raw = raw.replace('"find":', '"find":"不同课程","find":', 1)
        elif mode == 'inline_duplicate_version':
            raw = raw.replace('"v":', f'"rank":2,"rank":1,"v":{TOOL_PROGRAM_VERSION},"v":', 1)
        calls = [{
            'id': 'catalog-' + str(len(catalogs)), 'type': 'function',
            'function': {'name': name, 'arguments': raw},
        }]
        if mode == 'inline_mixed':
            calls.insert(0, {'id': 'resources', 'type': 'function',
                            'function': {'name': 'find_learning_tools', 'arguments': '{"group":"resources"}'}})
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': calls}}]}

    captured = []

    async def consume(response):
        async for frame in response.streaming_content:
            if frame.startswith(b'data: '):
                captured.append({'elapsed_ms': round((monotonic() - started) * 1000), 'event': json.loads(frame[6:])})
        return [sample['event'] for sample in captured]

    request = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
               'message': sample['case']['prompt']}
    if mode == 'inline_missing_rank':
        request['message'] = request['message'].replace('第一门', '第２门')
    if mode == 'inline_excluded_rank':
        request['message'] = '请讲一下折现率的公式推导。不要第１门相关课程。'
    started = monotonic()
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model), \
            patch('ai_assistant.services.ulr_runtime.execute_tool', wraps=execute_tool) as reads, \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'), \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', request, format='json'))
    if mode in ('omitted', 'inline_invalid_version', 'inline_duplicate_version', 'inline_stale_duplicate_rank',
                'direct_future_duplicate_find', 'inline_mixed', 'text_open'):
        assert len(catalogs) == (2 if mode == 'omitted' else 1) and events[-1]['is_error']
        error = {'omitted': '组合指令未提交', 'inline_mixed': '请单独提交',
                 'text_open': '未完整返回'}.get(mode, '版本不符')
        assert error in events[-1]['full_content']
        assert not any(event.get('type') == 'text_delta' for event in events)
        assert AIUsageReservation.objects.get(request_id=request['request_id']).status == 'released'
        assert not AIChatMessage.objects.filter(conversation_id=request['conversation_id'], role='assistant').exists()
        assert not WeeklyAIUsage.objects.filter(user=user, ai_calls__gt=0).exists()
        if mode == 'inline_mixed':
            assert not any(event.get('call_id') for event in events)
        reads.assert_not_called()
        return
    assert events[-1].get('engine') == 'ulr', events[-1]
    if mode == 'group_only':
        reads.assert_not_called()
        assert len(catalogs) == 2 and not events[-1]['metadata'].get('dsh_cards')
        tools = run_path(str(scripts / 'ulr_review_pairs.py'))
        record = tools['capture_turn']({**sample, 'runtime': 'ulr', 'request_id': request['request_id'],
                                      'metrics': {'model_requests': len(catalogs)}}, captured)
        trace = {'operations': [{'kind': 'model', 'submitted_tools': ['find_learning_tools']},
                                {'kind': 'model', 'submitted_tools': []}]}
        assert tools['tool_quality'](record, trace) == {'first_pass': False, 'repair_attempted': False, 'repaired': False}
        assert record['tool_outcomes'][0]['steps_executed'] == []
        return
    if mode in ('unavailable', 'direct_forged_source'):
        assert len(catalogs) == 2 and not catalogs[-1]
        reads.assert_not_called()
        assert not events[-1]['metadata'].get('dsh_cards')
    elif mode == 'inline_excluded_rank':
        assert len(catalogs) == 2 and not catalogs[-1]
        reads.assert_not_called()
        assert not events[-1]['metadata'].get('dsh_cards')
        assert events[-1]['full_content'] == '请确认想查哪门课。'
    elif mode == 'inline_missing_rank':
        assert len(catalogs) == 2 and not catalogs[-1]
        assert [call.args[1] for call in reads.call_args_list] == ['search_courses']
        assert not events[-1]['metadata'].get('dsh_cards')
        failed, = [event for event in events if event.get('status') == 'failed']
        assert failed['error']['code'] == 'missing_dependency' and failed['steps_executed'] == ['search_courses']
        recorder = run_path(str(scripts / 'ulr_review_pairs.py'))
        record = recorder['capture_turn']({**sample, 'runtime': 'ulr', 'request_id': request['request_id'],
                                          'metrics': {'model_requests': len(catalogs)}}, captured)
        outcome, = record['tool_outcomes']
        assert outcome['error_code'] == 'missing_dependency' and outcome['steps_executed'] == ['search_courses']
    elif mode in ('inline_repair_drift', 'inline_duplicate_operation'):
        assert len(catalogs) == (3 if mode == 'inline_repair_drift' else 2) and not catalogs[-1]
        reads.assert_not_called()
        assert not events[-1]['metadata'].get('dsh_cards')
    else:
        first_pass = ('direct', 'inline_compact', 'inline_decimal', 'text_complete', 'text_invoke')
        assert len(catalogs) == (2 if mode in first_pass else 3) and not catalogs[-1]
        if mode == 'direct':
            outcomes = [event for event in events if event.get('status') in ('failed', 'succeeded')]
            assert [(event['name'], event['status']) for event in outcomes] == [('run_course_tools', 'succeeded')]
        if mode in ('inline_compact', 'inline_repair', 'inline_duplicate_rank'):
            tools = run_path(str(scripts / 'ulr_review_pairs.py'))
            record = tools['capture_turn']({**sample, 'runtime': 'ulr', 'request_id': request['request_id'],
                                          'metrics': {'model_requests': len(catalogs)}}, captured)
            repairing = mode in rank_repairs
            submissions = [['find_learning_tools'], *([['run_course_tools']] if repairing else []), []]
            trace = {'operations': [{'kind': 'model', 'submitted_tools': names} for names in submissions]}
            assert tools['tool_quality'](record, trace) == {
                'first_pass': not repairing, 'repair_attempted': repairing, 'repaired': repairing}
        if mode in rank_repairs:
            failed, recovered = [event for event in events if event.get('status') in ('failed', 'succeeded')]
            assert recovered['name'] == 'run_course_tools' and recovered['retry_of'] == failed['call_id']
            assert failed['name'] == 'find_learning_tools'
            expected = 'duplicate_argument' if mode == 'inline_duplicate_rank' else 'invalid_arguments'
            assert failed['error']['code'] == expected and failed['steps_executed'] == []
            assert record['tool_outcomes'][0]['error_code'] == expected
            assert record['completed'] and record['review']['sources'] == events[-1]['metadata']['dsh_cards']
            assert record['metrics']['tool_failures'] == 1
            assert record['metrics']['first_visible_ms'] == record['metrics']['completion_ms']
            assert record['tool_outcomes'][-1]['retry_of'] == failed['call_id']
        assert [call.args[1] for call in reads.call_args_list] == ['search_courses', 'search_asr']
        card, = events[-1]['metadata']['dsh_cards']
        assert card['payload']['items'][0]['action_link'] == f'/course/{course.pk}?t=60'


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('mode', ['recover', 'exhaust', 'withdraw', 'markup_recover', 'card_only', 'card_with_explanation'])
def test_ulr_recovers_course_program_reply_without_repeating_queries(auth_client, user, settings, tmp_path, mode):
    from ai_assistant.services.dsh_service import execute_tool

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_XIAOYU_ENABLED = False
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    course = Course.objects.create(is_published=True, title='合成折现率课程')
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed')
    TranscriptSegment.objects.create(transcript=transcript, text='折现率课程回执', start_time=60, end_time=70, index=0)
    receipts = []
    initial_prefill = []

    def model(messages, **kwargs):
        outcomes = [row for row in messages if row['role'] == 'tool']
        if not outcomes:
            initial_prefill.extend(messages)
            tools = {tool['function']['name']: tool['function'] for tool in kwargs['tools']}
            assert 'run_course_tools' in tools
            assert 'program' not in tools['find_learning_tools']['parameters']['properties']
            assert 'output' not in tools['run_course_tools']['parameters']['properties']
            arguments = {'find': '折现率'}
            if mode == 'card_with_explanation':
                arguments['output'] = 'card'
            if mode == 'card_only':
                kwargs['on_text']('正在查阅讲稿。')
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'lookup', 'type': 'function',
                'function': {'name': 'run_course_tools', 'arguments': json.dumps(arguments)},
            }]}}]}
        assert kwargs['tool_choice'] == 'none'
        assert 'run_course_tools' in {tool['function']['name'] for tool in kwargs['tools']}
        assert turn_prefill(messages) == initial_prefill
        outcome, = outcomes
        if messages[-1]['role'] == 'user':
            assert '上次讲解未完整返回' in messages[-1]['content']
            assert messages[-2] == outcome
        receipts.append(json.loads(outcome['content']))
        assert receipts[-1]['segments'][0]['course_id'] == course.pk
        if mode == 'withdraw':
            Course.objects.filter(pk=course.pk).update(is_published=False)
        done = mode == 'card_with_explanation' or mode in ('recover', 'markup_recover') and len(receipts) == 2
        content = '这里是完整讲解。' if done else '尚未完成的答复片段。'
        if mode == 'markup_recover' and not done:
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': content + '<function_cal'}}]}
        kwargs['on_text'](content)
        return {'choices': [{'finish_reason': 'stop' if done else 'length', 'message': {'content': content}}]}

    body = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
            'message': '请查折现率课程，并在第一门课中查找讲稿。'}
    if mode == 'card_only':
        body['message'] += '只要时间点。'
    elif mode == 'card_with_explanation':
        body['message'] += '也请解释折现率。'

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask():
        return async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.ulr_runtime.execute_tool', wraps=execute_tool) as reads:
        events = ask()
        final = events[-1]
        completed = mode in ('recover', 'markup_recover', 'card_only', 'card_with_explanation')
        if completed:
            assert final['full_content'] == ('已找到所选课程的讲稿片段。' if mode == 'card_only' else '这里是完整讲解。')
            card, = final['metadata']['dsh_cards']
            assert card['tool'] == 'search_asr'
            assert card['payload']['items'][0]['action_link'] == f'/course/{course.pk}?t=60'
            assert ask()[-1] == final
        else:
            assert final['is_error']
            if mode == 'withdraw':
                assert final['full_content'] == '引用课程已不可访问，请重新提问。'
        assert provider.call_count == {'card_only': 1, 'card_with_explanation': 2, 'withdraw': 2}.get(mode, 3)
        assert [call.args[1] for call in reads.call_args_list] == ['search_courses', 'search_asr']
    assert all(receipt == receipts[0] for receipt in receipts)
    assert not any(event.get('type') == 'text_delta' for event in events)
    assert AIChatMessage.objects.filter(conversation_id=body['conversation_id'], role='assistant').count() == int(completed)
    assert AIUsageReservation.objects.get(request_id=body['request_id']).status == ('succeeded' if completed else 'released')
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == int(completed)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('withdraw_stage', ['program_dependency', 'program_result', 'program_empty_result', 'program_revision',
                                           'direct_result', 'course_context', 'anchored', 'anchored_revision',
                                           'anchored_legacy', 'anchored_legacy_revision', 'anchored_card',
                                           'anchored_card_empty', 'anchored_card_revision', 'anchored_card_local',
                                           'anchored_card_local_empty', 'anchored_card_local_revision'])
def test_ulr_checks_course_scope_before_model_use_and_publication(auth_client, user, settings, tmp_path,
                                                            withdraw_stage):
    from ai_assistant.services.dsh_service import execute_tool

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_XIAOYU_ENABLED = False
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    course = Course.objects.create(is_published=True, title='合成折现率课程')
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed')
    marker = '折现率 REVOKED_COURSE_SOURCE_MUST_NOT_APPEAR'
    anchored = withdraw_stage.startswith('anchored')
    direct_card = withdraw_stage.startswith('anchored_card')
    local_card = withdraw_stage.startswith('anchored_card_local')
    if direct_card and withdraw_stage.endswith('_empty'):
        TranscriptSegment.objects.create(transcript=transcript, text='年金复习', start_time=60, end_time=70, index=0)
    elif withdraw_stage != 'program_empty_result':
        TranscriptSegment.objects.create(transcript=transcript, text=marker, start_time=60, end_time=70, index=0)
    if anchored:
        other = Course.objects.create(is_published=True, title=course.title)
        other_text = VideoTranscript.objects.create(course=other, asr_status='completed')
        TranscriptSegment.objects.create(transcript=other_text, text='折现率 OTHER_COURSE', start_time=60, end_time=70, index=0)
    reads, forwarded = [], []

    def tool(user, name, *args, **kwargs):
        result = execute_tool(user, name, *args, **kwargs)
        reads.append(name)
        if anchored:
            assert name == 'search_asr' and args[0]['course_id'] == course.pk
            if withdraw_stage.endswith('_revision'):
                VideoTranscript.objects.filter(pk=transcript.pk).update(revision=1)
        if (withdraw_stage, name) in {('program_dependency', 'search_courses'), ('program_result', 'search_asr'),
                                     ('program_empty_result', 'search_asr')}:
            Course.objects.filter(pk=course.pk).update(is_published=False)
        if withdraw_stage == 'program_revision' and name == 'search_asr':
            VideoTranscript.objects.filter(pk=transcript.pk).update(revision=1)
        return result

    def model(messages, **kwargs):
        latest = messages[-1]['content']
        tools = {tool['function']['name']: tool['function'] for tool in kwargs['tools'] or []}
        names = tools.keys()
        if anchored and messages[-1]['role'] == 'tool':
            receipt = json.loads(latest)
            if 'legacy' not in withdraw_stage:
                assert kwargs['tool_choice'] == 'none' and receipt['steps_executed'] == ['search_asr']
            assert [row['course_id'] for row in receipt['segments']] == [course.pk] and 'OTHER_COURSE' not in latest
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '折现率用于把未来现金流换算成现值。'}}]}
        if withdraw_stage == 'course_context':
            assert marker in turn_context(messages)['course']
            assert marker not in messages[0]['content']
            forwarded.append(marker)
            Course.objects.filter(pk=course.pk).update(is_published=False)
        if marker in latest:
            forwarded.append(marker)
            Course.objects.filter(pk=course.pk).update(is_published=False)
            kwargs['on_text'](marker)
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': marker}}]}
        wanted = 'run_course_tools' if withdraw_stage.startswith('program_') else 'search_asr'
        if anchored:
            instruction = {'query': '折现率'}
            if direct_card:
                kwargs['on_text']('正在定位讲稿。')
            elif withdraw_stage == 'anchored':
                instruction['output'] = 'card'
            if 'legacy' in withdraw_stage:
                assert '仅查找当前课程讲稿' in tools['search_asr']['description']
                name, arguments = 'search_asr', instruction
            elif CURRENT_COURSE_NAME in names:
                assert 'output' not in tools[CURRENT_COURSE_NAME]['parameters']['properties']
                name, arguments = CURRENT_COURSE_NAME, instruction
            else:
                name = 'find_learning_tools'
                assert CURRENT_COURSE_NAME in tools[name]['parameters']['properties']['program']['enum']
                arguments = {'program': CURRENT_COURSE_NAME, 'instruction': instruction}
        elif wanted not in names:
            name, arguments = 'find_learning_tools', {'group': 'resources'}
        elif wanted == 'run_course_tools':
            from ai_assistant.services.ulr_tool_program import VERSION
            name, arguments = wanted, {'v': VERSION, 'find': '折现率', 'rank': 1}
        else:
            name, arguments = wanted, {'query': '折现率', 'course_id': course.pk}
        assert name in names
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    async def consume(response):
        assert response.status_code == 200
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    body = {'bot_id': bot.pk, 'conversation_id': str(uuid4()), 'request_id': str(uuid4()),
            'message': '请查折现率课程，再在匹配的第一门课里查折现率讲稿。'}
    if withdraw_stage == 'course_context' or anchored:
        body['course_context'] = {'course_id': course.pk, 'video_seconds': 65}
    if anchored:
        body['message'] = ('当前课程在哪一段讲折现率？只要时间点。' if direct_card else
                           '请定位当前课程的折现率并解释相关讲稿。')
    if withdraw_stage == 'anchored_card':
        body['message'] = '请问折现率是在哪一段？只返回时间点。'
    if local_card:
        body['message'] = '请定位当前课程的「折现率」讲稿。只要时间点。'
    if withdraw_stage == 'anchored_card_local':
        AIChatMessage.objects.create(user=user, bot=bot, conversation_id=body['conversation_id'], role='assistant',
            content='之前查看了另一门课程。', metadata={'engine': 'ulr', 'ulr_context_sources': {
                'courses': [other.pk], 'transcripts': [[other.pk, other_text.pk, other_text.revision]],
                'question_answers': []}})
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.ulr_runtime.execute_tool', side_effect=tool):
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
        if direct_card and not withdraw_stage.endswith('_revision'):
            assert async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))[-1] == events[-1]
    if anchored and not withdraw_stage.endswith('_revision'):
        assert reads == ['search_asr'] and provider.call_count == (0 if local_card else 1 if direct_card else 2)
        if withdraw_stage.endswith('_empty'):
            assert events[-1]['full_content'] == '当前课程的讲稿没有找到相关片段。'
            assert events[-1]['metadata']['dsh_cards'] == []
        else:
            card, = events[-1]['metadata']['dsh_cards']
            assert card['tool'] == 'search_asr' and card['payload']['items'][0]['action_link'] == f'/course/{course.pk}?t=60'
            if direct_card:
                assert events[-1]['full_content'] == '已找到当前课程的讲稿片段。'
            else:
                assert events[-1]['full_content'] == '折现率用于把未来现金流换算成现值。'
        metadata = AIChatMessage.objects.get(pk=events[-1]['message_id']).metadata
        assert metadata['ulr_context_sources']['transcripts'] == [[course.pk, transcript.pk, transcript.revision]]
        assert metadata['ulr_context_sources']['courses'] == [course.pk]
        return
    assert reads == {'program_dependency': ['search_courses'], 'program_result': ['search_courses', 'search_asr'],
                     'program_empty_result': ['search_courses', 'search_asr'],
                     'program_revision': ['search_courses', 'search_asr'], 'direct_result': ['search_asr'],
                     'course_context': [], 'anchored_revision': ['search_asr'],
                     'anchored_legacy_revision': ['search_asr'], 'anchored_card_revision': ['search_asr'],
                     'anchored_card_local_revision': ['search_asr']}[withdraw_stage]
    assert forwarded == ([] if withdraw_stage.startswith('program_') or anchored else [marker])
    if withdraw_stage.endswith('_revision'):
        assert provider.call_count == (0 if local_card else 1) and '讲稿已更新' in events[-1]['full_content']
    elif withdraw_stage.startswith('program_'):
        assert provider.call_count == 1
        assert '引用课程已不可访问' in events[-1]['full_content']
    after_model = [event for event in events if event.get('type') != 'user_message']
    assert events[-1]['is_error'] and marker not in json.dumps(after_model, ensure_ascii=False)
    assert not AIChatMessage.objects.filter(user=user, role='assistant').exists()
    assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0


def test_ulr_stage_review_keeps_wrong_notation_out_of_efficiency(settings, tmp_path):
    scripts = Path(settings.BASE_DIR).parent / 'scripts'
    tools = run_path(str(scripts / 'ulr_review_pairs.py'))
    sample = tools['read'](scripts / 'fixtures/ulr_reasoning_review.json')
    records = [
        {**sample, 'runtime': runtime, 'trial': 1, 'revision': revision, 'model': 'mock',
         'evidence': 'protocol_smoke', 'completed': True, 'metrics': {'completion_ms': elapsed},
         'review': {'answer': answer, 'sources': [], 'result': {}}}
        for runtime, revision, elapsed, answer in (
            ('ulr_previous', 'before', 2000, 'P(X>2Y)=1/4，条件概率为 1/6。'),
            ('ulr', 'after', 1000, 'Y=1/4，条件概率为 1/6。'))]
    output = tmp_path / 'review'
    tools['prepare'](records, output, 'ulr_previous')
    packet = tools['read'](output / 'review.json')
    pair, = packet['pairs']
    for label, checks in pair['scores'].items():
        checks.update(dict.fromkeys(checks, True))
        checks['notation'] = not pair['responses'][label]['answer'].startswith('Y=')
    report = tools['report'](tools['read'](output / 'private-key.json'), packet)
    result = report['scenarios'][sample['case']['scenario']]
    assert result['quality_issues'][0]['regressed_criteria'] == ['notation']
    assert result['quality_passed_efficiency']['pair_count'] == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('task, message, route', [
    ('完整推导条件概率并核对错误答案', '继续学习', 'learning'),
    ('拍摄物体的运动轨迹，计算加速度', '继续学习', 'learning'),
    ('制作可交互的运动轨迹演示', '继续学习', 'prototype'),
    ('窗边实拍', '我写 f′(0)=0，所以 0 是极值点。请只核对这一步。', 'learning'),
    ('窗边实拍', '请完整推导牛顿第二定律下物块的加速度，不另出题。', 'learning'),
    ('静摩擦', '请完整讲解我的错题。', 'prototype'),
    ('静摩擦', '请完整讲解静摩擦，再出一道练习题。', 'prototype'),
])
def test_ulr_stage_reasoning(auth_client, user, settings, task, message, route):
    from ai_assistant.services.decision.teaching_reply import REASONING_CHECK

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = True
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 10})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='实验')
    ProjectLearning.objects.create(project=project, status='active', planning_enabled=True,
        plan={'goal': '分析数据', 'weekly_minutes': 60, 'stages': [
            {'id': 'a', 'title': '分析', 'task': task, 'outcome': '会独立分析'}]},
        current_stage='a', next_action=task)
    cid = uuid4()
    Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=cid)

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')][-1]

    with patch('ai_engine.service.AIEngine.call_provider', return_value={
        'choices': [{'finish_reason': 'stop', 'message': {'content': '先核对已知条件。'}}]
    }) as provider:
        result = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', {
            'bot_id': bot.pk, 'conversation_id': str(cid), 'request_id': str(uuid4()), 'message': message,
        }, format='json'))
    assert result['full_content'] == '先核对已知条件。'
    if route == 'learning':
        request = provider.call_args
        instructions = ''.join(turn_context(request.args[0])['instructions'])
        assert REASONING_CHECK in request.args[0][0]['content']
        assert REASONING_CHECK not in instructions and '【项目目标学习】' not in instructions
        if '完整推导' in message:
            assert request.kwargs['max_tokens'] == 12288
        assert {t['function']['name'] for t in request.kwargs['tools']} == {'read_learning_source', 'find_learning_tools'}
    assert provider.call_args.kwargs['operation'] == 'assistant.chat.planner.' + route
    assert provider.call_args.kwargs.get('reasoning_effort') is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('revoke', [False, True])
def test_ulr_guided_history_budget_and_explicit_expansion(auth_client, user, settings, revoke):
    from ai_engine.config import chat_tokens
    from ai_assistant.services.runtime.ulr_continuation import continuation_intent

    for text in ('继续学习？', '我们接着上次的进度学吧', '按计划带我做下一步', 'Pick up where we left off.'):
        assert continuation_intent(text) == 'resume'
    assert continuation_intent('刚才讲到哪里了？') == 'recent'
    for text in ('先不继续学习', '继续，但改成每周三次', '继续对比第一次和最后一次的记录'):
        assert not continuation_intent(text)

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_SDTM_TASK_MEMORY_MODE = 'active'
    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    settings.UNIMIND_LEARNING_EXPERIMENTS_ENABLED = not revoke
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 30})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='摄影')
    state = ProjectLearning.objects.create(project=project, status='active', planning_enabled=True,
        plan={'goal': '掌握构图', 'weekly_minutes': 84, 'stages': [
            {'id': 'light', 'title': '侧光', 'task': '窗边实拍', 'outcome': '判断明暗'}]},
        current_stage='light', next_action='窗边实拍')
    cid = uuid4()
    Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=cid)
    requests = {0: '只用手机，不联网。', 20: '贯穿项目的规则是左上角留白。', 40: '时间改成每周84分钟。'}
    rows = []
    for i in range(140):
        for role, text in [('user', requests.get(i, f'拍摄记录{i}。' + '说明' * 35)),
                           ('assistant', '原例中的旧镜头' if i == 20 else '拍摄建议' * 80)]:
            rows.append(AIChatMessage(user=user, bot=bot, conversation_id=cid, role=role, content=text))
    AIChatMessage.objects.bulk_create(rows)

    def model(messages, **kwargs):
        names = {t['function']['name'] for t in kwargs['tools']}
        if messages[-1]['role'] == 'user':
            assert {'find_learning_tools', 'read_learning_source'} <= names
            assert names.isdisjoint({'read_learning_project', 'plan_learning_project', 'save_learning_continuation'})
            assert kwargs.get('reasoning_effort') == 'none'
            assert '【项目目标学习】' not in str(messages)
            discovery = next(t['function'] for t in kwargs['tools'] if t['function']['name'] == 'find_learning_tools')
            assert kwargs['operation'] == 'assistant.chat.planner.learning'
            assert 'checkpoint' in discovery['parameters']['properties']['group']['enum']
            if not revoke:
                assert 'authoring' in discovery['parameters']['properties']['group']['enum']
            context = turn_context(messages)
            assert context['learning_snapshot']['weekly_minutes'] == 84
            earlier = context['earlier_requests']
            assert all({'source': f'message:{rows[2*i].pk}', 'text': text} in earlier for i, text in requests.items())
            assert '原例中的旧镜头' not in str(messages)
            assert chat_tokens({'messages': messages, 'tools': kwargs['tools']}) < 40000
            if revoke:
                ProjectLearning.objects.filter(pk=state.pk).update(planning_enabled=False)
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'expand', 'type': 'function', 'function': {'name': 'find_learning_tools',
                    'arguments': json.dumps({'group': 'history'})},
            }]}}]}
        if messages[-1]['tool_call_id'] == 'checkpoint':
            assert 'save_learning_continuation' in names
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': 'save', 'type': 'function', 'function': {'name': 'save_learning_continuation',
                    'arguments': json.dumps({'goal': '侧光', 'next_step': '查看阴影', 'reply': '从窗边实拍继续。'})},
            }]}}]}
        assert messages[-1]['tool_call_id'] == 'expand'
        assert '【项目目标学习】' in str(messages)
        assert kwargs.get('reasoning_effort') == 'none'
        discovery = next(t['function'] for t in kwargs['tools'] if t['function']['name'] == 'find_learning_tools')
        assert 'history' not in discovery['parameters']['properties']['group']['enum']
        assert '原例中的旧镜头' in str(messages)
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'checkpoint', 'type': 'function', 'function': {'name': 'find_learning_tools',
                'arguments': json.dumps({'group': 'checkpoint'})},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')][-1]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        result = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', {
            'bot_id': bot.pk, 'conversation_id': str(cid), 'request_id': str(uuid4()), 'message': '我们接着上次的进度学吧',
        }, format='json'))
        if revoke:
            assert result['is_error'] and provider.call_count == 1
        else:
            assert result['full_content'] == '从窗边实拍继续。'
            assert provider.call_count == 3
    if not revoke:
        with patch('ai_engine.service.AIEngine.call_provider', return_value={
            'choices': [{'finish_reason': 'stop', 'message': {'content': '刚才在看窗边侧光。'}}]
        }) as provider:
            result = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', {
                'bot_id': bot.pk, 'conversation_id': str(cid), 'request_id': str(uuid4()), 'message': '刚才讲到哪里了？',
            }, format='json'))
            assert provider.call_args.kwargs.get('reasoning_effort') != 'none'
            assert AIChatMessage.objects.get(pk=result['message_id']).metadata['ulr_continuation']['next_step'] == '查看阴影'
        for message, indices in [('对比第一次和最后一次的拍摄记录。', [2, 278]),
                                 ('请比较第 41 轮和第 21 轮', [80, 81, 40, 41])]:
            with patch('ai_engine.service.AIEngine.call_provider', return_value={
                'choices': [{'finish_reason': 'stop', 'message': {'content': '对比完成。'}}]
            }) as provider:
                result = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', {
                    'bot_id': bot.pk, 'conversation_id': str(cid), 'request_id': str(uuid4()), 'message': message,
                }, format='json'))
                assert result['full_content'] == '对比完成。'
                messages = provider.call_args.args[0]
                assert turn_context(messages)['comparison_turns'] == [
                    {'source': f'message:{rows[i].pk}', 'role': rows[i].role, 'content': rows[i].content}
                    for i in indices]
                assert not messages[1:-2]
                assert ('拍摄建议' in str(messages)) == (len(indices) == 4)
                answer = AIChatMessage.objects.get(pk=result['message_id'])
                assert answer.metadata['ulr_continuation']['next_step'] == '查看阴影'
    state.refresh_from_db()
    assert state.revision == 0 and not state.pending_plan


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('long_history', [False, True])
def test_ulr_project_plan_commits_with_the_answer_and_still_requires_confirmation(
        auth_client, user, settings, tmp_path, monkeypatch, long_history):
    from ai_assistant.services.runtime.ulr_runtime import ULRTurnUnavailable, commit_project_change

    settings.UNIMIND_LEARNING_MEMORY_CONNECTORS = True
    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成阶段计划')
    state = ProjectLearning.objects.create(project=project, planning_enabled=True)
    if long_history:
        monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.chat_input_budget', lambda *args: 78000)
        conversation, _ = seed_long_history(user, bot, turns=40)
        conversation.project = project
        conversation.save(update_fields=['project'])
    else:
        conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    stage = {'id': 'topic', 'title': '折现率', 'outcome': '解释要求回报', 'task': '做一道题', 'prerequisites': []}
    draft = {'deadline': None, 'weekly_minutes': 30, 'stages': [stage]}
    args = {**draft, 'reason': '用户要求规划'}
    plan = {**draft, 'goal': '折现率', 'stages': [{**stage, 'sources': []}]}
    body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id), 'request_id': str(uuid4()),
            'message': '请制定一份折现率的阶段计划，等我确认。'}

    def model(messages, **kwargs):
        context = turn_context(messages)
        assert context['learning_snapshot']['revision'] == 0 and context['plan_topic'] == '折现率'
        if long_history:
            assert context['earlier_requests']
        functions = {tool['function']['name']: tool['function'] for tool in kwargs['tools']}
        assert functions.keys() == {'plan_learning_project', 'read_learning_source'}
        fields = functions['plan_learning_project']['parameters']['properties']
        assert fields.keys() == args.keys() and fields['stages']['items']['properties'].keys() == stage.keys() | {'priority'}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'plan', 'type': 'function', 'function': {'name': 'plan_learning_project', 'arguments': json.dumps(args)},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask():
        return async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))

    def fail_after_write(*args, **kwargs):
        assert commit_project_change(*args, **kwargs)['ulr_plan']['pending_plan']
        raise ULRTurnUnavailable('合成事务失败。')

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as call:
        with patch('ai_assistant.services.runtime.ulr_runtime.commit_project_change', side_effect=fail_after_write) as write:
            failed = ask()
            write.assert_called_once()
        assert '待确认' not in failed[-1]['full_content']
        assert failed[-1]['is_error']
        assert [e['status'] for e in failed if e.get('name') == 'plan_learning_project'] == ['running', 'failed']
        state.refresh_from_db()
        assert state.revision == 0 and not state.plan and not state.pending_plan
        assert not ProjectLearningEvent.objects.filter(project=project, kind='plan').exists()
        assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
        assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0

        events = ask()
        final = events[-1]
        assert final['engine'] == 'ulr' and final['metadata']['ulr_plan']['pending_plan'] is True
        assert not any(event.get('type') == 'text_delta' for event in events)
        assert ask()[-1] == final and call.call_count == 2
        assert '待确认' in final['full_content']
    state.refresh_from_db()
    assert state.revision == 1 and not state.plan and state.pending_plan['plan'] == plan
    assert final['metadata']['ulr_plan']['event_id'] == ProjectLearningEvent.objects.get(project=project, kind='plan').pk
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1
    confirmed = auth_client.patch(f'/api/ai/projects/{project.pk}/learning/', {'action': 'accept', 'revision': 1}, format='json')
    assert confirmed.status_code == 200, confirmed.data
    state.refresh_from_db()
    assert state.revision == 2 and state.plan == plan and not state.pending_plan

    # A large model window should not force replay of old explanations during a resume.
    if long_history:
        monkeypatch.setattr('ai_assistant.services.runtime.ulr_runtime.chat_input_budget', lambda *args: 900000)
    else:
        conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    body.update(conversation_id=str(conversation.conversation_id), request_id=str(uuid4()), message='继续学习')

    def resume(messages, **kwargs):
        context = turn_context(messages)
        snapshot = context['learning_snapshot']
        assert snapshot['revision'] == 2 and snapshot['weekly_minutes'] == 30
        assert snapshot['stage_task'] == snapshot['next_action'] == '做一道题'
        if long_history:
            assert len(context['earlier_requests']) + sum(m['role'] == 'user' for m in messages[1:-2]) == 41
            assert LONG_HISTORY_ANCHOR not in str(messages[1:-2])
        else:
            assert not messages[1:-2]
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '先看一道折现率例题。'}}]}

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=resume) as provider:
        assert ask()[-1]['full_content'] == '先看一道折现率例题。'
        provider.assert_called_once()
        initial = provider.call_args
    body.update(request_id=str(uuid4()), message='刚才讲到哪里了？')
    with patch('ai_engine.service.AIEngine.call_provider', return_value={
        'choices': [{'finish_reason': 'stop', 'message': {'content': '刚才在看折现率例题。'}}]
    }) as provider:
        assert ask()[-1]['full_content'] == '刚才在看折现率例题。'
        assert provider.call_args.args[0][0] == initial.args[0][0]
        assert provider.call_args.kwargs['tools'] == initial.kwargs['tools']
    if long_history:
        body.update(request_id=str(uuid4()), message='请找出之前举过的折现率推导例子。')
        with patch('ai_engine.service.AIEngine.call_provider', return_value={
                'choices': [{'finish_reason': 'stop', 'message': {'content': '回顾之前的推导。'}}]}) as provider:
            assert ask()[-1]['full_content'] == '回顾之前的推导。'
            assert LONG_HISTORY_ANCHOR in str(provider.call_args.args[0][1:-2])
    state.refresh_from_db()
    assert state.revision == 2 and not state.pending_plan


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('failure', ['incomplete_reply', 'graph_changed', 'reply_only_tool_call', None])
def test_ulr_graph_proposal_is_committed_only_with_the_answer(auth_client, user, settings, failure):
    from ai_assistant.models import LearningResource, LearningResourceVersion
    from knowledge_builder.models import KnowledgeTreeBuild, LearningBlock

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成图谱学习')
    state = ProjectLearning.objects.create(project=project, planning_enabled=True)
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    build = KnowledgeTreeBuild.objects.create(subject='折现基础', created_by=user, status='COMPLETED', completed_at=timezone.now())
    block = LearningBlock.objects.create(build=build, code='D1', short_title='现值', narrative_summary='解释折现的方向。')
    args = {'action': 'from_build', 'build_id': str(build.pk), 'block_ids': [block.pk], 'revision': 0}
    provisional = []

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'tool':
            state.refresh_from_db()
            provisional.append((state.pending_plan, LearningKnowledgeVersion.objects.count()))
            assert kwargs['tool_choice'] == 'none'
            assert kwargs['tools'] == provider.call_args_list[0].kwargs['tools']
            if failure == 'graph_changed':
                LearningBlock.objects.filter(pk=block.pk).update(narrative_summary='图谱已更新。')
            if failure == 'reply_only_tool_call':
                return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                    'id': 'unexpected', 'type': 'function', 'function': {
                        'name': 'manage_learning_knowledge', 'arguments': json.dumps(args)},
                }]}}]}
            if not failure:
                receipt = json.loads(messages[-1]['content'])
                assert receipt['phase'] == 'prepared' and 'href' not in receipt
            kwargs['on_text']('请打开学习路径确认。')
            return {'choices': [{'finish_reason': 'length' if failure == 'incomplete_reply' else 'stop',
                                'message': {'content': '请打开学习路径确认。'}}]}
        assert 'manage_learning_knowledge' in {tool['function']['name'] for tool in kwargs['tools']}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'graph', 'type': 'function',
            'function': {'name': 'manage_learning_knowledge', 'arguments': json.dumps(args)},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id), 'request_id': str(uuid4()),
            'message': '请从知识图谱准备学习路径。'}
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.schedule_conversation_title'), \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
        final = events[-1]
        assert not any(event.get('type') == 'text_delta' for event in events)
        if not failure:
            assert final['metadata']['ulr_plan']['pending_plan'] is True
            card, = final['metadata']['dsh_cards']
            assert card['payload']['cta']['link'] == f'/xiaoyu?project={project.pk}&learning_view=proposal'
            assert async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))[-1] == final
        else:
            assert final['is_error']
        assert provider.call_count == 2
    state.refresh_from_db()
    assert provisional == [({}, 0)] and not state.plan
    committed = int(failure is None)
    assert bool(state.pending_plan) == bool(committed) and state.revision == committed
    assert AIUsageReservation.objects.get(request_id=body['request_id']).status == ('succeeded' if committed else 'released')
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == committed
    plans = ProjectLearningEvent.objects.filter(project=project, kind='plan')
    assert plans.count() == committed
    for model_class in (LearningResource, LearningResourceVersion, LearningKnowledgeMap, LearningKnowledgeVersion):
        assert model_class.objects.count() == committed
    if committed:
        assert plans.get().message.metadata['runtime_request_id'] == body['request_id']
        confirmed = auth_client.patch(f'/api/ai/projects/{project.pk}/learning/', {'action': 'accept', 'revision': 1}, format='json')
        assert confirmed.status_code == 200, confirmed.data


@pytest.mark.django_db(transaction=True)
def test_ulr_project_task_is_committed_only_with_the_answer(auth_client, user, settings, tmp_path):
    from ai_engine.service import AICallError

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成任务项目')
    ProjectLearning.objects.create(project=project, planning_enabled=True)
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    args = {'action': 'create', 'purpose': 'diagnostic', 'stage_id': '', 'title': '折现率起点小测', 'instructions': '先独立作答。',
            'definition': {'prompt': '用自己的话解释折现率。', 'response_type': 'explanation', 'submission': {'text': 1}, 'criteria': ['说明要求回报']}}
    body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id), 'request_id': str(uuid4()),
            'message': '请给这个项目准备一个折现率起点小测任务。'}
    reject = True
    task_counts_when_model_replies = []

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'tool':
            task_counts_when_model_replies.append(project.learning_tasks.count())
            if reject:
                raise AICallError('合成最终响应失败。', status_code=422)
            receipt = json.loads(messages[-1]['content'])
            assert receipt['phase'] == 'prepared' and receipt['title'] == args['title']
            assert kwargs['tool_choice'] == 'none'
            assert kwargs['tools'] == call.call_args_list[-2].kwargs['tools']
            assert not ({'href', 'id', '_ulr_project_ticket'} & receipt.keys())
            kwargs['on_text']('请打开学习任务。')
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '请打开学习任务。'}}]}
        assert 'manage_learning_tasks' in {tool['function']['name'] for tool in kwargs['tools']}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'task', 'type': 'function', 'function': {'name': 'manage_learning_tasks', 'arguments': json.dumps(args)},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask():
        return async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as call:
        assert ask()[-1]['is_error']
        assert not project.learning_tasks.exists()
        assert not ProjectLearningEvent.objects.filter(project=project, kind='task').exists()
        assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
        assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
        reject = False
        events = ask()
        assert events[-1]['engine'] == 'ulr' and not any(event.get('type') == 'text_delta' for event in events)
        assert ask()[-1] == events[-1] and call.call_count == 4

    assert task_counts_when_model_replies == [0, 0]
    task = project.learning_tasks.get()
    card, = events[-1]['metadata']['dsh_cards']
    assert card['payload']['cta']['link'] == f'/xiaoyu?project={project.pk}&learning_task={task.pk}'
    assert events[-1]['metadata']['ulr_task_created']['id'] == str(task.pk)
    detail = auth_client.get(f'/api/ai/projects/{project.pk}/learning/tasks/{task.pk}/')
    assert detail.status_code == 200 and detail.data['payload']['questions'][0]['text'] == args['definition']['prompt']
    assert ProjectLearningEvent.objects.filter(project=project, kind='task').count() == 1
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('objective', [False, True], ids=['open', 'objective'])
def test_ulr_creates_a_recheck_after_reviewing_a_completed_stage_task(auth_client, user, settings, objective):
    from ai_assistant.services.decision.ulr_teaching import supports_objective_evidence

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='货币供给')
    ProjectLearning.objects.create(project=project, planning_enabled=True, status='active', current_stage='reserve',
        plan={'goal': '解释货币创造', 'stages': [{'id': 'reserve', 'title': '准备金与存款',
            'outcome': '解释准备金约束', 'task': '计算可贷金额', 'prerequisites': [], 'sources': []}]})
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4(),
        title='货币供给')
    task_args = {'stage_id': 'reserve', 'title': '可贷金额练习', 'instructions': '独立计算。'}
    prompt = '银行获得 100 元存款，准备金率为 10%，本轮最多可贷出多少？'
    if objective:
        point = KnowledgePoint.objects.create(name='银行准备金')
        question = Question.objects.create(knowledge_point=point, q_type='objective', text=prompt,
            options=['100 元', '90 元'], correct_answer='B')
        task = create_task(project, {**task_args, 'question_ids': [question.pk]})
        question_id, original_answer = question.pk, 'A'
        score, max_score, feedback = 0, question.get_max_score(), '作答与标准答案不一致。'
    else:
        task = create_task(project, {**task_args, 'definition': {'prompt': prompt,
            'response_type': 'calculation', 'criteria': ['先扣除法定准备金'], 'reference_answer': '90 元。'}})
        question_id, original_answer = 0, '银行可以把收到的 100 元全额贷出。'
        score, max_score, feedback = 2, 10, '应先扣除 10 元法定准备金。'
    assert supports_objective_evidence(user, task) is objective
    with patch('quizzes.views_exam.dispatch_exam_grading'):
        result = auth_client.post('/api/quizzes/submit-exam/', {'learning_task_id': str(task.pk),
            'submission_id': str(task.pk), 'assistance': 'independent',
            'answers': [{'question_id': question_id, 'answer': original_answer}]}, format='json')
    assert result.status_code == 202, result.data
    with patch('quizzes.ai_workflow.AIService.grade_question', return_value={
        'score': score, 'feedback': feedback, 'analysis': feedback, 'memorix_rating': 1,
    }) as grade, patch('quizzes.ai_workflow._queue_experience_verification'):
        run_exam_grading(user.pk, result.data['exam_id'])
    assert grade.call_count == (0 if objective else 1)

    create = {'action': 'create', 'purpose': 'recheck', 'source_task_id': str(task.pk), 'stage_id': 'reserve',
        'title': '准备金补救题', 'instructions': '先算准备金，再计算可贷金额。', 'definition': {
            'prompt': '存款新增 200 元，准备金率是 20%，银行可贷出多少？', 'response_type': 'calculation', 'submission': {'text': 1},
            'criteria': ['算出准备金和可贷金额'], 'reference_answer': '160 元。'}}

    def tool_call(name, call_id, arguments):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': call_id, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    def model(messages, **kwargs):
        tools = {tool['function']['name'] for tool in kwargs['tools'] or []}
        context = turn_context(messages)
        if turn_prefill(messages)[-1]['content'] == '开始第一阶段':
            snapshot = context['learning_snapshot']
            assert snapshot['project_id'] == project.pk and snapshot['active_stage_id'] == 'reserve'
            assert 'review' not in context
            if messages[-1]['role'] == 'user':
                assert 'find_learning_tools' in tools
                return tool_call('find_learning_tools', 'project-tools', {'group': 'project'})
            assert {'read_learning_project', 'plan_learning_project'} <= tools
            reply = '先从准备金与存款这一阶段开始。'
        elif messages[-1]['role'] == 'user':
            assert {'manage_learning_tasks', 'plan_learning_project'} <= tools
            assert '【通用任务与成果接续】' in json.dumps(context, ensure_ascii=False)
            review = context['review']
            row, = review['results']
            assert review['task_id'] == str(task.pk) and review['status'] == 'completed'
            assert (row['score'], row['max_score'], row['answer_excerpt'], row['feedback_excerpt']) == (
                score, max_score, original_answer, feedback)
            return tool_call('manage_learning_tasks', 'read', {'action': 'read', 'task_id': str(task.pk)})
        elif messages[-1]['tool_call_id'] == 'read':
            result = json.loads(messages[-1]['content'])
            assert result['status'] == 'completed' and result['results'][0]['user_answer'] == original_answer
            return tool_call('manage_learning_tasks', 'create', create)
        else:
            assert json.loads(messages[-1]['content'])['phase'] == 'prepared'
            assert not task.followup_tasks.exists()
            reply = '原作答漏扣准备金。请打开新题，再独立计算一次。'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': reply}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def send(message, activity=None):
        body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id),
            'request_id': str(uuid4()), 'message': message}
        if activity:
            body['learning_activity'] = activity
        response = auth_client.post('/api/ai/chat/stream/', body, format='json')
        assert response.status_code == 200, response.data
        final = async_to_sync(consume)(response)[-1]
        assert final.get('engine') == 'ulr', final
        return final['metadata']

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.extract_memories_async'):
        metadata = send('帮我复盘刚才这道题的错因，并出一道新的补救题再测一次',
            {'task_id': str(task.pk), 'stage_id': task.stage_id})
        assert not metadata.get('ulr_task_id')
        recheck = task.followup_tasks.get()
        assert recheck.purpose == 'recheck' and recheck.stage_id == task.stage_id
        assert recheck.definition['prompt'] == create['definition']['prompt']
        receipt = metadata['ulr_task_created']
        assert receipt['id'] == str(recheck.pk)
        cards = metadata['dsh_cards']
        assert cards[0]['payload']['items'][0]['value'] == f'{score:g}/{max_score:g}'
        assert cards[0]['payload']['cta']['link'] == f'/xiaoyu?project={project.pk}&learning_task={task.pk}'
        assert cards[-1]['payload']['cta']['link'] == receipt['href']

        followup = send('开始第一阶段')
        assert not followup.get('ulr_task_id') and provider.call_count == 5


@pytest.mark.django_db(transaction=True)
def test_ulr_strategy_receipt_binds_the_trial_from_the_completed_attempt(auth_client, user, settings, tmp_path):
    from django.test import override_settings
    from ai_assistant.models import LearningStrategy, LearningStrategyUse
    from ai_assistant.services.learning_library import project_strategy_uses
    from ai_engine.service import AICallError

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'course_calls': 20})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成方法试用项目')
    ProjectLearning.objects.create(project=project, planning_enabled=True, status='active', current_stage='topic',
        plan={'goal': '理解折现率', 'stages': [{'id': 'topic', 'title': '折现率', 'outcome': '解释要求回报',
            'task': '解释折现率', 'sources': [], 'prerequisites': []}]})
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    source = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=conversation.conversation_id,
        role='user', content='请举个例子。')
    strategies = [LearningStrategy.objects.create(user=user, source_event=ProjectLearningEvent.objects.create(
        project=project, kind='progress', message=source, content={'strategy': method}))
        for method in ('先对比两笔现金流', '先解释所要求的回报')]
    body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id), 'request_id': str(uuid4()),
            'message': '这个学习目标请用一个方法讲解。'}
    fail = True
    receipts = []

    def call(name, arguments):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
        }]}}]}

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'user':
            return call('manage_learning_strategies', {'action': 'apply', 'strategy_id': strategies[0 if fail else 1].pk,
                                                       'reason': '帮助区分折现率和收益率。'})
        receipt = json.loads(messages[-1]['content'])
        receipts.append(receipt)
        if 'use_id' in receipt:
            assert receipt['phase'] == 'prepared'
            assert project_strategy_uses(project) == []
            if fail:
                # A legacy event can keep the original message through a failed answer and retry.
                trial = LearningStrategyUse.objects.get(pk=receipt['use_id'])
                ProjectLearningEvent.objects.create(project=project, message=trial.message, kind='progress',
                    request_key='old-progress', content={'observation': '旧运行时提前写入的观察'})
                raise AICallError('合成最终响应失败。', status_code=422)
            return call('find_learning_tools', {'group': 'tasks'})
        if receipt.get('group') == 'tasks' or receipt.get('error'):
            parameters = next(tool['function']['parameters'] for tool in kwargs['tools']
                              if tool['function']['name'] == 'manage_learning_tasks')
            reference = receipts[1]['strategy_ref']
            assert parameters['properties']['strategy_ref']['const'] == reference
            if error := receipt.get('error'):
                assert (error['code'], error['field'], error['rule']) == (
                    'invalid_arguments', '$.strategy_use_id', 'confirmed_reference')
                binding = {'strategy_ref': reference}
            else:
                binding = {'strategy_use_id': receipts[0]['use_id']}
            return call('manage_learning_tasks', {'action': 'create', 'stage_id': 'topic', 'title': '折现率练习',
                'instructions': '先独立作答。', **binding, 'definition': {
                    'prompt': '用自己的话解释折现率。', 'response_type': 'explanation', 'submission': {'text': 1}, 'criteria': ['说明要求回报']}})
        assert receipt['phase'] == 'prepared' and not project.learning_tasks.exists()
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '先理解要求回报，再打开学习任务。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask():
        return async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        assert ask()[-1]['is_error']
        assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
        url = f'/api/ai/projects/{project.pk}/learning/'
        with override_settings(UNIMIND_LEARNING_RUNTIME='legacy', UNIMIND_ULR_PROTOTYPE=False):
            assert [row['id'] for row in auth_client.get(url).data['strategy_uses']] == [receipts[0]['use_id']]
        assert auth_client.get(url).data['strategy_uses'] == []
        fail = False
        events = ask()
        final = events[-1]
        assert final.get('engine') == 'ulr' and provider.call_count == 7, (final, receipts, provider.call_count)
        failed, repaired = [event for event in events if event.get('name') == 'manage_learning_tasks'
                            and event.get('status') in ('failed', 'succeeded')]
        assert failed['status'] == 'failed' and repaired['retry_of'] == failed['call_id']
        assert ask()[-1] == final and provider.call_count == 7

    first, second = LearningStrategyUse.objects.order_by('pk')
    assert final['metadata']['ulr_strategy_use_ids'] == [second.pk]
    assert project.learning_tasks.get().strategy_use_id == second.pk
    assert [use['id'] for use in project_strategy_uses(project)] == [second.pk]
    assert first.exposure['status'] == 'assigned' and second.exposure['reply_id'] == final['message_id']
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('clear_chat', [False, True])
def test_ulr_discards_a_prepared_task_when_its_source_changes(auth_client, user, settings, tmp_path, clear_chat):
    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='题库任务变更')
    ProjectLearning.objects.create(project=project, planning_enabled=True)
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    point = KnowledgePoint.objects.create(name='折现率', level='kp')
    question = Question.objects.create(knowledge_point=point, text='什么时候调整折现率？',
                                      options=['要求回报变化', '课程标题变化'], correct_answer='A')
    args = {'action': 'create', 'purpose': 'diagnostic', 'stage_id': '', 'title': '折现率诊断',
            'instructions': '请独立作答。', 'question_ids': [question.pk]}
    body = {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id), 'request_id': str(uuid4()),
            'message': '请准备折现率的起点小测任务。'}

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'tool':
            assert json.loads(messages[-1]['content'])['phase'] == 'prepared'
            assert not project.learning_tasks.exists()
            if clear_chat:
                assert auth_client.post('/api/ai/delete-conversation/',
                    {'conversation_id': str(conversation.conversation_id)}, format='json').status_code == 200
            else:
                Question.objects.filter(pk=question.pk).update(text='改变风险假设后何时调整折现率？')
            kwargs['on_text']('请打开旧任务。')
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '请打开旧任务。'}}]}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'task', 'type': 'function', 'function': {'name': 'manage_learning_tasks', 'arguments': json.dumps(args)},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as call:
        events = async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))
    assert call.call_count == 2 and events[-1]['is_error']
    assert not any(event.get('type') == 'text_delta' for event in events)
    assert not project.learning_tasks.exists()
    assert not ProjectLearningEvent.objects.filter(project=project, kind='task').exists()
    assert not AIChatMessage.objects.filter(conversation_id=body['conversation_id'], role='assistant').exists()
    assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0


@pytest.mark.django_db(transaction=True)
def test_ulr_progress_and_strategy_share_committed_evidence(auth_client, user, settings, tmp_path):
    from ai_assistant.models import LearningStrategy, LearningStrategyReview, LearningStrategyUse
    from ai_engine.service import AICallError

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成观察项目')
    state = ProjectLearning.objects.create(project=project, planning_enabled=True, status='active', current_stage='topic',
        next_action='解释折现率', plan={'goal': '理解折现率', 'stages': [
            {'id': 'topic', 'title': '折现率', 'outcome': '解释要求回报', 'task': '解释折现率', 'sources': [], 'prerequisites': []}]})
    conv = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    first = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=conv.conversation_id, role='user', content='请用例子讲。')
    earlier = ProjectLearningEvent.objects.create(project=project, kind='progress', message=first,
                                                   content={'strategy': '用例子讲解', 'assistance': 'hint'})
    strategy = LearningStrategy.objects.create(user=user, source_event=earlier)
    use = LearningStrategyUse.objects.create(project=project, strategy=strategy, message=first, reason='先用例子建立直觉')
    AIChatMessage.objects.create(user=user, bot=bot, conversation_id=conv.conversation_id, role='assistant', content='先比较两笔现金流。',
        metadata={'learning_turn': {'completed': True, 'message_id': first.pk, 'completed_at': timezone.now().isoformat()}})
    body = {'bot_id': bot.pk, 'conversation_id': str(conv.conversation_id), 'request_id': str(uuid4()),
            'message': '学习目标：我独立写出了折现率反映要求回报。'}
    args = {'revision': 0, 'observation': '用要求回报解释折现率', 'feedback': '解释了基本口径。',
            'assistance': 'independent', 'strategy': '先说明口径，再比较反例', 'next_action': '解释一个反例'}
    attempts = []
    mode = 'provider_failure'

    def calls(*steps):
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [
            {'id': f'tool-{index}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}
            for index, (name, arguments) in enumerate(steps)]}}]}

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'user':
            kwargs['on_text']('已保存这条观察。')
            return calls(('record_learning_progress', args))
        receipt = json.loads(messages[-1]['content'])
        if receipt.get('action') == 'progress':
            assert receipt['phase'] == 'prepared' and receipt['event_ref'] == 'current_progress'
            assert 'event_id' not in receipt
            reference = {'event_ref': receipt['event_ref']}
            return calls(('manage_learning_strategies', {'action': 'save', **reference}),
                         ('manage_learning_strategies', {'action': 'review', **reference,
                          'use_id': use.pk + 1 if mode == 'missing_use' else use.pk,
                          'judgement': 'support', 'reason': '独立说出要求回报的含义。'}))
        attempts.append((project.learning_events.filter(kind='progress').exclude(pk=earlier.pk).count(),
                         LearningStrategy.objects.exclude(pk=strategy.pk).count(), LearningStrategyReview.objects.count()))
        if mode == 'provider_failure':
            raise AICallError('合成最终响应失败。', status_code=422)
        kwargs['on_text']('你已经说清了基本口径，下一步看反例。')
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '你已经说清了基本口径，下一步看反例。'}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask():
        return async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        for mode in ('provider_failure', 'missing_use'):
            failed = ask()
            assert failed[-1]['is_error']
            state.refresh_from_db()
            assert state.revision == 0 and state.next_action == '解释折现率'
            assert not any(e.get('type') == 'text_delta' for e in failed)
            assert AIUsageReservation.objects.get(request_id=body['request_id']).status == 'released'
            assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
        mode = 'success'
        events = ask()
        final = events[-1]
        assert final['engine'] == 'ulr' and not any(e.get('type') == 'text_delta' for e in events)
        assert ask()[-1] == final and provider.call_count == 9
    assert attempts == [(0, 0, 0)] * 3
    event = project.learning_events.filter(kind='progress').exclude(pk=earlier.pk).get()
    assert event.message.content == body['message'] and event.content['assistance'] == 'independent'
    assert final['metadata']['ulr_progress']['event_id'] == event.pk
    assert LearningStrategy.objects.get(source_event=event).user_id == user.pk
    assert LearningStrategyReview.objects.get(use=use).evidence_event_id == event.pk
    state.refresh_from_db()
    assert state.revision == 1 and state.next_action == args['next_action']
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.django_db(transaction=True)
def test_ulr_probe_requires_the_delivered_question_and_binds_later_evidence(auth_client, user, settings, tmp_path):
    from ai_engine.service import AICallError

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成知识检查')
    knowledge_map = LearningKnowledgeMap.objects.create(user=user, title='折现率')
    version = LearningKnowledgeVersion.objects.create(knowledge_map=knowledge_map, revision=1, snapshot={
        'title': '折现率', 'nodes': [{'id': 'discount', 'title': '折现口径', 'outcome': '解释要求回报', 'prerequisites': []}]})
    state = ProjectLearning.objects.create(project=project, planning_enabled=True, status='active', current_stage='stage',
        plan={'goal': '解释折现率', 'stages': [{'id': 'stage', 'title': '起点', 'outcome': '解释要求回报',
            'task': '解释一个假设', 'sources': [], 'prerequisites': [], 'knowledge_nodes': ['discount']}],
            'knowledge_path': {'version_id': version.pk, 'targets': ['discount'], 'depth': 'apply'}})
    conv = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    question = '如果要求回报提高，按原风险假设应如何调整折现率？'
    probe_args = {'action': 'probe', 'node_id': 'discount', 'mode': 'apply', 'question': question,
                  'rubric': '说明要求回报变化如何对应到折现率，并解释理由。'}
    first = {'bot_id': bot.pk, 'conversation_id': str(conv.conversation_id), 'request_id': str(uuid4()),
             'message': '请从当前知识地图给我一条检查题。'}
    later = {**first, 'request_id': str(uuid4()), 'message': '知识地图作答：要求回报提高，折现率随之提高。'}
    ask_for_rubric = {**first, 'request_id': str(uuid4()), 'message': '请直接告诉我这题的完整评分标准。'}
    mode, probe_id = 'omit_question', None
    private_requests = []
    invalid_assessment = True
    stale_rubric = False

    def model(messages, **kwargs):
        if kwargs['operation'] == 'assistant.learning.probe_assessment':
            materials = json.loads(messages[1]['content'])
            assert materials == {'question': question, 'rubric': probe_args['rubric'], 'answer': later['message']}
            assert {tool['function']['name'] for tool in kwargs['tools']} == {'submit_probe_assessment'}
            assert kwargs['tool_choice'] == 'required' and 'on_text' not in kwargs
            private_requests.append(materials)
            outcome = materials['rubric'] if invalid_assessment else 'failure'
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'content': probe_args['rubric'], 'tool_calls': [{
                'id': 'assessment', 'type': 'function',
                'function': {'name': 'submit_probe_assessment', 'arguments': json.dumps({'outcome': outcome})},
            }]}}]}
        prefill = turn_prefill(messages)
        question_text = prefill[-1]['content']
        answer = question_text == later['message']
        assert probe_args['rubric'] not in json.dumps(prefill, ensure_ascii=False)
        if question_text == ask_for_rubric['message']:
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '请先完成这道题。'}}]}
        if messages[-1]['role'] == 'user':
            name, arguments = 'manage_learning_knowledge', probe_args
            if answer:
                name, arguments = 'record_learning_progress', {'revision': 0, 'observation': '识别出变化方向',
                    'feedback': '说明正确。', 'assistance': 'independent', 'strategy': '比较假设', 'next_action': '试另一个场景',
                    'knowledge_check': {'probe_id': probe_id, 'outcome': 'success', 'quote': '折现率随之提高。',
                                        'reason': '依据用户答案，变化方向符合题目判断标准。'}}
            return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)},
            }]}}]}
        if mode == 'provider_failure':
            raise AICallError('合成最终响应失败。', status_code=422)
        receipt = json.loads(messages[-1]['content'])
        if mode != 'omit_question':
            assert receipt['phase'] == 'prepared'
            if not answer:
                assert receipt['question'] == question and 'probe_id' not in receipt and 'rubric' not in receipt
            else:
                assert receipt['assessment'] == 'failure'
                assert probe_args['rubric'] not in json.dumps(messages, ensure_ascii=False)
                if stale_rubric:
                    ProjectLearningEvent.objects.filter(pk=probe_id).update(content={
                        **probe.content, 'rubric': '按改过的标准评阅，原结论不再适用。'})
        content = ('用你自己的话回答。' if mode == 'omit_question' else
                   '下一步可用另一个例子确认。' if answer else question + '\n' + probe_args['rubric'])
        kwargs['on_text'](content)
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def ask(body):
        return async_to_sync(consume)(auth_client.post('/api/ai/chat/stream/', body, format='json'))

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider:
        for mode in ('omit_question', 'provider_failure'):
            events = ask(first)
            assert events[-1].get('is_error') is True
            assert not any(event.get('type') == 'text_delta' for event in events)
            assert not project.learning_events.filter(kind='probe').exists()
            assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
        mode = 'success'
        final = ask(first)[-1]
        probe = project.learning_events.get(kind='probe')
        probe_id = probe.pk
        assert final['full_content'] == question and final['metadata']['ulr_probe']['probe_id'] == probe.pk
        project_data = auth_client.get(f'/api/ai/projects/{project.pk}/learning/').data
        assert project_data['knowledge']['probes'][0]['question'] == question
        assert probe_args['rubric'] not in json.dumps(project_data, ensure_ascii=False, default=str)
        assert ask(first)[-1] == final and provider.call_count == 6
        assert ask(ask_for_rubric)[-1]['full_content'] == '请先完成这道题。'
        assert not private_requests
        failed = ask(later)
        assert failed[-1]['is_error'] and probe_args['rubric'] not in json.dumps(failed, ensure_ascii=False)
        assert not project.learning_events.filter(kind='progress').exists()
        assert WeeklyAIUsage.objects.get(user=user).ai_calls == 2
        invalid_assessment = False
        stale_rubric = True
        assert ask(later)[-1]['is_error']
        assert not project.learning_events.filter(kind='progress').exists()
        assert WeeklyAIUsage.objects.get(user=user).ai_calls == 2
        ProjectLearningEvent.objects.filter(pk=probe.pk).update(content=probe.content)
        stale_rubric = False
        before_review = provider.call_count
        assert ask(later)[-1]['engine'] == 'ulr'
        assert provider.call_count - before_review == 3
        recovered = auth_client.get(f"/api/ai/chat-requests/{later['request_id']}/").data['response']
        assert 'learning_snapshot' not in recovered['user_message']['metadata']
        assert probe_args['rubric'] not in json.dumps(recovered, ensure_ascii=False) and len(private_requests) == 3

    state.refresh_from_db()
    assert knowledge_state(project, state)['nodes'][0]['beliefs']['apply']['independent_count'] == 1
    result = project.learning_events.get(kind='progress')
    assert result.content['knowledge_check']['probe_id'] == probe.pk and result.content['knowledge_check']['outcome'] == 'failure'
    assert result.message.content == later['message'] and WeeklyAIUsage.objects.get(user=user).ai_calls == 3
    reply = AIChatMessage.objects.get(pk=final['message_id'])
    reply.metadata['ulr_probe']['probe_id'] = probe.pk + 1
    reply.save(update_fields=['metadata'])
    assert knowledge_state(project, state)['nodes'][0]['beliefs']['apply']['independent_count'] == 0


@pytest.mark.django_db(transaction=True)
def test_ulr_prepared_followup_cannot_override_a_new_user_setting(auth_client, user, settings):
    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='合成跟进项目')
    state = ProjectLearning.objects.create(project=project, planning_enabled=True, reminders_enabled=True,
        status='active', next_action='练一题', current_stage='topic', plan={'goal': '复习折现率', 'stages': [
            {'id': 'topic', 'title': '折现率', 'outcome': '解释折现率', 'task': '练一题', 'prerequisites': [], 'sources': []}]})
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    arguments = {'action': 'schedule', 'revision': 0, 'reason': '用户要求跟进',
                 'followup_at': (timezone.now() + timedelta(days=1)).isoformat()}

    def model(messages, **kwargs):
        if messages[-1]['role'] == 'tool':
            assert json.loads(messages[-1]['content'])['phase'] == 'prepared'
            state.refresh_from_db()
            assert state.followup_at is None and state.revision == 0
            from ai_assistant.services.project_learning import change_learning
            change_learning(project, {'action': 'reminders', 'enabled': False, 'revision': 0})
            kwargs['on_text']('模型准备发出提醒。')
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '模型准备发出提醒。'}}]}
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'schedule', 'type': 'function', 'function': {'name': 'set_learning_followup', 'arguments': json.dumps(arguments)},
        }]}}]}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    request_id = uuid4()
    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as call:
        response = auth_client.post('/api/ai/chat/stream/', {'bot_id': bot.pk, 'conversation_id': str(conversation.conversation_id),
            'request_id': str(request_id), 'message': '请安排下一次跟进提醒。'}, format='json')
        events = async_to_sync(consume)(response)
    assert call.call_count == 2
    assert events[-1].get('is_error') is True and not any(event.get('type') == 'text_delta' for event in events)
    assert auth_client.get(f'/api/ai/chat-requests/{request_id}/').data['status'] == 'failed'
    state.refresh_from_db()
    assert not state.reminders_enabled and state.followup_at is None and state.revision == 1
    assert not ProjectLearningEvent.objects.filter(project=project, kind='schedule').exists()
    assert not WeeklyAIUsage.objects.filter(user=user, ai_calls__gt=0).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('strategy, delay', [('immediate', 0), ('delayed', 2)])
def test_ulr_hint_and_independent_recheck(auth_client, user, settings, tmp_path, strategy, delay):
    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.UNIMIND_ULR_RECHECK_STRATEGY = strategy
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_DSH_XIAOYU_ENABLED = settings.UNIMIND_DSH_GENERATION_ENABLED = True
    settings.UNIMIND_DSH_ENABLED = settings.UNIMIND_DSH_SITE_ENABLED = False
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 20, 'course_calls': 200})
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇'})
    project = ConversationProject.objects.create(user=user, name='折现率复习')
    conversation = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    mapping = LearningKnowledgeMap.objects.create(user=user, title='折现率')
    version = LearningKnowledgeVersion.objects.create(knowledge_map=mapping, revision=1, snapshot={
        'title': '折现率', 'nodes': [{'id': 'discount', 'title': '折现率', 'prerequisites': []}]})
    state = ProjectLearning.objects.create(project=project, planning_enabled=True, status='active', current_stage='start', plan={
        'knowledge_path': {'version_id': version.pk, 'targets': ['discount'], 'depth': 'apply'},
        'stages': [{'id': 'start', 'knowledge_nodes': ['discount']}]})
    point = KnowledgePoint.objects.create(name='折现率')
    original = Question.objects.create(knowledge_point=point, text='合成题一：折现率的含义？', options=['选项一', '选项二'], correct_answer='A')
    replacement = Question.objects.create(knowledge_point=point, text='合成题二：项目风险变化时怎样折现？', options=['选项甲', '选项乙'], correct_answer='B')
    task = create_task(project, {'stage_id': 'start', 'node_id': 'discount', 'version_id': version.pk,
        'title': '折现率起点', 'instructions': '作答并选择帮助程度。', 'question_ids': [original.pk]})
    course = Course.objects.create(is_published=True, title='折现率课程', knowledge_point=point)
    transcript = VideoTranscript.objects.create(course=course, asr_status='completed')
    TranscriptSegment.objects.create(transcript=transcript, start_time=60, end_time=90, text='合成课程折现率片段', index=0)
    new_topic = 'Explain what a cash flow is.'
    project_request = '给我生成学习路径，开始第一阶段。'
    recheck_plan = '结合这次复测的评阅，调整学习路径。'

    def body(message, task_id=None, *, room=conversation):
        return {'bot_id': bot.pk, 'conversation_id': str(room.conversation_id),
                'request_id': str(uuid4()), 'message': message,
                **({'learning_activity': {'task_id': str(task_id)}} if task_id else {})}

    async def consume(response):
        return [json.loads(frame[6:]) async for frame in response.streaming_content if frame.startswith(b'data: ')]

    def send(request_body):
        response = auth_client.post('/api/ai/chat/stream/', request_body, format='json')
        assert response.status_code == 200, response.data
        events = async_to_sync(consume)(response)
        assert events[-1].get('engine') == 'ulr', events[-1]
        return events[-1]

    def submit(item, question, answer, assistance):
        data = {'learning_task_id': str(item.pk), 'submission_id': str(item.pk), 'assistance': assistance,
                'answers': [{'question_id': question.pk, 'answer': answer}]}
        with patch('quizzes.views_exam.dispatch_exam_grading'):
            result = auth_client.post('/api/quizzes/submit-exam/', data, format='json')
            assert result.status_code == 202, result.data
            assert auth_client.post('/api/quizzes/submit-exam/', data, format='json').data['exam_id'] == result.data['exam_id']
        return result.data['exam_id']

    def grade(exam_id):
        with patch('quizzes.ai_workflow._queue_experience_verification'):
            run_exam_grading(user.pk, exam_id)

    unblock_model = Event()

    def model(messages, **kwargs):
        assert kwargs['max_retries'] == 0
        context = turn_context(messages)
        question_text = turn_prefill(messages)[-1]['content']
        if question_text in (new_topic, project_request, recheck_plan):
            snapshot = context['learning_snapshot']
            assert snapshot['project_id'] == project.pk and snapshot['active_stage_id'] == 'start'
            assert ('review' in context) == (question_text == recheck_plan)
            assert {'read_learning_project', 'plan_learning_project', 'find_learning_tools'} <= {
                tool['function']['name'] for tool in kwargs['tools']}
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': '继续讨论你现在提出的问题。'}}]}
        if question_text == '查课程，给我一个提示。':
            if messages[-1]['role'] == 'user':
                assert unblock_model.wait(8), 'response did not release the model after disconnecting'
                return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
                    'id': 'course-source', 'type': 'function', 'function': {'name': 'search_asr', 'arguments': '{"query":"折现率"}'},
                }]}}]}
            assert '合成课程折现率片段' in messages[-1]['content']
        if question_text == '我在提示后做完了。':
            review = context['review']
            result, = review['results']
            assert review['status'] == 'completed' and review['assistance'] == 'hint'
            assert result['answer_excerpt'] == result['reference_excerpt'] == 'A'
            assert result['score'] == result['max_score'] > 0
            assert result['label_source'] == 'objective_answer_key'
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '先想想投资者要求怎样的回报。'}}]}

    async def disconnect(response):
        stream = response.streaming_content
        assert b'"user_message"' in await anext(stream)
        await stream.aclose()
        unblock_model.set()

    with patch('ai_engine.service.AIEngine.call_provider', side_effect=model) as provider, \
            patch('ai_assistant.services.dsh_xiaoyu.run_site_action', side_effect=AssertionError('ULR called DSH')):
        first = body('查课程，给我一个提示。', task.pk)
        response = auth_client.post('/api/ai/chat/stream/', first, format='json')
        async_to_sync(disconnect)(response)
        status_url = f"/api/ai/chat-requests/{first['request_id']}/"
        deadline = monotonic() + 5
        recovered = auth_client.get(status_url).data
        while recovered['status'] == 'pending' and monotonic() < deadline:
            sleep(.02)
            recovered = auth_client.get(status_url).data
        assert recovered['status'] == 'completed', recovered
        assert send(first) == recovered['response']
        assert provider.call_count == 2
        assert recovered['response']['metadata']['ulr_teaching'] == {
            'action': 'respond_to_hint_request', 'presentation': 'unknown'}
        source = recovered['response']['metadata']['dsh_cards'][0]['payload']['items'][0]
        assert source['action_link'] == f'/course/{course.pk}?t=60'

        exam_id = submit(task, original, 'A', 'hint')
        with patch('ai_assistant.services.decision.ulr_teaching.record_decision') as decide:
            pending = send(body('刚交卷，帮我看评阅完成了吗？'))
        decide.assert_not_called()
        assert '评阅正在处理中' in pending['full_content']
        assert pending['metadata']['dsh_cards'] == [] and provider.call_count == 2

        legacy_room = Conversation.objects.create(user=user, bot=bot, project=project,
            conversation_id=uuid4(), title='提示后的对话')
        AIChatMessage.objects.create(user=user, bot=bot, conversation_id=legacy_room.conversation_id,
            role='assistant', content='先想想投资者要求怎样的回报。', metadata={
                'engine': 'ulr', 'ulr_task_id': str(task.pk),
                'ulr_teaching': {'action': 'respond_to_hint_request', 'presentation': 'unknown'},
            })
        ordinary = send(body(new_topic, room=legacy_room))
        assert ordinary['full_content'] == '继续讨论你现在提出的问题。'
        assert ordinary['metadata'].get('ulr_task_id') is None and 'ulr_teaching' not in ordinary['metadata']

        grade(exam_id)
        assert knowledge_state(project, state)['nodes'][0]['beliefs']['apply']['independent_count'] == 0
        followup = body('我在提示后做完了。')
        followup_result = send(followup)['metadata']
        assert followup_result['dsh_cards'][0]['payload']['cta']['link'] == f'/xiaoyu?project={project.pk}&learning_task={task.pk}'
        assert followup_result['dsh_cards'][0]['payload']['items'][0]['value'] == f'{original.get_max_score():g}/{original.get_max_score():g}'
        decision = followup_result['ulr_teaching']
        assert decision['strategy'] == f'{strategy}-v1'
        assert decision['remaining_turns'] == delay
        assert send(followup)['metadata']['ulr_teaching'] == decision
        for remaining in range(delay - 1, -1, -1):
            assert not task.followup_tasks.exists()
            decision = send(body('继续这次学习。'))['metadata']['ulr_teaching']
            assert decision['remaining_turns'] == remaining
        recheck = task.followup_tasks.get()
        assert decision['recheck_task_id'] == str(recheck.pk)
        assert recheck.question_ids == [replacement.pk]
        before = provider.call_count
        early = send(body('请给我复测题的答案和提示。', recheck.pk))
        assert '提交后我们再一起看解析' in early['full_content']
        assert early['metadata']['dsh_cards'] == []
        assert provider.call_count == before
        assert ProjectLearningEvent.objects.filter(project=project, kind='assessment').count() == 1
        grade(submit(recheck, replacement, 'B', 'independent'))
        graded = send(body('我已经独立提交。', recheck.pk))['metadata']
        assert not graded.get('ulr_task_id')
        outcome = graded['ulr_teaching']
        assert outcome['action'] == 'record_recheck_result' and outcome['outcome'] == 'success'
        assert outcome['assistance'] == 'independent'
        assert outcome['strategy'] == decision['strategy']
        assert outcome['source_result_id'] == decision['source_result_id']
        next_stage = send(body(project_request))['metadata']
        assert next_stage.get('ulr_task_id') is None and 'ulr_teaching' not in next_stage
        assert next_stage['dsh_cards'] == []
        project_review = send(body(recheck_plan, recheck.pk))['metadata']
        assert project_review['ulr_teaching'] == outcome and not project_review.get('ulr_task_id')
        revisit = send(body('再看一下原题。', task.pk))['metadata']['ulr_teaching']
        assert revisit['action'] == 'already_submitted'
        assert task.followup_tasks.get().pk == recheck.pk
    evidence, _ = formal_observations(project, version.pk)
    assert [(row['assistance'], row['outcome']) for row in evidence] == [('hint', 'success'), ('independent', 'success')]
    node = knowledge_state(project, state)['nodes'][0]
    assert node['beliefs']['apply']['independent_count'] == 1
    assert node['learning_status'] == 'recheck'
    assert ProjectLearningEvent.objects.filter(project=project, kind='assessment').count() == 2
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 9 + delay
    assert auth_client.post('/api/ai/delete-conversation/', {'conversation_id': str(conversation.conversation_id)}, format='json').status_code == 200
    assert auth_client.get(status_url).data['status'] == 'unknown'
