"""Streaming provider errors through the build runner and ORM."""

import pytest

from ai_engine.ai_service import AIService
from ai_engine.service import AICallError
from knowledge_builder.exceptions import AIResponseError
from knowledge_builder.pipeline import create_build, run_build


pytestmark = pytest.mark.django_db


def assert_failed(build, message):
    build.refresh_from_db()
    assert build.status == 'FAILED'
    assert build.current_stage == 'streaming_seed'
    assert message in build.error_message
    assert not build.modules.exists() and not build.atoms.exists() and not build.blocks.exists()


def test_ai_failure_is_rethrown_and_recorded(monkeypatch):
    failure = RuntimeError('semantic service unavailable')

    def fail(**kwargs):
        assert kwargs['raise_on_error'] is True
        assert kwargs['tool_name'] == 'streaming_seed'
        raise failure

    monkeypatch.setattr(AIService, 'structured_output', fail)
    build = create_build('微积分极限与连续性')
    with pytest.raises(RuntimeError) as raised:
        run_build(build.pk)
    assert raised.value is failure
    assert_failed(build, 'semantic service unavailable')


def test_service_failure_becomes_typed_domain_error(monkeypatch, caplog):
    failure = AICallError('provider rejected the request', upstream_status=503, request_id='kb-test-request')

    def fail(**kwargs):
        assert kwargs['raise_on_error'] is True
        assert kwargs['tool_name'] == 'streaming_seed'
        raise failure

    monkeypatch.setattr('knowledge_builder.llm_runtime.sleep', lambda delay: None)
    monkeypatch.setattr(AIService, 'structured_output', fail)
    build = create_build('微积分极限与连续性')
    with pytest.raises(AIResponseError, match='provider rejected') as raised:
        run_build(build.pk)
    assert raised.value.__cause__ is failure
    assert raised.value.request_id == failure.request_id
    assert 'request_id=kb-test-request' in caplog.text
    assert_failed(build, 'AIResponseError')
