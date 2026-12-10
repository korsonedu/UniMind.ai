import json
from unittest.mock import patch

import pytest

from ai_engine.config import get_model_tier_for_operation
from users.learning import usage_info
from users.login_sessions import LoginSession
from users.models import WeeklyAIQuotaConfig

URL = '/api/ai/video-rescue/'
GENERATOR = 'ai_assistant.views_video_rescue._generate_lesson'


@pytest.fixture
def signed_in_client(api_client, user):
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 30})
    token = LoginSession.issue(user).key
    api_client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
    return api_client


@pytest.fixture
def rescue_payload():
    return {
        'video_title': '理解 ReAct',
        'video_url': 'https://www.youtube.com/watch?v=example',
        'video_key': 'youtube:example',
        'start_sec': 1758,
        'end_sec': 2058,
        'transcript_window': '讲师解释了思考、行动、观察如何交替进行。',
        'mode': 'full',
    }


@pytest.fixture
def lesson():
    return {
        'range_label': '29:18 – 34:18',
        'concept_title': '边想边查',
        'analogy': '就像去陌生城市找路。先看地图，再走一步，然后确认方向。',
        'flow_steps': ['想清楚查什么', '动手查', '核对结果'],
        'quick_check': {
            'question': '只推理、不查证，最容易遇到什么问题？',
            'options': [
                {'key': 'A', 'text': '把猜测当事实', 'is_correct': True, 'nudge': '对，查证可以纠正猜测。'},
                {'key': 'B', 'text': '反复调用工具', 'is_correct': False, 'nudge': '只推理时尚未调用工具。'},
            ],
        },
        'summary_markdown': '先想清楚，再检查现实反馈。',
    }


def test_video_rescue_requires_login(api_client, rescue_payload):
    with patch(GENERATOR) as generate:
        response = api_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 401
    generate.assert_not_called()


@pytest.mark.parametrize('transcript', ['', ' \n\t ', 123])
def test_video_rescue_rejects_invalid_transcript(signed_in_client, rescue_payload, transcript):
    rescue_payload['transcript_window'] = transcript
    with patch(GENERATOR) as generate:
        response = signed_in_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 400
    assert 'transcript_window' in response.json()
    generate.assert_not_called()


@pytest.mark.parametrize('mode', ['full', 'quiz_only'])
def test_video_rescue_returns_lesson(signed_in_client, rescue_payload, lesson, mode):
    rescue_payload['mode'] = mode
    model_output = {**lesson, 'range_label': '模型误写的时间'}
    provider_response = {'choices': [{'message': {'content': json.dumps(model_output, ensure_ascii=False)}}]}
    with patch('ai_engine.service.AIEngine.call_provider', return_value=provider_response) as provider:
        response = signed_in_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 200
    assert response.json() == lesson
    provider.assert_called_once()
    assert get_model_tier_for_operation(provider.call_args.kwargs['operation']) == 'fast'
    messages = provider.call_args.args[0]
    assert json.loads(messages[-1]['content'])['mode'] == mode


def test_video_rescue_keeps_latest_transcript(signed_in_client, rescue_payload, lesson):
    tail = '新' * 3497 + '尾字幕'
    rescue_payload['transcript_window'] = '旧片段' * 1500 + tail
    with patch(GENERATOR, return_value=json.dumps(lesson, ensure_ascii=False)) as generate:
        response = signed_in_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 200
    assert generate.call_args.args[0]['transcript_window'] == tail


@pytest.mark.parametrize('invalid_output', ['{invalid-json', '{"concept_title": "缺少题目"}'])
def test_video_rescue_invalid_model_response_returns_json_error(
    signed_in_client, rescue_payload, invalid_output, user,
):
    with patch(GENERATOR, return_value=invalid_output):
        response = signed_in_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 502
    assert response.json()['detail']
    assert invalid_output not in response.content.decode()
    assert usage_info(user)['remaining'] == 30


def test_video_rescue_rejects_quiz_without_a_unique_answer(signed_in_client, rescue_payload, lesson):
    lesson['quick_check']['options'][1]['is_correct'] = True
    with patch(GENERATOR, return_value=json.dumps(lesson, ensure_ascii=False)):
        response = signed_in_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 502
    assert response.json()['detail']


def test_video_rescue_rejects_invalid_unicode_from_model(signed_in_client, rescue_payload, lesson):
    lesson['concept_title'] = '\ud800'
    with patch(GENERATOR, return_value=json.dumps(lesson)):
        response = signed_in_client.post(URL, rescue_payload, format='json')

    assert response.status_code == 502
    assert response.json()['detail']


def test_video_rescue_uses_existing_weekly_ai_quota(signed_in_client, rescue_payload, lesson):
    WeeklyAIQuotaConfig.objects.update_or_create(pk=1, defaults={'experience_calls': 1})
    with patch(GENERATOR, return_value=json.dumps(lesson, ensure_ascii=False)) as generate:
        first = signed_in_client.post(URL, rescue_payload, format='json')
        second = signed_in_client.post(URL, rescue_payload, format='json')

    assert first.status_code == 200
    assert second.status_code == 403
    generate.assert_called_once()
