"""Focused internal-generation routing checks; no model provider or real data."""
from time import monotonic
from unittest.mock import patch

import pytest

from ai_engine.service import AIEngine
from ai_assistant.services.dsh_runtime import DshUnavailable
from ai_assistant.services.runtime.ulr_structured import KNOWLEDGE_TREE_COLLECTORS


def test_internal_generation_uses_dsh_without_legacy_fallback(settings):
    settings.UNIMIND_DSH_GENERATION_ENABLED = True
    schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok']}
    messages = [{'role': 'user', 'content': '合成材料'}]
    with patch('ai_assistant.services.dsh_generation.generate', return_value={'ok': True}) as generate:
        assert AIEngine.structured_output(messages, schema, operation='courses.generate_outline') == {'ok': True}
        assert generate.call_args.kwargs['schema'] == schema
    with patch('ai_assistant.services.dsh_generation.generate', return_value={'text': '合成说明'}):
        result = AIEngine.call_ai(messages, operation='notes.understanding')
        assert result['choices'][0]['message']['content'] == '合成说明'
    with patch('ai_assistant.services.dsh_generation.generate', side_effect=DshUnavailable()), patch('ai_engine.service._session.post') as legacy:
        with pytest.raises(DshUnavailable):
            AIEngine.call_ai(messages, operation='memory.analyze_profile')
        legacy.assert_not_called()
    with patch('ai_engine.service._session.post') as legacy:
        with pytest.raises(DshUnavailable):
            AIEngine.call_ai_with_streaming_tools(messages, [], None, operation='assistant.chat.planner')
        legacy.assert_not_called()


def test_native_generation_rejects_incomplete_text_and_invalid_arrays(settings):
    from ai_assistant.services.dsh_scope import current_execution, generation_scope
    from ai_assistant.services.ulr_structured import InvalidStructuredOutput

    settings.DEBUG = False
    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    messages = [{'role': 'system', 'content': '只提取给定事实。'}, {'role': 'user', 'content': '合成材料'}]
    response = {'choices': [{'finish_reason': 'length', 'message': {'content': '{"partial": true}'}}]}
    with patch.object(AIEngine, 'call_provider', return_value=response) as provider:
        assert AIEngine.call_ai(messages, operation='notes.understanding', _response_format={'type': 'json_object'}) is None
        assert provider.call_args.args[8] == {'type': 'json_object'}
        assert provider.call_args.kwargs['max_retries'] == 0

    def cancelled_result(*args, **kwargs):
        current_execution()['cancelled'].set()
        return {'choices': [{'finish_reason': 'stop', 'message': {'content': '任务退出后的合成结果'}}]}

    with generation_scope(), patch.object(AIEngine, 'call_provider', side_effect=cancelled_result) as provider:
        with pytest.raises(DshUnavailable):
            AIEngine.call_ai(messages, operation='notes.understanding')
        provider.assert_called_once()

    schema = {'type': 'array', 'items': {'type': 'integer', 'minimum': 0}}
    invalid = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
        'function': {'name': 'emit_items', 'arguments': '{"items": [-1]}'},
    }]}}]}
    with patch.object(AIEngine, 'call_provider', return_value=invalid) as provider, \
            patch('ai_assistant.services.dsh_generation.generate') as legacy:
        with pytest.raises(InvalidStructuredOutput, match='minimum'):
            AIEngine.structured_output(messages, schema, tool_name='emit_items', raise_on_error=True)
        provider.assert_called_once()
        assert provider.call_args.args[0] == messages
        legacy.assert_not_called()


@pytest.fixture
def collect_block():
    from ai_assistant.services.runtime.ulr_structured import collect_messages

    def collect(**kwargs):
        return collect_messages([{'role': 'user', 'content': '合成材料'}], operation='knowledge_tree_block',
            name='submit_block', schema={'type': 'object', 'properties': {'score': {'type': 'number'}},
                                         'required': ['score']}, max_tokens=32, temperature=0, **kwargs)

    return collect


def _block_tool_result(arguments, finish_reason='tool_calls'):
    return {'choices': [{'finish_reason': finish_reason, 'message': {'tool_calls': [{
        'function': {'name': 'submit_block', 'arguments': arguments},
    }]}}]}


def test_collector_streams_and_uses_the_earliest_upstream_deadline(collect_block):
    from ai_assistant.services.dsh_scope import current_execution, generation_scope
    from ai_assistant.services.runtime.ulr_structured import StructuredProviderFailure

    valid = _block_tool_result('{"score": 1}')
    with patch.object(AIEngine, 'call_provider', return_value=valid) as provider:
        assert collect_block() == {'score': 1}
        assert provider.call_args.kwargs['deadline'] is None
        assert provider.call_args.kwargs['stream'] is True
        assert provider.call_args.kwargs['max_retries'] == 0
        assert 'timeout_seconds' not in provider.call_args.kwargs

        with generation_scope():
            scope_deadline = current_execution()['deadline']
            collect_block(deadline=scope_deadline + 60)
            assert provider.call_args.kwargs['deadline'] == scope_deadline
            collect_block(deadline=scope_deadline - 60)
            assert provider.call_args.kwargs['deadline'] == scope_deadline - 60

        provider.reset_mock()
        with pytest.raises(StructuredProviderFailure) as failure:
            collect_block(deadline=monotonic() - 1)
        assert failure.value.error_category == 'attempt_deadline_exceeded'
        assert not failure.value.retryable
        provider.assert_not_called()


@pytest.mark.parametrize(('category', 'status', 'retryable'), [
    ('connect_timeout', 0, True), ('read_idle_timeout', 0, True), ('stream_stall', 0, True),
    ('rate_limit', 429, True), ('upstream_5xx', 503, True), ('attempt_deadline_exceeded', 0, False),
])
def test_collector_preserves_transport_failure_without_retrying(collect_block, category, status, retryable):
    from ai_assistant.services.runtime.ulr_structured import RetryableProviderFailure, StructuredProviderFailure
    from ai_engine.service import AICallError

    error = AICallError('合成模型异常', error_category=category, upstream_status=status, retryable=retryable)
    with patch.object(AIEngine, 'call_provider', side_effect=error) as provider:
        with pytest.raises(StructuredProviderFailure) as failure:
            collect_block(repair=True)
        assert failure.value.error_category == category
        assert failure.value.upstream_status == status
        assert isinstance(failure.value, RetryableProviderFailure) is retryable
        provider.assert_called_once()


@pytest.mark.parametrize(('arguments', 'finish_reason', 'category'), [
    ('{"score": 1}', None, 'incomplete'), ('{"score":', 'tool_calls', 'json_syntax_error'),
    ('{"score": NaN}', 'tool_calls', 'non_finite_number'), ('{"score": "1"}', 'tool_calls', 'schema_validation'),
])
def test_collector_rejects_unvalidated_tool_output(collect_block, arguments, finish_reason, category):
    from ai_assistant.services.runtime.ulr_structured import InvalidStructuredOutput

    response = _block_tool_result(arguments, finish_reason)
    with patch.object(AIEngine, 'call_provider', return_value=response) as provider:
        with pytest.raises(InvalidStructuredOutput) as error:
            collect_block()
        assert error.value.error_category == category
        provider.assert_called_once()


def test_collector_exposes_cancellation_to_inflight_transport(collect_block):
    from ai_assistant.services.dsh_scope import current_execution, generation_scope

    def cancel(*args, check_active, **kwargs):
        current_execution()['cancelled'].set()
        check_active()

    with generation_scope(), patch.object(AIEngine, 'call_provider', side_effect=cancel) as provider:
        with pytest.raises(DshUnavailable):
            collect_block()
        provider.assert_called_once()


@pytest.mark.parametrize(('operation', 'request_limit', 'prompt_bytes'), [
    *[(operation, 256 * 1024, 60 * 1024) for operation in sorted(KNOWLEDGE_TREE_COLLECTORS)],
    ('pipeline.author', 64 * 1024, 48_000),
])
def test_native_structured_request_budget_by_operation(settings, operation, request_limit, prompt_bytes):
    import json
    from ai_engine.ai_service import AIService

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok']}
    response = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
        'function': {'name': 'output', 'arguments': '{"ok": true}'},
    }]}}]}
    char_bytes = len('文'.encode('utf-8'))
    user_prompt = '文' * (prompt_bytes // char_bytes)

    def request(system_prompt):
        return AIService.structured_output(system_prompt, user_prompt, schema, operation=operation, raise_on_error=True)

    with patch.object(AIEngine, 'call_provider', return_value=response) as provider:
        assert request('') == {'ok': True}
        messages = provider.call_args.args[0]
        tools = provider.call_args.kwargs['tools']
        base_size = len(json.dumps([messages, tools], ensure_ascii=False).encode('utf-8'))
        characters, remainder = divmod(request_limit - base_size, char_bytes)
        system_prompt = '文' * characters + 'x' * remainder

        provider.reset_mock()
        assert request(system_prompt) == {'ok': True}
        provider.assert_called_once()
        provider.reset_mock()
        with pytest.raises(ValueError, match='结构化任务超出执行预算'):
            request(system_prompt + 'x')
        provider.assert_not_called()


def test_native_structured_default_user_prompt_budget(settings):
    from ai_engine.ai_service import AIService

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    user_prompt = '文' * 16_000 + 'x'
    with patch.object(AIEngine, 'call_provider') as provider:
        with pytest.raises(ValueError, match=r'^任务材料超过结构化执行预算。$'):
            AIService.structured_output('', user_prompt, {'type': 'object'},
                operation='pipeline.author', raise_on_error=True)
        provider.assert_not_called()


def test_teaching_switch_routes_research_and_preserves_executor(settings):
    settings.UNIMIND_DSH_TEACHING_ENABLED = True
    executor = lambda name, arguments: '{}'
    schema = {'type': 'object'}
    with patch('ai_assistant.services.dsh_generation.generate', return_value={'score': .8}) as generate:
        result = AIEngine.agentic_structured_output([], schema, 'submit_review', '评阅', [], executor, operation='pipeline.reviewer')
        assert result == {'score': .8}
        assert generate.call_args.kwargs['executor'] is executor
    with patch('ai_assistant.services.dsh_generation.generate', return_value={'text': '候选已准备'}) as generate:
        result = AIEngine.call_ai_with_tools([], [], executor, operation='assistant.chat.exam_generator')
        assert result['choices'][0]['message']['content'] == '候选已准备'


def test_generation_budget_and_schema_are_server_owned(settings, tmp_path):
    from ai_assistant.services.dsh_generation import generate
    with patch('ai_assistant.services.dsh_generation.run_structured', return_value={'text': '合成'} ) as run:
        assert generate([], 'pipeline.reviewer', max_tokens=20000) == {'text': '合成'}
        spec = run.call_args.kwargs['internal']
        assert spec['tokens'] == 8192 and spec['max_requests'] == 1
        assert spec['tier'] == 'pro' and spec['thinking'] == 'high'
        assert spec['operation'] == 'pipeline.reviewer'
    with patch('ai_assistant.services.dsh_generation.run_structured', return_value={'text': '合成'}) as run:
        generate([], 'notes.understanding', temperature=0)
        assert run.call_args.kwargs['internal']['temperature'] == 0


def test_maintenance_command_and_mem0_cannot_bypass_generation(settings):
    from unittest.mock import Mock
    from quizzes.management.commands.backfill_question_kp import Command
    from ai_assistant.services.tenant_memory import TenantMemoryManager
    settings.UNIMIND_DSH_GENERATION_ENABLED = True
    with patch('ai_engine.ai_service.AIService.simple_chat_text', return_value='{"kp_id": 1}') as text, patch('httpx.post', side_effect=AssertionError('direct model request')):
        assert Command()._call_llm('合成系统', '合成题目') == {'kp_id': 1}
        assert text.call_args.kwargs['max_tokens'] == 256
    manager = object.__new__(TenantMemoryManager)
    manager.memory, manager.institution_id = Mock(), 1
    manager.add(1, '单次请求')
    manager.memory.add.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_teaching_job_revocation_reaches_reviewer_and_drops_candidates(settings):
    from uuid import uuid4
    from users.models import User
    from quizzes.models import ContentPipelineTask, KnowledgePoint
    from backoffice.tasks import run_teaching_task
    from ai_assistant.services.dsh_generation import generate
    admins = [User.objects.create_superuser(username=f'dsh-job-admin-{i}') for i in range(2)]
    settings.UNIMIND_DIRECTUS_ADMIN_MAP = dict(zip([str(uuid4()), str(uuid4())], [user.pk for user in admins]))
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.UNIMIND_DSH_TEACHING_ENABLED = True
    kp = KnowledgePoint.objects.create(name='合成考点', level='kp')
    task = ContentPipelineTask.objects.create(created_by=admins[0], title='合成候选', payload={'kind': 'quick', 'kp_ids': [kp.pk], 'count': 1})
    def revoke(*args, **kwargs):
        User.objects.filter(pk=admins[0].pk).update(is_active=False)
        # Reviewer uses a plain closure, rather than TeachingExecutor.
        with patch('ai_assistant.services.dsh_generation.run_structured') as run:
            with pytest.raises(DshUnavailable):
                generate([], 'pipeline.reviewer', tools=[{'function': {'name': 'lookup_knowledge_point_definition', 'parameters': {'type': 'object'}}}], executor=lambda *_: '{}')
            run.assert_not_called()
        return [{'kp_id': kp.pk, 'question': '不应保存的候选'}]
    with patch('quizzes.services.adversarial_pipeline._author_generate', side_effect=revoke):
        run_teaching_task(task.pk)
    task.refresh_from_db()
    assert task.status == 'failed' and not task.result.get('questions')


def test_nested_generation_shares_deadline_and_stops_after_callback_closes():
    from ai_assistant.services.dsh_generation import generate, callbacks
    from ai_assistant.services.dsh_scope import generation_scope, current_execution
    with generation_scope():
        execution = current_execution()
        with patch('ai_assistant.services.dsh_generation.run_structured', return_value={'text': '合成'}) as run:
            generate([], 'pipeline.author')
            assert run.call_args.kwargs['internal']['deadline'] == execution['deadline']
            execution['cancelled'].set()
            with pytest.raises(DshUnavailable):
                generate([], 'pipeline.author')
            assert run.call_count == 1


def test_closing_bridge_stops_later_nested_requests_and_joins_handler():
    import json
    from threading import Event, Thread
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    from ai_assistant.services.dsh_generation import generate, callbacks
    from ai_assistant.services.dsh_scope import generation_scope, current_execution
    started, results = Event(), []
    tool = {'function': {'name': 'lookup_knowledge_point_definition', 'parameters': {'type': 'object'}}}
    def slow_result(*args, **kwargs):
        started.set()
        assert current_execution()['cancelled'].wait(2)
        return {'text': '晚到候选'}
    def executor(*args):
        for _ in range(3):
            generate([], 'pipeline.author')
        return {}
    with generation_scope(), patch('ai_assistant.services.dsh_generation.run_structured', side_effect=slow_result) as run:
        with callbacks([tool], executor, current_execution()) as bridge:
            def request():
                req = Request(bridge['url'] + '/lookup_knowledge_point_definition', json.dumps({}).encode(),
                              headers={'Authorization': 'Bearer ' + bridge['token']})
                try:
                    with urlopen(req, timeout=5) as response:
                        results.append(response.status)
                except HTTPError as error:
                    results.append(error.code)
            thread = Thread(target=request)
            thread.start()
            assert started.wait(2)
        thread.join(2)
        assert not thread.is_alive() and results == [403]
        assert run.call_count == 1


def test_callback_auth_schema_and_revoked_scope():
    import json
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    from ai_assistant.services.dsh_generation import callbacks
    schema = {'type': 'object', 'properties': {'limit': {'type': 'integer', 'minimum': 1, 'maximum': 2}},
              'required': ['limit'], 'additionalProperties': False}
    tools = [{'function': {'name': 'lookup_knowledge_point_definition', 'parameters': schema}}]
    class Executor:
        allowed = True
        calls = 0
        def check_dsh_scope(self):
            if not self.allowed:
                raise PermissionError()
        def __call__(self, name, args):
            self.calls += 1
            return {'found': True}
    executor = Executor()
    with callbacks(tools, executor) as bridge:
        def request(name, args, token=None):
            req = Request(bridge['url'] + '/' + name, json.dumps(args).encode(),
                          headers={'Authorization': 'Bearer ' + (token or bridge['token'])})
            try:
                with urlopen(req, timeout=5) as response:
                    return response.status
            except HTTPError as error:
                return error.code
        assert request('lookup_knowledge_point_definition', {'limit': 1}, 'wrong') == 403
        assert request('send_notification', {'limit': 1}) == 403
        assert request('lookup_knowledge_point_definition', {'limit': 3}) == 403
        assert executor.calls == 0
        assert request('lookup_knowledge_point_definition', {'limit': 1}) == 200
        executor.allowed = False
        assert request('lookup_knowledge_point_definition', {'limit': 1}) == 403
        assert executor.calls == 1


@pytest.mark.django_db
def test_teaching_executor_rechecks_current_admin_and_content(settings):
    from uuid import uuid4
    from users.models import User, Institution
    from backoffice.teaching_executor import TeachingExecutor
    admins = [User.objects.create_superuser(username=f'dsh-teacher-{i}') for i in range(2)]
    settings.UNIMIND_DIRECTUS_ADMIN_MAP = dict(zip([str(uuid4()), str(uuid4())], [user.pk for user in admins]))
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    executor = TeachingExecutor(admins[0])
    executor.check_dsh_scope()
    User.objects.filter(pk=admins[0].pk).update(is_active=False)
    with pytest.raises(PermissionError):
        executor.check_dsh_scope()
    User.objects.filter(pk=admins[0].pk).update(is_active=True)
    scope = Institution.objects.create(name='Another scope', slug='dsh-another-scope')
    settings.UNIMIND_CONTENT_INSTITUTION_ID = str(scope.pk)
    with pytest.raises(PermissionError):
        executor.check_dsh_scope()


def test_dsh_knowledge_draft_projects_legacy_fields_before_local_validation(settings, monkeypatch, tmp_path, caplog):
    import json
    import sys

    from ai_assistant.services.runtime import fixed_tasks
    from ai_assistant.services.runtime.ulr_structured import StructuredProviderFailure
    from knowledge_builder.exceptions import AIResponseError, StaleBuildAttempt
    from knowledge_builder.prompts import ask

    settings.DEBUG = True
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_DSH_GENERATION_ENABLED = True
    settings.UNIMIND_DSH_PYTHON = sys.executable
    settings.UNIMIND_DSH_STATE_DIR = str(tmp_path)
    settings.UNIMIND_DSH_FIXTURE_URL = 'http://127.0.0.1:50000/v1/messages'
    legacy = {
        'modules': [{'code': 'M1', 'parent_code': '', 'title': '路由 > 常规',
                     'path': '路由 > 常规', 'depth': 1, 'order': 0.0}],
        'blocks': [{'code': 'B1', 'module_code': 'M1', 'short_title': '常规路由', 'core_question': '如何路由？',
                    'is_entry_block': True, 'source_node_refs': []}],
    }
    requests = []
    deadline = monotonic() + 30

    class Process:
        returncode = 0

        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def communicate(self, payload, *, timeout):
            request = json.loads(payload)
            requests.append(request)
            return json.dumps({'status': 200, 'result': legacy}).encode(), b''

    monkeypatch.setattr(fixed_tasks.subprocess, 'Popen', Process)
    caplog.set_level('INFO', logger='ai_engine.observability')
    options = dict(max_attempts=1, model_override='deepseek-v4-pro', deadline=deadline, request_id='dsh-draft-test')
    assert ask('plan_blocks', {'subject': '网络'}, **options) == legacy
    policy = requests[0]['context']['model_policy']
    assert (policy['model'], policy['tier'], policy['deadline']) == ('deepseek-v4-pro', 'pro', deadline)
    module_schema = requests[0]['context']['tools'][0]['function']['parameters']['properties']['modules']['items']
    assert module_schema['additionalProperties'] is True and 'path' not in module_schema['properties']
    assert any('projected_fields' in row.message and 'dsh-draft-test' in row.message for row in caplog.records)

    legacy['blocks'][0]['invented_field'] = True
    with pytest.raises(AIResponseError, match='invented_field') as raised:
        ask('plan_blocks', {'subject': '网络'}, **options)
    assert raised.value.parsed_payload == legacy and raised.value.request_id == 'dsh-draft-test'

    cleanup = []
    timed_out = False

    class CancelledProcess(Process):
        pid = 100
        running = False

        def __enter__(self):
            type(self).running = True
            return self

        def poll(self):
            return None if self.running else -9

        def communicate(self, payload=None, *, timeout=None):
            if timed_out and payload is not None:
                raise fixed_tasks.subprocess.TimeoutExpired('fixture', timeout)
            assert payload is None and not self.running
            cleanup.append('reaped')

        def __exit__(self, *_args):
            assert not self.running and cleanup == ['terminated', 'reaped']

    def killpg(pid, sig):
        assert pid == CancelledProcess.pid
        CancelledProcess.running = False
        cleanup.append('terminated')

    def check_active():
        if CancelledProcess.running:
            raise StaleBuildAttempt('已取消')

    monkeypatch.setattr(fixed_tasks.os, 'killpg', killpg)
    monkeypatch.setattr(fixed_tasks.subprocess, 'Popen', CancelledProcess)
    with pytest.raises(StaleBuildAttempt, match='已取消'):
        ask('plan_blocks', {'subject': '网络'}, check_active=check_active, **options)
    cleanup.clear()
    timed_out = True
    with pytest.raises(StructuredProviderFailure) as interrupted:
        ask('plan_blocks', {'subject': '网络'}, **options)
    assert interrupted.value.error_category == 'attempt_deadline_exceeded'
