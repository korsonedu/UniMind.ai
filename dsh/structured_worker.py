"""One temporary DSH structured task, no persistent student session or callbacks."""
from contextlib import ExitStack
import json
from math import ceil
from pathlib import Path
import sys
from time import monotonic

from deepseek_harness import DeepSeekHarness
from gateway import AttemptTimeout, task_gateway
from worker import reserve_slot


ROOT = Path(__file__).resolve().parent


class RetryableTask(Exception):
    """Provider stream was malformed; the caller may retry once."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def turn_error(result):
    for event in reversed(result.events):
        if event.get('type') != 'turn/end':
            continue
        reason = (event.get('data') or {}).get('reason') or {}
        error = reason.get('error') or {}
        if reason.get('kind') == 'error' and isinstance(error.get('code'), str):
            return error['code']
    return None


def execute(payload, diagnostics):
    context, model = payload['context'], payload['model']
    tool = context['tools'][0]['function']
    with ExitStack() as stack:
        if not reserve_slot(stack, payload['state_dir']):
            raise RuntimeError('Runtime capacity exhausted')
        audit = None
        if model['mode'] == 'deepseek-official':
            directory = Path(payload['state_dir']).parent / 'usage'
            directory.mkdir(mode=0o700, exist_ok=True)
            audit = directory / 'gateway-usage.jsonl'
        with task_gateway(context, model['url'], model.get('key'), model['mode'], audit,
                          api_keys=model.get('api_keys', ())) as gateway:
            diagnostics['key_failures'] = gateway['key_failures']
            if payload.get('observe'):
                diagnostics['observations'] = gateway['requests']
            with DeepSeekHarness(dsh_home=payload['home'], cwd=payload['home'],
                patches=(str(ROOT / 'profile.patch.yml'), str(ROOT / 'structured.patch.yml')),
                provider='deepseek-official', model=context['model_policy']['model'],
                base_url=gateway['url'], api_key=gateway['credential'], max_tokens=context['model_policy']['max_tokens'],
                request_timeout_seconds=max(1, ceil(gateway['deadline'] - monotonic())),
                initialize_timeout_seconds=20,
                reasoning_effort=context['model_policy'].get('thinking'),
                env={'UNIMIND_DSH_TASK_INSTRUCTION': context['task_instruction'], 'UNIMIND_DSH_STRUCTURED_TOOL': json.dumps(tool, ensure_ascii=False),
                     'UNIMIND_DSH_RESEARCH': json.dumps({key: context.get(key) for key in ('research_tools', 'research_groups', 'bridge')}, ensure_ascii=False)}) as harness:
                result = harness.run(payload['prompt'])
        if result.finish_reason != 'completed' or not gateway['requests'] or any(request['status'] != 'completed' for request in gateway['requests']):
            for request in gateway['requests']:
                if request.get('error_category') in {
                    'connect_timeout', 'read_idle_timeout', 'thinking_timeout', 'stream_stall', 'attempt_deadline_exceeded',
                }:
                    raise AttemptTimeout(request['error_category'])
            if result.finish_reason == 'error' and turn_error(result) == 'MALFORMED_RESPONSE':
                raise RetryableTask('MALFORMED_RESPONSE')
            if (context['model_policy']['operation'] in {'assistant.prism_observe', 'assistant.prism_complete'}
                    and not context.get('research_tools') and gateway['requests']
                    and all(request['status'] == 'completed' for request in gateway['requests'])):
                raise RetryableTask('INCOMPLETE_TASK')
            raise RuntimeError('Incomplete structured task')
        calls, outputs = set(), []
        for event in result.events:
            data = event.get('data', {})
            if event.get('type') == 'tool/call' and data.get('name') == tool['name']:
                calls.add(data['callId'])
            if event.get('type') == 'tool/result' and data.get('message', {}).get('toolCallId') in calls:
                if data['message'].get('isError'):
                    raise RuntimeError('Collector failed')
                outputs.append(data.get('meta', {}).get('unimindStructured'))
        if len(outputs) != 1 or len(calls) != 1 or not isinstance(outputs[0], dict):
            raise RuntimeError('Expected one successful collector')
        return outputs[0]


if __name__ == '__main__':
    diagnostics = {}
    try:
        payload = json.load(sys.stdin)
        response = {'status': 200, 'result': execute(payload, diagnostics)}
    except RetryableTask as exc:
        response = {'status': 503, 'error': 'DSH 结构化任务未完成。', 'code': exc.code, 'retryable': True}
    except AttemptTimeout as exc:
        response = {'status': 503, 'error': 'DSH 结构化任务超时。', 'code': exc.category}
    except Exception as exc:
        code = {'Collector failed': 'COLLECTOR_FAILED', 'Incomplete structured task': 'INCOMPLETE_TASK',
            'Expected one successful collector': 'INVALID_COLLECTOR_COUNT', 'Runtime capacity exhausted': 'CAPACITY_EXHAUSTED'}.get(
                str(exc), 'TASK_FAILED')
        response = {'status': 503, 'error': 'DSH 结构化任务未完成。', 'code': code}
    response.update(diagnostics)
    print(json.dumps(response, ensure_ascii=False, allow_nan=False))
