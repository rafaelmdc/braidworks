"""ApiBackend: the one way to write an API backend (#552)."""

from __future__ import annotations

import asyncio
import json
from types import MappingProxyType

import httpx
import pytest
from braidworks.core import (
    ApiBackend,
    BackendConfigurationError,
    Batch,
    Found,
    InvalidResponse,
    LookupRecord,
    RequestPolicy,
    UnsupportedCapability,
    handles,
    wait_until,
)

POLICY = RequestPolicy(chunk_size=2, max_in_flight=2, retry_attempts=1)


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url="https://toy.test", transport=httpx.MockTransport(handler))


class Toy(ApiBackend):
    source = "toy"
    request_policy = POLICY
    default_base_url = "https://toy.test"

    def fingerprint(self) -> str:
        return "toy-v1"

    @handles("describe_thing")
    async def describe(self, batch: Batch) -> list[LookupRecord]:
        async def ask(chunk: list[str]) -> dict[str, dict]:
            resp = await self.http.get("/things", params={"ids": ",".join(chunk)})
            resp.raise_for_status()
            body = resp.json()
            if not isinstance(body, dict):
                raise InvalidResponse("things response must be an object")
            return body

        ids = batch.keys("thing.id")
        found = await self.lookup(ids, ask)
        return batch.records(
            ids, found, lambda query, row: LookupRecord(query, True, {"thing.name": row["name"]})
        )


def _things(request: httpx.Request) -> httpx.Response:
    ids = request.url.params["ids"].split(",")
    if "boom" in ids:
        return httpx.Response(500)
    if "junk" in ids:
        return httpx.Response(200, content=b"[1]")
    return httpx.Response(
        200, content=json.dumps({i: {"name": i.upper()} for i in ids if i != "x"})
    )


async def _fetch(backend, capability="describe_thing", ids=("a",)):
    return await backend.fetch(
        capability,
        [{"thing.id": i} for i in ids],
        requested_outputs=frozenset(),
        groups_to_compute=frozenset(),
    )


async def test_a_handler_answers_one_record_per_query_in_order():
    backend = Toy(client=_client(_things))
    records = await _fetch(backend, ids=["b", "a", "x", " a ", ""])
    assert [r.found for r in records] == [True, True, False, True, False]
    assert records[0].values == {"thing.name": "B"}
    assert [r.query["thing.id"] for r in records] == ["b", "a", "x", " a ", ""]


async def test_ids_are_chunked_by_the_policy_and_sent_once_each():
    asked = []

    def handler(request):
        asked.append(request.url.params["ids"])
        return _things(request)

    await _fetch(Toy(client=_client(handler)), ids=["c", "a", "b", "a", "d", "e"])
    assert sorted(asked) == ["a,b", "c,d", "e"]


async def test_failures_are_errors_for_their_own_chunk_only():
    # sorted chunks of 2: [a, b] fine, [boom, c] -> 500, [junk, z] -> invalid response
    ids = ["a", "b", "boom", "c", "junk", "z"]
    a, b, boom, c, junk, z = await _fetch(Toy(client=_client(_things)), ids=ids)
    assert a.found and b.found and not a.error
    assert boom.error and c.error and "toy error" in boom.error
    assert junk.error and z.error and "must be an object" in junk.error


async def test_an_unknown_capability_is_refused():
    with pytest.raises(UnsupportedCapability):
        await _fetch(Toy(client=_client(_things)), capability="list_things")


async def test_the_client_is_paced_by_the_declared_policy():
    backend = Toy(client=_client(_things))
    assert backend.http._policy is POLICY
    assert backend.supports_request_pacing is True


async def test_max_in_flight_override_limits_chunks_at_once():
    running = peak = 0

    async def handler(request):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return _things(request)

    await _fetch(Toy(client=_client(handler), max_in_flight=1), ids=list("abcdef"))
    assert peak == 1


async def test_several_lookups_merge_their_failures():
    class Two(Toy):
        @handles("list_things")
        async def two(self, batch: Batch) -> list[LookupRecord]:
            async def first(chunk):
                return {i: i for i in chunk}

            async def second(chunk):
                if "b" in chunk:
                    raise InvalidResponse("bad detail")
                return {i: i for i in chunk}

            ids = batch.keys("thing.id")
            found = await self.lookup(ids, first, chunk_size=1)
            found = found | await self.lookup(ids, second, chunk_size=1, source="detail")
            return batch.records(ids, found, lambda q, v: LookupRecord(q, True, {"v": v}))

    a, b = await _fetch(Two(client=_client(_things)), capability="list_things", ids=["a", "b"])
    assert a.found and not a.error
    assert b.error and "detail error" in b.error


# --- what the class refuses at definition and construction --------------------------


@pytest.mark.parametrize("name", ["fetch", "http", "lookup"])
def test_overriding_the_owned_methods_fails_when_the_class_is_defined(name):
    with pytest.raises(TypeError, match=name):
        type("Bad", (Toy,), {name: lambda self: None})


def test_a_handler_must_be_async():
    with pytest.raises(TypeError, match="async"):

        class Bad(Toy):
            @handles("list_things")
            def sync(self, batch):
                return []


def test_one_capability_cannot_have_two_handlers():
    with pytest.raises(TypeError, match="describe_thing"):

        class Bad(Toy):
            @handles("describe_thing")
            async def again(self, batch):
                return []


def test_a_subclass_may_replace_a_handler_under_the_same_name():
    class Better(Toy):
        @handles("describe_thing")
        async def describe(self, batch):
            return [LookupRecord(q) for q in batch.queries]

    assert Better._handlers == {"describe_thing": "describe"}


def test_source_policy_and_handlers_are_required_to_construct():
    class NoSource(Toy):
        source = ""

    class NoPolicy(Toy):
        request_policy = None

    class NoHandlers(ApiBackend):
        source = "x"
        request_policy = POLICY

        def fingerprint(self):
            return "x"

    for cls, word in [(NoSource, "source"), (NoPolicy, "request_policy")]:
        with pytest.raises(BackendConfigurationError, match=word):
            cls(base_url="https://x.test")
    # A backend the spec gives no capability may exist (verify checks the wiring); it
    # answers nothing.
    assert NoHandlers(base_url="https://x.test")._handlers == {}


async def test_a_subclass_init_must_call_the_base_init():
    class Lazy(Toy):
        def __init__(self):
            pass

    with pytest.raises(BackendConfigurationError, match="ApiBackend.__init__"):
        await _fetch(Lazy())


async def test_a_handler_returning_the_wrong_number_of_records_is_a_bug():
    class Short(Toy):
        @handles("describe_thing")
        async def describe(self, batch):
            return []

    with pytest.raises(RuntimeError, match="one record per query"):
        await _fetch(Short(client=_client(_things)))


def test_invalid_response_is_a_value_error():
    assert issubclass(InvalidResponse, ValueError)


# --- wait_until --------------------------------------------------------------------


async def test_wait_until_returns_the_first_answer():
    answers = iter([None, None, "done"])

    async def check():
        return next(answers)

    assert await wait_until(check, every=0, timeout=1) == "done"


async def test_wait_until_times_out():
    async def check():
        return None

    with pytest.raises(TimeoutError):
        await wait_until(check, every=0.01, timeout=0.03)


async def test_a_resolver_backend_gets_resolver_misses_and_errors():
    from braidworks.core import MatchStatus, ResolverRecord

    class Names(Toy):
        kind = "resolver"

        @handles("resolve_name")
        async def resolve(self, batch: Batch) -> list[ResolverRecord]:
            async def ask(chunk):
                if "bad" in chunk:
                    raise InvalidResponse("no")
                return {}

            ids = batch.keys("thing.id")
            found = await self.lookup(ids, ask, chunk_size=1)
            return batch.records(ids, found, lambda q, v: ResolverRecord(q))

    miss, bad = await _fetch(Names(client=_client(_things)), "resolve_name", ["a", "bad"])
    assert isinstance(miss, ResolverRecord) and miss.status is MatchStatus.NO_MATCH
    assert bad.status is MatchStatus.ERROR and "no" in bad.error


def test_kind_must_be_lookup_or_resolver():
    with pytest.raises(TypeError, match="kind"):

        class Bad(Toy):
            kind = "fuzzy"


async def test_get_if_found_is_none_for_a_missing_part_and_raises_otherwise():
    def handler(request):
        return {
            "/card": httpx.Response(200, json={"ok": True}),
            "/history": httpx.Response(404),
            "/broken": httpx.Response(500),
        }[request.url.path]

    backend = Toy(client=_client(handler))
    assert (await backend.get_if_found("/card")).json() == {"ok": True}
    assert await backend.get_if_found("/history") is None
    with pytest.raises(httpx.HTTPStatusError):
        await backend.get_if_found("/broken")


def test_get_if_found_is_owned_by_the_base():
    with pytest.raises(TypeError, match="get_if_found"):
        type("Bad", (Toy,), {"get_if_found": lambda self: None})


async def test_client_headers_are_sent_by_the_client_the_base_builds():
    class Polite(Toy):
        client_headers = MappingProxyType({"Accept": "application/json"})

    backend = Polite()
    assert backend.http._client.headers["Accept"] == "application/json"
    await backend.aclose()


async def test_scan_asks_one_chunk_at_a_time_in_order_and_can_stop_early():
    asked = []

    async def request(chunk):
        asked.append(chunk)
        return {i: i.upper() for i in chunk}

    backend = Toy(client=_client(_things))
    async for chunk, payloads in backend.scan(["a", "b", "c", "d", "e"], request, chunk_size=2):
        if "C" in payloads.values():
            break
    assert asked == [["a", "b"], ["c", "d"]]


async def test_scan_lets_a_failure_end_the_scan():
    async def request(chunk):
        raise InvalidResponse("bad page")

    backend = Toy(client=_client(_things))
    with pytest.raises(InvalidResponse):
        async for _ in backend.scan(["a"], request):
            pass


def test_scan_is_owned_by_the_base():
    with pytest.raises(TypeError, match="scan"):
        type("Bad", (Toy,), {"scan": lambda self: None})


async def test_follow_redirects_is_set_on_the_client_the_base_builds():
    class Redirecting(Toy):
        follow_redirects = True

    backend = Redirecting()
    assert backend.http._client.follow_redirects is True
    await backend.aclose()


async def test_wait_until_stops_after_its_attempts():
    calls = 0

    async def check():
        nonlocal calls
        calls += 1

    with pytest.raises(TimeoutError):
        await wait_until(check, every=0, attempts=2)
    assert calls == 2


async def test_retry_invalid_asks_again_when_an_answer_does_not_parse(monkeypatch):
    import braidworks.core.http_pacing as pacing

    waits = []

    async def no_wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(pacing, "_retry_sleep", no_wait)
    calls = 0

    async def request(chunk):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise json.JSONDecodeError("truncated", "{", 1)
        return {"a": "ok"}

    class Four(Toy):
        request_policy = RequestPolicy(retry_attempts=4)

    backend = Four(client=_client(_things))
    found = await backend.lookup(["a"], request, retry_invalid=True)
    assert found.get("a") == "ok" and calls == 3 and len(waits) == 2
    calls = -10  # never parses within the attempts: an error, not a crash
    found = await backend.lookup(["a"], request, retry_invalid=True)
    assert "a" in found.failed and calls == -6


async def test_a_capability_chunk_size_is_the_default_for_its_lookups():
    asked = []

    class Sized(Toy):
        chunk_sizes = MappingProxyType({"list_things": 3})

        @handles("list_things")
        async def list_things(self, batch):
            async def request(chunk):
                asked.append(len(chunk))
                return {}

            ids = batch.keys("thing.id")
            await self.lookup(ids, request)  # the capability's 3, not the policy's 2
            return batch.records(ids, Found(), lambda q, v: LookupRecord(q))

    await _fetch(Sized(client=_client(_things)), "list_things", list("abcdefg"))
    assert sorted(asked) == [1, 3, 3]
    asked.clear()
    await _fetch(Sized(client=_client(_things)), "describe_thing", list("abc"))
    assert asked == []  # describe_thing has no capability size: the policy's applies


async def test_an_explicit_chunk_size_still_wins():
    asked = []

    class Sized(Toy):
        chunk_sizes = MappingProxyType({"list_things": 3})

        @handles("list_things")
        async def list_things(self, batch):
            async def request(chunk):
                asked.append(len(chunk))
                return {}

            ids = batch.keys("thing.id")
            await self.lookup(ids, request, chunk_size=5)
            return batch.records(ids, Found(), lambda q, v: LookupRecord(q))

    await _fetch(Sized(client=_client(_things)), "list_things", list("abcdef"))
    assert sorted(asked) == [1, 5]


# --- paginate: one way to walk paged results ----------------------------------------


def _paged(pages: dict[str, httpx.Response]):
    asked = []

    def handler(request):
        key = request.url.path + ("?" + request.url.query.decode() if request.url.query else "")
        asked.append(key)
        return pages[key]

    return handler, asked


def _next_token(page):
    token = page.body.get("next")
    return ("/items", {"token": token}) if token else None


async def test_paginate_follows_the_next_page_until_there_is_none():
    handler, _ = _paged(
        {
            "/items": httpx.Response(200, json={"rows": [1], "next": "b"}),
            "/items?token=b": httpx.Response(200, json={"rows": [2], "next": "c"}),
            "/items?token=c": httpx.Response(200, json={"rows": [3]}),
        }
    )
    pager = Toy(client=_client(handler)).paginate(
        "/items", next_page=_next_token, max_pages=10, label="toy"
    )
    rows = [row async for body in pager for row in body["rows"]]
    assert rows == [1, 2, 3] and pager.count == 3 and not pager.truncated


async def test_a_missing_continuation_page_is_an_error_not_absence():
    handler, _ = _paged(
        {
            "/items": httpx.Response(200, json={"rows": [1], "next": "b"}),
            "/items?token=b": httpx.Response(404),
        }
    )
    pager = Toy(client=_client(handler)).paginate(
        "/items", next_page=_next_token, max_pages=10, label="toy"
    )
    with pytest.raises(InvalidResponse, match="toy: continuation page unavailable; complete=false"):
        [body async for body in pager]


async def test_a_missing_first_page_propagates_for_lookup_to_read_as_a_miss():
    handler, _ = _paged({"/items": httpx.Response(404)})
    pager = Toy(client=_client(handler)).paginate(
        "/items", next_page=_next_token, max_pages=10, label="toy"
    )
    with pytest.raises(httpx.HTTPStatusError):
        [body async for body in pager]


async def test_a_repeated_page_is_an_error():
    handler, _ = _paged({"/items": httpx.Response(200, json={"rows": [], "next": "a"}),
                         "/items?token=a": httpx.Response(200, json={"rows": [], "next": "a"})})  # fmt: skip
    pager = Toy(client=_client(handler)).paginate(
        "/items", next_page=_next_token, max_pages=10, label="toy"
    )
    with pytest.raises(InvalidResponse, match="repeats a page; complete=false"):
        [body async for body in pager]


async def test_the_page_budget_is_an_error_or_a_stop():
    pages = {"/items": httpx.Response(200, json={"rows": [1], "next": "b"}),
             "/items?token=b": httpx.Response(200, json={"rows": [2], "next": "c"})}  # fmt: skip
    handler, asked = _paged(pages)
    backend = Toy(client=_client(handler))
    with pytest.raises(InvalidResponse, match="exceeds 2 pages; complete=false"):
        [
            b
            async for b in backend.paginate(
                "/items", next_page=_next_token, max_pages=2, label="toy"
            )
        ]
    asked.clear()
    pager = backend.paginate(
        "/items", next_page=_next_token, max_pages=2, label="toy", at_limit="stop"
    )
    assert [b["rows"] async for b in pager] == [[1], [2]]
    assert pager.truncated and pager.count == 2 and len(asked) == 2


async def test_next_page_sees_the_page_number_and_parse_shapes_the_body():
    handler, asked = _paged(
        {f"/items?page={n}": httpx.Response(200, json={"n": n, "pages": 3}) for n in (1, 2, 3)}
    )

    def by_number(page):
        return ("/items", {"page": page.number + 1}) if page.number < page.body["pages"] else None

    pager = Toy(client=_client(handler)).paginate(
        "/items", params={"page": 1}, next_page=by_number, max_pages=5, label="toy",
        parse=lambda response: {**response.json(), "seen": True},
    )  # fmt: skip
    assert [b["n"] async for b in pager] == [1, 2, 3]
    assert asked == ["/items?page=1", "/items?page=2", "/items?page=3"]


def test_paginate_is_owned_by_the_base():
    with pytest.raises(TypeError, match="paginate"):
        type("Bad", (Toy,), {"paginate": lambda self: None})


async def test_the_pager_exposes_the_current_page_response():
    handler, _ = _paged({"/items": httpx.Response(200, json={}, headers={"x-release": "7"})})
    pager = Toy(client=_client(handler)).paginate(
        "/items", next_page=lambda page: None, max_pages=1, label="toy"
    )
    async for _ in pager:
        assert pager.last_response.headers["x-release"] == "7"
