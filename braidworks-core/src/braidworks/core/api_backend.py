"""ApiBackend: the one way to write a backend that calls a web API (#552).

A source writes only what is specific to it: one ``@handles`` method per capability,
and inside it, how to ask for a chunk of ids and read the answer. The base class owns
the rest and does not let a subclass replace it: ``fetch`` (routing, one record per
query), the HTTP client (paced, limited and retried by the declared ``RequestPolicy``)
and ``lookup`` (distinct ids, chunked, sent together, failures as values)::

    class PdbeApiBackend(ApiBackend):
        source = "pdbe"
        request_policy = REQUEST_POLICIES["api"]
        default_base_url = "https://www.ebi.ac.uk/pdbe/api"

        @handles("describe_structure")
        async def describe_structure(self, batch: Batch) -> list[LookupRecord]:
            async def summaries(chunk):
                resp = await self.http.post("/pdb/entry/summary", content=",".join(chunk))
                resp.raise_for_status()
                return {...}  # {id: payload}; raise InvalidResponse on a bad shape
            ids = batch.keys("pdb.id")
            found = await self.lookup(ids, summaries)
            return batch.records(ids, found, lambda query, row: ...)

Design: docs/superpowers/specs/2026-12-18-api-backend-design.md.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Hashable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, ClassVar, final

import httpx

from braidworks.core import observe as observing
from braidworks.core.backend import BackendBase
from braidworks.core.backend_support import InvalidResponse, fetch_chunks
from braidworks.core.exceptions import BackendConfigurationError, UnsupportedCapability
from braidworks.core.http import is_not_found_status
from braidworks.core.http_pacing import PacedHTTPClient
from braidworks.core.lifecycle import HTTPClientLifecycle
from braidworks.core.records import LookupRecord, MatchStatus, ResolverRecord
from braidworks.core.request_policy import RequestPolicy, retry_wait

__all__ = [
    "ApiBackend",
    "Batch",
    "Found",
    "InvalidResponse",
    "Page",
    "Pager",
    "handles",
    "wait_until",
]

# the chunk size of the capability being handled, for lookup's default
_capability_chunk: ContextVar[int | None] = ContextVar("braidworks_capability_chunk", default=None)

_OWNED = ("fetch", "http", "lookup", "get_if_found", "scan", "paginate")
_HANDLES = "__braidworks_handles__"


def handles[F: Callable[..., Any]](*capability_ids: str) -> Callable[[F], F]:
    """Mark an ``async def name(self, batch) -> list[record]`` method as the handler for
    one or more capabilities."""
    if not capability_ids or not all(isinstance(c, str) and c for c in capability_ids):
        raise TypeError("@handles needs at least one capability id")

    def mark(method: F) -> F:
        setattr(method, _HANDLES, tuple(capability_ids))
        return method

    return mark


@dataclass(frozen=True)
class Found:
    """What ``lookup`` got back: payloads for the ids the source had, and an error
    message for each id whose request failed. ``a | b`` merges two lookups; a failure
    in either wins."""

    payloads: Mapping[Any, Any] = field(default_factory=dict)
    failed: Mapping[Any, str] = field(default_factory=dict)

    def __or__(self, other: Found) -> Found:
        return Found({**self.payloads, **other.payloads}, {**self.failed, **other.failed})

    def get(self, key: Any, default: Any = None) -> Any:
        return self.payloads.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self.payloads


def _strip(value: Any) -> str:
    return str(value if value is not None else "").strip()


@dataclass(frozen=True)
class Batch:
    """One call to a capability: the queries and what was asked of them."""

    capability_id: str
    queries: list[dict[str, Any]]
    requested_outputs: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    params: dict[str, Any] = field(default_factory=dict)
    resolver: bool = False  # the backend's kind: misses and errors are ResolverRecords

    def miss(self, query: dict[str, Any]) -> Any:
        """The record for "the source has nothing for this input"."""
        return ResolverRecord(query=query) if self.resolver else LookupRecord(query=query)

    def error(self, query: dict[str, Any], message: str) -> Any:
        """The record for "asking the source about this input failed"."""
        if self.resolver:
            return ResolverRecord(query=query, status=MatchStatus.ERROR, error=message)
        return LookupRecord(query=query, error=message)

    def keys(self, field_name: str, normalize: Callable[[Any], Hashable] = _strip) -> list[Any]:
        """One key per query, in order (stripped text by default; ``""`` is a miss)."""
        return [normalize(query.get(field_name)) for query in self.queries]

    def records[R](
        self,
        keys: Sequence[Any],
        found: Found,
        build: Callable[[dict[str, Any], Any], R],
        *,
        on_miss: Callable[[dict[str, Any]], R] | None = None,
        on_error: Callable[[dict[str, Any], str], R] | None = None,
    ) -> list[R]:
        """One record per query, in order: an error if its id failed, a miss if the
        source had nothing, else ``build(query, payload)``."""
        miss = on_miss or self.miss
        error = on_error or self.error
        out = []
        for query, key in zip(self.queries, keys, strict=True):
            if key in found.failed:
                out.append(error(query, found.failed[key]))
            elif key in found.payloads and found.payloads[key] is not None:
                out.append(build(query, found.payloads[key]))
            else:
                out.append(miss(query))
        return out


@dataclass(frozen=True)
class Page:
    """One page of a paged answer, as ``next_page`` sees it."""

    response: httpx.Response
    body: Any
    number: int  # 1 for the first page


def collect_handlers(
    cls: type, *, owned: Sequence[str], base: str, run_async: bool, hint: str
) -> None:
    """The class-definition checks both backend bases share: no owned method overridden, a
    valid ``kind``, one handler per capability, and handlers async (API) or sync (local)."""
    if cls.kind not in ("lookup", "resolver"):  # type: ignore[attr-defined]
        raise TypeError(f"{cls.__name__}.kind must be 'lookup' or 'resolver'")
    for name in owned:
        if name in cls.__dict__:
            raise TypeError(f"{cls.__name__} overrides {name!r}; {base} owns it. {hint}")
    # a method this class redefines no longer handles what its parent's version did
    handlers = {k: v for k, v in cls._handlers.items() if v not in cls.__dict__}  # type: ignore[attr-defined]
    for attr, value in cls.__dict__.items():
        ids = getattr(value, _HANDLES, None)
        if ids is None:
            continue
        if inspect.iscoroutinefunction(value) != run_async:
            kind = "async" if run_async else "sync (it runs in a thread)"
            raise TypeError(f"{cls.__name__}.{attr} handles {ids} but must be {kind}")
        for capability_id in ids:
            owner = handlers.get(capability_id)
            if owner is not None and owner != attr:
                raise TypeError(
                    f"{cls.__name__}: {capability_id!r} has two handlers ({owner} and "
                    f"{attr}); to replace one, redefine it under the same name"
                )
            handlers[capability_id] = attr
    cls._handlers = handlers  # type: ignore[attr-defined]


class Pager:
    """Walk a paged answer: ``async for body in pager``; then ``pager.count`` pages were
    read and ``pager.truncated`` says the page budget stopped it (``at_limit="stop"``).

    A 400/404 on the first page propagates, so ``lookup`` reads it as a miss; a missing
    later page, a repeated page and, by default, the budget are errors (``complete=false``),
    so interrupted acquisition never reads as absence."""

    def __init__(
        self,
        backend: ApiBackend,
        url: str,
        params: Mapping[str, Any] | None,
        *,
        next_page: Callable[[Page], tuple[str, Mapping[str, Any] | None] | None],
        max_pages: int,
        label: str,
        parse: Callable[[httpx.Response], Any],
        at_limit: str,
    ) -> None:
        if at_limit not in ("error", "stop"):
            raise ValueError("at_limit must be 'error' or 'stop'")
        if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        self._backend = backend
        self._start = (url, dict(params) if params is not None else None)
        self._next_page = next_page
        self._max_pages = max_pages
        self._label = label
        self._parse = parse
        self._at_limit = at_limit
        self.count = 0
        self.truncated = False
        self.last_response: httpx.Response | None = None  # the page being read (headers)

    async def __aiter__(self) -> AsyncIterator[Any]:
        url, params = self._start
        visited: set[str] = set()
        while url is not None:
            key = json.dumps([str(url), params], sort_keys=True, default=str)
            if key in visited:
                raise InvalidResponse(f"{self._label}: pagination repeats a page; complete=false")
            if self.count >= self._max_pages:
                if self._at_limit == "stop":
                    self.truncated = True
                    return
                raise InvalidResponse(
                    f"{self._label}: pagination exceeds {self._max_pages} pages; complete=false"
                )
            visited.add(key)
            if self.count == 0:
                response = await self._backend.http.get(url, params=params)
                response.raise_for_status()
            else:
                found = await self._backend.get_if_found(url, params=params)
                if found is None:
                    raise InvalidResponse(
                        f"{self._label}: continuation page unavailable; complete=false"
                    )
                response = found
            body = self._parse(response)
            self.count += 1
            self.last_response = response
            yield body
            following = self._next_page(Page(response, body, self.count))
            url, params = following if following is not None else (None, None)
            if params is not None:
                params = dict(params)


class ApiBackend(HTTPClientLifecycle, BackendBase):
    """Base class every API backend extends. See the module docstring."""

    name: ClassVar[str] = "api"
    kind: ClassVar[str] = "lookup"  # or "resolver", as the spec's kind
    source: ClassVar[str] = ""
    request_policy: ClassVar[RequestPolicy | None] = None
    default_base_url: ClassVar[str] = ""
    timeout: ClassVar[float] = 30.0
    client_headers: ClassVar[Mapping[str, str]] = {}  # sent by the client the base builds
    follow_redirects: ClassVar[bool] = False  # for the client the base builds
    # ids per request for a capability whose endpoint differs from the policy's (spec
    # [[capability]] chunk_size, generated vocab CHUNK_SIZES)
    chunk_sizes: ClassVar[Mapping[str, int]] = {}
    supports_request_pacing: ClassVar[bool] = True
    _handlers: ClassVar[dict[str, str]] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        collect_handlers(
            cls,
            owned=_OWNED,
            base="ApiBackend",
            run_async=True,
            hint="Write @handles methods and use self.http and self.lookup instead.",
        )

    def __init__(
        self,
        *,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        max_in_flight: int | None = None,
    ) -> None:
        cls = type(self)
        if not isinstance(cls.source, str) or not cls.source:
            raise BackendConfigurationError(f"{cls.__name__} must set source (e.g. 'pdbe')")
        if not isinstance(cls.request_policy, RequestPolicy):
            raise BackendConfigurationError(
                f"{cls.__name__} must set request_policy from the spec's [backend.{cls.name}]"
            )
        if max_in_flight is not None and (
            isinstance(max_in_flight, bool)
            or not isinstance(max_in_flight, int)
            or max_in_flight < 1
        ):
            raise ValueError("max_in_flight must be a positive integer")
        self._configure_client(client, base_url or cls.default_base_url)
        self._max_in_flight = max_in_flight
        self._paced: PacedHTTPClient | None = None
        self._api_ready = True

    def is_configured(self) -> bool:
        """A keyless API is always usable; a backend that needs a key overrides this."""
        return True

    def has_key(self) -> bool:
        """Whether the user supplied an API key (selects ``rate_with_key``)."""
        return False

    @final
    @property
    def http(self) -> PacedHTTPClient:
        """The HTTP client, paced, limited and retried by ``request_policy``."""
        self._ensure_open()
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self.timeout,
                headers=dict(self.client_headers),
                follow_redirects=self.follow_redirects,
            )
        if self._paced is None:
            self._paced = PacedHTTPClient(
                self._client,
                self.source,
                self.name,
                policy=self.request_policy,
                has_key=self.has_key(),
            )
        return self._paced

    @final
    async def get_if_found(self, url: str, **kwargs: Any) -> httpx.Response | None:
        """GET a part of an answer that may be absent: ``None`` on a 400/404 (that part
        does not exist), the response otherwise; any other failure raises, so ``lookup``
        reports it. For a follow-up request where "not there" is not a miss, e.g. a genome
        that exists but has no taxon history."""
        response = await self.http.get(url, **kwargs)
        if is_not_found_status(response.status_code):
            return None
        response.raise_for_status()
        return response

    @final
    async def lookup(
        self,
        ids: Sequence[Any],
        request: Callable[[list[Any]], Awaitable[Mapping[Any, Any]]],
        *,
        chunk_size: int | None = None,
        source: str | None = None,
        expected: tuple[type[BaseException], ...] = (),
        all_or_nothing: bool = False,
        not_found_is_miss: bool = True,
        retry_invalid: bool = False,
    ) -> Found:
        """Ask for many ids: distinct, sorted, in chunks (``chunk_size``, else the handled
        capability's from ``chunk_sizes``, else the policy's)
        sent together within the source's limit. ``request(chunk)`` returns
        ``{id: payload}`` for the ids found. A 400/404 is a miss; an HTTP, network or
        invalid-response failure is an error for that chunk's ids only; with
        ``all_or_nothing`` the first failure cancels the rest and fails every id. Pass
        ``not_found_is_miss=False`` when a 400/404 never means "no match" (a job API), and
        ``retry_invalid=True`` to ask again, within the policy's attempts, when an answer
        does not parse (a service that sometimes cuts a slow response short)."""
        policy = self.request_policy
        assert policy is not None
        default_size = _capability_chunk.get() or policy.chunk_size
        if retry_invalid:
            request = _retrying_invalid(request, policy)
        found, failed = await fetch_chunks(
            ids,
            request,
            chunk_size=chunk_size or default_size,
            max_in_flight=self._max_in_flight or policy.max_in_flight,
            source=source or self.source,
            expected=expected,
            all_or_nothing=all_or_nothing,
            not_found_is_miss=not_found_is_miss,
        )
        return Found(found, failed)

    @final
    def paginate(
        self,
        url: str,
        *,
        next_page: Callable[[Page], tuple[str, Mapping[str, Any] | None] | None],
        max_pages: int,
        label: str,
        params: Mapping[str, Any] | None = None,
        parse: Callable[[httpx.Response], Any] = lambda response: response.json(),
        at_limit: str = "error",
    ) -> Pager:
        """Walk a paged answer one page at a time. ``next_page(page)`` returns the next
        ``(url, params)`` from a page (a token in the body, a ``Link`` header, a page
        number) or ``None`` when there is none; ``parse`` reads a page's body. See
        :class:`Pager` for what is an error."""
        return Pager(
            self,
            url,
            params,
            next_page=next_page,
            max_pages=max_pages,
            label=label,
            parse=parse,
            at_limit=at_limit,
        )

    @final
    async def scan(
        self,
        ids: Sequence[Any],
        request: Callable[[list[Any]], Awaitable[Mapping[Any, Any]]],
        *,
        chunk_size: int | None = None,
    ) -> AsyncIterator[tuple[list[Any], Mapping[Any, Any]]]:
        """Ask for ``ids`` one chunk at a time, in the order given, yielding each chunk with
        its answer, so the caller can stop as soon as it has what it needs (a type strain
        among a species' strains). Use ``lookup`` when every id is needed. A failure ends
        the scan; the ``lookup`` around it reports it."""
        policy = self.request_policy
        assert policy is not None
        size = chunk_size or policy.chunk_size
        for start in range(0, len(ids), size):
            chunk = list(ids[start : start + size])
            yield chunk, await request(chunk)

    @final
    async def fetch(
        self,
        capability_id: str,
        queries: list[dict[str, Any]],
        *,
        requested_outputs: frozenset[str],
        groups_to_compute: frozenset[str],
        params: dict[str, Any] | None = None,
    ) -> list[Any]:
        if not getattr(self, "_api_ready", False):
            raise BackendConfigurationError(
                f"{type(self).__name__}.__init__ must call ApiBackend.__init__"
            )
        attr = self._handlers.get(capability_id)
        if attr is None:
            raise UnsupportedCapability(f"{type(self).__name__} does not handle {capability_id!r}")
        batch = Batch(
            capability_id,
            list(queries),
            frozenset(requested_outputs),
            frozenset(groups_to_compute),
            dict(params or {}),
            resolver=self.kind == "resolver",
        )
        token = _capability_chunk.set(self.chunk_sizes.get(capability_id))
        inputs = [value for query in batch.queries for value in query.values()]
        try:
            with observing.asking(capability_id, inputs):
                records = list(await getattr(self, attr)(batch))
        finally:
            _capability_chunk.reset(token)
        if len(records) != len(queries):
            raise RuntimeError(
                f"{type(self).__name__}.{attr} must return one record per query "
                f"({len(records)} for {len(queries)})"
            )
        return records


def _retrying_invalid(
    request: Callable[[list[Any]], Awaitable[Mapping[Any, Any]]], policy: RequestPolicy
) -> Callable[[list[Any]], Awaitable[Mapping[Any, Any]]]:
    """``request``, asked again with the policy's backoff while its answer does not parse."""
    from braidworks.core import http_pacing

    async def ask(chunk: list[Any]) -> Mapping[Any, Any]:
        for attempt in range(1, policy.retry_attempts + 1):
            try:
                return await request(chunk)
            except (InvalidResponse, json.JSONDecodeError, UnicodeDecodeError):
                if attempt == policy.retry_attempts:
                    raise
                await http_pacing._retry_sleep(retry_wait(attempt, None, policy))
        raise AssertionError("unreachable")  # pragma: no cover

    return ask


_wait_sleep = asyncio.sleep  # tests may replace it


async def wait_until[T](
    check: Callable[[], Awaitable[T | None]],
    *,
    every: float,
    timeout: float | None = None,
    attempts: int | None = None,
) -> T:
    """Call ``check`` every ``every`` seconds until it returns something other than
    ``None`` (a job finished). ``TimeoutError`` after ``timeout`` seconds or ``attempts``
    checks, whichever comes first. For APIs that answer with a job to poll; ``lookup``
    reports the timeout as an error for its ids."""
    if timeout is None and attempts is None:
        raise ValueError("wait_until needs a timeout or a number of attempts")
    deadline = None if timeout is None else time.monotonic() + timeout
    tries = 0
    while True:
        answer = await check()
        tries += 1
        if answer is not None:
            return answer
        if attempts is not None and tries >= attempts:
            raise TimeoutError(f"no answer after {tries} checks")
        if deadline is not None and time.monotonic() + every > deadline:
            raise TimeoutError(f"no answer within {timeout:g}s")
        await _wait_sleep(every)
