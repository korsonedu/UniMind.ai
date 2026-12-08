"""Block-First builds through the structured provider, worker and ORM."""

import json
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from runpy import run_path
from threading import Thread

import pytest
from django.test import override_settings

from ai_assistant.services.runtime.ulr_structured import KNOWLEDGE_TREE_COLLECTORS
from ai_engine.ai_service import AIService
from ai_engine.service import AICallError, AIEngine
from knowledge_builder.exceptions import AIResponseError, InvariantViolationError, PipelineRepairExhaustedError
from knowledge_builder.models import BlockStepAtom, KnowledgeTreeBuild
from knowledge_builder.pipeline import create_build, run_build
from knowledge_builder.serializers import FullKnowledgeTreeSerializer
from knowledge_builder.tasks import build_knowledge_tree

pytestmark = pytest.mark.django_db

STAGES = ['dispatch', 'blocks_and_graph', 'block_internals', 'publication']


class SemanticFixture:
    """Answer the real structured prompts without contacting a model."""

    def __init__(self, diagnostic=False):
        self.diagnostic = diagnostic
        self.calls = Counter()
        self.profile = 'taskflow_diagnostic_tree' if diagnostic else 'formula_derivation_chain'
        self.titles = ('症状识别', '鉴别诊断') if diagnostic else ('极限', '连续性')

    def plan_blocks(self, payload):
        budget = payload['scale_budget']
        source_nodes = payload.get('source_nodes', [])
        count = min(budget['min_blocks'], len(source_nodes)) if source_nodes else budget['min_blocks']
        module_count = min(budget['min_top_level_modules'], count)
        titles = [*self.titles, *(f'专题{i}' for i in range(3, module_count + 1))]
        modules = [
            dict(code=f'M{i}', parent_code='', title=title, path=title, depth=1, order=i)
            for i, title in enumerate(titles[:module_count], 1)
        ]
        blocks = [
            dict(code=f'B{i:02}', module_code=modules[(i - 1) % module_count]['code'],
                 short_title=f'{titles[(i - 1) % module_count]}第{i}部分', core_question=f'如何处理第{i}个问题？',
                 is_entry_block=i == 1, source_node_refs=[])
            for i in range(1, count + 1)
        ]
        for index, node in enumerate(source_nodes):
            blocks[index % count]['source_node_refs'].append(node['source_node_ref'])
        return {'modules': modules, 'blocks': blocks}

    def atom_names(self, block, chunks):
        index = int(block['code'][1:])
        title = self.titles[index - 1] if index <= len(self.titles) else block['short_title']
        return [f'{title}能力{i}' for i in range(1, 4)]

    def evidence_keys(self, name, chunks):
        return [chunk['cite_key'] for chunk in chunks]

    def block_internals(self, payload):
        block, chunks = payload['block'], payload.get('chunks', [])
        atoms = []
        for index, name in enumerate(self.atom_names(block, chunks), 1):
            keys = self.evidence_keys(name, chunks)
            atoms.append(dict(
                code=f'{block["code"]}-A{index}', module_code=block['module_code'],
                name=name, goal_statement=f'解释{name}的使用方法', parent_path=payload['module_path'],
                goal_type='机制分析' if self.diagnostic else '公式推导', granularity_minutes=4, cognitive_level='理解',
                key_elements=[name], prerequisites_hint=[], common_misconceptions=[],
                branch_condition='若出现危险征象则升级检查' if self.diagnostic else '', order=index,
                kind='理论' if self.diagnostic else '模型', overview_role='concrete',
                point_question=f'如何掌握{name}？', parent_question=block['core_question'],
                covered_concepts=[name], evidence_chunk_keys=keys,
                evidence_roles=[{'cite_key': key, 'role': 'primary'} for key in keys],
            ))
        codes = [atom['code'] for atom in atoms]
        edges = [
            dict(from_atom=source, to_atom=target, edge_strength='strong',
                 relation_label='计算输入', rationale='前一步输出供后续调用', confidence=.9)
            for source, target in zip(codes, codes[1:])
        ]
        buckets = [codes[:2], codes[2:]] if len(codes) == 3 else [[code] for code in codes]
        roles = payload['profile']['step_roles']
        steps = [
            dict(step_title=f'学习第{index + 1}步', step_role=roles[index], core_atoms=bucket, extension_atoms=[],
                 branch_condition='若检查阳性则进入下一鉴别步骤' if self.diagnostic else '',
                 intra_lines=[dict(from_atom_code=left, to_atom_code=right, kind='progression', reason='使用前项定义')
                              for left, right in zip(bucket, bucket[1:])])
            for index, bucket in enumerate(buckets)
        ]
        return {
            'atoms': atoms, 'atom_edges': edges,
            'plan': {'steps': steps, 'narrative_summary': '，然后'.join(atom['name'] for atom in atoms)},
            'interface_bindings': [
                dict(from_block=source['code'], from_atom=source['core_atoms'][-1]['code'], to_atom=codes[-1],
                     target_step_index=len(steps),
                     interface_role='diagnostic_escalation' if self.diagnostic else 'prerequisite_handoff',
                     bridge_explanation='前块能力为后块的具体动作提供输入')
                for source in payload['predecessors']
            ],
        }

    def ask(self, name, payload, operation):
        assert operation is None or operation in KNOWLEDGE_TREE_COLLECTORS
        self.calls[name] += 1
        if name == 'archetype_classify':
            return {'archetype': self.profile}
        if name in {'plan_blocks', 'plan_source_blocks'}:
            return self.plan_blocks(payload)
        if name == 'interblock_review':
            codes = [block['code'] for block in payload['blocks']]
            return {
                'edges': [
                    dict(from_block=source, to_block=target, edge_kind='unidirectional',
                         directness_score=5, rationale='按能力先后衔接')
                    for source, target in zip(codes, codes[1:])
                ],
                'entry_blocks': codes[:1],
            }
        if name in {'block_internals', 'grounded_block_internals'}:
            return self.block_internals(payload)
        raise AssertionError(f'Unexpected AI call {name}')

    def ai(self, **kwargs):
        assert kwargs['raise_on_error'] is True
        system = kwargs.get('system_prompt', '')
        shared = json.loads(system[system.index('\n{') + 1:]) if '\n{' in system else {}
        local = json.loads(kwargs['user_prompt'].split('\n', 1)[1])
        return self.ask(kwargs['tool_name'], {**shared, **local}, kwargs.get('operation'))


def no_embedding(*args, **kwargs):
    pytest.fail('Block-First construction called the embedding provider')


@pytest.mark.parametrize('subject,diagnostic', [
    ('微积分极限与连续性', False),
    ('急性胸痛急诊鉴别诊断', True),
])
def test_subject_only_four_stage_tree(monkeypatch, subject, diagnostic):
    fixture = SemanticFixture(diagnostic=diagnostic)
    monkeypatch.setattr(AIService, 'structured_output', fixture.ai)
    monkeypatch.setattr('knowledge_builder.embedding_client.httpx.post', no_embedding)
    build = create_build(subject)
    stages = []
    result = run_build(build.pk, progress=stages.append)
    build.refresh_from_db()
    assert result.pk == build.pk
    assert build.status == 'COMPLETED'
    assert build.archetype == fixture.profile
    assert build.error_message == ''
    assert build.completed_at is not None
    assert stages == STAGES
    assert build.modules.count() == 3
    assert build.atoms.count() == 30
    assert build.atom_edges.count() == 20
    assert build.blocks.count() == 10
    assert BlockStepAtom.objects.filter(step__block__build=build).count() == 30
    retained = build.block_edges.filter(is_retained=True)
    assert retained.count() == 9
    assert build.cross_block_interfaces.count() == retained.count()
    assert fixture.calls == {'archetype_classify': 1, 'plan_blocks': 1, 'interblock_review': 1, 'block_internals': 10}
    for edge in retained.select_related('from_block', 'to_block'):
        assert edge.from_block.layer < edge.to_block.layer
        interface = edge.interfaces.get()
        assert interface.target_step.step_atoms.filter(atom=interface.to_atom).exists()
    for edge in build.atom_edges.select_related('from_atom__block_assignment__step', 'to_atom__block_assignment__step'):
        source = edge.from_atom.block_assignment.step
        target = edge.to_atom.block_assignment.step
        assert source.block_id == target.block_id and source.step_index <= target.step_index
        if source.pk == target.pk:
            assert source.intra_lines
    if diagnostic:
        assert all(atom.branch_condition for atom in build.atoms.all())
        assert all(step.branch_condition for block in build.blocks.all() for step in block.steps.all())
    payload = FullKnowledgeTreeSerializer(build).data
    assert 'question_ids' not in json.dumps(payload, allow_nan=False)
    assert {'modules', 'atoms', 'atom_edges', 'blocks', 'block_edges', 'interfaces'} <= payload.keys()
    with pytest.raises(InvariantViolationError, match='PENDING'):
        run_build(build.pk)
    build.refresh_from_db()
    assert build.status == 'COMPLETED'
    assert (build.atoms.count(), build.blocks.count(), build.cross_block_interfaces.count()) == (30, 10, 9)


def assert_failed(build, message):
    build.refresh_from_db()
    assert build.status == 'FAILED'
    assert message in build.error_message
    assert not build.modules.exists() and not build.atoms.exists() and not build.blocks.exists()


@pytest.mark.parametrize(('send_finish', 'category'), [(False, 'incomplete'), (True, 'json_syntax_error')])
def test_partial_tool_stream_leaves_only_previously_validated_blocks(monkeypatch, settings, send_finish, category):
    from knowledge_builder.mother_tree_engine import CHECKPOINT_KEY

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    model = SemanticFixture()
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            name = request['tools'][0]['function']['name']
            system, user = [message['content'] for message in request['messages']]
            code = json.loads(user.split('\n', 1)[1]).get('block', {}).get('code')
            calls.append((name, code, request.get('stream')))
            if code == 'B02':
                arguments = '{"atoms":['
            else:
                arguments = json.dumps(model.ai(tool_name=name, user_prompt=user, system_prompt=system, raise_on_error=True))
            call = {'index': 0, 'id': 'call_fixture', 'type': 'function',
                    'function': {'name': name, 'arguments': arguments}}

            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            self.wfile.write(b': keep-alive\n\n')
            records = [{'choices': [{'index': 0, 'delta': {'tool_calls': [call]}, 'finish_reason': None}]}]
            if code != 'B02' or send_finish:
                records.append({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'tool_calls'}]})
            for record in records:
                self.wfile.write(b'data: ' + json.dumps(record).encode() + b'\n\n')
            self.wfile.write(b'data: [DONE]\n\n')

    with ThreadingHTTPServer(('127.0.0.1', 0), Provider) as server:
        monkeypatch.setenv('LLM_BASE_URL', f'http://127.0.0.1:{server.server_port}/v1/chat/completions')
        monkeypatch.setenv('LLM_API_KEY', 'loopback-test-token')
        monkeypatch.setenv('NO_PROXY', '127.0.0.1')
        monkeypatch.setenv('no_proxy', '127.0.0.1')
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            build = create_build('半截工具参数检查点测试')
            with pytest.raises(PipelineRepairExhaustedError, match='B02'):
                build_knowledge_tree(str(build.pk))
        finally:
            server.shutdown()
            thread.join()

    build.refresh_from_db()
    assert build.status == 'FAILED' and build.stop_reason == category
    assert (build.planned_blocks, build.completed_blocks) == (10, 1)
    assert set(build.checkpoint[CHECKPOINT_KEY]['stages']['block_internals']) == {'B01'}
    assert not build.atoms.exists() and not build.blocks.exists()
    assert calls == [
        ('archetype_classify', None, True), ('plan_blocks', None, True), ('interblock_review', None, True),
        ('block_internals', 'B01', True), ('block_internals', 'B02', True), ('block_internals', 'B02', True),
    ]


@pytest.mark.parametrize('failure_at', ['interblock_review', 'block_internals', 'publication'])
def test_ulr_build_resumes_validated_stages_and_publishes_once(
        monkeypatch, settings, user, api_client, failure_at, caplog, tmp_path):
    from ai_engine.observability import log_ai_operation, runtime_observation
    from knowledge_builder import mother_tree_engine, pipeline

    settings.DEBUG = settings.UNIMIND_ULR_PROTOTYPE = True
    settings.ROOT_URLCONF = 'knowledge_builder.urls'
    settings.UNIMIND_DSH_GENERATION_ENABLED = settings.UNIMIND_DSH_TEACHING_ENABLED = False
    settings.UNIMIND_KB_ONLINE_AUTO_MOUNT = False
    fixture = SemanticFixture()
    requests = []
    observations = []
    write_graph = pipeline._write_graph

    def interrupted_publish(build, result):
        write_graph(build, result)
        assert build.blocks.exists() and build.cross_block_interfaces.exists()
        raise RuntimeError('本次构建中断')

    def provider(messages, *, tools, raise_on_error, **kwargs):
        name = tools[0]['function']['name']
        content = messages[1]['content']
        block_code = json.loads(content.split('\n', 1)[1]).get('block', {}).get('code')
        requests.append((name, block_code))
        observations.append(runtime_observation.get().copy())
        if name == failure_at and requests.count((name, block_code)) == 1:
            if name != 'block_internals' or block_code == 'B02':
                raise RuntimeError('本次构建中断')
        if failure_at == 'publication':
            log_ai_operation(kwargs['operation'], True, 1, metadata={
                'model': 'capture-fixture-model', 'reported_model': 'capture-fixture-model',
                'max_output_tokens': kwargs['max_tokens'], 'prompt_tokens': 50,
                'completion_tokens': 10, 'cached_tokens': 30,
            })
        if name == 'plan_blocks' and requests.count((name, block_code)) == 1:
            output = fixture.ai(tool_name=name, operation=kwargs['operation'], raise_on_error=raise_on_error,
                                system_prompt=messages[0]['content'], user_prompt=content)
            output['modules'] = '格式错误'
        else:
            if name == 'plan_blocks' and requests.count((name, block_code)) == 2:
                errors = json.loads(content.split('\n', 1)[1])['validation_errors']
                assert any(error['path'] == '$.modules' and error['rule'] == 'type' for error in errors)
            output = fixture.ai(tool_name=name, operation=kwargs['operation'], raise_on_error=raise_on_error,
                                system_prompt=messages[0]['content'], user_prompt=content)
        return {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'function': {'name': name, 'arguments': json.dumps(output)},
        }]}}]}

    monkeypatch.setattr(AIEngine, 'call_provider', provider)
    monkeypatch.setattr('knowledge_builder.embedding_client.httpx.post', no_embedding)
    submissions = []
    monkeypatch.setattr('knowledge_builder.views.build_knowledge_tree.delay', submissions.append)
    if failure_at == 'publication':
        monkeypatch.setattr(pipeline, '_write_graph', interrupted_publish)
    api_client.force_authenticate(user=user)
    caplog.set_level('INFO', logger='ai_engine.observability')
    created = api_client.post('/', {'subject': '合成微积分知识图谱'}, format='json')
    assert created.status_code == 202
    build = KnowledgeTreeBuild.objects.get(pk=created.data['id'])
    assert submissions == [str(build.pk)] and build.requires_ulr
    with pytest.raises(RuntimeError, match='本次构建中断'):
        build_knowledge_tree(str(build.pk))
    assert_failed(build, '本次构建中断')
    assert build.current_stage == ('blocks_and_graph' if failure_at == 'interblock_review' else failure_at)
    status = api_client.get(f'/{build.pk}/status/').data
    assert status['can_resume'] and 'checkpoint' not in status
    stages = build.checkpoint[mother_tree_engine.CHECKPOINT_KEY]['stages']
    if failure_at == 'interblock_review':
        assert 'blocks_and_graph' not in stages
    else:
        assert 'blocks_and_graph' in stages
        if failure_at == 'block_internals':
            assert set(stages['block_internals']) == {'B01'}
        else:
            assert len(stages['block_internals']) == 10

    count = len(requests)
    monkeypatch.setattr(pipeline, '_write_graph', write_graph)
    url = f'/{build.pk}/resume/'
    if failure_at == 'publication':
        checkpoint = build.checkpoint
        assert api_client.post(url).status_code == 202
        with override_settings(UNIMIND_LEARNING_RUNTIME='legacy', UNIMIND_ULR_PROTOTYPE=False):
            with pytest.raises(InvariantViolationError, match='requires an ULR worker'):
                build_knowledge_tree(str(build.pk))
        build.refresh_from_db()
        assert build.status == 'FAILED' and build.checkpoint == checkpoint
        assert len(requests) == count

    previous_submissions = len(submissions)
    resumed = api_client.post(url)
    assert resumed.status_code == 202 and resumed.data['id'] == str(build.pk)
    assert api_client.post(url).status_code == 409
    assert submissions == [str(build.pk)] * (previous_submissions + 1)
    assert build_knowledge_tree(str(build.pk)) == str(build.pk)
    build.refresh_from_db()
    assert build.status == 'COMPLETED' and build.current_stage == 'completed' and build.checkpoint == {}
    if failure_at == 'publication':
        expected = []
    elif failure_at == 'interblock_review':
        expected = [('plan_blocks', None), ('interblock_review', None)]
        expected += [('block_internals', f'B{i:02}') for i in range(1, 11)]
    else:
        expected = [('block_internals', f'B{i:02}') for i in range(2, 11)]
    assert requests[count:] == expected
    request_id = f'build:{build.pk}'
    assert {row['request_id'] for row in observations} == {request_id}
    assert {row['build_id'] for row in observations} == {build.pk}
    assert [row.get('block_code') for row in observations] == [code for _, code in requests]
    assert all(row.get('block_attempt_id') for row in observations if row.get('block_code'))
    first_attempt, = {row['attempt_id'] for row in observations[:count]}
    if expected:
        second_attempt, = {row['attempt_id'] for row in observations[count:]}
        assert first_attempt != second_attempt
    assert not runtime_observation.get()
    assert (build.modules.count(), build.atoms.count(), build.atom_edges.count(), build.blocks.count()) == (3, 30, 20, 10)
    assert build.cross_block_interfaces.count() == 9
    total = len(requests)
    with pytest.raises(InvariantViolationError, match='PENDING'):
        build_knowledge_tree(str(build.pk))
    assert len(requests) == total
    if failure_at != 'publication':
        return

    local = [row.args for row in caplog.records if row.name == 'ai_engine.observability' and row.msg.startswith('ai.obs ')
             and row.args[4].get('kind') == 'build_local']
    assert [(row[0], row[1], row[4]['runtime'], row[4]['attempts']) for row in local] == [
        ('knowledge_tree.worker_guard', False, 'legacy', '0'),
        ('knowledge_tree.checkpoint_publication', True, 'ulr', '0'),
    ]
    tool = run_path(str(Path(settings.BASE_DIR).parent / 'scripts/ulr_review_pairs.py'))
    logfile = tmp_path / 'model-operations.log'
    logfile.write_text('\n'.join(f'{row.name} {row.getMessage()}' for row in caplog.records
                                 if row.name == 'ai_engine.observability'))
    operations = tool['read_operations']([logfile])
    original_attempt = str(first_attempt)
    model_operations = operations[request_id, original_attempt]
    local_attempts = [row[4]['attempt_id'] for row in local]
    record = {'request_id': request_id, 'attempt_ids': [original_attempt, *local_attempts], 'runtime': 'ulr',
              'model': {call['operation']: call['reported_model'] for call in model_operations}}
    metrics = dict.fromkeys(tool['METRICS']) | {'model_requests': count, 'embedding_requests': 0}
    rates = {'models': {'capture-fixture-model': {'uncached_input': 1_000_000, 'cached_input': 100_000, 'output': 2_000_000}}}
    values = metrics.copy()
    trace = tool['reconcile'](record, values, operations, rates)
    assert trace['local_build_attempt_ids'] == local_attempts and not trace['unobserved_attempt_ids']
    assert trace['model_verified'] and tool['request_configurations'](trace)
    assert values['input_tokens'] == count * 50 and values['embedding_input_tokens'] == 0
    assert values['cost_microusd'] == count * 43

    publication = (request_id, local_attempts[-1])
    missing = {key: rows for key, rows in operations.items() if key != publication}
    values = metrics.copy()
    trace = tool['reconcile'](record, values, missing, rates)
    assert trace['unobserved_attempt_ids'] == [local_attempts[-1]] and values['cost_microusd'] is None
    operations[publication].append({**model_operations[0], 'attempt_id': local_attempts[-1]})
    with pytest.raises(ValueError, match='本地构建批次'):
        tool['reconcile'](record, metrics.copy(), operations, rates)


def test_ai_failure_is_rethrown_and_recorded(monkeypatch):
    failure = RuntimeError('semantic service unavailable')

    def fail(**kwargs):
        assert kwargs['raise_on_error'] is True
        raise failure

    monkeypatch.setattr(AIService, 'structured_output', fail)
    build = create_build('微积分极限与连续性')
    with pytest.raises(RuntimeError) as raised:
        run_build(build.pk)
    assert raised.value is failure
    assert_failed(build, 'semantic service unavailable')


def test_invalid_local_graph_stops_after_one_repair(monkeypatch):
    class CyclicFixture(SemanticFixture):
        def block_internals(self, payload):
            result = super().block_internals(payload)
            edge = result['atom_edges'][0]
            result['atom_edges'].append(dict(edge, from_atom=edge['to_atom'], to_atom=edge['from_atom']))
            return result

        def ask(self, name, payload, operation):
            if name == 'repair_block_edges':
                self.calls[name] += 1
                assert 'cycle' in str(payload['validation_errors'])
                return {'remove': [], 'upsert': []}
            return super().ask(name, payload, operation)

    fixture = CyclicFixture()
    monkeypatch.setattr(AIService, 'structured_output', fixture.ai)
    monkeypatch.setattr('ai_engine.config.knowledge_tree_fallback_model', lambda: None)
    build = create_build('微积分极限与连续性')
    with pytest.raises(PipelineRepairExhaustedError, match='cycle'):
        run_build(build.pk)
    assert fixture.calls['block_internals'] == fixture.calls['repair_block_edges'] == 1
    assert_failed(build, 'cycle')


def test_service_failure_becomes_typed_domain_error(monkeypatch, caplog):
    failure = AICallError('provider rejected the request', upstream_status=503, request_id='kb-test-request')

    def fail(**kwargs):
        assert kwargs['raise_on_error'] is True
        raise failure

    monkeypatch.setattr(AIService, 'structured_output', fail)
    build = create_build('微积分极限与连续性')
    with pytest.raises(AIResponseError, match='provider rejected') as raised:
        run_build(build.pk)
    assert raised.value.__cause__ is failure
    assert raised.value.request_id == failure.request_id
    assert 'request_id=kb-test-request' in caplog.text
    assert_failed(build, 'AIResponseError')


def test_schema_failure_is_recorded_without_semantic_fallback(monkeypatch):
    monkeypatch.setattr(AIService, 'structured_output', lambda **kwargs: {'archetype': 'unrecognized'})
    build = create_build('微积分极限与连续性')
    with pytest.raises(AIResponseError, match='invalid structured response'):
        run_build(build.pk)
    assert_failed(build, 'archetype_classify')
