"""describe_missense (#467): AlphaMissense pathogenicity per residue, from AlphaFold DB's
annotations call (one accession per call). Shape as seen live on 2026-12-26."""

from __future__ import annotations

import json

import httpx
from alphafold_weaver.backends.api import AlphafoldApiBackend

CAP = "describe_missense"
OUT = frozenset({"protein.alphamissense.residues", "protein.alphamissense.detail"})
ANSWER = {
    "accession": "P04637",
    "id": "AF-P04637-F1",
    "sequence": "MEE",
    "annotation": [
        {
            "type": "MUTAGEN",
            "description": "AM score",
            "source_name": "AFDB",
            "source_url": "https://alphafold.ebi.ac.uk/files/AF-P04637-F1-aa-substitutions.csv",
            "evidence": "COMPUTATIONAL/PREDICTED",
            "residues": [1, 2, 3],
            "regions": [
                {"start": 1, "end": 1, "annotation_value": "0.4911", "unit": None},
                {"start": 2, "end": 2, "annotation_value": "0.2725", "unit": None},
                {"start": 3, "end": 3, "annotation_value": "0.1885", "unit": None},
            ],
        }
    ],
}


def _backend(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, request.url.params.get("type")))
        if request.url.path == "/api/annotations/P04637.json":
            return httpx.Response(200, content=json.dumps(ANSWER))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(base_url="https://af", transport=httpx.MockTransport(handler))
    return AlphafoldApiBackend(client=client)


async def _fetch(accessions):
    calls: list = []
    records = await _backend(calls).fetch(
        CAP,
        [{"protein.uniprot.accession": a} for a in accessions],
        requested_outputs=OUT,
        groups_to_compute=frozenset(),
    )
    return records, calls


async def test_a_score_per_residue_with_its_amino_acid():
    (record,), calls = await _fetch(["P04637"])
    assert calls == [("/api/annotations/P04637.json", "MUTAGEN")]
    assert record.values["protein.alphamissense.residues"] == [
        {"position": 1, "residue": "M", "mean_score": 0.4911},
        {"position": 2, "residue": "E", "mean_score": 0.2725},
        {"position": 3, "residue": "E", "mean_score": 0.1885},
    ]
    detail = record.values["protein.alphamissense.detail"]
    assert detail["model"] == "AF-P04637-F1"
    assert detail["substitutions_url"].endswith("AF-P04637-F1-aa-substitutions.csv")


async def test_a_protein_without_scores_is_a_miss():
    (record,), _ = await _fetch(["Q9XXX9"])
    assert record.found is False and record.error is None


async def test_one_call_per_distinct_accession():
    records, calls = await _fetch(["P04637", "P04637", "Q9XXX9"])
    assert [r.found for r in records] == [True, True, False]
    assert len(calls) == 2
