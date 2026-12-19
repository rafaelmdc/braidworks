"""Request-level pacing without a required HTTP client or broker dependency."""

from __future__ import annotations

import asyncio
import logging
import math
import os
from collections.abc import Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic
from typing import Any

import httpx

from braidworks.core import observe as observing
from braidworks.core.exceptions import BackendConfigurationError
from braidworks.core.request_policy import (
    THROTTLE_STATUSES,
    RequestPolicy,
    limiter_for,
    retry_wait,
    server_wait,
)

logger = logging.getLogger(__name__)


async def _scaled_retry_sleep(seconds: float) -> None:
    """Wait between attempts. ``BRAIDWORKS_RETRY_WAIT_SCALE`` (for tests and CI, e.g. 0)
    shortens the real wait; the wait recorded in request stats is unchanged."""
    try:
        scale = float(os.environ.get("BRAIDWORKS_RETRY_WAIT_SCALE", "1"))
    except ValueError:
        scale = 1.0
    await asyncio.sleep(seconds * max(0.0, scale))


_retry_sleep = _scaled_retry_sleep  # tests may replace it


class RetryBudgetExceeded(httpx.HTTPError):
    """A request ran out of its policy's ``retry_budget``: an HTTP error, so ``lookup``
    reports it as an error for the ids asked about, like any other failed request."""


RequestBudget = Callable[[str, str], Awaitable[None]]
_budget: ContextVar[RequestBudget | None] = ContextVar("braidworks_request_budget", default=None)
_target: ContextVar[tuple[str, str, float | None] | None] = ContextVar(
    "braidworks_http_target", default=None
)


def parse_rate_limits(spec: str | None) -> dict[str, float]:
    limits = {}
    for entry in (spec or "").split(","):
        if not entry.strip() or "=" not in entry:
            continue
        target, _, value = entry.strip().partition("=")
        value = value.partition("/")[0]  # "rate/in-flight": the rate part
        if not value.strip():
            continue  # "/4": an in-flight limit only
        try:
            rate = float(value)
        except ValueError:
            continue
        if not target.strip() or not math.isfinite(rate) or rate <= 0:
            raise ValueError(f"invalid rate limit: {entry}")
        limits[target.strip()] = rate
    return limits


def parse_in_flight_limits(spec: str | None) -> dict[str, int]:
    """The ``/N`` part of ``BRAIDWORKS_RATE_LIMITS`` entries (``ncbi:api=3/4``, ``ncbi=/2``)."""
    limits = {}
    for entry in (spec or "").split(","):
        target, _, value = entry.strip().partition("=")
        _, slash, count = value.partition("/")
        if not slash or not target.strip():
            continue
        if not count.strip().isdigit() or int(count) < 1:
            raise ValueError(f"invalid in-flight limit: {entry}")
        limits[target.strip()] = int(count)
    return limits


def rate_for(limits: dict[str, float], weaver_id: str, backend: str) -> float | None:
    return limits.get(f"{weaver_id}:{backend}", limits.get(weaver_id))


def validate_request_pacing(weaver: Any, backend: str) -> None:
    try:
        rate = rate_for(
            parse_rate_limits(os.environ.get("BRAIDWORKS_RATE_LIMITS")),
            weaver.MANIFEST.weaver_id,
            backend,
        )
    except ValueError as exc:
        raise BackendConfigurationError(str(exc)) from exc
    if rate is not None and not weaver.supports_request_pacing(backend):
        raise BackendConfigurationError(
            f"{weaver.MANIFEST.weaver_id}:{backend} does not declare request pacing support"
        )


@contextmanager
def request_budget(budget: RequestBudget) -> Iterator[None]:
    """Install an async budget callback for this task and its children; restore on exit."""
    token = _budget.set(budget)
    try:
        yield
    finally:
        _budget.reset(token)


class _LocalBucket:
    def __init__(self, rate: float, now: float):
        self.rate = rate
        self.tokens = 1.0
        self.updated = now

    async def acquire(self, rate: float) -> None:
        while True:
            with _local_lock:
                now = monotonic()
                self.tokens = min(1.0, self.tokens + max(0, now - self.updated) * self.rate)
                self.updated = now
                self.rate = rate
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                delay = min((1 - self.tokens) / self.rate, 0.5)
            await asyncio.sleep(delay)


_local: dict[tuple[str, str], _LocalBucket] = {}
_local_lock = Lock()


async def _pace_request(request: Any) -> None:
    target = _target.get()
    if target is None:
        return
    budget = _budget.get()
    if budget is not None:
        await budget(*target[:2])
        return
    try:
        limits = parse_rate_limits(os.environ.get("BRAIDWORKS_RATE_LIMITS"))
    except ValueError as exc:
        raise BackendConfigurationError(str(exc)) from exc
    rate = rate_for(limits, *target[:2])
    if rate is None:
        rate = target[2]
    if rate is None:
        return
    with _local_lock:
        bucket = _local.setdefault(target[:2], _LocalBucket(rate, monotonic()))
    await bucket.acquire(rate)


class PacedHTTPClient:
    """Delegate to an async client, tagging each request for its shared pacing hook.

    Redirects and authentication round trips invoke the client's request hook again.
    Connections, existing hooks, transports and ownership remain with the original
    client. ``default_rate`` applies when no executor budget or environment rate is
    configured; those explicit policies take precedence. Reusing one injected client
    across different weavers does not double-charge.
    """

    def __init__(
        self,
        client: Any,
        weaver_id: str,
        backend: str = "api",
        *,
        default_rate: float | None = None,
        policy: RequestPolicy | None = None,
        has_key: bool = False,
    ):
        if default_rate is not None and (
            isinstance(default_rate, bool)
            or not isinstance(default_rate, (int, float))
            or not math.isfinite(default_rate)
            or default_rate <= 0
        ):
            raise ValueError("default request rate must be finite and positive")
        if policy is not None and default_rate is None:
            default_rate = policy.rate_for(has_key=has_key)
        self._client = client
        self._policy = policy
        self._target = (weaver_id, backend, default_rate)
        hooks = client.event_hooks.setdefault("request", [])
        if _pace_request not in hooks:
            hooks.append(_pace_request)

    def __getattr__(self, name: str) -> Any:
        operation = getattr(self._client, name)
        if name not in {
            "get",
            "post",
            "put",
            "patch",
            "delete",
            "head",
            "options",
            "request",
            "send",
        }:
            return operation

        async def paced(*args, **kwargs):
            token = _target.set(self._target)
            try:
                retries = [0]
                if self._policy is None:
                    response = await operation(*args, **kwargs)
                else:
                    response = await self._with_policy(operation, args, kwargs, retries)
                if observing.watching():
                    observing.record(
                        response,
                        source=self._target[0],
                        backend=self._target[1],
                        client=self._client,
                        retries=retries[0],
                    )
                return response
            finally:
                _target.reset(token)

        return paced

    async def _with_policy(
        self, operation: Any, args: tuple, kwargs: dict, retries: list[int] | None = None
    ) -> Any:
        """Retry outermost; each attempt holds an in-flight slot; the rate hook fires
        inside ``send`` for every attempt (and every redirect). With a ``retry_budget``,
        the attempts and waits together never take longer than it."""
        policy = self._policy
        assert policy is not None
        weaver_id, backend, _rate = self._target
        try:
            env = parse_in_flight_limits(os.environ.get("BRAIDWORKS_RATE_LIMITS"))
        except ValueError as exc:
            raise BackendConfigurationError(str(exc)) from exc
        ceiling = env.get(f"{weaver_id}:{backend}", env.get(weaver_id, policy.max_in_flight))
        limiter = limiter_for(weaver_id, backend, ceiling)
        budget = policy.retry_budget
        deadline = None if budget is None else monotonic() + budget
        attempt = 0
        while True:
            attempt += 1
            last = attempt >= policy.retry_attempts
            await limiter.acquire()
            throttled = False
            answered = False
            try:
                if deadline is None:
                    response = await operation(*args, **kwargs)
                else:
                    try:
                        async with asyncio.timeout(max(0.0, deadline - monotonic())):
                            response = await operation(*args, **kwargs)
                    except TimeoutError as exc:
                        raise RetryBudgetExceeded(
                            f"retry budget exhausted during request ({budget:g}s)"
                        ) from exc
                answered = True
                status = getattr(response, "status_code", 200)
                throttled = status in THROTTLE_STATUSES
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                if last:
                    raise
                wait, advised, outcome = retry_wait(attempt, None, policy), None, "network error"
            else:
                if last or status not in policy.retry_statuses:
                    return response
                wait = retry_wait(attempt, response, policy)
                advised, outcome = server_wait(response), f"HTTP {status}"
                close = getattr(response, "aclose", None)
                if close is not None:
                    await close()
            finally:
                # whatever happened (an answer, an error, a cancellation), the slot goes back
                limiter.release(throttled=throttled, answered=answered)
            if deadline is not None and max(wait, advised or 0.0) >= deadline - monotonic():
                raise RetryBudgetExceeded(
                    f"retry wait exceeds the {budget:g}s retry budget after {outcome}"
                )
            limiter.record_retry(wait)
            if retries is not None:
                retries[0] += 1
            logger.info(
                "%s:%s request retried (attempt %d of %d) after %.1fs",
                weaver_id,
                backend,
                attempt + 1,
                policy.retry_attempts,
                wait,
            )
            await _retry_sleep(wait)

    @asynccontextmanager
    async def stream(self, *args, **kwargs):
        token = _target.set(self._target)
        try:
            async with self._client.stream(*args, **kwargs) as response:
                yield response
        finally:
            _target.reset(token)
