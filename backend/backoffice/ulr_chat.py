"""Bounded ULR execution for a teacher's workbench task."""
import json
import re
from copy import copy
from time import monotonic

from django.db import close_old_connections

from ai_assistant.services.dsh_scope import check_execution, current_execution, generation_scope
from ai_engine.service import AIEngine
from ai_engine.tool_run import ToolRunCoordinator, distinct_batch_calls


GROUPS = {
    'questions': ('search_knowledge', 'quick_generate', 'launch_arc_pipeline', 'check_pipeline_status',
                  'get_workbench_stats', 'list_questions'),
    'students': ('get_student_detail', 'send_notification'),
    'content': ('list_courses', 'list_articles'),
}


@generation_scope()
def run_workbench(messages, tools, executor, progress):
    execution = current_execution()
    definitions = {tool['function']['name']: tool for tool in tools}
    discovery = AIEngine._tool_def('find_teaching_tools',
        '切换教研工具。questions 为出题、审题和题库，students 为学情和通知预览，content 为课程和文章。',
        {'type': 'object', 'properties': {'group': {'type': 'string', 'enum': list(GROUPS)}},
         'required': ['group'], 'additionalProperties': False})
    definitions['find_teaching_tools'] = discovery
    prompt = messages[-1]['content'].casefold()
    group = ('students' if re.search(r'通知|学情|学生|学员|\bstudents?\b|\bnotif(?:y|ications?)\b', prompt) else
             'content' if re.search(r'课程|文章|\bcourses?\b|\barticles?\b', prompt) else 'questions')
    generation_requested = False

    def execute(name, arguments):
        close_old_connections()
        try:
            with generation_scope(execution):
                if name == 'find_teaching_tools':
                    target = arguments['group']
                    return {'group': target, 'tools': list(GROUPS[target])}
                # A timed-out worker can finish later. Only the coordinator publishes results.
                worker = copy(executor)
                worker.generated_batches, worker.confirmations = [], []
                worker.check_dsh_scope()
                return worker(name, arguments)
        finally:
            close_old_connections()

    coordinator = ToolRunCoordinator(execute, [], on_step=progress, tool_timeout_seconds=35, strict_arguments=True)
    for index in range(8):
        check_execution(execution)
        offered = [definitions[name] for name in GROUPS[group] if name in definitions] + [discovery] if index < 7 else []
        model_messages = [*messages, coordinator.response_context()]
        if len(json.dumps([model_messages, offered], ensure_ascii=False).encode()) > 65536:
            raise ValueError('教研对话上下文超过本轮预算。')
        remaining = execution['deadline'] - monotonic()
        if remaining <= 0:
            raise ValueError('教研对话超过本轮时限。')
        response = AIEngine.call_provider(model_messages, operation='assistant.chat.exam_generator',
            temperature=0.6, max_tokens=2500, tools=offered or None, tool_choice='auto' if offered else None,
            raise_on_error=True, max_retries=0, timeout_seconds=min(30, remaining))
        check_execution(execution)
        result = response['choices'][0]
        message = result['message']
        content = message.get('content') or ''
        calls = AIEngine._extract_tool_calls(response)
        if (AIEngine._has_open_dsml(content) or len(calls) > 7
                or not AIEngine._complete_tool_round(result.get('finish_reason'), calls, offered)):
            raise ValueError('教研对话未返回完整答复。')
        message['content'] = AIEngine._strip_dsml(content)
        if not calls:
            if generation_requested and not executor.generated_batches:
                raise ValueError('本次未生成可审核的题目，请重试。')
            return response
        calls = distinct_batch_calls(calls, {'quick_generate', 'launch_arc_pipeline', 'send_notification'})
        coordinator.tool_definitions = offered
        outcomes = coordinator.execute_batch(calls, index + 1)
        messages.append({**message, 'role': 'assistant', 'tool_calls': [outcome.call.tool_call for outcome in outcomes]})
        messages.extend({'role': 'tool', 'tool_call_id': outcome.call.call_id, 'content': outcome.result} for outcome in outcomes)
        for outcome in outcomes:
            name = outcome.call.name
            generation_requested |= name == 'quick_generate' and not outcome.call.error
            if outcome.failed:
                continue
            result = json.loads(outcome.result)
            if name == 'find_teaching_tools':
                group = result['group']
            elif name == 'quick_generate':
                executor.generated_batches.extend(result['questions'])
            elif name == 'launch_arc_pipeline':
                executor.confirmations.append({'type': 'arc', 'payload': result['payload']})
            elif name == 'send_notification':
                executor.confirmations.append({'type': 'notification', 'payload': result['preview']})
