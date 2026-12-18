"""Offline api-backend tests for wikidata_weaver — rank disambiguation of homonyms.

Drives the api backend through the mock client (no network). The homonym case is
"Pholidota": an orchid genus (botany) AND the pangolin order (zoology) both carry
P225 "Pholidota". Without help the name is AMBIGUOUS; the ``expected_rank`` param
collapses it to the single rank-matching item.
"""

from __future__ import annotations

from urllib.parse import unquote_plus

import braidworks.core.http_pacing as pacing
import httpx
from braidworks.core import MatchStatus, Strand, StrandSet, WeaveStatus
from wikidata_weaver import factory
from wikidata_weaver.backends import api
from wikidata_weaver.backends.api import WikidataApiBackend


def _weaver():
    return factory.build_wikidata_weaver_fixture()


async def _resolve(name: str, *, params=None):
    ss = StrandSet.from_strands("e1", [Strand("organism.scientific_name", name)])
    return (
        await _weaver().execute_batch(
            "resolve_taxon",
            [ss],
            requested_outputs=frozenset({"wikipedia.title", "organism.vernacular_names"}),
            backend="api",
            params=params,
        )
    )[0]


async def test_homonym_is_ambiguous_without_rank():
    # Both the orchid genus and the pangolin order match P225 "Pholidota".
    result = await _resolve("Pholidota")
    assert result.status is WeaveStatus.AMBIGUOUS


async def test_expected_rank_disambiguates_to_the_animal():
    # rank=order picks the pangolin order, not the orchid genus.
    result = await _resolve("Pholidota", params={"expected_rank": "order"})
    assert result.status is WeaveStatus.OK
    produced = {s.type_id: s.value for s in result.strands}
    assert produced["wikipedia.title"] == "Pangolin"


async def test_expected_rank_with_no_unique_match_stays_ambiguous():
    # rank=family matches neither candidate (genus/order) -> left ambiguous, not forced.
    result = await _resolve("Pholidota", params={"expected_rank": "family"})
    assert result.status is WeaveStatus.AMBIGUOUS


async def test_single_match_is_unaffected_by_rank():
    # A non-homonym still resolves; the param only acts on multi-item names.
    result = await _resolve("Ursus arctos", params={"expected_rank": "species"})
    assert result.status is WeaveStatus.OK
    produced = {s.type_id: s.value for s in result.strands}
    assert produced["wikipedia.title"] == "Brown_bear"


# --- transient-failure resilience (WDQS flakiness) ------------------------------------


def _good_for(name: str) -> dict:
    """A minimal valid SPARQL-results payload resolving `name` to one English item."""
    return {
        "head": {"vars": ["sname", "item", "article", "vn"]},
        "results": {
            "bindings": [
                {
                    "sname": {"type": "literal", "value": name},
                    "item": {"type": "uri", "value": "http://www.wikidata.org/entity/Q1"},
                    "article": {"type": "uri", "value": "https://en.wikipedia.org/wiki/Some_title"},
                    "vn": {"xml:lang": "en", "type": "literal", "value": "some name"},
                }
            ]
        },
    }


def _backend(handler) -> WikidataApiBackend:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://query.wikidata.org"
    )
    return WikidataApiBackend(client=client)


async def _fetch(be, *names):
    return await be.fetch(
        "resolve_taxon",
        [{"organism.scientific_name": n} for n in names],
        requested_outputs=frozenset({"wikipedia.title"}),
        groups_to_compute=frozenset(),
    )


async def test_retries_recover_from_a_bad_json_response(monkeypatch):
    # WDQS returns HTTP 200 with a truncated body twice, then a valid one — the chunk
    # should retry and recover (this is the reptilia "JSONDecodeError" crash).
    monkeypatch.setattr(pacing, "_retry_sleep", lambda _t: _noop())
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(
                200,
                content=b'{"results": {"bindings": [ {',
                headers={"content-type": "application/sparql-results+json"},
            )
        return httpx.Response(200, json=_good_for("Ursus arctos"))

    recs = await _fetch(_backend(handler), "Ursus arctos")
    assert calls["n"] == 3  # 2 bad + 1 good
    assert recs[0].status is MatchStatus.RESOLVED


async def test_persistent_failure_errors_instead_of_crashing(monkeypatch):
    monkeypatch.setattr(pacing, "_retry_sleep", lambda _t: _noop())
    recs = await _fetch(_backend(lambda r: httpx.Response(503)), "Ursus arctos")
    assert recs[0].status is MatchStatus.ERROR  # not an unhandled exception


async def test_chunk_failure_is_scoped_to_its_own_names(monkeypatch):
    # One name's chunk fails permanently; another's succeeds. The failure must NOT poison
    # the whole batch (the bug behind many fish silently losing enrichment).
    monkeypatch.setattr(api, "_CHUNK", 1)
    monkeypatch.setattr(pacing, "_retry_sleep", lambda _t: _noop())

    def handler(request):
        body = unquote_plus(request.content.decode("utf-8", "ignore"))
        if "Gadus chalcogrammus" in body:
            return httpx.Response(503)
        return httpx.Response(200, json=_good_for("Ursus arctos"))

    recs = await _fetch(_backend(handler), "Ursus arctos", "Gadus chalcogrammus")
    by = {r.query["organism.scientific_name"]: r.status for r in recs}
    assert by["Ursus arctos"] is MatchStatus.RESOLVED
    assert by["Gadus chalcogrammus"] is MatchStatus.ERROR


async def _noop():
    return None


async def test_aliases_are_distinct_sorted_and_duplicate_queries_preserved():
    base = _good_for("Species")["results"]["bindings"][0]
    bindings = [{**base, "vn": {"value": name}} for name in ["zebra", "ant", "zebra"]]
    results = []
    for rows in (bindings, list(reversed(bindings))):
        backend = _backend(
            lambda request, rows=rows: httpx.Response(200, json={"results": {"bindings": rows}})
        )
        records = await _fetch(backend, "Species", "Species")
        assert [record.query for record in records] == [{"organism.scientific_name": "Species"}] * 2
        assert records[0].values == records[1].values
        results.append(records[0].values)
    assert results[0] == results[1]
    assert results[0]["organism.vernacular_names"] == ["ant", "zebra"]


async def test_conflicting_scalar_bindings_fail_independently_of_order():
    base = _good_for("Species")["results"]["bindings"][0]
    bindings = [base, {**base, "article": {"value": "https://en.wikipedia.org/wiki/Other_title"}}]
    errors = []
    for rows in (bindings, list(reversed(bindings))):
        backend = _backend(
            lambda request, rows=rows: httpx.Response(200, json={"results": {"bindings": rows}})
        )
        record = (await _fetch(backend, "Species"))[0]
        assert record.status is MatchStatus.ERROR
        assert not record.values
        errors.append(record.error)
    assert errors[0] == errors[1]
    assert "Other_title" in errors[0] and "Some_title" in errors[0]


async def test_wikidata_batches_many_into_one_request():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"results": {"bindings": []}})

    names = [f"Species {i}" for i in range(50)]
    records = await _fetch(_backend(handler), *names)
    assert len(seen) == 1 and len(records) == 50


async def test_sparql_chunks_are_sent_together_within_the_limit(monkeypatch):
    """Each chunk takes seconds on the query service; one at a time, 1,000 names took
    18 s (#547). The service allows 5 queries at once per client; we use at most 3."""
    monkeypatch.setattr(api, "_CHUNK", 1)
    monkeypatch.setattr(pacing, "_retry_sleep", lambda _t: _noop())
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await _pause()
            body = unquote_plus(request.content.decode("utf-8", "ignore"))
            if "Bad name" in body:
                return httpx.Response(503)
            name = next(n for n in names if f'"{n}"' in body)
            return httpx.Response(200, json=_good_for(name))
        finally:
            active -= 1

    names = [f"Species {i}" for i in range(6)] + ["Bad name"]
    recs = await _fetch(_backend(handler), *names)
    assert peak == api.WikidataApiBackend.request_policy.max_in_flight == 3 and active == 0
    assert [r.query["organism.scientific_name"] for r in recs] == names
    assert recs[-1].status is MatchStatus.ERROR
    assert all(r.status is MatchStatus.RESOLVED for r in recs[:-1])


async def _pause():
    import asyncio as _asyncio

    loop = _asyncio.get_running_loop()
    done = loop.create_future()
    loop.call_later(0.02, done.set_result, None)
    await done
