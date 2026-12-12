import pytest
from django.conf import LazySettings
from django.core.exceptions import ImproperlyConfigured

from ai_engine.config import (
    XIAOYU_ARTIFACT_GENERATE,
    effective_llm_config,
    get_model_for_task,
    get_vision_model_for_task,
    instance_codex_config,
    model_provider_configured,
    use_user_llm_config,
)


@pytest.fixture
def codex_instance(settings):
    settings.DEBUG = True
    settings.IS_PROD = False
    settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LOCAL_CODEX_INSTANCE_URL = 'http://127.0.0.1:19231/v1'
    settings.UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN = 'fixture_bridge_token_for_local_codex42'
    return settings


def test_instance_overrides_both_user_and_dedicated_platform_model_routes(codex_instance, monkeypatch):
    monkeypatch.setenv('LLM_API_KEY', 'platform-key')
    monkeypatch.setenv('AI_VISION_API_KEY', 'vision-key')
    monkeypatch.setenv('UNIMIND_XIAOYU_ARTIFACT_GLM_API_KEY', 'artifact-key')
    config = instance_codex_config()
    assert config == {
        'mode': 'local_codex',
        'api_key': codex_instance.UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN,
        'base_url': 'http://127.0.0.1:19231/v1/chat/completions',
        'model': 'codex',
    }
    assert effective_llm_config() == config
    assert model_provider_configured()

    with use_user_llm_config({'mode': 'user_api_key', 'api_key': 'request-key'}):
        assert effective_llm_config() == config
        for selected in (
            get_model_for_task('assistant.chat.planner'),
            get_model_for_task(XIAOYU_ARTIFACT_GENERATE),
            get_vision_model_for_task('assistant.chat.planner'),
            get_vision_model_for_task(XIAOYU_ARTIFACT_GENERATE),
        ):
            assert selected['credential_source'] == 'local_codex'
            assert selected['api_key'] == config['api_key']
            assert selected['base_url'] == config['base_url']
            assert selected['model'] == 'codex'


@pytest.mark.parametrize(
    ('name', 'invalid'),
    [
        ('UNIMIND_LOCAL_CODEX_INSTANCE_URL', ''),
        ('UNIMIND_LOCAL_CODEX_INSTANCE_URL', 'https://provider.example/v1'),
        ('UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN', ''),
        ('UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED', False),
        ('UNIMIND_LEARNING_RUNTIME', 'legacy'),
        ('DEBUG', False),
        ('IS_PROD', True),
    ],
)
def test_incomplete_or_invalid_instance_fails_closed(codex_instance, monkeypatch, name, invalid):
    monkeypatch.setenv('LLM_API_KEY', 'platform-key')
    setattr(codex_instance, name, invalid)
    with pytest.raises(ImproperlyConfigured):
        get_model_for_task()


def test_offline_model_config_without_a_django_settings_module(monkeypatch):
    monkeypatch.delenv('DJANGO_SETTINGS_MODULE', raising=False)
    monkeypatch.setattr('ai_engine.config.settings', LazySettings())
    monkeypatch.setenv('LLM_MODEL', 'offline-model')
    monkeypatch.setenv('UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN', 'unused_offline_instance_fixture_token42')

    assert instance_codex_config() is None
    assert get_model_for_task()['model'] == 'offline-model'


def test_knowledge_draft_custom_compute_uses_native_projection_and_keeps_diagnostics(codex_instance, monkeypatch):
    import json

    from knowledge_builder.exceptions import AIResponseError
    from knowledge_builder.prompts import ask

    codex_instance.UNIMIND_DSH_GENERATION_ENABLED = True
    draft = {'remove': [], 'upsert': [{
        'from_atom': 'B01-A1', 'to_atom': 'B01-A2', 'edge_strength': 'strong',
        'relation_label': '前置', 'rationale': '先识别 IP 前缀，再选择路由。',
        'confidence': 0.9, 'similarity': 0,
    }]}
    arguments = json.dumps(draft)

    def provider(config, *, json, attempt, **_):
        assert config['model'] == 'codex' and config['credential_source'] == 'local_codex'
        assert attempt.trace['request_id'] == 'codex-draft-test'
        tool, = json['tools']
        assert tool['function']['name'] == 'repair_block_edges'
        assert 'similarity' not in tool['function']['parameters']['properties']['upsert']['items']['properties']
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'fixture-call', 'function': {'name': 'repair_block_edges', 'arguments': arguments},
        }]}}]}

    monkeypatch.setattr('ai_engine.service.run_codex_execution', provider)
    options = dict(operation='knowledge_tree_block', max_attempts=1, request_id='codex-draft-test')
    assert ask('repair_block_edges', {'subject': '网络'}, **options) == draft
    arguments = '{"upsert":'
    with pytest.raises(AIResponseError) as error:
        ask('repair_block_edges', {'subject': '网络'}, **options)
    assert error.value.error_category == 'json_syntax_error'
    assert error.value.request_id == 'codex-draft-test'
