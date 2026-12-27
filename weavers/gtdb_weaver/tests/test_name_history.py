"""describe_gtdb_name_history (#471): GTDB names like this taxon that earlier releases
used and the current one no longer does — splits (``_A``, ``_B``) and renamings — with the
first and last release each was seen in. Shapes as seen live on 2026-12-27."""

from __future__ import annotations

import json

import httpx
from gtdb_weaver.backends.api import GtdbApiBackend

CAP = "describe_gtdb_name_history"
OUT = frozenset({"gtdb.taxon.releases"})
ANSWERS = {
    "p__Firmicutes": [
        {"taxon": "p__Firmicutes_A", "firstSeen": "R83", "lastSeen": "R207"},
        {"taxon": "p__Firmicutes", "firstSeen": "R80", "lastSeen": "R207"},
    ],
    "g__Faecalibacterium": [],
}


def _backend(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.raw_path.decode())
        name = request.url.path.split("/taxon/")[1].rsplit("/", 1)[0]
        return httpx.Response(200, content=json.dumps(ANSWERS.get(name, [])))

    client = httpx.AsyncClient(base_url="https://g", transport=httpx.MockTransport(handler))
    return GtdbApiBackend(client=client)


async def _fetch(taxa):
    calls: list[str] = []
    records = await _backend(calls).fetch(
        CAP, [{"gtdb.taxon.id": t} for t in taxa], requested_outputs=OUT,
        groups_to_compute=frozenset(),
    )  # fmt: skip
    return records, calls


async def test_earlier_names_in_release_order():
    (record,), calls = await _fetch(["p__Firmicutes"])
    assert calls == ["/taxon/p__Firmicutes/previous-releases"]
    assert record.values["gtdb.taxon.releases"] == [
        {"taxon": "p__Firmicutes", "first_seen": "R80", "last_seen": "R207"},
        {"taxon": "p__Firmicutes_A", "first_seen": "R83", "last_seen": "R207"},
    ]


async def test_a_taxon_with_no_earlier_names_is_a_miss():
    (record,), _ = await _fetch(["g__Faecalibacterium"])
    assert record.found is False and record.error is None


async def test_a_name_with_a_space_is_sent_encoded_once_per_distinct_taxon():
    records, calls = await _fetch(["s__Escherichia coli", "s__Escherichia coli"])
    assert calls == ["/taxon/s__Escherichia%20coli/previous-releases"]
    assert [r.found for r in records] == [False, False]
