"""Per-turn loopback gateway prototype; no student billing or public admission."""
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import socket
from threading import Event, Lock, Thread, Timer
from time import monotonic
from urllib.parse import urlsplit


from streaming import text_delta


TASK_TIMEOUT_SECONDS = 90
COURSE_VISUAL_REQUEST_BYTES = 4 * 1024 * 1024


def attach_course_visual(body, context):
    """Attach only the server-authorized course pixels to this turn's question.

    The SDK continues to send bounded text/tool requests. Inline images are added
    at the final provider boundary, never interpolated into the system prompt.
    """
    visual = context.get('course_visual_content')
    if not visual:
        return body
    blocks = []
    for part in visual:
        if part['type'] == 'text':
            blocks.append(part)
        elif part['type'] == 'image_url':
            header, data = part['image_url']['url'].split(',', 1)
            if header != 'data:image/jpeg;base64':
                raise ValueError('Invalid server course image')
            blocks.append({'type': 'image', 'source': {'type': 'base64',
                           'media_type': 'image/jpeg', 'data': data}})
        else:
            raise ValueError('Invalid server course content')
    messages = list(body['messages'])
    for index in range(len(messages) - 1, -1, -1):
        row = messages[index]
        if row['role'] != 'user':
            continue
        content = row['content']
        # DSH appends a separate runtime-context text block to the user input.
        # Match the actual first question block, not that appended snapshot.
        text = content if isinstance(content, str) else (
            content[0].get('text') if content and content[0].get('type') == 'text' else None)
        if text != context['course_visual_message']:
            continue
        content = [{'type': 'text', 'text': content}] if isinstance(content, str) else list(content)
        messages[index] = {**row, 'content': [*content, *blocks]}
        return {**body, 'messages': messages}
    raise ValueError('Course image question is missing')


@contextmanager
def task_gateway(context, upstream_url, upstream_key, mode, audit_path=None, on_event=None, refresh_context=None):
    target = urlsplit(upstream_url)
    official = upstream_url == 'https://api.deepseek.com/anthropic/v1/messages'
    fixture = target.scheme == 'http' and target.hostname in ('127.0.0.1', 'localhost', '::1')
    if not ((mode == 'deepseek-official' and official) or (mode == 'local-protocol-smoke' and fixture)):
        raise ValueError('Unsupported model destination')
    if not upstream_key:
        raise ValueError('Missing upstream credential')
    policy = context['model_policy']
    budgets = {'assistant.chat.planner': ('fast', 4, 1024),
               'assistant.chat.planner.learning': ('fast', 6, 4096),
               'assistant.chat.planner.prototype': ('fast', 6, 8192),
               'assistant.title': ('fast', 1, 64),
               'assistant.memory_extract': ('fast', 1, 800),
               'assistant.prism_observe': ('fast', 1, 2400),
               'assistant.prism_complete': ('fast', 1, 3200),
               'quizzes.preview_parse': ('fast', 1, 3200),
               'quizzes.grade_question': ('pro', 1, 2500),
               'quizzes.objective_analysis': ('fast', 1, 2000),
               'server.generate': (('fast', 'pro'), 8, 8192)}
    budget = budgets.get(policy['operation'])
    request_limit = 262144 if context.get('learning_project') and policy['operation'] in (
        'assistant.chat.planner.learning', 'assistant.chat.planner.prototype') else 65536
    if (not budget or policy['tier'] not in (budget[0] if isinstance(budget[0], tuple) else (budget[0],)) or not 1 <= policy['max_requests'] <= budget[1]
            or not 1 <= policy['max_tokens'] <= budget[2] or not 1 <= policy['max_request_bytes'] <= request_limit):
        raise ValueError('Unsupported task policy')
    allowed_tools = {t['function']['name'] for t in context.get('available_tools', context['tools']) + context['tools']}
    capability = secrets.token_urlsafe(32)
    requests = []
    fatal_status = None
    lock = Lock()
    expires = min(monotonic() + TASK_TIMEOUT_SECONDS, policy.get('deadline', float('inf')))
    task_id = secrets.token_hex(12)
    stopping = Event()
    io_lock = Lock()
    active_sockets = set()

    def track(connection):
        with io_lock:
            if stopping.is_set():
                raise TimeoutError('Task closed')
            active_sockets.add(connection)

    def stop_io():
        with io_lock:
            stopping.set()
            connections = list(active_sockets)
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    class Gateway(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(max(0.001, min(5, expires - monotonic())))
            track(self.connection)

        def finish(self):
            try:
                super().finish()
            finally:
                with io_lock:
                    active_sockets.discard(self.connection)

        def log_message(self, *_args):
            pass

        def reject(self, status, code):
            body = json.dumps({'type': 'error', 'error': {'type': 'unimind_gateway', 'message': code}}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            nonlocal fatal_status
            if self.path != '/v1/messages':
                return self.reject(404, 'path_denied')
            credential = self.headers.get('x-api-key', '') or self.headers.get('Authorization', '').removeprefix('Bearer ')
            if not secrets.compare_digest(credential, capability):
                return self.reject(401, 'task_credential_required')
            if monotonic() >= expires:
                return self.reject(403, 'task_expired')
            if not lock.acquire(blocking=False):
                return self.reject(429, 'task_busy')
            try:
                if fatal_status is not None:
                    return self.reject(fatal_status, 'upstream_non_retryable')
                if len(requests) >= policy['max_requests']:
                    return self.reject(429, 'task_request_budget_exhausted')
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= policy['max_request_bytes']:
                        return self.reject(413, 'request_budget_exceeded')
                    body = json.loads(self.rfile.read(length))
                    if (not isinstance(body, dict) or body.get('model') != policy['model']
                            or body.get('stream') is not True or type(body.get('max_tokens')) is not int
                            or not 0 < body['max_tokens'] <= policy['max_tokens']):
                        return self.reject(403, 'model_policy_denied')
                    tools = body.get('tools', [])
                    dynamic = {}
                    if 'session_registry' in context or context.get('reauthorize_history'):
                        if refresh_context is None:
                            return self.reject(403, 'session_registry_unavailable')
                        try:
                            current = refresh_context()
                            if any(current.get(key) != context.get(key) for key in ('student', 'permissions_version', 'model_policy')) or current['memory']['version'] != context['memory']['version']:
                                return self.reject(403, 'session_authorization_changed')
                            dynamic = {t['function']['name']: t['function']['parameters']
                                       for t in current.get('session_registry', {}).get('tools', [])}
                        except Exception:
                            if context.get('reauthorize_history'):
                                return self.reject(403, 'history_authorization_unavailable')
                            return self.reject(503, 'session_registry_unavailable')
                    permitted = {name for name in allowed_tools if not name.startswith('session_')} | set(dynamic)
                    if not isinstance(tools, list) or len(tools) > 8 or any(not isinstance(t, dict) or 'type' in t
                            or t.get('name') not in permitted
                            or (t.get('name') in dynamic and t.get('input_schema') != dynamic[t['name']]) for t in tools):
                        return self.reject(403, 'tool_policy_denied')
                except (ValueError, TypeError):
                    return self.reject(400, 'invalid_request')
                if stopping.is_set() or monotonic() >= expires:
                    return self.reject(403, 'task_expired')
                # Never forward client headers or enable provider-side search/tools.
                body = {k: v for k, v in body.items() if k in {
                    'model', 'max_tokens', 'messages', 'system', 'tools', 'tool_choice',
                    'stream', 'temperature', 'top_p', 'stop_sequences',
                }}
                if (turn_budget := context.get('turn_token_budget')) is not None and not any(
                        tool['name'] in {'build_learning_experiment', 'compose_learning_component'} for tool in tools):
                    body['max_tokens'] = min(body['max_tokens'], turn_budget)
                try:
                    body = attach_course_visual(body, context)
                    if len(json.dumps(body).encode()) > COURSE_VISUAL_REQUEST_BYTES:
                        return self.reject(413, 'course_visual_budget_exceeded')
                except (ValueError, KeyError, TypeError):
                    return self.reject(403, 'course_visual_context_denied')
                body['thinking'] = {'type': 'disabled'}
                if policy['operation'] == 'server.generate':
                    body['temperature'] = policy.get('temperature', .7)
                if policy['operation'] == 'server.generate' and policy.get('thinking') in ('low', 'high', 'max'):
                    body['thinking'] = {'type': 'enabled'}
                    body['output_config'] = {'effort': policy['thinking']}
                    body.pop('temperature', None)
                if policy['operation'] in ('quizzes.grade_question', 'quizzes.objective_analysis', 'quizzes.preview_parse', 'assistant.title', 'assistant.memory_extract'):
                    body['temperature'] = 0.4 if policy['operation'] == 'quizzes.objective_analysis' else 0.2
                record = {'request': len(requests) + 1, 'model': policy['model'],
                          'operation': policy.get('task_operation', policy['operation']), 'tier': policy['tier'],
                          'offered_tools': [tool['name'] for tool in tools], 'submitted_tools': [],
                          'max_output_tokens': body['max_tokens'],
                          'tool_count': len(tools), 'tool_schema_bytes': len(json.dumps(tools, ensure_ascii=False).encode()),
                          'status': 'started', 'usage': {}, 'usage_complete': False,
                          'tool_results': sum(b.get('type') == 'tool_result'
                              for m in body.get('messages', [])[-1:] if isinstance(m.get('content'), list)
                              for b in m['content'] if isinstance(b, dict))}
                if on_event:
                    on_event({'type': 'step', 'step': record['request']})
                requests.append(record)  # Failures consume the attempt; no invisible retries.
                started = monotonic()
                streaming = False
                connection = (HTTPSConnection if official else HTTPConnection)(
                    target.hostname, target.port, timeout=max(0.001, min(30, expires - monotonic())))
                upstream_socket = None
                try:
                    connection.connect()
                    upstream_socket = connection.sock
                    track(upstream_socket)
                    if monotonic() >= expires:
                        raise TimeoutError('Task expired')
                    connection.request('POST', target.path, json.dumps(body).encode(), {
                        'Content-Type': 'application/json', 'x-api-key': upstream_key,
                        'anthropic-version': '2023-06-01',
                    })
                    with connection.getresponse() as response:
                        if response.status != 200:
                            record['status'] = f'upstream_http_{response.status}'
                            if 400 <= response.status < 500 and response.status not in (408, 409, 429):
                                fatal_status = response.status
                                return self.reject(response.status, 'upstream_non_retryable')
                            return self.reject(502, 'upstream_unavailable')
                        if 'text/event-stream' not in response.headers.get('Content-Type', ''):
                            record['status'] = 'invalid_protocol'
                            return self.reject(502, 'upstream_protocol_error')
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/event-stream')
                        self.send_header('Cache-Control', 'no-store')
                        self.end_headers()
                        streaming = True
                        size = 0
                        source_complete = output_reported = False
                        while True:
                            line = response.readline(65537)
                            if not line:
                                break
                            size += len(line)
                            if len(line) > 65536 or size > 2097152 or monotonic() >= expires:
                                raise RuntimeError('Response budget exceeded')
                            if line.startswith(b'data: '):
                                event = json.loads(line[6:])
                                public = text_delta(event)
                                if on_event and public:
                                    on_event(public)
                                if event.get('type') == 'message_start':
                                    model = event.get('message', {}).get('model')
                                    if isinstance(model, str) and len(model) <= 160:
                                        record['reported_model'] = model
                                if event.get('type') == 'content_block_start':
                                    block = event.get('content_block')
                                    if isinstance(block, dict) and block.get('type') == 'tool_use':
                                        name = block.get('name')
                                        record['submitted_tools'].append(name if name in record['offered_tools'] else '<unoffered>')
                                usage = event.get('usage', event.get('message', {}).get('usage', {}))
                                counts = {k: v for k, v in usage.items()
                                    if k in ('input_tokens', 'output_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
                                    and type(v) is int and v >= 0} if isinstance(usage, dict) else {}
                                record['usage'].update(counts)
                                if event.get('type') == 'message_delta':
                                    output_reported = 'output_tokens' in counts
                                if event.get('type') == 'message_stop':
                                    source_complete = all(k in record['usage'] for k in ('input_tokens', 'output_tokens'))
                                    record['usage_complete'] = source_complete and output_reported
                            self.wfile.write(line)
                            self.wfile.flush()
                        record['status'] = 'completed' if source_complete else ('interrupted' if stopping.is_set() else 'incomplete')
                except Exception:
                    record['status'] = 'interrupted'
                    if not streaming and not stopping.is_set():
                        self.reject(502, 'upstream_unavailable')
                finally:
                    connection.close()
                    with io_lock:
                        active_sockets.discard(upstream_socket)
                    record['elapsed_ms'] = round((monotonic() - started) * 1000)
                    if on_event:
                        on_event({'type': 'model_observation', 'record': record})
            finally:
                lock.release()

    # Open the local audit destination before any paid request can be admitted.
    audit = os.fdopen(os.open(audit_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), 'a') if audit_path else None
    class TaskServer(ThreadingHTTPServer):
        daemon_threads = False  # server_close must join handlers before usage is persisted.

    server = TaskServer(('127.0.0.1', 0), Gateway)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    deadline = Timer(max(0.001, expires - monotonic()), stop_io)
    deadline.daemon = True
    deadline.start()
    try:
        yield {'url': f'http://127.0.0.1:{server.server_port}/v1', 'credential': capability,
               'requests': requests, 'mode': mode, 'policy': policy, 'task_id': task_id}
    finally:
        stop_io()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        deadline.cancel()
        deadline.join()
        if audit:
            with audit:
                audit.write(json.dumps({'task_id': task_id, 'at': datetime.now(timezone.utc).isoformat(),
                    'operation': policy['operation'], 'mode': mode, 'model': policy['model'], 'requests': requests}) + '\n')
