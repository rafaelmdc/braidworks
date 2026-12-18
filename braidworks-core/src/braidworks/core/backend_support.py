"""Small shared pieces a backend's ``fetch`` can use (#449).

``answer_each`` is superseded by ``LocalBackend.each`` (every local backend extends
``LocalBackend``); it stays for compatibility until the P4 removals (#539).

Not a new contract: a backend still implements :class:`~braidworks.core.BackendBase`.
:func:`answer_each` does the part every per-input lookup repeats: look each distinct
input up once, keep the input order, and turn "nothing found" and a failure for one
input into the standard records, so every source reports them the same way.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from braidworks.core.records import LookupRecord


@dataclass(frozen=True)
class Answer:
    """What a lookup found for one input: its fields, and any limits worth saying."""

    values: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def answer_each(
    queries: Sequence[dict[str, Any]],
    *,
    key: Callable[[dict[str, Any]], Hashable],
    lookup: Callable[[Any], Answer | None],
) -> list[LookupRecord]:
    """One record per query, in order; ``lookup`` runs once per distinct ``key``.

    ``lookup`` returns an :class:`Answer`, or ``None`` when the source holds nothing for
    that input (a miss, not an error). An exception fails only that input, as an error
    record, so one bad row never hides the rest of the batch.
    """
    answers: dict[Hashable, LookupRecord] = {}
    out = []
    for query in queries:
        k = key(query)
        if k not in answers:
            try:
                found = lookup(k)
            except Exception as exc:  # noqa: BLE001 - one input's failure is that input's error
                answers[k] = LookupRecord(query=query, error=f"{type(exc).__name__}: {exc}")
            else:
                answers[k] = (
                    LookupRecord(query=query)
                    if found is None
                    else LookupRecord(
                        query=query, found=True, values=dict(found.values), warnings=found.warnings
                    )
                )
        record = answers[k]
        out.append(
            LookupRecord(
                query=query,
                found=record.found,
                values=dict(record.values),
                error=record.error,
                warnings=record.warnings,
            )
        )
    return out


# --- the batching pattern every API backend shares (#550) ----------------------------


class _GroupFailed(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class InvalidResponse(ValueError):
    """The source answered, but not in the shape it documents: an error for those ids.

    Raise it from a ``request`` function when a response fails validation. ``lookup`` /
    :func:`fetch_chunks` turn it, a JSON or Unicode decode error, an HTTP or network
    failure, and a ``TimeoutError`` into an error for that chunk's ids. Any other
    exception, a plain ``ValueError`` included, is a bug and propagates.
    """


async def fetch_chunked[R](
    queries: Sequence[dict[str, Any]],
    *,
    key: Callable[[dict[str, Any]], Hashable],
    request: Callable[[list[Any]], Awaitable[Mapping[Any, Any]]],
    to_record: Callable[[dict[str, Any], Any], R],
    chunk_size: int = 1,
    max_in_flight: int = 4,
    source: str = "source",
    on_error: Callable[[dict[str, Any], str], R] | None = None,
    expected: tuple[type[BaseException], ...] = (),
) -> list[R]:
    """Ask a source for many ids the way every API backend should (DataLoader-style).

    The distinct, non-empty keys are sorted and cut into chunks of ``chunk_size``;
    ``request(chunk)`` asks for one chunk and returns ``{key: payload}`` for the keys it
    found. Chunks go out together, at most ``max_in_flight`` at once (the source's
    shared limiter, inside its ``PacedHTTPClient``, still caps the whole process and
    retries). A chunk that fails turns into an error for its own ids only; a 400/404
    means its ids were not found. Returns ``to_record(query, payload or None)`` for every
    query, in input order. Pass ``chunk_size`` and ``max_in_flight`` from the backend's
    ``RequestPolicy``.
    """
    keys = [key(query) for query in queries]
    found, failed = await fetch_chunks(
        keys,
        request,
        chunk_size=chunk_size,
        max_in_flight=max_in_flight,
        source=source,
        expected=expected,
    )
    error = on_error or (lambda query, message: LookupRecord(query=query, error=message))
    return [
        error(query, failed[k]) if k in failed else to_record(query, found.get(k))
        for query, k in zip(queries, keys, strict=True)
    ]


async def fetch_chunks(
    keys: Sequence[Any],
    request: Callable[[list[Any]], Awaitable[Mapping[Any, Any]]],
    *,
    chunk_size: int = 1,
    max_in_flight: int = 4,
    source: str = "source",
    expected: tuple[type[BaseException], ...] = (),
    all_or_nothing: bool = False,
    not_found_is_miss: bool = True,
) -> tuple[dict[Any, Any], dict[Any, str]]:
    """The chunk level of :func:`fetch_chunked`, for backends that need every payload
    before building records: ``(found, failed)`` keyed by id.

    Distinct non-empty keys are sorted, cut into chunks of ``chunk_size`` and sent
    together, at most ``max_in_flight`` at once. ``found`` holds the payloads the source
    returned for keys it was asked about; ``failed`` maps each key of a failed chunk to
    its error message. ``request`` may return an :class:`InvalidResponse` as one key's
    payload when only that key failed (an ambiguous match); it goes to ``failed``. A
    400/404 for a chunk means its keys were not found. With ``all_or_nothing`` (requests
    that only make sense together, like a pair of mapping jobs) the first failure cancels
    the other chunks and becomes the error for every key. ``not_found_is_miss=False`` makes a
    400/404 an error, for requests where it never means "no match" (submitting a job).
    Expected
    failures become values: HTTP and network errors, :class:`InvalidResponse`, JSON and
    Unicode decode errors, ``TimeoutError`` from a job that never finished, and
    ``expected``. Anything else, a plain ``ValueError`` included, is a bug and propagates.
    """
    import json

    import httpx

    from braidworks.core.concurrency import map_bounded
    from braidworks.core.errors import format_exc
    from braidworks.core.http import is_not_found_status

    wanted = {k for k in keys if k not in (None, "")}
    try:
        distinct = sorted(wanted)  # numbers in numeric order, text in text order
    except TypeError:
        distinct = sorted(wanted, key=str)  # mixed kinds: a stable text order
    chunks = [distinct[i : i + chunk_size] for i in range(0, len(distinct), chunk_size)]

    async def ask(chunk: list[Any]) -> Mapping[Any, Any] | str:
        try:
            return await request(chunk)
        except httpx.HTTPStatusError as exc:
            if not_found_is_miss and is_not_found_status(exc.response.status_code):
                return {}
            return f"{source} error: {format_exc(exc)}"
        except (
            httpx.HTTPError,
            InvalidResponse,
            json.JSONDecodeError,
            UnicodeDecodeError,
            TimeoutError,
            *expected,
        ) as exc:
            return f"{source} error: {format_exc(exc)}"

    if all_or_nothing:

        async def ask_together(chunk: list[Any]) -> Mapping[Any, Any]:
            answer = await ask(chunk)
            if isinstance(answer, str):
                raise _GroupFailed(answer)  # map_bounded cancels and joins the rest
            return answer

        try:
            answers = await map_bounded(chunks, ask_together, limit=max(1, max_in_flight))
        except _GroupFailed as failure:
            return {}, dict.fromkeys(distinct, failure.message)
    else:
        answers = await map_bounded(chunks, ask, limit=max(1, max_in_flight))
    found: dict[Any, Any] = {}
    failed: dict[Any, str] = {}
    for chunk, answer in zip(chunks, answers, strict=True):
        if isinstance(answer, str):
            failed.update(dict.fromkeys(chunk, answer))
        else:
            asked = set(chunk)
            for k, v in answer.items():
                if k not in asked:
                    continue
                if isinstance(v, InvalidResponse):  # this id alone failed (ambiguous, say)
                    failed[k] = f"{source} error: {v}"
                else:
                    found[k] = v
    return found, failed
