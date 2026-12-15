"""Cancellation and monotonic deadlines for the blocking Requests transport."""

import os
import socket
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from functools import cache
from threading import Condition, Thread
from uuid import uuid4

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ReadTimeoutError

from . import AIExecutionCancelled


MAX_PROVIDER_RETRY_WAIT_SECONDS = 4

_attempt = ContextVar('model_transport_attempt', default=None)
_scope = ContextVar('model_provider_scope', default=(None, None))


@contextmanager
def provider_scope(*, deadline, check_active=None):
    parent_deadline, parent_check = _scope.get()

    def check_scope():
        if parent_check is not None:
            parent_check()
        if check_active is not None:
            check_active()

    limits = [limit for limit in (deadline, parent_deadline) if limit is not None]
    token = _scope.set((min(limits) if limits else None, check_scope if parent_check or check_active else None))
    try:
        yield
    finally:
        _scope.reset(token)


def current_provider_scope():
    return _scope.get()


@contextmanager
def without_provider_attempt():
    token = _attempt.set(None)
    try:
        yield
    finally:
        _attempt.reset(token)


class ProviderTimeout(requests.Timeout):
    def __init__(self, error_category):
        self.error_category = error_category
        super().__init__(error_category)


class ProviderInactive(AIExecutionCancelled):
    """The caller's scope check failed and its original exception should propagate."""


def request_timeout_category(error):
    if isinstance(error, ProviderTimeout):
        return error.error_category
    if isinstance(error, requests.ConnectTimeout):
        return 'connect_timeout'
    if isinstance(error, (requests.Timeout, ReadTimeoutError)):
        return 'read_idle_timeout'
    # Requests wraps urllib3 body read timeouts in ConnectionError.
    if isinstance(error, requests.ConnectionError) and any(isinstance(arg, ReadTimeoutError) for arg in error.args):
        return 'read_idle_timeout'
    return None


class ProviderAttempt:
    """Run blocking I/O off-thread so the caller can cancel even during headers."""

    def __init__(self, policy, *, streaming, deadline=None, timeout_seconds=None, trace=None, progress_deadline=None):
        self.policy = policy
        self.streaming = streaming
        self.started_at = time.monotonic()
        limits = [self.started_at + policy.attempt_hard_timeout]
        if deadline is not None:
            limits.append(deadline)
        if timeout_seconds is not None:
            limits.append(self.started_at + timeout_seconds)
        self.deadline = min(limits)
        self._progress_deadline = progress_deadline
        self.trace = trace if trace is not None else {}
        self.trace.setdefault('execution_id', str(uuid4()))
        self.trace['request_started_at'] = time.time()
        self.trace['progress_observable'] = streaming
        self._condition = Condition()
        self._events = deque()
        self._outcome = None
        self._connect_deadline = None
        self._last_delta = None
        self._socket = None
        self._stopped = False
        self._want_text = False
        self._want_reasoning = False

    def _next_deadline(self):
        deadlines = [(self.deadline, 'attempt_deadline_exceeded')]
        if self._progress_deadline is not None:
            deadlines.append((self._progress_deadline, 'attempt_deadline_exceeded'))
        if self._connect_deadline is not None:
            deadlines.append((self._connect_deadline, 'connect_timeout'))
        if self.streaming:
            if self._last_delta is None:
                deadlines.append((self.started_at + self.policy.first_delta_timeout, 'thinking_timeout'))
            else:
                deadlines.append((self._last_delta + self.policy.stream_stall_timeout, 'stream_stall'))
        return min(deadlines, key=lambda item: item[0])

    def check_deadline(self):
        with self._condition:
            due, category = self._next_deadline()
            if time.monotonic() >= due:
                raise ProviderTimeout(category)
            if self._stopped:
                raise ProviderTimeout('attempt_deadline_exceeded')

    def remaining(self):
        return self.deadline - time.monotonic()

    def request_timeout(self):
        self.check_deadline()
        # The caller independently enforces the hard deadline for the whole attempt.
        return self.policy.connect_timeout, self.policy.read_idle_timeout

    @contextmanager
    def connecting(self):
        with self._condition:
            self.check_deadline()
            self._connect_deadline = time.monotonic() + self.policy.connect_timeout
            self._condition.notify()
        try:
            yield
        finally:
            with self._condition:
                self.check_deadline()
                self._connect_deadline = None
                self._condition.notify()

    def mark(self, phase):
        with self._condition:
            self.check_deadline()
            if phase == 'last_valid_delta_at':
                self._last_delta = time.monotonic()
                if self._progress_deadline is not None:
                    self._progress_deadline = self._last_delta + 120
                self.trace[phase] = time.time()
                self._condition.notify()
            else:
                self.trace.setdefault(phase, time.time())

    def mark_buffered_response(self):
        with self._condition:
            self.streaming = False
            self.trace['progress_observable'] = False
            self._condition.notify()

    def _emit(self, event, value):
        with self._condition:
            self.check_deadline()
            self._events.append((event, value))
            self._condition.notify()

    def emit_text(self, text):
        if self._want_text:
            self._emit('text', text)

    @property
    def wants_text(self):
        return self._want_text

    def emit_reasoning(self):
        if self._want_reasoning:
            self._emit('reasoning', None)

    def _attach_socket(self, sock):
        with self._condition:
            self.check_deadline()
            # TLS wrapping transfers ownership of the original descriptor.
            # A duplicate can interrupt the same connection during the handshake.
            self._detach_socket()
            if os.name == 'nt':
                original = getattr(sock, 'socket', sock)
                self._socket = socket.fromshare(original.share(os.getpid()))
            else:
                self._socket = socket.socket(fileno=os.dup(sock.fileno()))

    def _detach_socket(self):
        with self._condition:
            if self._socket is not None:
                self._socket.close()
                self._socket = None

    def _stop(self):
        with self._condition:
            self._stopped = True
            if self._socket is not None:
                try:
                    self._socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self._detach_socket()

    def _work(self, work):
        token = _attempt.set(self)
        try:
            self.check_deadline()
            result = work()
            self.mark('completed_at')
            outcome = (result, None)
        except BaseException as exc:
            outcome = (None, exc)
        finally:
            self._detach_socket()
            _attempt.reset(token)
        with self._condition:
            self._outcome = outcome
            self._condition.notify()

    def run(self, work, *, on_text=None, on_reasoning=None, check_active=None):
        self._want_text = on_text is not None
        self._want_reasoning = on_reasoning is not None
        context = copy_context()
        worker = Thread(target=context.run, args=(self._work, work), name='model-provider-io', daemon=True)
        next_check = 0
        try:
            self.check_deadline()
            while True:
                now = time.monotonic()
                with self._condition:
                    if self._outcome is None and 'completed_at' not in self.trace:
                        self.check_deadline()
                if check_active is not None and now >= next_check:
                    try:
                        check_active()
                    except AIExecutionCancelled:
                        raise
                    except Exception as exc:
                        raise ProviderInactive(exc) from exc
                    next_check = now + 0.25
                if worker.ident is None:
                    worker.start()
                with self._condition:
                    if self._events:
                        event, value = self._events.popleft()
                    elif self._outcome is not None:
                        result, error = self._outcome
                        if error is not None:
                            raise error
                        return result
                    else:
                        self.check_deadline()
                        due, _ = self._next_deadline()
                        if check_active is not None:
                            due = min(due, next_check)
                        self._condition.wait(max(0, due - time.monotonic()))
                        continue
                if event == 'text':
                    on_text(value)
                else:
                    on_reasoning()
        finally:
            self._stop()


class _CancellableConnection:
    def connect(self):
        attempt = _attempt.get()
        if attempt is None:
            return super().connect()
        with attempt.connecting():
            return super().connect()

    def _new_conn(self):
        attempt = _attempt.get()
        if attempt is not None:
            attempt.check_deadline()
        sock = super()._new_conn()
        if attempt is not None:
            try:
                attempt._attach_socket(sock)
            except BaseException:
                sock.close()
                raise
        return sock


class _CancellablePool:
    def _get_conn(self, timeout=None):
        connection = super()._get_conn(timeout)
        attempt = _attempt.get()
        if attempt is not None and connection.sock is not None:
            try:
                attempt._attach_socket(connection.sock)
            except BaseException:
                connection.close()
                self._put_conn(connection)
                raise
        return connection

    def _put_conn(self, connection):
        # Drop our socket reference before another request can acquire the connection.
        if (attempt := _attempt.get()) is not None:
            attempt._detach_socket()
        super()._put_conn(connection)


@cache
def _interruptible_pool(pool_class):
    class CancellableConnection(_CancellableConnection, pool_class.ConnectionCls):
        pass

    class CancellablePool(_CancellablePool, pool_class):
        ConnectionCls = CancellableConnection

    return CancellablePool


def _enable_cancellation(manager):
    manager.pool_classes_by_scheme = {
        scheme: pool if issubclass(pool, _CancellablePool) else _interruptible_pool(pool)
        for scheme, pool in manager.pool_classes_by_scheme.items()
    }


class CancellableHTTPAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        _enable_cancellation(self.poolmanager)

    def proxy_manager_for(self, proxy, **kwargs):
        known = proxy in self.proxy_manager
        manager = super().proxy_manager_for(proxy, **kwargs)
        if not known:
            _enable_cancellation(manager)
        return manager
