import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import pytest
import requests
from asgiref.sync import async_to_sync
from django.urls import reverse

from ai_assistant.models import AIChatMessage, Bot
from ai_engine.config import parse_and_validate_user_llm_headers, user_llm_override
from users.learning import usage_info
from users.models import AIUsageReservation, WeeklyAIQuotaConfig, WeeklyAIUsage


API_KEY = 'synthetic-codex-probe-token'
MODEL = 'codex'
ENDPOINT = 'http://127.0.0.1:43189/v1/chat/completions'
HEADERS = {
    'X-UniMind-LLM-Mode': 'local_codex',
    'X-UniMind-LLM-Api-Key': API_KEY,
    'X-UniMind-LLM-Base-Url': ENDPOINT,
}
LOCAL_REQUEST = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': 'localhost:8000'}
ANSWER = 'Synthetic Codex reply.'


@pytest.fixture
def exhausted_quota(user):
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 0, 'course_calls': 0})
    assert usage_info(user)['remaining'] == 0
    return user


def provider_response(status=200, payload=None):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload if payload is not None else {
        'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': ANSWER}}],
        'model': MODEL,
    }).encode()
    response._content_consumed = True
    return response


def provider_event_stream(chunks):
    response = provider_response()
    response._content = b''.join(f'data: {json.dumps(chunk)}\n\n'.encode() for chunk in chunks) + b'data: [DONE]\n\n'
    return response


@pytest.mark.django_db
def test_codex_probe_requires_explicit_opt_in_and_same_machine(auth_client, settings):
    settings.DEBUG = True
    settings.IS_PROD = False
    settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = False
    url = reverse('learning-llm-test')
    with patch('users.views_learning.post_external_completion', return_value=provider_response()) as provider:
        assert auth_client.post(url, {}, format='json', headers=HEADERS, **LOCAL_REQUEST).status_code == 400
        settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
        assert auth_client.post(url, {}, format='json', headers=HEADERS).status_code == 400
        assert auth_client.post(url, {}, format='json', headers=HEADERS, **{
            **LOCAL_REQUEST, 'REMOTE_ADDR': '192.0.2.8',
        }).status_code == 400
        provider.assert_not_called()
        response = auth_client.post(url, {}, format='json', headers=HEADERS, **LOCAL_REQUEST)
        assert response.status_code == 200, response.data
        assert provider.call_args.args[0]['base_url'] == ENDPOINT
        assert provider.call_args.kwargs['timeout'] == (5, 60)
        assert provider.call_args.kwargs['json']['max_tokens'] == 1
        assert API_KEY not in response.content.decode()
    with patch('users.views_learning.post_external_completion', side_effect=requests.Timeout(API_KEY)):
        response = auth_client.post(url, {}, format='json', headers=HEADERS, **LOCAL_REQUEST)
        assert response.status_code == 502
        assert response.data == {'detail': '本地 Codex 响应超时，请检查本机网络或稍后重试。'}


async def consume_sse(response):
    return [json.loads(line[6:]) async for line in response.streaming_content if line.startswith(b'data: ')]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('runtime', ['legacy', 'ulr'])
@pytest.mark.parametrize('stream', [False, True], ids=['polling', 'sse'])
def test_chat_keeps_local_codex_in_turn_worker(auth_client, exhausted_quota, settings, tmp_path, monkeypatch, stream, runtime):
    from ai_assistant import tasks, utils
    from ai_assistant.services import trajectory_recorder
    from ai_assistant.services.runtime import ulr_runtime, xiaoyu_turn
    from ai_assistant.services.views import title_generator

    user = exhausted_quota
    settings.DEBUG = True
    settings.IS_PROD = False
    settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
    settings.UNIMIND_LEARNING_RUNTIME = runtime
    settings.UNIMIND_ULR_PROTOTYPE = False
    settings.UNIMIND_DSH_ENABLED = False
    settings.UNIMIND_DSH_XIAOYU_ENABLED = True
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    bot, _ = Bot.objects.get_or_create(is_xiaoyu=True, defaults={'name': '小宇', 'bot_type': 'planner'})
    seen = []
    in_provider, finish = Event(), Event()

    def complete():
        seen.append(user_llm_override.get())
        in_provider.set()
        if not stream:
            assert finish.wait(timeout=10)

    def run_turn(*args, **kwargs):
        complete()
        return ANSWER, [], None, None, [], {}

    def post_provider(config, **request):
        assert config['base_url'] == ENDPOINT
        assert request['headers']['Authorization'] == f'Bearer {API_KEY}'
        complete()
        if request['json'].get('stream'):
            return provider_event_stream([{
                'model': MODEL, 'choices': [{'finish_reason': 'stop', 'delta': {'content': ANSWER}}],
            }])
        return provider_response()

    def reject_platform_request(*args, **kwargs):
        raise AssertionError('The custom chat must use its external provider transport')

    monkeypatch.setattr('ai_engine.service._session.post', reject_platform_request)
    if runtime == 'ulr':
        monkeypatch.setattr(ulr_runtime, 'run_turn', run_turn)
    else:
        monkeypatch.setattr('ai_engine.service.post_external_completion', post_provider)
        monkeypatch.setattr('ai_engine.tool_router.route_tools', lambda message, tools, **kwargs: tools)
        monkeypatch.setattr(trajectory_recorder, 'record_trajectory', lambda *args, **kwargs: None)
        monkeypatch.setattr(title_generator, 'sync_generate_title', lambda *args, **kwargs: None)
        monkeypatch.setattr(tasks.generate_conversation_title, 'delay', lambda *args, **kwargs: None)
    monkeypatch.setattr(xiaoyu_turn, 'schedule_conversation_title', lambda *args, **kwargs: None)
    monkeypatch.setattr(xiaoyu_turn, 'extract_memories_async', lambda *args, **kwargs: None)
    body = {'bot_id': bot.pk, 'message': '你好', 'request_id': str(uuid4()), 'conversation_id': str(uuid4())}

    with ThreadPoolExecutor(max_workers=2) as executor:
        monkeypatch.setattr(utils, '_THREAD_POOL', executor)
        url = '/api/ai/chat/stream/' if stream else '/api/ai/chat/'
        try:
            response = auth_client.post(url, body, format='json', headers=HEADERS, **LOCAL_REQUEST)
            assert response.status_code == 200, getattr(response, 'data', None)
            if stream:
                events = async_to_sync(consume_sse)(response)
                assert events[-1]['done'] and events[-1]['full_content'] == ANSWER
                assert API_KEY not in str(events)
            else:
                assert response.data['status'] == 'pending'
                assert in_provider.wait(timeout=5)
                competing = auth_client.post(url, {
                    **body, 'message': '下一条问题', 'request_id': str(uuid4()),
                }, format='json', headers=HEADERS, **LOCAL_REQUEST)
                assert competing.status_code == 409, competing.data
        finally:
            finish.set()

    assert seen == [parse_and_validate_user_llm_headers(HEADERS)]
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
    reservation = AIUsageReservation.objects.get(user=user, request_id=body['request_id'])
    assert reservation.status == 'succeeded' and reservation.unlimited and not reservation.uses_platform_quota
    assert reservation.response['full_content'] == ANSWER
    metadata = list(AIChatMessage.objects.filter(user=user).values_list('metadata', flat=True))
    assert API_KEY not in str((metadata, reservation.response))
