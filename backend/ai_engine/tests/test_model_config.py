from ai_engine.config import (
    FALLBACK_FAST,
    FALLBACK_VISION,
    get_model_for_task,
    get_model_tier_for_operation,
    get_vision_model_for_task,
)
from ai_engine.service import AIEngine


def _clear_model_env(monkeypatch):
    for key in (
        'LLM_MODEL',
        'AI_MODEL_FAST',
        'AI_MODEL_PRO',
        'AI_MODEL_CHAT',
        'AI_MODEL_CHAT_LEARNING',
        'AI_MODEL_CHAT_PROTOTYPE',
        'AI_MODEL_VISION',
        'AI_THINKING_ENABLED',
    ):
        monkeypatch.delenv(key, raising=False)


def test_longest_prefix_model_and_thinking_routing(monkeypatch):
    _clear_model_env(monkeypatch)
    monkeypatch.setenv('AI_MODEL_PRO', 'old-pro-model')

    planner = get_model_for_task('assistant.chat.planner')
    assert planner['model'] == 'deepseek-flash'
    assert planner['thinking'] == 'medium'
    assert get_model_tier_for_operation('assistant.chat.planner') == 'fast'

    learning = get_model_for_task('assistant.chat.planner.learning')
    assert learning['model'] == FALLBACK_FAST
    assert learning['thinking'] == 'high'
    assert get_model_tier_for_operation('assistant.chat.planner.learning') == 'fast'

    prototype = get_model_for_task('assistant.chat.planner.prototype')
    assert prototype['model'] == FALLBACK_FAST
    assert prototype['thinking'] == 'high'
    assert get_model_tier_for_operation('assistant.chat.planner.prototype') == 'fast'

    shadow = get_model_for_task('assistant.chat.planner.rsi_shadow')
    assert shadow['model'] == FALLBACK_FAST
    assert shadow['thinking'] is None

    title = get_model_for_task('assistant.title')
    assert title['model'] == FALLBACK_FAST
    assert title['thinking'] is None

    grade = get_model_for_task('quizzes.grade_question')
    assert grade['model'] == FALLBACK_FAST
    assert get_model_tier_for_operation('quizzes.grade_question') == 'pro'
    assert grade['thinking'] == 'high'

    prism = get_model_for_task('assistant.prism_complete')
    assert prism['model'] == FALLBACK_FAST
    assert prism['thinking'] == 'low'


def test_thinking_kill_switch_and_env_overrides(monkeypatch):
    _clear_model_env(monkeypatch)
    monkeypatch.setenv('AI_MODEL_CHAT', 'custom-chat-model')
    monkeypatch.setenv('AI_THINKING_ENABLED', '0')

    planner = get_model_for_task('assistant.chat.planner')
    assert planner['model'] == 'custom-chat-model'
    assert planner['thinking'] is None

    learning = get_model_for_task('assistant.chat.planner.learning')
    assert learning['model'] == FALLBACK_FAST
    assert learning['thinking'] is None


def test_vision_model_inherits_thinking(monkeypatch):
    _clear_model_env(monkeypatch)

    vision_learning = get_vision_model_for_task('assistant.chat.planner.learning')
    assert vision_learning['model'] == FALLBACK_VISION
    assert vision_learning['thinking'] == 'high'

    vision_title = get_vision_model_for_task('assistant.title')
    assert vision_title['model'] == FALLBACK_VISION
    assert vision_title['thinking'] is None


def test_build_body_downgrades_required_tool_choice_when_thinking_enabled():
    body = AIEngine._build_body(
        config={'model': FALLBACK_FAST, 'thinking': 'high'},
        messages=[{'role': 'user', 'content': 'hi'}],
        temperature=0.2,
        max_tokens=4096,
        tools=[{'type': 'function', 'function': {'name': 'submit', 'parameters': {'type': 'object'}}}],
        tool_choice='required',
    )
    assert body['thinking'] == {'type': 'enabled'}
    assert body['tool_choice'] == 'auto'


def test_build_body_strips_reasoning_content_when_thinking_disabled():
    body = AIEngine._build_body(
        config={'model': FALLBACK_FAST, 'thinking': None},
        messages=[
            {'role': 'assistant', 'content': 'ok', 'reasoning_content': 'secret'},
            {'role': 'user', 'content': 'next'},
        ],
        temperature=0.2,
        max_tokens=1024,
        tools=None,
        tool_choice=None,
    )
    assert body['thinking'] == {'type': 'disabled'}
    assert 'reasoning_content' not in body['messages'][0]
