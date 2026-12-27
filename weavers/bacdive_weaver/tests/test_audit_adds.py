"""BacDive adds from the capability audit (#472): strains for a 16S rRNA accession, and a
strain's isolation source categories and antibiotic resistance. Shapes as seen live on
2026-12-27."""

from copy import deepcopy

import httpx
from bacdive_weaver.backends.api import BacdiveApiBackend
from bacdive_weaver.fixture import _TYPE_STRAIN


async def _fetch(capability, queries, groups, answer):
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=answer(request))

    async with httpx.AsyncClient(
        base_url="https://test/v2", transport=httpx.MockTransport(handle)
    ) as client:
        records = await BacdiveApiBackend(client=client).fetch(
            capability, queries, requested_outputs=frozenset(), groups_to_compute=groups
        )
    return records, calls


async def test_strains_for_a_16s_accession():
    def answer(request):
        hit = request.url.path.endswith("/sequence_16s/AB681963")
        return {
            "count": int(hit),
            "next": None,
            "previous": None,
            "results": [17297] if hit else [],
        }

    records, calls = await _fetch(
        "map_to_strain",
        [{"nucleotide.insdc.accession": "AB681963"}, {"nucleotide.insdc.accession": "X00000"}],
        frozenset({"strains"}),
        answer,
    )
    assert records[0].values["microbe.bacdive.strain_id"] == [17297]
    assert records[0].values["microbe.bacdive.strain_coverage"]["source_endpoint"] == "sequence_16s"
    assert records[1].found is False
    assert sorted(calls) == ["/v2/sequence_16s/AB681963", "/v2/sequence_16s/X00000"]


async def test_a_strain_gives_its_isolation_categories_and_antibiotic_resistance():
    record = deepcopy(_TYPE_STRAIN)
    record["Isolation, sampling and environmental information"] = {
        "isolation": [{"@ref": 6420, "sample type": "gut of abalone"}],
        "isolation source categories": [
            {"Cat1": "#Host", "Cat2": "#Invertebrates (Other)", "Cat3": "#Mollusca"},
            {"Cat1": "#Host Body-Site", "Cat2": "#Gastrointestinal tract"},
        ],
    }
    record["Physiology and metabolism"] = {
        "antibiotic resistance": [
            {"@ref": 116372, "metabolite": "vancomycin", "is sensitive": "no",
             "is resistant": "yes"},
            {"@ref": 116372, "metabolite": "ampicillin", "is sensitive": "yes",
             "is resistant": "no", "resistance conc.": "10 µg"},
        ]
    }  # fmt: skip
    (strain,), _ = await _fetch(
        "describe_strain",
        [{"microbe.bacdive.strain_id": 2}],
        frozenset({"ecology"}),
        lambda request: {"results": {"2": record}},
    )
    assert strain.values["microbe.bacdive.isolation_categories"] == [
        ["Host", "Invertebrates (Other)", "Mollusca"],
        ["Host Body-Site", "Gastrointestinal tract"],
    ]
    assert strain.values["microbe.bacdive.antibiotic_resistance"] == [
        {"substance": "ampicillin", "resistant": False, "sensitive": True,
         "concentration": "10 µg", "reference": 116372},
        {"substance": "vancomycin", "resistant": True, "sensitive": False,
         "concentration": None, "reference": 116372},
    ]  # fmt: skip


async def test_a_single_resistance_object_and_missing_sections_are_read():
    record = deepcopy(_TYPE_STRAIN)
    record.pop("Isolation, sampling and environmental information", None)
    record["Physiology and metabolism"] = {
        "antibiotic resistance": {"@ref": 1, "metabolite": "0129", "is sensitive": "no",
                                  "is resistant": "yes"}
    }  # fmt: skip
    (strain,), _ = await _fetch(
        "describe_strain",
        [{"microbe.bacdive.strain_id": 2}],
        frozenset({"ecology"}),
        lambda request: {"results": {"2": record}},
    )
    assert strain.values["microbe.bacdive.isolation_categories"] == []
    assert [r["substance"] for r in strain.values["microbe.bacdive.antibiotic_resistance"]] == [
        "0129"
    ]


async def test_categories_past_nine_keep_their_order_and_versions_are_dropped():
    record = deepcopy(_TYPE_STRAIN)
    record["Isolation, sampling and environmental information"] = {
        "isolation source categories": [{f"Cat{i}": f"#L{i}" for i in (1, 2, 10)}]
    }
    (strain,), _ = await _fetch(
        "describe_strain", [{"microbe.bacdive.strain_id": 2}], frozenset({"ecology"}),
        lambda request: {"results": {"2": record}},
    )  # fmt: skip
    assert strain.values["microbe.bacdive.isolation_categories"] == [["L1", "L2", "L10"]]
    _, calls = await _fetch(
        "map_to_strain", [{"nucleotide.insdc.accession": "AB681963.1"}], frozenset({"strains"}),
        lambda request: {"count": 0, "next": None, "results": []},
    )  # fmt: skip
    assert calls == ["/v2/sequence_16s/AB681963"]
