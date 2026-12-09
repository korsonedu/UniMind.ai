"""Small HTTP smoke for admission, budgets and actual streamed usage."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from gateway import attach_course_visual, task_gateway
from smoke import model_fixture


def slow_fixture():
    ready = Event()

    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            try:
                self.wfile.write(b'data: {')
                self.wfile.flush()
                ready.set()
                for _ in range(20):
                    Event().wait(0.06)
                    self.wfile.write(b' ')
                    self.wfile.flush()
                self.wfile.write(b'"type":"ping"}\n\n')
            except OSError:
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Slow)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, ready


def scripted_fixture(script):
    class Scripted(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            try:
                for delay, frame in script:
                    Event().wait(delay)
                    self.wfile.write(frame)
                    self.wfile.flush()
            except OSError:
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Scripted)
    Thread(target=server.serve_forever, daemon=True).start()
    return server


def sse(event_type, **fields):
    return b'data: ' + json.dumps({'type': event_type, **fields}).encode() + b'\n\n'


class GatewaySmoke(unittest.TestCase):
    def run_scripted_stream(self, script, **overrides):
        upstream = scripted_fixture(script)
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 1, 'max_tokens': 128,
                   'max_request_bytes': 4096}, 'tools': []}
        timeouts = {'connect_timeout': .5, 'read_idle_timeout': .17, 'first_delta_timeout': .4,
                    'stream_stall_timeout': .22, 'attempt_hard_timeout': 1.5, **overrides}
        try:
            with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                              'SYNTHETIC_SECRET', 'local-protocol-smoke', timeouts=timeouts) as gateway:
                body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128, 'messages': []}
                with urlopen(Request(gateway['url'] + '/messages', json.dumps(body).encode(),
                                     {'x-api-key': gateway['credential']}), timeout=2) as response:
                    result = response.read()
            return gateway['requests'][0], result
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_heartbeats_preserve_transport_while_reasoning_precedes_text(self):
        record, forwarded = self.run_scripted_stream([
            (0, sse('message_start', message={'usage': {'input_tokens': 5}})),
            (.06, b': keep-alive\n\n'),
            (.06, b'event: ping\ndata: {"type":"ping"}\n\n'),
            (.06, sse('content_block_delta', delta={'type': 'thinking_delta', 'thinking': 'private'})),
            (.06, sse('content_block_delta', delta={'type': 'text_delta', 'text': 'answer'})),
            (0, sse('message_delta', usage={'output_tokens': 3})),
            (0, sse('message_stop')),
        ])
        self.assertEqual(record['status'], 'completed')
        self.assertTrue(record['usage_complete'])
        self.assertIn(b': keep-alive\n\n', forwarded)
        self.assertGreater(record['first_content_at'] - record['response_headers_at'], .17)
        self.assertLess(record['first_keepalive_at'], record['first_reasoning_at'])
        self.assertLess(record['first_reasoning_at'], record['first_content_at'])
        self.assertEqual(record['last_valid_delta_at'], record['first_content_at'])
        self.assertLess(record['last_valid_delta_at'], record['completed_at'])

    def test_heartbeats_and_reasoning_do_not_extend_thinking_window(self):
        thinking = sse('content_block_delta', delta={'type': 'thinking_delta', 'thinking': 'private'})
        script = [(.06, b': keep-alive\n\n'), (.06, thinking)] * 8
        record, _ = self.run_scripted_stream(script, first_delta_timeout=.32)
        self.assertEqual(record['error_category'], 'thinking_timeout')
        self.assertIn('first_keepalive_at', record)
        self.assertIn('first_reasoning_at', record)
        self.assertNotIn('last_valid_delta_at', record)
        self.assertFalse(record['usage_complete'])

    def test_heartbeats_do_not_extend_attempt_deadline(self):
        script = [(.05, sse('ping'))] * 12
        record, _ = self.run_scripted_stream(script, first_delta_timeout=1, attempt_hard_timeout=.28)
        self.assertEqual(record['error_category'], 'attempt_deadline_exceeded')
        self.assertIn('first_keepalive_at', record)
        self.assertNotIn('completed_at', record)

    def test_no_bytes_hits_read_idle(self):
        record, _ = self.run_scripted_stream([(.55, sse('ping'))])
        self.assertEqual(record['error_category'], 'read_idle_timeout')
        self.assertNotIn('first_keepalive_at', record)

    def test_partial_tool_arguments_stall_despite_heartbeats(self):
        arguments = sse('content_block_delta', delta={'type': 'input_json_delta', 'partial_json': '{"answer":'})
        script = [(0, arguments)] + [(.06, b': keep-alive\n\n')] * 8
        record, forwarded = self.run_scripted_stream(script)
        self.assertIn(arguments, forwarded)
        self.assertEqual(record['error_category'], 'stream_stall')
        self.assertEqual(record['first_tool_delta_at'], record['last_valid_delta_at'])
        self.assertNotIn('first_content_at', record)
        self.assertFalse(record['usage_complete'])

    def test_prism_observation_admission_uses_the_fixed_task_budget(self):
        for operation, tokens in [('assistant.prism_observe', 2400), ('assistant.prism_complete', 3200)]:
            context = {'model_policy': {'operation': operation, 'tier': 'fast',
                'model': 'deepseek-v4-flash', 'max_requests': 1, 'max_tokens': tokens, 'max_request_bytes': 65536},
                'tools': [{'function': {'name': 'submit_learning_observation', 'parameters': {'type': 'object'}}}]}
            with task_gateway(context, 'http://127.0.0.1:9/v1/messages', 'SYNTHETIC', 'local-protocol-smoke') as gateway:
                self.assertEqual(gateway['requests'], [])
            for overrides in ({'max_requests': 2}, {'max_tokens': tokens + 1}, {'tier': 'pro'}):
                changed = {**context, 'model_policy': {**context['model_policy'], **overrides}}
                with self.assertRaisesRegex(ValueError, 'Unsupported task policy'):
                    with task_gateway(changed, 'http://127.0.0.1:9/v1/messages', 'SYNTHETIC', 'local-protocol-smoke'):
                        pass

    def test_session_tools_require_current_backend_registry(self):
        upstream, calls = model_fixture()
        context = {'model_policy': {'operation': 'assistant.chat.planner.prototype', 'tier': 'fast',
            'model': 'deepseek-v4-flash', 'max_requests': 2, 'max_tokens': 128, 'max_request_bytes': 4096},
            'student': {'id': 1}, 'memory': {'version': 'test'}, 'permissions_version': 'test',
            'tools': [], 'session_registry': {'tools': [], 'versions': {}}}
        current = {**context, 'session_registry': {'tools': [], 'versions': {}}}
        schema = {'type': 'object', 'properties': {}, 'additionalProperties': False}
        try:
            with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                              'SYNTHETIC_SECRET', 'local-protocol-smoke', refresh_context=lambda: current) as gateway:
                body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128,
                    'messages': [], 'tools': [{'name': 'session_test', 'input_schema': schema}]}
                def send():
                    try:
                        with urlopen(Request(gateway['url'] + '/messages', json.dumps(body).encode(),
                                             {'x-api-key': gateway['credential']}), timeout=5) as response:
                            response.read()
                            return response.status
                    except HTTPError as error:
                        with error:
                            return error.code
                self.assertEqual(send(), 403)
                current['session_registry']['tools'] = [{'function': {'name': 'session_test', 'parameters': schema}}]
                body['tools'][0]['input_schema'] = {'type': 'object'}
                self.assertEqual(send(), 403)
                self.assertEqual(calls, [])
                body['tools'][0]['input_schema'] = schema
                self.assertEqual(send(), 200)
                current['session_registry']['tools'] = []
                self.assertEqual(send(), 403)
                self.assertEqual(len(calls), 1)
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_course_pixels_are_user_image_blocks_for_exact_current_question(self):
        visual = [{'type': 'text', 'text': '当前课程画面 00:12'},
                  {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,Y291cnNl'}}]
        context = {'course_visual_content': visual, 'course_visual_message': '解释这一步'}
        body = {'messages': [{'role': 'user', 'content': '解释这一步'},
                             {'role': 'assistant', 'content': '旧回答'},
                             {'role': 'user', 'content': [{'type': 'text', 'text': '解释这一步'},
                                                         {'type': 'text', 'text': 'Current runtime context.'}]}]}
        result = attach_course_visual(body, context)
        self.assertEqual(result['messages'][0], body['messages'][0])
        self.assertEqual(result['messages'][1], body['messages'][1])
        self.assertEqual(result['messages'][2]['content'][-1], {'type': 'image', 'source': {
            'type': 'base64', 'media_type': 'image/jpeg', 'data': 'Y291cnNl'}})
        self.assertEqual(len(body['messages'][2]['content']), 2)
        self.assertEqual(attach_course_visual(body, {}), body)
        with self.assertRaisesRegex(ValueError, 'question is missing'):
            attach_course_visual(body, {**context, 'course_visual_message': '其他问题'})

    def test_signed_course_image_budget_does_not_expand_sdk_text_budget(self):
        upstream, calls = model_fixture()
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 2, 'max_tokens': 128, 'max_request_bytes': 4096},
                   'tools': [], 'course_visual_message': 'course visual question',
                   'course_visual_content': [{'type': 'image_url', 'image_url': {
                       'url': 'data:image/jpeg;base64,' + 'Y291cnNl' * 10000}}]}
        try:
            with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                              'SYNTHETIC_SECRET', 'local-protocol-smoke') as gateway:
                body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128,
                        'messages': [{'role': 'user', 'content': 'course visual question'}]}
                def send(value):
                    return urlopen(Request(gateway['url'] + '/messages', json.dumps(value).encode(),
                                   {'x-api-key': gateway['credential']}), timeout=5)
                with send(body) as response:
                    self.assertEqual(response.status, 200)
                    response.read()
                self.assertEqual(calls[0]['messages'][0]['content'][1]['type'], 'image')
                self.assertNotIn('Y291cnNl', json.dumps(gateway['requests']))
                body['messages'] = [{'role': 'user', 'content': 'x' * 5000}]
                with self.assertRaises(HTTPError) as error:
                    send(body)
                with error.exception:
                    self.assertEqual(error.exception.code, 413)
                self.assertEqual(len(calls), 1)
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_live_text_callback_is_filtered(self):
        from streaming import text_delta
        self.assertIsNone(text_delta({'type': 'content_block_delta', 'delta': {'type': 'thinking_delta', 'thinking': 'PRIVATE_REASONING'}}))
        self.assertIsNone(text_delta({'type': 'content_block_delta', 'delta': {'type': 'input_json_delta', 'partial_json': 'PRIVATE_ARGS'}}))
        self.assertEqual(text_delta({'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '正文'}}), {'type': 'text_delta', 'text': '正文'})
        upstream, _calls = model_fixture()
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 1, 'max_tokens': 128, 'max_request_bytes': 4096}, 'tools': []}
        events = []
        try:
            with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                              'SYNTHETIC_SECRET', 'local-protocol-smoke', on_event=events.append) as gateway:
                body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128,
                        'messages': [{'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'test', 'content': 'synthetic'}]}]}
                with urlopen(Request(gateway['url'] + '/messages', json.dumps(body).encode(),
                             {'x-api-key': gateway['credential']}), timeout=5) as response:
                    response.read()
                self.assertEqual(events[0], {'type': 'step', 'step': 1})
                self.assertTrue(any(event['type'] == 'text_delta' for event in events))
                self.assertNotIn('SYNTHETIC_SECRET', json.dumps(events))
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_discovered_tools_obey_visible_limit(self):
        upstream, calls = model_fixture()
        tools = [{'function': {'name': f'learning_{index}'}} for index in range(9)]
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 2, 'max_tokens': 128, 'max_request_bytes': 4096},
                   'tools': tools[:1], 'available_tools': tools}
        try:
            with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                              'SYNTHETIC_SECRET', 'local-protocol-smoke') as gateway:
                body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128,
                        'messages': [{'role': 'user', 'content': 'hello'}],
                        'tools': [tool['function'] for tool in tools]}
                def request():
                    return Request(gateway['url'] + '/messages', json.dumps(body).encode(), {'x-api-key': gateway['credential']})
                with self.assertRaises(HTTPError) as error:
                    urlopen(request(), timeout=5)
                with error.exception:
                    self.assertEqual(error.exception.code, 403)
                self.assertEqual(calls, [])
                body['tools'] = [tools[-1]['function']]
                with urlopen(request(), timeout=5) as response:
                    self.assertEqual(response.status, 200)
                    response.read()
                self.assertEqual(gateway['requests'][0]['tool_count'], 1)
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_insufficient_balance_is_not_retried_upstream(self):
        upstream, calls = model_fixture(status=402)
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 4, 'max_tokens': 128, 'max_request_bytes': 4096}, 'tools': []}
        try:
            with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                              'SYNTHETIC_SECRET', 'local-protocol-smoke') as gateway:
                for _ in range(2):
                    request = Request(gateway['url'] + '/messages', json.dumps({'model': 'deepseek-v4-flash',
                        'stream': True, 'max_tokens': 128, 'messages': []}).encode(), {'x-api-key': gateway['credential']})
                    with self.assertRaises(HTTPError) as error:
                        urlopen(request, timeout=5)
                    with error.exception:
                        self.assertEqual(error.exception.code, 402)
                self.assertEqual(len(calls), 1)
                self.assertEqual(gateway['requests'][0]['status'], 'upstream_http_402')
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_structured_key_failover_keeps_one_model_request(self):
        for status in (401, 402, 429):
            with self.subTest(status=status):
                seen = []

                class Model(BaseHTTPRequestHandler):
                    def log_message(self, *_args):
                        pass

                    def do_POST(self):
                        self.rfile.read(int(self.headers['Content-Length']))
                        key = self.headers['x-api-key']
                        seen.append(key)
                        if key == 'primary':
                            self.send_response(status)
                            self.end_headers()
                            return
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/event-stream')
                        self.end_headers()
                        self.wfile.write(sse('message_start', message={'usage': {'input_tokens': 1}})
                                         + sse('message_delta', usage={'output_tokens': 1}) + sse('message_stop'))

                context = {'model_policy': {'operation': 'server.generate', 'tier': 'fast',
                           'model': 'deepseek-v4-flash', 'max_requests': 1, 'max_tokens': 128,
                           'max_request_bytes': 4096}, 'tools': []}
                with ThreadingHTTPServer(('127.0.0.1', 0), Model) as upstream:
                    server = Thread(target=upstream.serve_forever, kwargs={'poll_interval': .01})
                    server.start()
                    try:
                        with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                                          None, 'local-protocol-smoke', api_keys=('primary', 'backup')) as gateway:
                            body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128, 'messages': []}
                            request = Request(gateway['url'] + '/messages', json.dumps(body).encode(),
                                              {'x-api-key': gateway['credential']})
                            with urlopen(request, timeout=5) as response:
                                self.assertIn(b'message_stop', response.read())
                        self.assertEqual(seen, ['primary', 'backup'])
                        self.assertEqual(gateway['key_failures'], [(0, status)])
                        self.assertEqual([row['status'] for row in gateway['requests']], ['completed'])
                    finally:
                        upstream.shutdown()
                        server.join()

    def check_interrupted_stream(self, deadline):
        upstream, ready = slow_fixture()
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 1, 'max_tokens': 128, 'max_request_bytes': 4096}, 'tools': []}
        try:
            with TemporaryDirectory() as temp, patch('gateway.TASK_TIMEOUT_SECONDS', deadline):
                audit = Path(temp) / 'usage.jsonl'
                with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                                  'SYNTHETIC_SECRET', 'local-protocol-smoke', audit) as gateway:
                    body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128, 'messages': []}
                    def consume():
                        try:
                            with urlopen(Request(gateway['url'] + '/messages', json.dumps(body).encode(),
                                         {'x-api-key': gateway['credential']}), timeout=3) as response:
                                response.read()
                        except OSError:
                            pass
                    started = monotonic()
                    client = Thread(target=consume, daemon=True)
                    client.start()
                    self.assertTrue(ready.wait(2))
                    if deadline < 1:
                        client.join(timeout=2)
                        self.assertLess(monotonic() - started, 0.8)
                saved = json.loads(audit.read_text())['requests'][0]
                self.assertEqual(saved['status'], 'interrupted')
                if deadline < 1:
                    self.assertEqual(saved['error_category'], 'attempt_deadline_exceeded')
                self.assertIn('elapsed_ms', saved)
                self.assertFalse(saved['usage_complete'])
                client.join(timeout=2)
                self.assertFalse(client.is_alive())
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_deadline_interrupts_partial_line(self):
        self.check_interrupted_stream(0.2)

    def test_shutdown_settles_audit(self):
        self.check_interrupted_stream(5)

    def test_task_admission_and_usage(self):
        upstream, calls = model_fixture()
        upstream.tool_response = lambda _: [('get_learning_stats', {}), ('SYNTHETIC_UNOFFERED_NAME', {})]
        context = {'model_policy': {'operation': 'assistant.chat.planner', 'tier': 'fast',
                   'model': 'deepseek-v4-flash', 'max_requests': 1, 'max_tokens': 128, 'max_request_bytes': 4096},
                   'tools': [{'function': {'name': 'get_learning_stats'}}]}
        try:
            with TemporaryDirectory() as temp:
                audit = Path(temp) / 'usage.jsonl'
                with task_gateway(context, f'http://127.0.0.1:{upstream.server_port}/v1/messages',
                                  'SYNTHETIC_UPSTREAM_SECRET', 'local-protocol-smoke', audit) as gateway:
                    body = {'model': 'deepseek-v4-flash', 'stream': True, 'max_tokens': 128,
                            'messages': [{'role': 'user', 'content': 'SYNTHETIC_PRIVATE_PROMPT'}],
                            'tools': [{'name': 'get_learning_stats'}]}

                    def send(data, credential=gateway['credential']):
                        request = Request(gateway['url'] + '/messages', json.dumps(data).encode(),
                                          {'Content-Type': 'application/json', 'x-api-key': credential})
                        try:
                            with urlopen(request, timeout=5) as response:
                                return response.status, response.read()
                        except HTTPError as exc:
                            with exc:
                                return exc.code, exc.read()

                    self.assertEqual(send(body, 'wrong')[0], 401)
                    self.assertEqual(send({**body, 'model': 'deepseek-v4-pro'})[0], 403)
                    self.assertEqual(send({**body, 'max_tokens': 129})[0], 403)
                    self.assertEqual(send({**body, 'tools': [{'name': 'web_search', 'type': 'web_search'}]})[0], 403)
                    self.assertEqual(send({**body, 'messages': [{'role': 'user', 'content': 'x' * 4096}]})[0], 413)
                    self.assertEqual(calls, [])
                    self.assertEqual(send(body)[0], 200)
                    self.assertEqual(send(body)[0], 429)
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(gateway['requests'][0]['usage'], {'input_tokens': 20, 'output_tokens': 10})
                    self.assertTrue(gateway['requests'][0]['usage_complete'])
                    self.assertEqual(gateway['requests'][0]['submitted_tools'], ['get_learning_stats', '<unoffered>'])
                text = audit.read_text()
                self.assertNotIn('SYNTHETIC_UPSTREAM_SECRET', text)
                self.assertNotIn('SYNTHETIC_PRIVATE_PROMPT', text)
                self.assertNotIn('SYNTHETIC_UNOFFERED_NAME', text)
                self.assertEqual(json.loads(text)['requests'][0]['status'], 'completed')
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_official_destination_cannot_be_replaced(self):
        with self.assertRaises(ValueError):
            with task_gateway({}, 'https://example.invalid/messages', 'SYNTHETIC_SECRET', 'deepseek-official'):
                self.fail('Unapproved destination admitted')


if __name__ == '__main__':
    unittest.main()
