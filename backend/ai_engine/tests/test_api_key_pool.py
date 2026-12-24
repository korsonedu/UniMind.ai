import json
import sys
import traceback
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest
import requests

from ai_assistant.services.runtime.ulr_structured import StructuredProviderFailure
from ai_engine import config
from ai_engine.circuit_breaker import AICircuitBreaker
from ai_engine.service import AICallError, AIEngine
from ai_engine.tests.test_provider_timeouts import DONE, MESSAGES, _delta, provider
from ai_engine.tests.test_structured_provider_reliability import call_payload, send_json
from knowledge_builder.prompts import ask
from knowledge_builder.public_asset_discovery import DeepSeekSearchProvider


PRIMARY = 'fixture-platform-key-primary'
BACKUP = 'fixture-platform-key-backup'


@pytest.fixture(autouse=True)
def key_pool(monkeypatch, settings):
    config.reset_api_key_pool_state()
    settings.UNIMIND_LOCAL_CODEX_INSTANCE_URL = ''
    settings.UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN = ''
    monkeypatch.setenv('LLM_API_KEYS', f'{PRIMARY}, {BACKUP}')
    yield
    config.reset_api_key_pool_state()


def test_text_and_vision_pool_configuration(monkeypatch):
    monkeypatch.setenv('LLM_API_KEYS', f' {PRIMARY}; {BACKUP}\n{PRIMARY},\tthird  ')
    monkeypatch.setenv('LLM_API_KEY', 'single-key')
    monkeypatch.setenv('AI_VISION_API_KEYS', 'vision-one\tvision-two;vision-one')
    monkeypatch.setenv('AI_VISION_API_KEY', 'vision-single')

    text = config.get_model_for_task()
    assert text['api_key'] == PRIMARY
    assert text['api_keys'] == (PRIMARY, BACKUP, 'third')
    vision = config.get_vision_model_for_task()
    assert vision['api_key'] == 'vision-one'
    assert vision['api_keys'] == ('vision-one', 'vision-two')

    monkeypatch.setenv('AI_VISION_API_KEYS', ', ; ')
    assert config.get_vision_model_for_task()['api_keys'] == ('vision-single',)
    monkeypatch.delenv('AI_VISION_API_KEY')
    assert config.get_vision_model_for_task()['api_keys'] == text['api_keys']
    monkeypatch.setenv('LLM_API_KEYS', '\t;,')
    assert config.get_model_for_task()['api_keys'] == ('single-key',)
    monkeypatch.delenv('LLM_API_KEY')
    assert config.get_model_for_task()['api_keys'] == ()
    assert config.get_model_for_task()['api_key'] == ''


def test_billing_cooldown_survives_worker_restart(settings):
    settings.IS_PROD = True
    config.mark_api_key_unavailable(PRIMARY, status_code=402)
    config.reset_api_key_pool_state()
    assert config.ordered_api_keys((PRIMARY, BACKUP)) == [BACKUP, PRIMARY]


def test_round_robin_tracks_each_pool_and_recovers_on_expiry(monkeypatch):
    now = 100.0
    monkeypatch.setattr(config, 'time', SimpleNamespace(monotonic=lambda: now))
    text = (PRIMARY, BACKUP, 'third')
    vision = ('vision-one', 'vision-two')
    assert config.ordered_api_keys(text) == [PRIMARY, BACKUP, 'third']
    assert config.ordered_api_keys(vision) == list(vision)
    assert config.ordered_api_keys(text) == [BACKUP, 'third', PRIMARY]
    assert config.ordered_api_keys(vision) == list(reversed(vision))

    config.mark_api_key_unavailable(PRIMARY, status_code=402)
    config.mark_api_key_unavailable(BACKUP, status_code=429)
    assert config.ordered_api_keys(text) == ['third', BACKUP, PRIMARY]
    now += 1
    config.mark_api_key_unavailable('third', status_code=401)
    assert config.ordered_api_keys(text) == [BACKUP, PRIMARY, 'third']
    now = 159.9
    assert config.ordered_api_keys((BACKUP, 'fresh')) == ['fresh', BACKUP]
    now = 160
    assert config.ordered_api_keys((BACKUP, 'fresh')) == [BACKUP, 'fresh']
    now = 1899.9
    assert config.ordered_api_keys((PRIMARY, 'fresh')) == ['fresh', PRIMARY]
    now = 1900
    assert config.ordered_api_keys((PRIMARY, 'fresh')) == [PRIMARY, 'fresh']
    assert config.ordered_api_keys(('third', 'fresh')) == ['fresh', 'third']
    now = 1901
    assert config.ordered_api_keys(('third', 'fresh')) == ['third', 'fresh']
    config.reset_api_key_pool_state()
    assert config.ordered_api_keys(text) == list(text)


@pytest.mark.parametrize('status', [401, 402, 429])
@pytest.mark.parametrize('entry', ['provider', 'chat', 'stream', 'knowledge_builder'])
def test_key_failover_reaches_existing_entry_points(provider, settings, caplog, status, entry):
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.AI_STRICT_TOOL_SCHEMA_ENABLED = True
    expected = {'alignments': []} if entry == 'knowledge_builder' else 'Pong'
    seen, events = [], []

    def script(handler, body):
        auth = handler.headers['Authorization']
        seen.append(auth)
        if auth == f'Bearer {PRIMARY}':
            send_json(handler, status, {'error': {'message': PRIMARY}}, retry_after=3600)
            return
        if entry == 'knowledge_builder':
            assert body['stream'] is True
            assert body['tools'][0]['function']['strict'] is True
            send_json(handler, 200, call_payload(json.dumps(expected), name='source_tree_align'))
        elif entry == 'stream':
            assert body['stream'] is True
            handler.begin_sse()
            handler.wfile.write(_delta({'content': expected}, 'stop') + DONE)
        else:
            send_json(handler, 200, {'choices': [{'finish_reason': 'stop', 'message': {'content': expected}}]})

    def invoke():
        if entry == 'knowledge_builder':
            return ask('source_tree_align', {'subject': '网络'}, operation='knowledge_builder_source_align', max_attempts=1)
        if entry == 'stream':
            result = AIEngine.call_ai_with_streaming_tools(
                MESSAGES, [], None, on_step=events.append, raise_on_error=True,
            )
            return result['content']
        if entry == 'chat':
            result = AIEngine.call_ai(MESSAGES, raise_on_error=True)
        else:
            result = AIEngine.call_provider(MESSAGES, max_retries=0, raise_on_error=True)
        return result['choices'][0]['message']['content']

    with provider(script) as observe:
        assert invoke() == expected
        assert seen == [f'Bearer {PRIMARY}', f'Bearer {BACKUP}']
        assert invoke() == expected

    assert seen == [f'Bearer {PRIMARY}', f'Bearer {BACKUP}', f'Bearer {BACKUP}']
    assert AICircuitBreaker.check.call_count == 2
    assert AICircuitBreaker.record_success.call_count == 2
    AICircuitBreaker.record_failure.assert_not_called()
    assert all(call.kwargs['metadata']['attempts'] == 1 for call in observe.call_args_list)
    assert f'status={status}' in caplog.text
    assert PRIMARY not in caplog.text and BACKUP not in caplog.text
    if entry == 'stream':
        assert [event['delta'] for event in events if event['type'] == 'text_delta'] == ['Pong', 'Pong']


@pytest.mark.parametrize('status', [401, 402, 429])
def test_exhaustion_records_one_failure_and_hides_provider_error_text(provider, caplog, status):
    seen = []

    def script(handler, _body):
        auth = handler.headers['Authorization']
        seen.append(auth)
        handler.send_response(status, f'Provider echoed {auth}')
        handler.send_header('Content-Length', '0')
        handler.end_headers()

    with provider(script) as observe, pytest.raises(AICallError) as raised:
        AIEngine.call_provider(MESSAGES, max_retries=2, raise_on_error=True)

    assert seen == [f'Bearer {PRIMARY}', f'Bearer {BACKUP}']
    AICircuitBreaker.record_failure.assert_called_once()
    AICircuitBreaker.record_success.assert_not_called()
    assert raised.value.upstream_status == status
    assert observe.call_args.kwargs['metadata']['status'] == status
    trace = ''.join(traceback.format_exception(raised.value))
    assert PRIMARY not in trace + caplog.text and BACKUP not in trace + caplog.text


def test_key_switch_preserves_the_normal_retry_budget_and_reuses_the_backup(provider):
    seen = []

    def script(handler, _body):
        seen.append(handler.headers['Authorization'])
        status = {1: 402, 2: 503}.get(len(seen))
        if status is not None:
            send_json(handler, status, {'error': {}}, retry_after=0)
        else:
            send_json(handler, 200, {'choices': [{'message': {'content': 'Pong'}, 'finish_reason': 'stop'}]})

    with provider(script) as observe:
        result = AIEngine.call_provider(MESSAGES, max_retries=1, raise_on_error=True)

    assert result['choices'][0]['message']['content'] == 'Pong'
    assert seen == [f'Bearer {PRIMARY}', f'Bearer {BACKUP}', f'Bearer {BACKUP}']
    assert observe.call_args.kwargs['metadata']['attempts'] == 2
    AICircuitBreaker.record_failure.assert_called_once()  # The 503 on the backup.


@pytest.mark.parametrize('source', ['user_api_key', 'local_codex'])
def test_external_compute_never_uses_platform_or_vision_keys(monkeypatch, settings, source):
    monkeypatch.setenv('AI_VISION_API_KEYS', 'fixture-vision-key')
    private = {'mode': source, 'api_key': 'fixture-private-compute-key-123456', 'model': 'private-model',
               'base_url': 'https://api.deepseek.com/v1/chat/completions'}
    if source == 'local_codex':
        settings.DEBUG = True
        settings.IS_PROD = False
        settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
        settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
        settings.UNIMIND_LOCAL_CODEX_INSTANCE_URL = 'http://127.0.0.1:23456/v1'
        settings.UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN = private['api_key']
    platform = Mock()
    mark = Mock()
    response = requests.Response()
    response.status_code = 402
    response._content = b'{}'
    response._content_consumed = True
    external = Mock(return_value=response)
    monkeypatch.setattr('ai_engine.service._session.post', platform)
    monkeypatch.setattr('ai_engine.service.post_external_completion', external)
    monkeypatch.setattr('ai_engine.service.mark_api_key_unavailable', mark)

    with config.use_user_llm_config(private):
        assert config.effective_llm_config()['mode'] == source
        for selected in (config.get_model_for_task(), config.get_vision_model_for_task()):
            assert selected['credential_source'] == source
            assert selected['api_keys'] == (private['api_key'],)
        with pytest.raises(AICallError) as raised:
            AIEngine.call_provider(MESSAGES, max_retries=3, raise_on_error=True)

    assert raised.value.upstream_status == 402
    external.assert_called_once()
    assert external.call_args.kwargs['headers']['Authorization'] == f"Bearer {private['api_key']}"
    platform.assert_not_called()
    mark.assert_not_called()


@pytest.mark.parametrize('status', [401, 402, 429])
def test_deepseek_public_search_and_fetch_share_key_cooldown(status, caplog):
    seen = []

    def post(url, *, headers, **_kwargs):
        auth = headers['Authorization']
        seen.append((url.rsplit('/', 1)[-1], auth))
        if auth == f'Bearer {PRIMARY}':
            return httpx.Response(status, json={'error': PRIMARY}, request=httpx.Request('POST', url, headers=headers))
        return {'results': [{'title': 'Example', 'url': 'https://example.com/'}]}

    search = DeepSeekSearchProvider(post)
    assert search.search('test')[0]['title'] == 'Example'
    assert search.fetch('https://example.com/')['results'][0]['title'] == 'Example'
    assert seen == [('search', f'Bearer {PRIMARY}'), ('search', f'Bearer {BACKUP}'), ('fetch', f'Bearer {BACKUP}')]
    assert f'status={status}' in caplog.text
    assert PRIMARY not in caplog.text and BACKUP not in caplog.text


@pytest.mark.parametrize('exhausted', [False, True])
def test_legacy_knowledge_collector_shares_worker_key_failures(monkeypatch, settings, tmp_path, caplog, exhausted):
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_ULR_PROTOTYPE = False
    settings.UNIMIND_DSH_GENERATION_ENABLED = True
    settings.UNIMIND_DSH_PYTHON = sys.executable
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_DSH_FIXTURE_URL = ''
    monkeypatch.setenv('LLM_BASE_URL', config.DEFAULT_BASE_URL)
    seen = []

    def communicate(payload, **_kwargs):
        keys = json.loads(payload)['model']['api_keys']
        seen.append(keys)
        response = {'status': 200, 'result': {'alignments': []}}
        if exhausted:
            response = {'status': 503, 'code': 'INCOMPLETE_TASK', 'key_failures': [[0, 401], [1, 402]]}
        elif keys[0] == PRIMARY:
            response['key_failures'] = [[0, 402]]
        return json.dumps(response).encode(), b''

    popen = MagicMock()
    popen.return_value.__enter__.return_value = Mock(returncode=0, communicate=communicate)
    monkeypatch.setattr('ai_assistant.services.runtime.fixed_tasks.subprocess.Popen', popen)
    record_failure = Mock()
    monkeypatch.setattr(AICircuitBreaker, 'record_failure', record_failure)

    def invoke():
        return ask('source_tree_align', {'subject': '网络'}, operation='knowledge_builder_source_align', max_attempts=1)

    if exhausted:
        with pytest.raises(StructuredProviderFailure) as raised:
            invoke()
        assert raised.value.upstream_status == 402
        assert seen == [[PRIMARY, BACKUP]]
        record_failure.assert_called_once()
    else:
        assert invoke() == invoke() == {'alignments': []}
        assert seen == [[PRIMARY, BACKUP], [BACKUP, PRIMARY]]
        record_failure.assert_not_called()
    assert 'status=402' in caplog.text
    assert PRIMARY not in caplog.text and BACKUP not in caplog.text
