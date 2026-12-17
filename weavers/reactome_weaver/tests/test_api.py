"""Unit tests for the Reactome api backend — dedup, ordering, status mapping.

Driven by ``httpx.MockTransport`` so they are offline and deterministic. They
exercise: dedup to distinct pathways, stId ordering, names-cap vs true count, and
400/404/empty/blank/error handling.
"""

from __future__ import annotations

import json

import httpx
from reactome_weaver.backends.api import ReactomeApiBackend

CAP = "list_pathways"
ALL = frozenset(
    {
        "pathway.reactome.id",
        "pathway.reactome.names",
        "pathway.reactome.count",
        "pathway.reactome.records",
    }
)


def _pw(st_id, name=None, in_disease=False):
    return {"stId": st_id, "displayName": name or st_id, "isInDisease": in_disease}


def _backend(rows=None, *, status=200, calls=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        if status != 200:
            return httpx.Response(status, content=b"{}")
        if request.url.path.endswith("/pathways"):
            return httpx.Response(200, content=json.dumps(rows if rows is not None else []))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(
        base_url="https://r/ContentService", transport=httpx.MockTransport(handler)
    )
    return ReactomeApiBackend(client=client)


async def _one(backend, accession):
    records = await backend.fetch(
        CAP,
        [{"protein.uniprot.accession": accession}],
        requested_outputs=ALL,
        groups_to_compute=frozenset(),
    )
    assert len(records) == 1
    return records[0]


async def test_dedups_and_orders_by_st_id():
    rows = [_pw("R-HSA-200", "Beta"), _pw("R-HSA-100", "Alpha"), _pw("R-HSA-200", "Beta")]
    v = (await _one(_backend(rows), "P04637")).values
    assert v["pathway.reactome.count"] == 2  # duplicate collapsed
    assert [r["st_id"] for r in v["pathway.reactome.records"]] == ["R-HSA-100", "R-HSA-200"]
    assert v["pathway.reactome.names"] == ["Alpha", "Beta"]
    # the fan dimension: every distinct stId, deduped and ordered
    assert v["pathway.reactome.id"] == ["R-HSA-100", "R-HSA-200"]


async def test_every_pathway_is_listed():
    rows = [_pw(f"R-HSA-{i:03d}") for i in range(40)]
    v = (await _one(_backend(rows), "P04637")).values
    # No display cap in the weaver: names, records and ids are all 40 pathways.
    assert len(v["pathway.reactome.names"]) == len(v["pathway.reactome.records"]) == 40
    assert v["pathway.reactome.id"] == [f"R-HSA-{i:03d}" for i in range(40)]
    assert v["pathway.reactome.count"] == 40


async def test_in_disease_flag_carried():
    v = (await _one(_backend([_pw("R-HSA-1", "X", in_disease=True)]), "P04637")).values
    assert v["pathway.reactome.records"][0]["in_disease"] is True


# --- describe_pathway (one id -> detail) --------------------------------------

DESCRIBE = "describe_pathway"
_DETAIL = {
    "stId": "R-HSA-69541",
    "displayName": "Stabilization of p53",
    "schemaClass": "Pathway",
    "speciesName": "Homo sapiens",
    "isInDisease": False,
    "releaseDate": "2004-07-06",
}


def _detail_backend(obj=None, *, status=200, calls=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        if status != 200:
            return httpx.Response(status, content=b"{}")
        if "/data/query/ids" in request.url.path:
            return httpx.Response(200, content=json.dumps([obj] if obj else []))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(
        base_url="https://r/ContentService", transport=httpx.MockTransport(handler)
    )
    return ReactomeApiBackend(client=client)


async def _describe(backend, pid):
    records = await backend.fetch(
        DESCRIBE,
        [{"pathway.reactome.id": pid}],
        requested_outputs=frozenset(
            {
                "pathway.reactome.display_name",
                "pathway.reactome.species",
                "pathway.reactome.in_disease",
                "pathway.reactome.detail",
            }
        ),
        groups_to_compute=frozenset(),
    )
    assert len(records) == 1
    return records[0]


async def test_describe_pathway_maps_detail():
    rec = await _describe(_detail_backend(_DETAIL), "R-HSA-69541")
    assert rec.found is True
    v = rec.values
    assert v["pathway.reactome.display_name"] == "Stabilization of p53"
    assert v["pathway.reactome.species"] == "Homo sapiens"
    assert v["pathway.reactome.in_disease"] is False
    assert v["pathway.reactome.detail"]["release_date"] == "2004-07-06"
    assert v["pathway.reactome.detail"]["schema_class"] == "Pathway"


async def test_describe_pathway_blank_and_404_are_misses():
    assert (await _describe(_detail_backend(_DETAIL), "  ")).found is False
    rec = await _describe(_detail_backend(status=404), "R-HSA-000")
    assert rec.found is False and rec.error is None


async def test_describe_pathway_server_error_is_per_entity_error():
    rec = await _describe(_detail_backend(status=500), "R-HSA-69541")
    assert rec.found is False and rec.error is not None and "Reactome" in rec.error


async def test_describe_pathway_batches_many_into_one_request():
    """N pathway ids -> a single POST /data/query/ids request, not one GET per id."""
    others = [
        {"stId": "R-HSA-69541", "displayName": "Stabilization of p53"},
        {"stId": "R-HSA-69560", "displayName": "Transcriptional activation of p53"},
    ]
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        ids = (request.content.decode() if request.content else "").split(",")
        found = [o for o in others if o["stId"] in ids]
        return httpx.Response(200, content=json.dumps(found))

    client = httpx.AsyncClient(
        base_url="https://r/ContentService", transport=httpx.MockTransport(handler)
    )
    backend = ReactomeApiBackend(client=client)
    records = await backend.fetch(
        DESCRIBE,
        [{"pathway.reactome.id": p} for p in ("R-HSA-69541", "R-HSA-69560", "R-HSA-000")],
        requested_outputs=frozenset({"pathway.reactome.display_name"}),
        groups_to_compute=frozenset(),
    )
    assert [r.found for r in records] == [True, True, False]
    assert records[1].values["pathway.reactome.display_name"] == "Transcriptional activation of p53"
    assert len(calls) == 1  # one bulk request for all three ids


async def test_400_and_404_are_misses():
    for status in (400, 404):
        record = await _one(_backend(status=status), "bad")
        assert record.found is False and record.error is None


async def test_empty_list_is_a_miss():
    record = await _one(_backend([]), "P99999")
    assert record.found is False and record.error is None


async def test_blank_accession_makes_no_call():
    calls: list[str] = []
    record = await _one(_backend(calls=calls), "   ")
    assert record.found is False and record.error is None and calls == []


async def test_server_error_becomes_per_entity_error():
    record = await _one(_backend(status=500), "P04637")
    assert record.found is False and record.error is not None and "Reactome" in record.error


def test_fingerprint_is_stable_and_real():
    fp = ReactomeApiBackend().fingerprint()
    assert fp and fp.lower() not in ("", "unknown") and "TODO" not in fp


async def test_lookup_batch_is_bounded_concurrent_and_keeps_query_order():
    import asyncio

    accessions = [f"P{i:05d}" for i in range(6)]
    active = peak = calls = 0

    async def handler(request):
        nonlocal active, peak, calls
        accession = request.url.path.split("/")[-2]
        active += 1
        peak = max(peak, active)
        calls += 1
        try:
            await asyncio.sleep(0.02 if accession == accessions[0] else 0.001)
            if accession == accessions[3]:
                return httpx.Response(503, json={})
            return httpx.Response(200, json=[_pw("R-HSA-" + accession)])
        finally:
            active -= 1

    backend = ReactomeApiBackend(
        client=httpx.AsyncClient(
            base_url="https://fixture",
            transport=httpx.MockTransport(handler),
        ),
        max_concurrency=2,
    )
    queries = [{"protein.uniprot.accession": accession} for accession in accessions]
    records = await backend.fetch(
        CAP,
        queries,
        requested_outputs=ALL,
        groups_to_compute=frozenset(),
    )
    # the 503 is retried (3 more attempts, #550) before its row becomes an error
    assert peak == 2 and active == 0 and calls == len(queries) + 3
    assert [record.query for record in records] == queries
    for accession, record in zip(accessions, records):
        if accession == accessions[3]:
            assert record.error and not record.found
        else:
            assert record.found and record.values["pathway.reactome.id"] == ["R-HSA-" + accession]


async def test_unnamed_pathway_still_listed_so_count_matches_names():
    rows = [_pw("R-HSA-100", "Alpha"), {**_pw("R-HSA-200", "Beta"), "displayName": None}]
    v = (await _one(_backend(rows), "P04637")).values
    # every pathway is in names (an unnamed one by its stable id), so count == len(names)
    assert v["pathway.reactome.names"] == ["Alpha", "R-HSA-200"]
    assert v["pathway.reactome.count"] == len(v["pathway.reactome.names"]) == 2
