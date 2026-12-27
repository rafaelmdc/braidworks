"""list_protein_reactions (#469): every reaction a protein takes part in, each drillable
through describe_reaction. Reactome answers one accession per call; shapes as seen live
on 2026-12-27."""

from __future__ import annotations

import json

import httpx
from reactome_weaver.backends.api import ReactomeApiBackend

CAP = "list_protein_reactions"
OUT = frozenset({"reaction.reactome.id", "reaction.reactome.records"})
ROWS = [
    {"dbId": 6804754, "displayName": "TP53 binds the PIDD1 promoter", "stId": "R-HSA-6804754",
     "isInDisease": False, "isInferred": False, "speciesName": "Homo sapiens",
     "className": "Reaction", "schemaClass": "Reaction"},
    {"dbId": 139913, "displayName": "TP53 stimulates BBC3 (PUMA) expression",
     "stId": "R-HSA-139913", "isInDisease": False, "isInferred": False,
     "speciesName": "Homo sapiens", "className": "Reaction", "schemaClass": "BlackBoxEvent"},
]  # fmt: skip


def _backend(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/data/mapping/UniProt/P04637/reactions"):
            return httpx.Response(200, content=json.dumps(ROWS))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(
        base_url="https://r/ContentService", transport=httpx.MockTransport(handler)
    )
    return ReactomeApiBackend(client=client)


async def _fetch(accessions):
    calls: list[str] = []
    records = await _backend(calls).fetch(
        CAP, [{"protein.uniprot.accession": a} for a in accessions],
        requested_outputs=OUT, groups_to_compute=frozenset(),
    )  # fmt: skip
    return records, calls


async def test_every_reaction_of_a_protein_sorted_and_drillable():
    (record,), calls = await _fetch(["P04637"])
    assert calls == ["/ContentService/data/mapping/UniProt/P04637/reactions"]
    assert record.values["reaction.reactome.id"] == ["R-HSA-139913", "R-HSA-6804754"]
    first = record.values["reaction.reactome.records"][0]
    assert first == {
        "st_id": "R-HSA-139913",
        "name": "TP53 stimulates BBC3 (PUMA) expression",
        "class": "BlackBoxEvent",
        "species": "Homo sapiens",
        "in_disease": False,
        "is_inferred": False,
    }


async def test_an_unmapped_accession_is_a_miss():
    (record,), _ = await _fetch(["Q9XXX9"])
    assert record.found is False and record.error is None


async def test_one_call_per_distinct_accession():
    records, calls = await _fetch(["P04637", "P04637", "Q9XXX9"])
    assert [r.found for r in records] == [True, True, False]
    assert len(calls) == 2
