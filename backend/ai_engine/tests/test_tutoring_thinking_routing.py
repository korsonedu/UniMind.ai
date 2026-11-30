import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import requests

from ai_engine.config import FALLBACK_FAST, get_model_for_task, get_vision_model_for_task
from ai_engine.service import AICallError, AIEngine


PLANNER = 'assistant.chat.planner'


@pytest.mark.parametrize('operation', [PLANNER, f'{PLANNER}.learning', f'{PLANNER}.prototype'])
def test_tutoring_uses_low_reasoning_effort_for_text_and_vision(monkeypatch, operation):
    monkeypatch.delenv('AI_CHAT_THINKING', raising=False)
    monkeypatch.delenv('AI_VISION_THINKING', raising=False)
    assert get_model_for_task(operation)['thinking'] == 'low'
    assert get_vision_model_for_task(operation)['thinking'] == 'low'


@pytest.mark.parametrize('operation', [f'{PLANNER}.workbench_overview', f'{PLANNER}.workbench.qbank_extract',
                                       f'{PLANNER}.studio.notes', f'{PLANNER}.rsi_shadow'])
def test_non_tutoring_planner_operations_keep_thinking_off(monkeypatch, operation):
    monkeypatch.setenv('AI_CHAT_THINKING', 'true')
    monkeypatch.setenv('AI_VISION_THINKING', 'true')
    assert get_model_for_task(operation)['thinking'] is None
    assert get_vision_model_for_task(operation)['thinking'] is None


@pytest.mark.parametrize('switch', ['false', '0'])
def test_vision_override_and_chat_opt_out_preserve_other_routes(monkeypatch, switch):
    monkeypatch.delenv('AI_CHAT_THINKING', raising=False)
    monkeypatch.delenv('AI_MODEL_VISION', raising=False)
    monkeypatch.setenv('AI_VISION_THINKING', switch)
    assert get_model_for_task(PLANNER)['thinking'] == 'low'
    assert get_vision_model_for_task(PLANNER)['thinking'] is None

    monkeypatch.setenv('AI_CHAT_THINKING', switch)
    monkeypatch.setenv('AI_VISION_THINKING', 'true')
    assert get_model_for_task(PLANNER)['thinking'] is None
    assert get_vision_model_for_task(PLANNER)['thinking'] is None
    assert get_model_for_task('pipeline.reviewer')['thinking'] == 'high'
    assert get_vision_model_for_task('pipeline.reviewer')['thinking'] == 'high'
    assert get_vision_model_for_task('quizzes.grade')['model'] == FALLBACK_FAST
    assert get_vision_model_for_task('quizzes.grade')['thinking'] is None


@pytest.mark.parametrize('switch,expected', [(None, None), ('false', None), ('unknown', None),
                                             (' true ', 'high'), ('1', 'high'), ('YES', 'high'), ('on', 'high')])
def test_answer_thinking_is_opt_in_and_matches_only_the_exact_operation(monkeypatch, switch, expected):
    if switch is None:
        monkeypatch.delenv('AI_ANSWER_THINKING', raising=False)
    else:
        monkeypatch.setenv('AI_ANSWER_THINKING', switch)
    assert get_model_for_task('answer')['thinking'] == expected
    for operation in ('answer.review', 'quizzes.grade'):
        assert get_model_for_task(operation)['thinking'] is None
        assert get_vision_model_for_task(operation)['thinking'] is None


@pytest.mark.parametrize('preserve_choice', [False, True])
def test_required_tool_disables_thinking_without_mutating_history(preserve_choice):
    config = {'model': FALLBACK_FAST, 'thinking': 'high'}
    tools = [AIEngine._tool_def('lookup', 'Lookup', {'type': 'object'})]
    messages = [{'role': 'assistant', 'content': None, 'reasoning_content': '内部核验'}]

    required = AIEngine._build_body(config, messages, 0.7, 1024, tools, 'required',
                                    _preserve_tool_choice=preserve_choice)
    assert required['tool_choice'] == 'required'
    assert required['thinking'] == {'type': 'disabled'}
    assert required['tools'] == tools
    assert required['messages'] == [{'role': 'assistant', 'content': None}]

    automatic = AIEngine._build_body(config, messages, 0.7, 1024, tools, 'auto')
    assert automatic['thinking'] == {'type': 'enabled'}
    assert automatic['messages'][0]['reasoning_content'] == '内部核验'


@pytest.mark.parametrize('runtime', ['ulr', 'legacy'])
def test_structured_output_preserves_required_submission(monkeypatch, settings, runtime):
    settings.UNIMIND_LEARNING_RUNTIME = runtime
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('AI_CHAT_THINKING', 'true')
    response = MagicMock(status_code=200)
    response.json.return_value = {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [
        {'id': 'submission', 'type': 'function', 'function': {'name': 'output', 'arguments': '{"checked": true}'}},
    ]}}]}
    post = MagicMock(return_value=response)
    monkeypatch.setattr('ai_engine.service._session.post', post)

    schema = {'type': 'object', 'properties': {'checked': {'type': 'boolean'}}, 'required': ['checked']}
    assert AIEngine.structured_output([{'role': 'user', 'content': '核验这一步。'}], schema,
                                      operation=PLANNER, raise_on_error=True) == {'checked': True}
    body = post.call_args.kwargs['json']
    assert body['tool_choice'] == 'required' and body['thinking'] == {'type': 'disabled'}
    assert 'stream' not in body


def stream_response(deltas, finish, *, decode_unicode=False):
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    choices = [{'delta': delta, 'finish_reason': None} for delta in deltas]
    choices.append({'delta': {}, 'finish_reason': finish})
    lines = [f'data: {json.dumps({"choices": [choice]})}' for choice in choices] + ['data: [DONE]']
    response.iter_lines.return_value = iter(lines if decode_unicode else [line.encode() for line in lines])
    return response


def test_legacy_stream_with_thinking_off_sends_clean_history(monkeypatch, settings):
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('AI_CHAT_THINKING', 'false')
    post = MagicMock(return_value=stream_response([{'reasoning_content': '内部核验'}, {'content': '答复'}],
                                                  'stop', decode_unicode=True))
    monkeypatch.setattr('ai_engine.service._session.post', post)

    messages = [{'role': 'assistant', 'content': '旧答复', 'reasoning_content': '旧推理'}]
    assert list(AIEngine.call_ai_stream(messages, operation=PLANNER, max_retries=0)) == ['答复']
    body = post.call_args.kwargs['json']
    assert body['thinking'] == {'type': 'disabled'}
    assert 'reasoning_content' not in body['messages'][0]


def test_legacy_tool_stream_does_not_show_reasoning_only_final_reply(monkeypatch, settings):
    settings.UNIMIND_LEARNING_RUNTIME = 'legacy'
    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setattr(AIEngine, 'call_ai', lambda **kwargs: {
        'choices': [{'finish_reason': 'length', 'message': {'content': None, 'reasoning_content': '内部核验'}}],
    })
    emit = MagicMock()

    reply = AIEngine.call_ai_with_streaming_tools([], [], None, on_step=emit, operation=PLANNER, max_tool_rounds=0)
    assert reply['content'] == ''
    emit.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize('has_image,thinking,turn_budget,initial_timeout', [
    (False, True, 60, 60),
    (True, True, 120, 75),
    (True, False, 120, 75),
    (False, False, 60, 20),
])
def test_tutoring_round_trip_keeps_reasoning_private_and_caps_request_timeout(
        monkeypatch, settings, user, has_image, thinking, turn_budget, initial_timeout):
    from ai_assistant.models import AIChatMessage, Bot, Conversation
    from ai_assistant.services.runtime import ulr_runtime
    from ai_engine import service
    from ai_engine.observability import observe_runtime
    from users.models import CourseStudentStatus

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    monkeypatch.setenv('AI_CHAT_THINKING', str(thinking).lower())
    monkeypatch.delenv('AI_VISION_THINKING', raising=False)
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    image = 'https://example.invalid/diagram.png'
    question = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
        role='user', content='请解释这个概念。', metadata={'chat_images': [{'url': image}]} if has_image else {})
    claims = {'message_id': question.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    requests, events = [], []
    elapsed = 0
    monkeypatch.setattr(ulr_runtime, 'monotonic', lambda: elapsed)
    monkeypatch.setattr(service, 'time', SimpleNamespace(monotonic=lambda: elapsed))

    def post(url, *, json, timeout, **kwargs):
        requests.append((json, timeout))
        if len(requests) == 1:
            return stream_response(([
                {'reasoning_content': '核对条件。'}, {'reasoning_content': '检查单位。'},
            ] if thinking else []) + [
                {'tool_calls': [{'index': 0, 'id': 'find', 'function': {
                    'name': 'find_learning_tools', 'arguments': '{"group":'}}]},
                {'tool_calls': [{'index': 0, 'function': {'arguments': '"resources"}'}}]},
            ], 'tool_calls')
        return stream_response([{'content': '这是核对后的讲解。'}], 'stop')

    def check_active():
        nonlocal elapsed
        if len(requests) == 1:
            elapsed = turn_budget - 7

    monkeypatch.setattr('ai_engine.service._session.post', post)
    with observe_runtime('ulr', claims['conversation_id']):
        content, *_ = ulr_runtime.run_turn(user, question.content, claims, events.append, source=question.pk,
                                           check_active=check_active)

    (first, first_timeout), (second, second_timeout) = requests
    assert first_timeout == initial_timeout and second_timeout == 7
    assert first['thinking'] == second['thinking'] == {'type': 'enabled' if thinking else 'disabled'}
    if thinking:
        assert first['max_tokens'] == second['max_tokens'] == 2048
        assert 'max_completion_tokens' not in first and 'max_completion_tokens' not in second
        assert first['reasoning_effort'] == second['reasoning_effort'] == 'low'
    else:
        assert first['max_completion_tokens'] == 1024
        assert 'reasoning_effort' not in first and 'reasoning_effort' not in second
    if has_image:
        assert first['messages'][1]['content'][-1] == {'type': 'image_url', 'image_url': {'url': image}}
        assert all(tool['function']['name'] != 'save_learning_continuation' for tool in first['tools'])
    assert '只有不同读法会改变方程时' in first['messages'][0]['content']
    assistant, result = second['messages'][-2:]
    assert assistant['tool_calls'][0]['function']['arguments'] == '{"group":"resources"}'
    assert result['role'] == 'tool' and result['tool_call_id'] == 'find'
    if thinking:
        assert assistant['reasoning_content'] == '核对条件。检查单位。'
    else:
        assert 'reasoning_content' not in assistant
    visible_events = json.dumps(events, ensure_ascii=False)
    assert '核对条件。' not in visible_events and '检查单位。' not in visible_events
    assert content == '这是核对后的讲解。'


@pytest.mark.django_db
@pytest.mark.parametrize('formal', [False, True])
@pytest.mark.parametrize('student_request', [
    '我已经算出结果了，只给我一个提示。',
    '我已经在聊天里提交了。请核对做完的解法和最终结论。',
])
def test_both_ulr_turns_include_the_same_disclosure_policy(monkeypatch, settings, user, formal, student_request):
    from rest_framework.exceptions import PermissionDenied
    from ai_assistant.models import AIChatMessage, Bot, Conversation, ConversationProject, ProjectLearning
    from ai_assistant.services.learning_tasks import create_task
    from ai_assistant.services.runtime.bridge import build_context, execute_tool
    from ai_assistant.services.runtime.ulr_runtime import run_turn
    from users.models import CourseStudentStatus

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    project = None
    metadata = {}
    if formal:
        project = ConversationProject.objects.create(user=user, name='算术练习')
        ProjectLearning.objects.create(project=project, planning_enabled=True)
        task = create_task(project, {'stage_id': '', 'purpose': 'diagnostic', 'title': '算术练习',
            'instructions': '写出计算过程。', 'definition': {
                'prompt': '计算两个整数的差。', 'response_type': 'explanation', 'criteria': ['正确应用减法']}})
        metadata['learning_activity'] = {'task': {'id': str(task.pk)}}
    room = Conversation.objects.create(user=user, bot=bot, project=project, conversation_id=uuid4())
    question = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
        role='user', content=student_request, metadata=metadata)
    claims = {'message_id': question.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    provider = MagicMock(return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': '请验算这一步。'}}]})
    monkeypatch.setattr(AIEngine, 'call_provider', provider)

    _, _, task_id, *_ = run_turn(user, question.content, claims, lambda event: None,
                                source=question.pk, check_active=lambda: None)

    assert task_id == (str(task.pk) if formal else None)
    prompt = provider.call_args.args[0][0]['content']
    prompt_file = Path(settings.BASE_DIR) / 'prompts/ai_assistant/bots/xiaoyu/dsh_system_prompt.txt'
    shared_section = prompt_file.read_text(encoding='utf-8').split('教学辅导与答案披露\n', 1)[1].split('\n\n', 1)[0]
    assert shared_section in prompt
    assert all(requirement in shared_section for requirement in (
        '第一处错误', '任何等价形式', '一个可立即执行的下一步',
        '核对：', '后续步骤', '明确判断学生原答案是否成立', '完整解析：', '独立的致命错误',
        '只给明确判断、第一处分歧和一个可立即执行的修正步骤',
        '服务端给出的提交状态', '正文、卡片及其图中标记遵守同一披露尺度',
        '即使已经写出了结果，也按提示处理', '让学生自己完成这一步', '沿已展示的推导算到需要核对的结论',
    ))
    assert provider.call_args.args[0][1]['content'] == student_request
    assert provider.call_count == 1
    assert ('当前正式任务尚未核验提交' in prompt) == formal
    dsh_context = build_context(user, student_request, chat_context=claims)
    assert dsh_context['turn_policy_instruction'] in prompt
    if formal:
        assert 'present_learning_visual' not in {
            tool['function']['name'] for tool in provider.call_args.kwargs['tools']
        }
        assert 'presentation' not in dsh_context['tool_groups']
        with pytest.raises(PermissionDenied, match='不允许生成图示'):
            execute_tool(user, 'present_learning_visual', {}, dsh_context['memory']['version'], chat_context=claims)


@pytest.mark.parametrize('message,attached,expected', [
    ('请讲解解题步骤', True, True),
    ('What does this diagram show?', True, True),
    ('Can you draw a graph of this function?', False, True),
    ('把结构画成一张示意图。', False, True),
    ('Please do not draw a diagram.', True, False),
    ('Use text only. Do not draw a diagram.', True, False),
    ('Just describe it in text. No graph, chart or plot please.', True, False),
    ('只用文字说明，别画图。', True, False),
    ('不要画柱状图，请画折线图。', True, True),
    ('Do not draw a bar chart. Plot a line chart instead.', False, True),
    ("Don't draw a bar chart; switch to a line chart instead.", False, True),
    ('换成折线图。', False, True),
    ('只用文字解释这个函数。', False, False),
    ('Text only, please. Describe the trend.', True, False),
    ('先只用文字解释，再画一张示意图。', True, True),
    ('只用正文，核对我写的单位。', True, False),
    ('不要配图。请说明两者关系。', True, False),
    ("Don't include a diagram. Please explain the sign.", True, False),
    ('Please show me a diagram.', False, True),
    ('Include a simple diagram to explain.', False, True),
    ('Could you give me a diagram?', False, True),
    ('Use a diagram to illustrate this relation.', False, True),
])
def test_presentation_tool_respects_the_requested_format(message, attached, expected):
    from ai_assistant.services.runtime.tool_routing import grouped_tools
    from ai_assistant.services.views.cards import PRESENTATION_TOOL

    tools, groups, _ = grouped_tools([PRESENTATION_TOOL], message, attached_visual=attached)
    assert [tool['function']['name'] for tool in tools] == (
        ['present_learning_visual', 'find_learning_tools'] if expected else [])
    assert ('presentation' in groups) is expected
    assert not grouped_tools([], message, attached_visual=attached)[0]


@pytest.mark.django_db
def test_explicit_text_only_rejects_unoffered_drawing_in_both_executors(monkeypatch, settings, user):
    from rest_framework.exceptions import PermissionDenied
    from ai_assistant.models import AIChatMessage, Bot, Conversation
    from ai_assistant.services.runtime.bridge import build_context, execute_tool
    from ai_assistant.services.runtime.ulr_runtime import run_turn
    from users.models import CourseStudentStatus

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    message = 'Use text only. Do not draw a diagram. Describe the graph in my sketch.'
    current = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
        role='user', content=message, metadata={'chat_images': [{'url': 'https://example.invalid/diagram.png'}]})
    claims = {'message_id': current.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    graph = {'type': 'function_graph', 'payload': {'expressions': [{'points': [{'x': 0, 'y': 1}, {'x': 1, 'y': 2}]}]}}
    context = build_context(user, message, chat_context=claims, attached_visual=True)
    for tools in (context['tools'], context['available_tools']):
        assert 'present_learning_visual' not in {tool['function']['name'] for tool in tools}
    assert 'presentation' not in context['tool_groups']
    with pytest.raises(PermissionDenied, match='不允许生成图示'):
        execute_tool(user, 'present_learning_visual', graph, context['memory']['version'], chat_context=claims)

    provider = MagicMock(side_effect=[
        {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'unsolicited-chart', 'type': 'function',
            'function': {'name': 'present_learning_visual', 'arguments': json.dumps(graph)},
        }]}}]},
        {'choices': [{'finish_reason': 'stop', 'message': {'content': 'The line rises.'}}]},
    ])
    monkeypatch.setattr(AIEngine, 'call_provider', provider)
    content, cards, *_ = run_turn(user, message, claims, lambda event: None,
                                source=current.pk, check_active=lambda: None)

    assert content == 'The line rises.'
    assert cards == []
    assert all('present_learning_visual' not in {tool['function']['name'] for tool in call.kwargs['tools'] or []}
               for call in provider.call_args_list)
    reply_to_tool = json.loads(provider.call_args_list[1].args[0][-1]['content'])
    assert reply_to_tool['error']['code'] == 'unknown_tool'


@pytest.mark.django_db(transaction=True)
def test_chart_type_switch_discovers_and_executes_the_tool_and_returns_line_card(monkeypatch, settings, user):
    from ai_assistant.models import AIChatMessage, Bot, Conversation
    from ai_assistant.services.runtime.ulr_runtime import run_turn
    from users.models import CourseStudentStatus

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    message = '不要画柱状图，请画一张连接 (1, 2) 和 (2, 5) 的折线图。'
    question = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
                                            role='user', content=message)
    claims = {'message_id': question.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    points = [{'x': 1, 'y': 2}, {'x': 2, 'y': 5}]
    visual = {'type': 'function_graph', 'payload': {'expressions': [{'points': points}]}}
    provider = MagicMock(side_effect=[
        {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'presentation-group', 'type': 'function',
            'function': {'name': 'find_learning_tools', 'arguments': '{"group":"presentation"}'},
        }]}}]},
        {'choices': [{'finish_reason': 'tool_calls', 'message': {'tool_calls': [{
            'id': 'line-chart', 'type': 'function',
            'function': {'name': 'present_learning_visual', 'arguments': json.dumps(visual)},
        }]}}]},
        {'choices': [{'finish_reason': 'stop', 'message': {'content': '折线经过两点。'}}]},
    ])
    monkeypatch.setattr(AIEngine, 'call_provider', provider)

    _, cards, *_ = run_turn(user, message, claims, lambda event: None, source=question.pk, check_active=lambda: None)

    for call in provider.call_args_list[:2]:
        assert 'present_learning_visual' in {tool['function']['name'] for tool in call.kwargs['tools']}
    assert len(cards) == 1 and cards[0]['type'] == 'function_graph'
    assert cards[0]['payload']['expressions'][0]['points'] == points


@pytest.mark.django_db
@pytest.mark.parametrize('message,with_image,output', [
    ('把这组纯文本数据画成折线图', False, 'chart_requested'),
    ('Plot these numbers from plain text as a line chart.', False, 'chart_requested'),
    ('附件上的曲线只要文字描述。', True, 'text_only'),
    ('Replace my attached figure with a chart using the updated numbers.', True, 'chart_requested'),
])
def test_turn_policy_matches_initial_discovery_and_execution_in_both_runtimes(
        settings, user, message, with_image, output):
    from rest_framework.exceptions import PermissionDenied
    from ai_assistant.models import AIChatMessage, Bot, Conversation
    from ai_assistant.services.runtime.bridge import build_context, execute_tool
    from users.models import CourseStudentStatus

    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    metadata = {'chat_images': [{'url': 'https://example.invalid/diagram.png'}]} if with_image else {}
    current = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
        role='user', content=message, metadata=metadata)
    claims = {'message_id': current.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    chart_name = 'present_learning_visual'
    points = [{'x': 1, 'y': 2}, {'x': 2, 'y': 5}]
    graph = {'type': 'function_graph', 'payload': {'expressions': [{'points': points}]}}

    for ulr in (False, True):
        context = build_context(user, message, chat_context=claims, ulr=ulr)
        assert context['turn_policy'] == {
            'input_medium': 'mixed' if with_image else 'plain_text',
            'allowed_output_modalities': output,
            'disclosure_scope': 'hint',
        }
        expected = output == 'chart_requested'
        assert (chart_name in {tool['function']['name'] for tool in context['tools']}) is expected
        assert ('presentation' in context['tool_groups']) is expected
        executor_kwargs = {'practice_questions': set()} if ulr else {}
        if expected:
            assert context['tool_groups']['presentation']['tools'][0]['function']['name'] == chart_name
            result = execute_tool(user, chart_name, graph, context['memory']['version'],
                                  chat_context=claims, **executor_kwargs)
            assert result['visual']['payload']['expressions'][0]['points'] == points
        else:
            with pytest.raises(PermissionDenied, match='不允许生成图示'):
                execute_tool(user, chart_name, graph, context['memory']['version'],
                             chat_context=claims, **executor_kwargs)


@pytest.mark.parametrize('message,formal,verified,scope', [
    ('请只给我一点提示。', False, False, 'hint'),
    ('Can you verify my derivation?', True, False, 'verification'),
    ('Check my work without revealing the full solution.', False, False, 'verification'),
    ('What is the correct answer for the right triangle?', False, False, 'hint'),
    ('我已在聊天里提交了，给我完整解析。', True, False, 'hint'),
    ('请给我的原作答做个完整复盘。', True, True, 'full_review'),
])
def test_turn_disclosure_scope_uses_verified_submission(message, formal, verified, scope):
    from ai_assistant.services.runtime.tutoring_policy import resolve_tutoring_turn

    policy = resolve_tutoring_turn(message, formal_task=formal, submission_verified=verified)
    assert policy.disclosure_scope == scope
    assert policy.allows_tool('present_learning_visual') is not formal


@pytest.mark.django_db
@pytest.mark.parametrize('enabled,message,budget,disable_thinking', [
    (False, 'Give me one hint.', 2048, False),
    (True, 'Give me one hint.', 384, True),
    (True, 'Please verify my second calculation.', 768, False),
    (True, 'Can you show me the full solution?', 2048, False),
])
def test_tutoring_mode_budget_changes_the_existing_stream_only(
        monkeypatch, settings, user, enabled, message, budget, disable_thinking):
    from ai_assistant.models import AIChatMessage, Bot, Conversation
    from ai_assistant.services.runtime.bridge import build_context
    from ai_assistant.services.runtime.ulr_runtime import run_turn
    from users.models import CourseStudentStatus

    settings.UNIMIND_LEARNING_RUNTIME = 'ulr'
    settings.UNIMIND_TUTORING_MODE_BUDGET = enabled
    settings.UNIMIND_CONTENT_INSTITUTION_ID = 'global'
    settings.USE_MEM0 = False
    monkeypatch.setenv('AI_CHAT_THINKING', '1')
    CourseStudentStatus.objects.create(user=user, is_course_student=True)
    bot = Bot.objects.create(name='小宇', is_xiaoyu=True)
    room = Conversation.objects.create(user=user, bot=bot, conversation_id=uuid4())
    current = AIChatMessage.objects.create(user=user, bot=bot, conversation_id=room.conversation_id,
                                            role='user', content=message)
    claims = {'message_id': current.pk, 'conversation_id': str(room.conversation_id), 'bot_id': bot.pk}
    provider = MagicMock(return_value={'choices': [{'finish_reason': 'stop', 'message': {'content': 'Check the units.'}}]})
    monkeypatch.setattr(AIEngine, 'call_provider', provider)

    run_turn(user, message, claims, lambda event: None, source=current.pk, check_active=lambda: None)

    provider.assert_called_once()
    assert callable(provider.call_args.kwargs['on_text'])
    assert provider.call_args.kwargs['max_tokens'] == budget
    assert provider.call_args.kwargs.get('disable_thinking', False) is disable_thinking
    assert build_context(user, message, chat_context=claims).get('turn_token_budget') == (budget if enabled else None)


@pytest.fixture
def provider_transport(monkeypatch, settings):
    from ai_engine import service
    from ai_engine.circuit_breaker import AICircuitBreaker

    settings.UNIMIND_DSH_GENERATION_ENABLED = False
    monkeypatch.setattr(AICircuitBreaker, 'record_failure', MagicMock())
    return service


@pytest.mark.parametrize('invalid_json', [False, True])
def test_provider_stream_distinguishes_missing_finish_from_invalid_json(
        monkeypatch, provider_transport, invalid_json):
    monkeypatch.setenv('LLM_API_KEY', 'test-key')
    response = stream_response([{'content': '未完成'}], None)
    if invalid_json:
        response.iter_lines.return_value = iter([b'data: invalid-json'])
    monkeypatch.setattr(provider_transport._session, 'post', MagicMock(return_value=response))

    with pytest.raises(AICallError) as caught:
        AIEngine.call_provider([], operation=PLANNER, raise_on_error=True,
                               on_text=lambda text: None, max_retries=0)

    assert caught.value.error_category == ('invalid_json' if invalid_json else 'incomplete')


@pytest.mark.parametrize('transport', ['json', 'callback', 'generator'])
@pytest.mark.parametrize('first_key_elapsed', [11, 30])
def test_key_failover_uses_one_call_deadline(monkeypatch, settings, provider_transport, transport, first_key_elapsed):
    service = provider_transport
    settings.LLM_REQUEST_TIMEOUT_SECONDS = 30
    monkeypatch.setattr(service, 'ordered_api_keys', lambda keys: ['first', 'backup'])
    monkeypatch.setattr(service, 'mark_api_key_unavailable', MagicMock())
    elapsed = 0
    monkeypatch.setattr(service, 'time', SimpleNamespace(monotonic=lambda: elapsed))
    declined = MagicMock(status_code=402, text='Quota exhausted')

    def reject_key():
        nonlocal elapsed
        elapsed = first_key_elapsed
        raise requests.HTTPError(response=declined)

    declined.raise_for_status.side_effect = reject_key
    reply = stream_response([{'content': '答复'}], 'stop')
    reply.json.return_value = {'choices': [{'message': {'content': '答复'}}]}
    requests_seen = []

    def post(url, *, headers, timeout, **kwargs):
        requests_seen.append((headers['Authorization'], timeout))
        return declined if len(requests_seen) == 1 else reply

    monkeypatch.setattr(service._session, 'post', post)

    def call():
        if transport == 'generator':
            return list(AIEngine.call_ai_stream([], max_retries=2))
        return AIEngine.call_provider([], timeout_seconds=30, max_retries=2, raise_on_error=True,
                                      on_text=MagicMock() if transport == 'callback' else None)

    if first_key_elapsed == 30:
        with pytest.raises(AICallError) as error:
            call()
        assert (error.value.status_code, error.value.error_category) == (504, 'timeout')
        assert requests_seen == [('Bearer first', 30)]
    else:
        assert call()
        assert requests_seen == [('Bearer first', 30), ('Bearer backup', 19)]


@pytest.mark.parametrize('transport', ['callback', 'generator'])
def test_stream_checks_original_deadline_after_key_failover(monkeypatch, settings, provider_transport, transport):
    service = provider_transport
    settings.LLM_REQUEST_TIMEOUT_SECONDS = 30
    monkeypatch.setattr(service, 'ordered_api_keys', lambda keys: ['first', 'backup'])
    monkeypatch.setattr(service, 'mark_api_key_unavailable', MagicMock())
    elapsed = 0
    monkeypatch.setattr(service, 'time', SimpleNamespace(monotonic=lambda: elapsed))
    declined = MagicMock(status_code=429, text='Rate limit')
    declined.raise_for_status.side_effect = requests.HTTPError(response=declined)
    reply = MagicMock(status_code=200)

    def lines(**kwargs):
        nonlocal elapsed
        elapsed = 30
        yield b'data: {"choices":[{"delta":{"content":"late"}}]}'

    reply.iter_lines.side_effect = lines

    def failover():
        nonlocal elapsed
        elapsed = 12
        yield declined
        yield reply

    post = MagicMock(side_effect=failover())
    monkeypatch.setattr(service._session, 'post', post)
    on_text = MagicMock()
    with pytest.raises(AICallError) as error:
        if transport == 'generator':
            next(AIEngine.call_ai_stream([], max_retries=2))
        else:
            AIEngine.call_provider([], timeout_seconds=30, max_retries=2, raise_on_error=True, on_text=on_text)
    assert (error.value.status_code, error.value.error_category) == (504, 'timeout')
    assert [call.kwargs['timeout'] for call in post.call_args_list] == [30, 18]
    on_text.assert_not_called()


@pytest.mark.parametrize('trickle_body', [False, True])
def test_provider_deadline_interrupts_slow_first_byte_and_partial_event(monkeypatch, provider_transport, trickle_body):
    service = provider_transport
    stop = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            if not trickle_body:
                stop.wait(2)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            try:
                self.wfile.write(b'data: ')
                while not stop.wait(0.02):
                    self.wfile.write(b' ')
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True, kwargs={'poll_interval': 0.02})
        worker.start()
        try:
            monkeypatch.setattr(service._session, 'trust_env', False)
            monkeypatch.setattr(service, 'get_model_for_task', lambda operation: {
                'api_key': 'local-key', 'base_url': f'http://127.0.0.1:{server.server_port}', 'model': 'local',
            })
            on_text = MagicMock()
            started = monotonic()
            with pytest.raises(AICallError) as error:
                AIEngine.call_provider([], timeout_seconds=0.25, max_retries=0, raise_on_error=True, on_text=on_text)
            assert monotonic() - started < 0.85
            assert (error.value.status_code, error.value.error_category) == (504, 'timeout')
            on_text.assert_not_called()
        finally:
            stop.set()
            server.shutdown()
            worker.join()


@pytest.mark.parametrize('error', [requests.Timeout(), requests.HTTPError(response=MagicMock(status_code=429)),
                                   requests.ConnectionError()])
def test_generator_does_not_replay_after_yielding(monkeypatch, provider_transport, error):
    service = provider_transport
    monkeypatch.setattr(service, 'ordered_api_keys', lambda keys: ['first', 'backup'])
    monkeypatch.setattr(service, 'mark_api_key_unavailable', MagicMock())

    def lines(**kwargs):
        yield b'data: {"choices":[{"delta":{"content":"first"}}]}'
        raise error

    response = MagicMock(status_code=200)
    response.iter_lines.side_effect = lines
    post = MagicMock(return_value=response)
    monkeypatch.setattr(service._session, 'post', post)
    stream = AIEngine.call_ai_stream([], max_retries=2)
    assert next(stream) == 'first'
    if isinstance(error, requests.Timeout):
        with pytest.raises(AICallError, match='响应超时'):
            next(stream)
    else:
        assert list(stream) == [None]
    post.assert_called_once()


def test_api_key_pool_round_robin_and_failover_on_402(monkeypatch):
    from unittest.mock import Mock
    import requests as req
    from ai_engine.circuit_breaker import AICircuitBreaker
    from ai_engine.config import get_model_for_task, ordered_api_keys, reset_api_key_pool_state

    reset_api_key_pool_state()
    AICircuitBreaker._reset_all() if hasattr(AICircuitBreaker, '_reset_all') else None
    monkeypatch.setenv('LLM_API_KEYS', 'sk-key-alpha, sk-key-beta')
    monkeypatch.setenv('LLM_API_KEY', 'sk-key-alpha')

    cfg = get_model_for_task('answer')
    assert cfg['api_keys'] == ('sk-key-alpha', 'sk-key-beta')
    assert ordered_api_keys(cfg['api_keys']) == ['sk-key-alpha', 'sk-key-beta']
    assert ordered_api_keys(cfg['api_keys']) == ['sk-key-beta', 'sk-key-alpha']

    reset_api_key_pool_state()
    seen_auths = []

    def fake_post(url, *, headers, json, timeout, **kwargs):
        auth = headers['Authorization']
        seen_auths.append(auth)
        resp = Mock()
        if auth == 'Bearer sk-key-alpha':
            resp.status_code = 402
            resp.text = '{"error":{"type":"insufficient_balance_error"}}'
            resp.raise_for_status.side_effect = req.HTTPError('402 Payment Required', response=resp)
            return resp
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        resp.json.return_value = {
            'choices': [{'finish_reason': 'stop', 'message': {'content': 'ok-from-beta'}}],
            'usage': {},
        }
        return resp

    monkeypatch.setattr('ai_engine.service._session.post', fake_post)
    monkeypatch.setattr('ai_engine.service.record_ai_operation', Mock())

    res1 = AIEngine.call_provider([{'role': 'user', 'content': 'hi'}], operation='answer', max_retries=0, raise_on_error=True)
    assert res1['choices'][0]['message']['content'] == 'ok-from-beta'
    assert seen_auths == ['Bearer sk-key-alpha', 'Bearer sk-key-beta']

    # Next call should skip cooled-down sk-key-alpha immediately
    seen_auths.clear()
    res2 = AIEngine.call_provider([{'role': 'user', 'content': 'hi2'}], operation='answer', max_retries=0, raise_on_error=True)
    assert res2['choices'][0]['message']['content'] == 'ok-from-beta'
    assert seen_auths == ['Bearer sk-key-beta']
    reset_api_key_pool_state()
