"""How a source wants to be asked: one declared policy, enforced in one shared place.

A backend declares a :class:`RequestPolicy` (generated from ``[backend.<name>]`` in its
spec). :class:`~braidworks.core.http_pacing.PacedHTTPClient` applies it to every
request, in a fixed order (design: docs/superpowers/specs/2026-12-17-request-execution-design.md):

    retry (backoff with jitter, honouring Retry-After)    one logical request
      └─ in-flight limit (shared by the whole process)    each attempt
           └─ rate (token bucket, ``http_pacing``)        each attempt
                └─ send

The in-flight limit is one per source and backend for the whole process, so two steps
asking the same source share it. It adapts only downwards: a 429 or 503 halves it, each
success grows it back towards the declared limit, never above it.
"""

from __future__ import annotations

import asyncio
import email.utils
import math
import random
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from threading import Lock
from typing import Any

RETRY_STATUSES = (429, 500, 502, 503, 504)
THROTTLE_STATUSES = frozenset({429, 503})
_POLL = 0.01  # seconds between checks for a free slot (loop-independent, like the bucket)
_poll_sleep = asyncio.sleep  # the real one, even if a test replaces asyncio.sleep


@dataclass(frozen=True)
class RequestPolicy:
    """A backend's declared request limits, from its provider's published policy.

    Every request is retried on the listed statuses and on network errors, POST included:
    the endpoints sources use are reads (a POSTed id list, a SPARQL query). A backend that
    calls an endpoint with side effects sets ``retry_attempts = 1``. Streamed downloads
    (``PacedHTTPClient.stream``) are paced but take no in-flight slot and are not retried.
    """

    rate: float | None = None  # requests per second; None = no rate limit declared
    rate_with_key: float | None = None  # when the user supplies an API key
    max_in_flight: int = 2  # requests at once, across the whole process
    chunk_size: int = 1  # ids per request (1: the endpoint takes one id)
    retry_attempts: int = 4  # attempts per logical request (1 = no retry)
    retry_statuses: tuple[int, ...] = RETRY_STATUSES
    max_retry_wait: float = 60.0  # seconds; a longer Retry-After is capped
    policy_url: str = ""  # where the numbers come from
    retry_budget: float | None = None  # seconds for one request, all attempts and waits

    def __post_init__(self) -> None:
        for name in ("rate", "rate_with_key"):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a positive number")
        for name in ("max_in_flight", "chunk_size", "retry_attempts"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if not all(isinstance(s, int) and 100 <= s <= 599 for s in self.retry_statuses):
            raise ValueError("retry_statuses must be HTTP status codes")
        if not isinstance(self.policy_url, str):
            raise ValueError("policy_url must be text")  # noqa: TRY004 - one error type for bad values
        if not (math.isfinite(self.max_retry_wait) and self.max_retry_wait >= 0):
            raise ValueError("max_retry_wait must be a non-negative number")
        if self.retry_budget is not None and (
            isinstance(self.retry_budget, bool)
            or not isinstance(self.retry_budget, (int, float))
            or not math.isfinite(self.retry_budget)
            or self.retry_budget <= 0
        ):
            raise ValueError("retry_budget must be a positive number of seconds")
        object.__setattr__(self, "retry_statuses", tuple(self.retry_statuses))

    def rate_for(self, *, has_key: bool = False) -> float | None:
        return self.rate_with_key if has_key and self.rate_with_key else self.rate

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["retry_statuses"] = list(self.retry_statuses)
        return data

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> RequestPolicy:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if "retry_statuses" in known:
            known["retry_statuses"] = tuple(known["retry_statuses"])
        return cls(**known)


# --- a caller's own cap (CLI --max-in-flight, bw.Session(max_in_flight=...)) ----------

_cap: ContextVar[int | None] = ContextVar("braidworks_max_in_flight", default=None)


@contextmanager
def request_limits(*, max_in_flight: int | None = None) -> Iterator[None]:
    """Lower every source's in-flight limit for requests made inside this block."""
    if max_in_flight is not None and (
        isinstance(max_in_flight, bool) or not isinstance(max_in_flight, int) or max_in_flight < 1
    ):
        raise ValueError("max_in_flight must be a positive integer")
    token = _cap.set(max_in_flight)
    try:
        yield
    finally:
        _cap.reset(token)


# --- the shared in-flight limit -------------------------------------------------------


@dataclass
class RequestStats:
    """What one source's requests cost, for logs and run reports."""

    requests: int = 0
    retries: int = 0
    throttled: int = 0
    waited_s: float = 0.0
    most_in_flight: int = 0


class SourceLimiter:
    """The in-flight limit of one source and backend, shared by the whole process.

    Uses a thread lock and short sleeps rather than asyncio primitives, so it works
    across the separate event loops of successive ``bw.get`` calls and threads.
    """

    def __init__(self, ceiling: int) -> None:
        self.ceiling = ceiling
        self.limit = float(ceiling)
        self.in_flight = 0
        self.stats = RequestStats()
        self._lock = Lock()

    def allowed(self) -> int:
        cap = _cap.get()
        limit = max(1, int(self.limit))
        return min(limit, cap) if cap is not None else limit

    async def acquire(self) -> None:
        while True:
            with self._lock:
                if self.in_flight < self.allowed():
                    self.in_flight += 1
                    self.stats.requests += 1
                    self.stats.most_in_flight = max(self.stats.most_in_flight, self.in_flight)
                    return
            await _poll_sleep(_POLL)

    def release(self, *, throttled: bool = False, answered: bool = True) -> None:
        """Give the slot back. A throttle halves the limit; an answer grows it; a
        request that raised (network error, cancellation) leaves it unchanged."""
        with self._lock:
            self.in_flight -= 1
            if not answered:
                return
            if throttled:  # multiplicative decrease
                self.limit = max(1.0, self.limit / 2)
                self.stats.throttled += 1
            else:  # additive increase, about one per limit's worth of successes
                self.limit = min(float(self.ceiling), self.limit + 1 / max(1.0, self.limit))

    def record_retry(self, waited: float) -> None:
        with self._lock:
            self.stats.retries += 1
            self.stats.waited_s += waited

    def set_ceiling(self, ceiling: int) -> None:
        with self._lock:
            self.ceiling = ceiling
            self.limit = min(self.limit, float(ceiling))


_limiters: dict[tuple[str, str], SourceLimiter] = {}
_limiters_lock = Lock()


def limiter_for(weaver_id: str, backend: str, max_in_flight: int) -> SourceLimiter:
    """The one limiter for this source and backend (its ceiling follows the latest policy)."""
    with _limiters_lock:
        limiter = _limiters.get((weaver_id, backend))
        if limiter is None:
            limiter = _limiters[(weaver_id, backend)] = SourceLimiter(max_in_flight)
        elif limiter.ceiling != max_in_flight:
            limiter.set_ceiling(max_in_flight)
        return limiter


def request_stats() -> dict[str, dict[str, Any]]:
    """Requests, retries, throttles and waits per ``source:backend`` in this process."""
    with _limiters_lock:
        return {f"{w}:{b}": asdict(lim.stats) for (w, b), lim in sorted(_limiters.items())}


# --- retry timing ---------------------------------------------------------------------

_jitter = random.Random()


def server_wait(response: Any) -> float | None:
    """The wait a response's ``Retry-After`` asks for, in seconds, uncapped; ``None`` when
    it sent none or one that is neither a number nor a date."""
    headers = getattr(response, "headers", None)
    header = headers.get("retry-after") if headers is not None else None
    if not header:
        return None
    try:
        seconds = float(header)
    except ValueError:
        try:
            seconds = email.utils.parsedate_to_datetime(header).timestamp() - time.time()
        except (TypeError, ValueError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


def retry_wait(attempt: int, response: Any, policy: RequestPolicy) -> float:
    """Seconds to wait before attempt ``attempt + 1``: Retry-After if the server sent one,
    else exponential backoff with full jitter (0.5 s, 1 s, 2 s ... before jitter)."""
    advised = server_wait(response)
    if advised is not None:
        return min(advised, policy.max_retry_wait)
    return min(_jitter.uniform(0, 0.5 * 2 ** (attempt - 1)), policy.max_retry_wait)
