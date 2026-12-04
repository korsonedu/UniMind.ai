from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from django.core.cache import cache

from ai_engine import observability


def test_token_counts_are_summed_per_operation_and_hour(monkeypatch):
    hour = datetime(2026, 12, 4, 3, tzinfo=timezone.utc)
    monkeypatch.setattr(observability.timezone, 'now', lambda: hour)
    planner = 'assistant.chat.planner'
    learning = 'assistant.chat.planner.learning'
    prototype = 'assistant.chat.planner.prototype'

    observability.record_ai_operation(planner, True, 10, metadata={
        'prompt_tokens': 50, 'cached_tokens': 0, 'cache_miss_tokens': 50,
    })
    observability.record_ai_operation(planner, True, 10, metadata={
        'prompt_tokens': 80, 'cached_tokens': 50, 'cache_miss_tokens': 30,
    })
    observability.record_ai_operation(learning, True, 10, metadata={
        'prompt_tokens': 70, 'cached_tokens': 55, 'cache_miss_tokens': 15,
    })
    observability.record_ai_operation(prototype, True, 10, metadata=observability.model_token_counts({
        'prompt_tokens': 40, 'prompt_tokens_details': {'cached_tokens': 30},
    }))
    hour = hour.replace(hour=4)
    observability.record_ai_operation(planner, True, 10, metadata={
        'prompt_tokens': 20, 'cached_tokens': 0, 'cache_miss_tokens': 20,
    })

    for base, expected_counts in (
        (f'ai:ops:{planner}:2026120403', (130, 50, 80, 2)),
        (f'ai:ops:{learning}:2026120403', (70, 55, 15, 1)),
        (f'ai:ops:{prototype}:2026120403', (40, 30, 10, 1)),
        (f'ai:ops:{planner}:2026120404', (20, 0, 20, 1)),
    ):
        counts = tuple(cache.get(f'{base}:{key}') for key in (
            'prompt_tokens', 'cached_tokens', 'cache_miss_tokens', 'total',
        ))
        assert counts == expected_counts


def test_planner_cache_metrics_accept_only_reported_nonnegative_counts(monkeypatch):
    hour = datetime(2026, 12, 4, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(observability.timezone, 'now', lambda: hour)
    operation = 'assistant.chat.planner'
    base = f'ai:ops:{operation}:2026120405'

    observability.record_ai_operation(operation, True, 10, metadata={
        'prompt_tokens': 50, 'cached_tokens': True, 'cache_miss_tokens': -1,
    })
    observability.record_ai_operation(operation, False, 10, error_category='timeout')

    assert cache.get(f'{base}:prompt_tokens') == 50
    assert cache.get(f'{base}:cached_tokens') is None
    assert cache.get(f'{base}:cache_miss_tokens') is None
    assert cache.get(f'{base}:err:timeout') == 1


@pytest.mark.parametrize('increment_error', [ValueError('missing counter'), ConnectionError('Redis unavailable')])
def test_planner_cache_failure_does_not_interrupt_observation(monkeypatch, caplog, increment_error):
    unavailable_cache = Mock(incr=Mock(side_effect=increment_error),
                             add=Mock(side_effect=ConnectionError('Redis unavailable')))
    monkeypatch.setattr(observability, 'cache', unavailable_cache)
    with caplog.at_level('INFO', logger=observability.__name__):
        observability.record_ai_operation('assistant.chat.planner', True, 10, metadata={'prompt_tokens': 20})

    assert 'ai.obs operation=assistant.chat.planner success=True' in caplog.text
