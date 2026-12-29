"""#536: describe_traits answers the input kinds the oxygen-tolerance case study sent
(genus, subspecies, strain, renamed species) instead of failing. Record shapes as seen
live on 2026-12-29."""

from __future__ import annotations

from copy import deepcopy

import httpx
from bacdive_weaver.backends.api import BacdiveApiBackend
from bacdive_weaver.fixture import _TYPE_STRAIN


def _record(species, *, type_strain="yes", synonyms=None, collection=None):
    record = deepcopy(_TYPE_STRAIN)
    genus = species.split()[0]
    taxonomy = {"genus": genus, "species": species, "type strain": type_strain}
    if synonyms is not None:
        taxonomy["LPSN"] = {"genus": genus, "species": species,
                            "synonyms": {"synonym": synonyms}}  # fmt: skip
    record["Name and taxonomic classification"] = taxonomy
    if collection:
        record["Literature"] = {"culture collection no.": collection}
    return record


RECORDS = {
    # Mediterraneibacter torques, listed under its LPSN synonym Ruminococcus torques
    163987: _record("Mediterraneibacter torques", synonyms="Ruminococcus torques"),
    # a subspecies' type strain
    6448: _record("Lactobacillus delbrueckii subsp. bulgaricus"),
    # a strain found by its culture-collection number
    7000: _record("Bacteroides fragilis", type_strain="no", collection="NCTC 9343, ATCC 25285"),
    # a listing whose record names an unrelated species with no synonym link
    9000: _record("Something else"),
}
LISTINGS = {
    "/v2/taxon/Ruminococcus/torques": [163987],
    "/v2/taxon/Lactobacillus/delbrueckii/bulgaricus": [6448],
    "/v2/culturecollectionno/NCTC%209343": [7000],
    "/v2/taxon/Odd/one": [9000],
}


def _handler(calls):
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode().split("?")[0]
        calls.append(path)
        if path.startswith("/v2/fetch/"):
            ids = [int(i) for i in path.removeprefix("/v2/fetch/").split(";")]
            return httpx.Response(200, json={"results": {str(i): RECORDS[i] for i in ids}})
        ids = LISTINGS.get(path, [])
        return httpx.Response(200, json={"count": len(ids), "next": None, "results": ids})

    return handle


async def _traits(names):
    calls: list[str] = []
    async with httpx.AsyncClient(
        base_url="https://test/v2", transport=httpx.MockTransport(_handler(calls))
    ) as client:
        records = await BacdiveApiBackend(client=client).fetch(
            "describe_traits", [{"organism.scientific_name": n} for n in names],
            requested_outputs=frozenset({"microbe.trait.records"}),
            groups_to_compute=frozenset(),
        )  # fmt: skip
    return records, calls


async def test_a_renamed_species_is_answered_through_its_synonym_and_says_so():
    (record,), _ = await _traits(["Ruminococcus torques"])
    assert record.found and record.error is None
    assert record.values["microbe.trait.records"]["strain_id"] == 163987
    assert any("Mediterraneibacter torques" in w for w in record.warnings)


async def test_a_bracketed_genus_is_read_as_the_plain_name():
    (record,), _ = await _traits(["[Ruminococcus] torques"])
    assert record.found and record.values["microbe.trait.records"]["strain_id"] == 163987


async def test_a_subspecies_gets_its_own_type_strain():
    (record,), calls = await _traits(["Lactobacillus delbrueckii subsp. bulgaricus"])
    assert record.found and record.values["microbe.trait.records"]["strain_id"] == 6448
    assert "/v2/taxon/Lactobacillus/delbrueckii/bulgaricus" in calls


async def test_a_culture_collection_number_finds_that_strain():
    (record,), _ = await _traits(["Bacteroides fragilis NCTC 9343"])
    assert record.found and record.values["microbe.trait.records"]["strain_id"] == 7000
    assert record.values["microbe.trait.records"]["scope"] == "culture_collection_strain"


async def test_inputs_bacdive_cannot_answer_say_why_and_are_not_errors():
    names = [
        "Escherichia",  # genus
        "Lachnospiraceae",  # family
        "Lachnospiraceae incertae sedis",
        "Candidatus Stoquefichus massiliensis",
        "Enterococcus sp.",
        "Chloracidobacterium thermophilum B",  # a strain designation, not a number
        "Enterococcus sp. NBRC 107345",  # a collection number BacDive does not hold
    ]
    records, calls = await _traits(names)
    for name, record in zip(names, records, strict=True):
        assert record.error is None and not record.found, name
        assert record.warnings, name
    reasons = [r.warnings[0] for r in records]
    assert "genus" in reasons[0] and "species" in reasons[0]
    assert "Candidatus" in reasons[3]
    assert "NBRC 107345" in reasons[6]
    # nothing about a genus or a placeholder is asked of BacDive
    assert not any("Lachnospiraceae" in c or c == "/v2/taxon/Escherichia" for c in calls)


async def test_a_genuine_mismatch_is_still_refused():
    (record,), _ = await _traits(["Odd one"])
    assert record.error and "conflicts" in record.error
