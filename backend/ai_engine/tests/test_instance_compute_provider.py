import json
import logging
from unittest.mock import patch
from uuid import UUID

import httpx
import pytest
import requests

from ai_engine.observability import observe_background
from ai_engine.service import AIEngine
from knowledge_builder.embedding_client import _request_batch


INSTANCE_URL = 'http://127.0.0.1:23456/v1/chat/completions'
INSTANCE_TOKEN = 'fixture-local-instance-proxy-bearer-token'


@pytest.fixture
def local_instance(settings, monkeypatch):
    settings.DEBUG = True
    settings.IS_PROD = False
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_LOCAL_CODEX_BRIDGE_ENABLED = True
    settings.UNIMIND_LOCAL_CODEX_INSTANCE_URL = INSTANCE_URL
    settings.UNIMIND_LOCAL_CODEX_INSTANCE_TOKEN = INSTANCE_TOKEN
    monkeypatch.delenv('LLM_API_KEY', raising=False)


@pytest.mark.parametrize('stream', [False, True])
def test_background_generation_uses_instance_transport(local_instance, caplog, stream):
    messages = [{'role': 'user', 'content': 'Ping'}]
    chunks = []
    response = requests.Response()
    response.status_code = 200
    if stream:
        response._content = (
            b'data: {"choices":[{"delta":{"content":"Pong"},"finish_reason":"stop"}]}\n\n'
            b'data: [DONE]\n\n'
        )
    else:
        response._content = json.dumps({
            'choices': [{'finish_reason': 'stop', 'message': {'content': 'Pong'}}],
        }).encode()
    response._content_consumed = True

    with (
        observe_background('ulr', 'background-job'),
        caplog.at_level(logging.INFO, logger='ai_engine.observability'),
        patch('ai_engine.service._session.post') as platform,
        patch('ai_engine.service.post_external_completion', return_value=response) as provider,
    ):
        reply = AIEngine.call_provider(
            messages, operation='knowledge_tree_dispatch', raise_on_error=True,
            on_text=chunks.append if stream else None,
        )

    assert reply['choices'][0]['message']['content'] == 'Pong'
    assert chunks == (['Pong'] if stream else [])
    platform.assert_not_called()
    provider.assert_called_once()
    assert provider.call_args.args[0]['base_url'] == INSTANCE_URL
    assert provider.call_args.kwargs['headers']['Authorization'] == f'Bearer {INSTANCE_TOKEN}'
    assert provider.call_args.kwargs['json']['model'] == 'codex'
    assert 'thinking' not in provider.call_args.kwargs['json']
    assert 'max_completion_tokens' not in provider.call_args.kwargs['json']
    assert provider.call_args.kwargs['json'].get('stream', False) is stream
    assert provider.call_args.kwargs['stream'] is True
    assert provider.call_args.kwargs['timeout'] == (5, 30)
    execution_id = provider.call_args.kwargs['headers']['X-UniMind-Execution-Id']
    assert UUID(execution_id).version == 4
    assert execution_id in caplog.text
    assert "'credential_source': 'local_codex'" in caplog.text
    assert INSTANCE_TOKEN not in caplog.text


def test_embedding_retains_platform_source_in_local_instance(local_instance, caplog, monkeypatch):
    from ai_engine import config

    endpoint = 'https://embedding.example/v1'
    monkeypatch.setattr(config, 'EMBEDDING_BASE_URL', endpoint)
    monkeypatch.setattr(config, 'EMBEDDING_DIMENSIONS', 2)
    monkeypatch.setattr(config, 'EMBEDDING_API_KEY', 'fixture-separate-embedding-key')
    response = httpx.Response(
        200, request=httpx.Request('POST', f'{endpoint}/embeddings'),
        json={'data': [{'index': 0, 'embedding': [1, 0]}]},
    )

    with (
        observe_background('ulr', 'background-job'),
        caplog.at_level(logging.INFO, logger='ai_engine.observability'),
        patch('knowledge_builder.embedding_client.httpx.post', return_value=response) as embedder,
    ):
        vectors = _request_batch(['chapter title'])

    assert vectors.tolist() == [[1, 0]]
    assert embedder.call_args.args[0] == f'{endpoint}/embeddings'
    assert embedder.call_args.kwargs['headers']['Authorization'] == 'Bearer fixture-separate-embedding-key'
    assert "'credential_source': 'platform'" in caplog.text
    assert INSTANCE_TOKEN not in caplog.text
