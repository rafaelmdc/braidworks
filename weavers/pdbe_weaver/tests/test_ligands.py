"""list_ligands (#466): every small molecule seen bound to a protein in PDB structures.
PDBe answers one accession per call; shapes as seen live on 2026-12-26."""

from __future__ import annotations

import json

import httpx
from pdbe_weaver.backends.api import PdbeApiBackend

CAP = "list_ligands"
OUT = frozenset({"protein.ligand.ids", "protein.ligand.records"})
ANSWER = {
    "P00918": [
        {"ZN": {"name": "ZINC ION", "pdbs": ["1ca2", "3ks3"], "acts_as": ["cofactor"],
                "scaffold_id": None, "fragments": [], "directly_interacts": True}},
        {"6M9": {"name": "2,1-benzoxaborol-1(3H)-ol", "pdbs": ["5jqt"], "acts_as": [],
                 "scaffold_id": "B1OCc2ccccc21", "fragments": ["c1ccccc1"],
                 "directly_interacts": True}},
    ]
}  # fmt: skip


def _backend(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        acc = request.url.path.rsplit("/", 1)[1]
        if request.url.path.startswith("/api/uniprot/ligands/") and acc in ANSWER:
            return httpx.Response(200, content=json.dumps({acc: ANSWER[acc]}))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(base_url="https://p/api", transport=httpx.MockTransport(handler))
    return PdbeApiBackend(client=client)


async def _fetch(accessions):
    calls: list[str] = []
    records = await _backend(calls).fetch(
        CAP,
        [{"protein.uniprot.accession": a} for a in accessions],
        requested_outputs=OUT,
        groups_to_compute=frozenset(),
    )
    return records, calls


async def test_every_ligand_of_a_protein_sorted_by_id():
    (record,), calls = await _fetch(["P00918"])
    assert calls == ["/api/uniprot/ligands/P00918"]
    assert record.values["protein.ligand.ids"] == ["6M9", "ZN"]
    zinc = record.values["protein.ligand.records"][1]
    assert zinc == {
        "id": "ZN",
        "name": "ZINC ION",
        "pdb_ids": ["1ca2", "3ks3"],
        "acts_as": ["cofactor"],
        "directly_interacts": True,
    }


async def test_a_protein_with_no_ligands_is_a_miss():
    (record,), _ = await _fetch(["Q9XXX9"])
    assert record.found is False and record.error is None


async def test_one_call_per_distinct_accession():
    records, calls = await _fetch(["P00918", "P00918", "Q9XXX9"])
    assert [r.found for r in records] == [True, True, False]
    assert sorted(calls) == ["/api/uniprot/ligands/P00918", "/api/uniprot/ligands/Q9XXX9"]
