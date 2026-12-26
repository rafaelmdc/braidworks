"""An accession's status (#465): UniProt's search returns inactive entries (merged,
demerged, deleted) with their replacements. They must say so, not pass for an
unreviewed protein with no name. Shapes as seen live on 2026-12-26."""

from __future__ import annotations

import httpx
from uniprot_weaver.backends.api import UniprotApiBackend

ACC = "protein.uniprot.accession"
STATUS = "protein.uniprot.status"
REPLACED_BY = "protein.uniprot.replaced_by"
ENTRIES = {
    "P04637": {
        "primaryAccession": "P04637",
        "entryType": "UniProtKB reviewed (Swiss-Prot)",
        "organism": {"taxonId": 9606, "scientificName": "Homo sapiens"},
    },
    "Q8NHW0": {
        "entryType": "Inactive",
        "primaryAccession": "Q8NHW0",
        "uniProtkbId": "Q8NHW0_HUMAN",
        "annotationScore": 0.0,
        "inactiveReason": {"inactiveReasonType": "MERGED", "mergeDemergeTo": ["Q8WZ73"]},
    },
    "P00001": {
        "entryType": "Inactive",
        "primaryAccession": "P00001",
        "inactiveReason": {
            "inactiveReasonType": "DEMERGED",
            "mergeDemergeTo": ["P99998", "P99999"],
        },
    },
    "A0A0B4J2F0": {
        "entryType": "Inactive",
        "primaryAccession": "A0A0B4J2F0",
        "inactiveReason": {"inactiveReasonType": "DELETED"},
    },
}


async def _describe(accessions, outputs=frozenset({ACC})):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        query = request.url.params["query"]
        hits = [e for a, e in ENTRIES.items() if f"accession:{a}" in query]
        return httpx.Response(200, json={"results": hits})

    async with httpx.AsyncClient(
        base_url="https://u", transport=httpx.MockTransport(handler)
    ) as client:
        records = await UniprotApiBackend(client=client).fetch(
            "describe_protein",
            [{ACC: a} for a in accessions],
            requested_outputs=outputs,
            groups_to_compute=frozenset(),
        )
    return records, calls


async def test_an_active_entry_says_it_is_active():
    (record,), _ = await _describe(["P04637"])
    assert record.values[STATUS] == "active"
    assert REPLACED_BY not in record.values


async def test_inactive_entries_give_their_status_and_replacements_in_one_request():
    records, calls = await _describe(["Q8NHW0", "P00001", "A0A0B4J2F0"])
    assert len(calls) == 1
    merged, demerged, deleted = records
    assert merged.found and merged.values[STATUS] == "merged"
    assert merged.values[REPLACED_BY] == ["Q8WZ73"]
    assert demerged.values[STATUS] == "demerged"
    assert demerged.values[REPLACED_BY] == ["P99998", "P99999"]
    assert deleted.values[STATUS] == "deleted" and deleted.values[REPLACED_BY] == []
    assert merged.warnings == ("UniProt: Q8NHW0 is no longer an entry: merged into Q8WZ73",)
    assert deleted.warnings == ("UniProt: A0A0B4J2F0 is no longer an entry: deleted",)


async def test_an_inactive_entry_is_not_labelled_unreviewed():
    (record,), _ = await _describe(["Q8NHW0"], outputs=frozenset({ACC, "protein.reviewed"}))
    assert "protein.reviewed" not in record.values
    assert record.values[ACC] == "Q8NHW0"


async def test_an_inactive_entry_asked_for_its_sequence_gives_none_not_an_error():
    (record,), _ = await _describe(["Q8NHW0"], outputs=frozenset({"protein.sequence"}))
    assert record.error is None and "protein.sequence" not in record.values
    assert record.values[STATUS] == "merged"
