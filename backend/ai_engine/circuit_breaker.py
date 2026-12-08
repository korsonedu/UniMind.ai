import logging
import time
from hashlib import sha256
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

STATE_CLOSED = "closed"
STATE_OPEN = "open"
STATE_HALF_OPEN = "half_open"


class CircuitBreakerError(Exception):
    """The route is cooling down or already has an in-flight probe."""


class AICircuitBreaker:
    """Isolate failures by operation, model tier, and provider route."""

    @staticmethod
    def _get_thresholds(model_tier='fast'):
        threshold = getattr(settings, 'AI_CB_FAILURE_THRESHOLD', 5)
        recovery = getattr(settings, 'AI_CB_RECOVERY_TIMEOUT', 300)
        window = getattr(settings, 'AI_CB_WINDOW_TIMEOUT', 60)
        if model_tier == 'pro':
            threshold = getattr(settings, 'AI_CB_PRO_FAILURE_THRESHOLD', 3)
            recovery = getattr(settings, 'AI_CB_PRO_RECOVERY_TIMEOUT', recovery)
        return threshold, recovery, window

    @staticmethod
    def _get_keys(service_name='default', model_tier=None, provider_route=None):
        scope = sha256(repr((service_name, model_tier, provider_route)).encode()).hexdigest()
        return tuple(f'ai_cb:{scope}:{field}' for field in ('fails', 'open_until', 'probe'))

    @classmethod
    def check(cls, service_name='default', model_tier=None, provider_route=None, *, probe_timeout=300):
        _, state_key, probe_key = cls._get_keys(service_name, model_tier, provider_route)
        try:
            open_until = cache.get(state_key)
            if open_until is None:
                return None
            if time.time() >= open_until:
                probe = uuid4().hex
                if cache.add(probe_key, probe, timeout=probe_timeout):
                    current_until = cache.get(state_key)
                    if current_until is not None and time.time() >= current_until:
                        return probe
                    cache.delete(probe_key)
                    if current_until is None:
                        return None
            raise CircuitBreakerError(f'Service {service_name} is currently circuit broken.')
        except CircuitBreakerError:
            raise
        except Exception:
            logger.warning('Circuit breaker check failed for %s', service_name, exc_info=True)
            return None

    @classmethod
    def record_failure(cls, service_name='default', model_tier=None, provider_route=None, *, probe=None):
        fail_key, state_key, probe_key = cls._get_keys(service_name, model_tier, provider_route)
        threshold, recovery, window = cls._get_thresholds(model_tier)
        try:
            if probe is not None:
                if cache.get(probe_key) != probe:
                    return
                cache.set(state_key, time.time() + recovery, timeout=24 * 3600 + recovery)
                cache.delete(probe_key)
                return
            if cache.get(state_key) is not None:
                return
            for _ in range(2):
                if cache.add(fail_key, 1, timeout=window):
                    fails = 1
                    break
                try:
                    fails = cache.incr(fail_key)
                    break
                except ValueError:
                    # The failure window expired between add() and incr().
                    continue
            else:
                return
            if fails >= threshold and cache.add(state_key, time.time() + recovery, timeout=24 * 3600 + recovery):
                logger.warning('Circuit breaker opened for %s (%s) for %ss', service_name, model_tier, recovery)
        except Exception:
            logger.warning('Circuit breaker failure could not be recorded for %s', service_name, exc_info=True)

    @classmethod
    def record_success(cls, service_name='default', model_tier=None, provider_route=None, *, probe=None):
        fail_key, state_key, probe_key = cls._get_keys(service_name, model_tier, provider_route)
        try:
            if probe is not None:
                if cache.get(probe_key) == probe:
                    cache.delete(fail_key)
                    cache.delete(state_key)
                    cache.delete(probe_key)
            elif cache.get(state_key) is None:
                cache.delete(fail_key)
        except Exception:
            logger.warning('Circuit breaker success could not be recorded for %s', service_name, exc_info=True)

    @classmethod
    def record_neutral(cls, service_name='default', model_tier=None, provider_route=None, *, probe=None):
        if probe is not None:
            _, _, probe_key = cls._get_keys(service_name, model_tier, provider_route)
            try:
                if cache.get(probe_key) == probe:
                    cache.delete(probe_key)
            except Exception:
                logger.warning('Circuit breaker probe could not be released for %s', service_name, exc_info=True)

    @classmethod
    def is_open(cls, service_name='default', model_tier=None, provider_route=None):
        _, state_key, probe_key = cls._get_keys(service_name, model_tier, provider_route)
        try:
            open_until = cache.get(state_key)
            return open_until is not None and (time.time() < open_until or bool(cache.get(probe_key)))
        except Exception:
            logger.warning('Circuit breaker state could not be read for %s', service_name, exc_info=True)
            return False
