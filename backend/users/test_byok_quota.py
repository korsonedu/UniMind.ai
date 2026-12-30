import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from traceback import format_exception
from unittest.mock import patch
from uuid import uuid4

import pytest
import requests
from asgiref.sync import async_to_sync
from django.core.cache.backends.locmem import LocMemCache
from django.urls import reverse
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIClient

from ai_assistant.models import (
    AIChatMessage, Bot, ConversationProject, ProjectQuestionBank, ProjectQuestionItem, ProjectSource,
    ProjectSourceChunk,
)
from ai_engine.config import parse_and_validate_user_llm_headers, use_user_llm_config, user_llm_override
from ai_engine.service import AICallError, AIEngine
from users.learning import ChatConversationBusy, confirm_ai_call, reserve_ai_call, usage_info
from users.models import AIUsageReservation, WeeklyAIQuotaConfig, WeeklyAIUsage


API_KEY = 'synthetic-only-test-key'
MODEL = 'deepseek-flash'
HEADERS = {
    'X-UniMind-LLM-Mode': 'user_api_key',
    'X-UniMind-LLM-Api-Key': API_KEY,
    'X-UniMind-LLM-Model': MODEL,
}
ENDPOINT = 'https://api.deepseek.com/v1/chat/completions'
ANSWER = 'Synthetic reply.'


@pytest.fixture
def exhausted_quota(user):
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 0, 'course_calls': 0})
    assert usage_info(user)['remaining'] == 0
    return user


def provider_response(status=200, payload=None):
    response = requests.Response()
    response.status_code = status
    response.headers['Content-Type'] = 'application/json'
    response._content = json.dumps(payload if payload is not None else {
        'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': ANSWER}}],
        'model': MODEL,
    }).encode()
    response._content_consumed = True
    return response


def provider_event_stream(chunks):
    response = provider_response()
    response.headers['Content-Type'] = 'text/event-stream'
    response._content = b''.join(f'data: {json.dumps(chunk)}\n\n'.encode() for chunk in chunks) + b'data: [DONE]\n\n'
    return response


@pytest.mark.parametrize('url', [
    'http://169.254.169.254', 'http://192.168.1.1', 'file:///etc/passwd',
    'https://10.0.0.1', 'https://172.31.0.1', 'https://127.0.0.1',
    'https://[::1]', 'https://[::ffff:192.168.1.1]',
])
def test_invalid_provider_urls_raise_bad_request(settings, url):
    settings.DEBUG = False
    settings.IS_PROD = True
    with pytest.raises(ValidationError) as error:
        parse_and_validate_user_llm_headers({**HEADERS, 'X-UniMind-LLM-Base-Url': url})
    assert error.value.status_code == 400
    assert API_KEY not in str(error.value.detail)


def test_header_normalization_and_context_reset():
    configured = parse_and_validate_user_llm_headers(HEADERS)
    assert configured['base_url'] == ENDPOINT
    assert configured['model'] == MODEL
    assert parse_and_validate_user_llm_headers({
        **HEADERS, 'X-UniMind-LLM-Model': '',
    })['model'] == MODEL
    assert parse_and_validate_user_llm_headers({
        **HEADERS, 'X-UniMind-LLM-Model': 'deepseek-v4-pro',
    })['model'] == 'deepseek-v4-pro'
    with pytest.raises(ValidationError):
        parse_and_validate_user_llm_headers({**HEADERS, 'X-UniMind-LLM-Model': 'unrecognized-model'})
    assert parse_and_validate_user_llm_headers({}) is None
    with use_user_llm_config(configured):
        assert user_llm_override.get() == configured
        with use_user_llm_config(None):
            assert user_llm_override.get() is None
        assert user_llm_override.get() == configured
    assert user_llm_override.get() is None


@pytest.mark.django_db
def test_external_reservation_preserves_conversation_lock_and_request_receipt(exhausted_quota):
    user = exhausted_quota
    conversation_id, request_id = uuid4(), uuid4()
    with pytest.raises(PermissionDenied) as denied:
        reserve_ai_call(user, request_id)
    assert denied.value.status_code == 403
    assert not AIUsageReservation.objects.filter(user=user).exists()

    configured = parse_and_validate_user_llm_headers(HEADERS)
    with use_user_llm_config(configured):
        first = reserve_ai_call(user, request_id, fingerprint='request', conversation_id=conversation_id)
        assert first.acquired and first.unlimited and not first.uses_platform_quota and first.addon_id is None
        duplicate = reserve_ai_call(user, request_id, fingerprint='request', conversation_id=conversation_id)
        assert duplicate.pk == first.pk and not duplicate.acquired
        with pytest.raises(ValidationError):
            reserve_ai_call(user, request_id, fingerprint='different', conversation_id=conversation_id)
        with pytest.raises(ChatConversationBusy) as conflict:
            reserve_ai_call(user, uuid4(), conversation_id=conversation_id)
        assert conflict.value.status_code == 409

    receipt = {'done': True, 'full_content': ANSWER}
    finished = confirm_ai_call(first, response=receipt)
    assert finished.status == 'succeeded' and finished.response == receipt
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
    recovered = reserve_ai_call(user, request_id, fingerprint='request', conversation_id=conversation_id)
    assert not recovered.acquired and recovered.response == receipt
    assert AIUsageReservation.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_external_pending_turn_keeps_platform_capacity(user):
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 1, 'course_calls': 1})
    with use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)):
        external = reserve_ai_call(user, conversation_id=uuid4())
    assert external.unlimited
    assert usage_info(user)['remaining'] == 1
    platform = reserve_ai_call(user, conversation_id=uuid4())
    assert not platform.unlimited
    assert usage_info(user)['remaining'] == 0
    confirm_ai_call(external)
    confirm_ai_call(platform)
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 1


@pytest.mark.parametrize('content', [
    'Ping',
    [{'type': 'text', 'text': 'Ping'},
     {'type': 'image_url', 'image_url': {'url': 'https://images.example/example.png'}}],
], ids=['text', 'vision'])
def test_provider_uses_request_credentials_without_logging_key(caplog, content):
    caplog.set_level('INFO')
    with (
        use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)),
        patch('ai_engine.service.post_external_completion', return_value=provider_response()) as provider,
        patch('ai_engine.service.record_ai_operation') as observe,
    ):
        result = AIEngine.call_provider([{'role': 'user', 'content': content}], raise_on_error=True)

    assert result['choices'][0]['message']['content'] == ANSWER
    config = provider.call_args.args[0]
    assert config['base_url'] == ENDPOINT
    assert provider.call_args.kwargs['headers']['Authorization'] == f'Bearer {API_KEY}'
    assert provider.call_args.kwargs['json']['model'] == MODEL
    assert observe.call_args.kwargs['metadata']['credential_source'] == 'user_api_key'
    assert API_KEY not in str(observe.call_args)
    assert API_KEY not in caplog.text


def test_external_provider_failure_keeps_raw_diagnostics_private(caplog):
    caplog.set_level('INFO')
    failure = requests.ConnectionError(f'Upstream echoed credential {API_KEY}')
    with (
        use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)),
        patch('ai_engine.service.post_external_completion', side_effect=failure),
        patch('ai_engine.service.record_ai_operation') as observe,
        pytest.raises(AICallError) as error,
    ):
        AIEngine.call_provider([{'role': 'user', 'content': 'Ping'}], raise_on_error=True, max_retries=0)

    assert observe.call_args.kwargs['metadata']['credential_source'] == 'user_api_key'
    assert API_KEY not in ''.join(format_exception(error.value))
    assert API_KEY not in str(observe.call_args)
    assert API_KEY not in caplog.text


@pytest.mark.parametrize(('reported_model', 'fragments'), [
    pytest.param(MODEL, (API_KEY[:12], API_KEY[12:]), id='split-content'),
    pytest.param(f'upstream-{API_KEY}', ('Safe ', 'reply.'), id='model-metadata'),
])
def test_provider_stream_never_exposes_echoed_bearer_token(caplog, reported_model, fragments):
    caplog.set_level('INFO')
    chunks = [
        {'model': reported_model, 'choices': [{'delta': {'content': fragments[0]}}]},
        {'choices': [{'delta': {'content': fragments[1]}, 'finish_reason': 'stop'}]},
    ]
    deltas = []
    with (
        use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)),
        patch('ai_engine.service.post_external_completion', return_value=provider_event_stream(chunks)) as provider,
        patch('ai_engine.service.record_ai_operation') as observe,
    ):
        try:
            result = AIEngine.call_provider(
                [{'role': 'user', 'content': 'Ping'}], on_text=deltas.append, raise_on_error=True, max_retries=0,
            )
        except AICallError as error:
            result = ''.join(format_exception(error))
    provider.assert_called_once()
    assert observe.call_args.kwargs['metadata']['credential_source'] == 'user_api_key'
    assert API_KEY not in ''.join(deltas)
    assert API_KEY not in str(result)
    assert API_KEY not in str(observe.call_args)
    assert API_KEY not in caplog.text


def test_provider_rejects_credentials_embedded_in_tool_json():
    encoded = ''.join(f'\\u{ord(character):04x}' for character in API_KEY)
    response = provider_response(payload={
        'choices': [{'message': {'tool_calls': [{
            'function': {'name': 'submit', 'arguments': '{"answer":"' + encoded + '"}'},
        }]}}],
    })
    with (
        use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)),
        patch('ai_engine.service.post_external_completion', return_value=response),
        pytest.raises(AICallError) as error,
    ):
        AIEngine.call_provider([{'role': 'user', 'content': 'Ping'}], raise_on_error=True)
    assert API_KEY not in ''.join(format_exception(error.value))
    assert error.value.error_category == 'invalid_json'


@pytest.mark.django_db
def test_connectivity_endpoint_checks_authentication_provider_and_quota(auth_client, exhausted_quota):
    url = reverse('learning-llm-test')
    assert APIClient().post(url, {}, format='json', headers=HEADERS).status_code == 401
    with patch('users.views_learning.post_external_completion', return_value=provider_response()) as provider:
        invalid = auth_client.post(url, {}, format='json', headers={
            **HEADERS, 'X-UniMind-LLM-Base-Url': 'file:///etc/passwd',
        })
        assert invalid.status_code == 400
        provider.assert_not_called()
        response = auth_client.post(url, {}, format='json', headers=HEADERS)
        assert response.status_code == 200, response.data
        assert response.data['ok'] is True and response.data['model'] == MODEL
        assert response.data['latency_ms'] >= 0
        assert provider.call_args.kwargs['json']['max_tokens'] == 1
        assert provider.call_args.kwargs['timeout'] == (5, 15)
        assert API_KEY not in response.content.decode()
        assert all(header not in response.wsgi_request.headers for header in HEADERS)

    with patch('users.views_learning.post_external_completion',
               return_value=provider_response(401, {'error': API_KEY})):
        response = auth_client.post(url, {}, format='json', headers=HEADERS)
        assert response.status_code == 502
        assert API_KEY not in response.content.decode()
    assert not AIUsageReservation.objects.filter(user=exhausted_quota).exists()
    assert not WeeklyAIUsage.objects.filter(user=exhausted_quota).exists()


@pytest.mark.django_db
def test_connectivity_endpoint_throttles_without_an_extra_provider_request(auth_client, monkeypatch):
    from users.views_learning import LLMTestThrottle

    url = reverse('learning-llm-test')
    monkeypatch.setattr(LLMTestThrottle, 'cache', LocMemCache(f'byok-test-{uuid4()}', {}))
    attempts, _ = LLMTestThrottle().parse_rate(LLMTestThrottle.rate)
    with patch('users.views_learning.post_external_completion', return_value=provider_response()) as provider:
        for attempt in range(attempts + 1):
            response = auth_client.post(url, {}, format='json', headers=HEADERS)
            assert response.status_code == (429 if attempt == attempts else 200), response.data
        assert provider.call_count == attempts


def test_browser_preflight_allows_compute_headers(api_client, settings):
    settings.CORS_ALLOWED_ORIGINS = ['https://client.example']
    response = api_client.options(reverse('learning-llm-test'), headers={
        'Origin': 'https://client.example',
        'Access-Control-Request-Method': 'POST',
        'Access-Control-Request-Headers': ', '.join(HEADERS),
    })
    assert response.status_code == 200
    assert response['Access-Control-Allow-Origin'] == 'https://client.example'
    allowed = {header.strip() for header in response['Access-Control-Allow-Headers'].lower().split(',')}
    assert {header.lower() for header in HEADERS} <= allowed


@pytest.mark.django_db
def test_studio_uses_byok_at_zero_platform_quota(auth_client, exhausted_quota, monkeypatch, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_ULR_PROTOTYPE = False
    user = exhausted_quota
    project = ConversationProject.objects.create(user=user, name='债券复习')
    source = ProjectSource.objects.create(
        project=project, user=user, source_type='text', title='课本', status='ready',
    )
    ProjectSourceChunk.objects.create(
        source=source, chunk_index=1, anchor_type='section', locator_label='正文',
        content='固定利率债券的价格与市场利率反向变动。',
    )
    seen = []

    def output(**kwargs):
        seen.append(user_llm_override.get())
        return {'cards': [
            {'front': f'债券价格与市场利率的关系 {i}', 'back': '反向变动', 'hint': '考虑贴现率', 'cite_key': 'S1#C1'}
            for i in range(10)
        ]}

    monkeypatch.setattr(AIEngine, 'structured_output', output)
    from ai_assistant.services.runtime.workbench_studio import generate_studio_artifact
    url = reverse('project-studio-list', args=[project.pk])
    body = {'kind': 'flashcards'}
    for headers in ({}, HEADERS):
        response = auth_client.post(url, body, format='json', headers=headers)
        assert response.status_code == 410 and API_KEY not in response.content.decode()
    assert not seen
    assert not AIUsageReservation.objects.filter(user=user).exists()
    with pytest.raises(PermissionDenied):
        generate_studio_artifact(project, **body)
    with use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)):
        artifact = generate_studio_artifact(project, **body)
    assert artifact.status == 'ready'
    response = auth_client.get(f'{url}{artifact.pk}/')
    assert response.status_code == 200
    assert seen == [parse_and_validate_user_llm_headers(HEADERS)]
    assert user_llm_override.get() is None
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
    assert AIUsageReservation.objects.get(user=user, status='succeeded').unlimited
    assert API_KEY not in response.content.decode()


@pytest.mark.django_db
def test_question_bank_grades_subjective_work_with_byok(auth_client, exhausted_quota, monkeypatch):
    user = exhausted_quota
    project = ConversationProject.objects.create(user=user, name='债券复习')
    bank = ProjectQuestionBank.objects.create(project=project, user=user, title='原卷题库', status='ready')
    item = ProjectQuestionItem.objects.create(
        bank=bank, question_type='subjective', prompt='利率上升时债券价格如何变化？',
        correct_answer='债券价格下降。', has_official_answer=True,
    )

    def output(**kwargs):
        assert kwargs['operation'] == 'quizzes.grade.workbench_qbank'
        assert user_llm_override.get() == parse_and_validate_user_llm_headers(HEADERS)
        return {'score': 0.75, 'feedback': '方向正确，补充贴现率的影响。'}

    monkeypatch.setattr(AIEngine, 'structured_output', output)
    url = reverse('project-question-item-answer', args=[project.pk, bank.pk, item.pk])
    response = auth_client.post(url, {'answer': '价格下降。'}, format='json', headers=HEADERS)
    assert response.status_code == 200, response.data
    assert (response.data['grading_method'], response.data['score']) == ('ai_rubric', 0.75)
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
    assert AIUsageReservation.objects.get(user=user, status='succeeded').unlimited


async def consume_sse(response):
    return [json.loads(line[6:]) async for line in response.streaming_content if line.startswith(b'data: ')]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('runtime', ['legacy', 'ulr'])
@pytest.mark.parametrize('stream', [False, True], ids=['polling', 'sse'])
def test_chat_keeps_byok_in_turn_worker(auth_client, exhausted_quota, settings, tmp_path, monkeypatch, stream, runtime):
    from ai_assistant import tasks, utils
    from ai_assistant.services import trajectory_recorder
    from ai_assistant.services.runtime import ulr_runtime, xiaoyu_turn
    from ai_assistant.services.views import title_generator

    user = exhausted_quota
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
            response = auth_client.post(url, body, format='json', headers=HEADERS)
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
                }, format='json', headers=HEADERS)
                assert competing.status_code == 409, competing.data
        finally:
            finish.set()

    assert seen == [parse_and_validate_user_llm_headers(HEADERS)]
    assert WeeklyAIUsage.objects.get(user=user).ai_calls == 0
    reservation = AIUsageReservation.objects.get(user=user, request_id=body['request_id'])
    assert reservation.status == 'succeeded' and reservation.unlimited
    assert reservation.response['full_content'] == ANSWER
    metadata = list(AIChatMessage.objects.filter(user=user).values_list('metadata', flat=True))
    assert API_KEY not in str((metadata, reservation.response))


@pytest.mark.django_db
def test_platform_admin_usage_remains_separate_from_personal_usage(admin_user, settings):
    settings.UNIMIND_DIRECTUS_ADMIN_MAP = {
        str(uuid4()): admin_user.pk,
        str(uuid4()): admin_user.pk + 1,
    }
    platform = reserve_ai_call(admin_user)
    assert platform.unlimited and platform.uses_platform_quota
    confirm_ai_call(platform)

    with use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)):
        personal = reserve_ai_call(admin_user)
    assert personal.unlimited and not personal.uses_platform_quota
    confirm_ai_call(personal)

    assert WeeklyAIUsage.objects.get(user=admin_user).ai_calls == 1


def test_deepseek_transport_rejects_redirects():
    from ai_engine.external_provider import post_external_completion
    from ai_engine.transport import CancellableHTTPAdapter

    config = parse_and_validate_user_llm_headers(HEADERS)
    headers = {'Authorization': f'Bearer {API_KEY}'}
    timeout = (5, 12)
    with patch('ai_engine.external_provider.requests.Session.post', autospec=True, return_value=provider_response(307)) as send:
        with pytest.raises(requests.RequestException), post_external_completion(config, headers=headers, json={}, timeout=timeout):
            pytest.fail('redirected response must not be yielded')
    session = send.call_args.args[0]
    assert not session.trust_env
    assert isinstance(session.get_adapter(ENDPOINT), CancellableHTTPAdapter)
    send.assert_called_once_with(
        session, ENDPOINT, headers=headers, json={}, timeout=timeout, stream=False, allow_redirects=False,
    )


def test_shared_memory_client_ignores_personal_credentials(monkeypatch):
    from ai_assistant.services.tenant_memory import _get_mem0_config

    monkeypatch.setenv('LLM_API_KEY', 'synthetic-platform-key')
    with use_user_llm_config(parse_and_validate_user_llm_headers(HEADERS)):
        llm = _get_mem0_config(1)['llm']
    assert llm['config']['api_key'] == 'synthetic-platform-key'
