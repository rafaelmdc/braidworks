"""Live end-to-end test against the real BacDive v2 API.

Opt-in: set ``BRAIDWORKS_RUN_LIVE=1`` to enable (it makes real network calls to
api.bacdive.dsmz.de — no key required). It resolves a few well-characterized
species through the weaver and asserts the type strain's core traits, confirming
the JSON paths the offline tests assume still match the live record schema. Run
this after any change that touches the api backend's parsing.
"""

from __future__ import annotations

import os

import pytest
from bacdive_weaver import build_bacdive_weaver
from braidworks.core import Strand, StrandSet, WeaveStatus, skip_if_transient

RUN_LIVE = os.environ.get("BRAIDWORKS_RUN_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
pytestmark = pytest.mark.skipif(
    not RUN_LIVE,
    reason="live BacDive E2E disabled; set BRAIDWORKS_RUN_LIVE=1 (real network calls)",
)


async def _resolve(weaver, name: str):
    ss = StrandSet.from_strands("e1", [Strand("organism.scientific_name", name)])
    results = await weaver.execute_batch(
        "describe_traits",
        [ss],
        requested_outputs=frozenset({"microbe.trait.gram_stain", "microbe.trait.cell_shape"}),
        backend="api",
    )
    return results[0]


async def test_live_ecoli_type_strain_traits():
    weaver = build_bacdive_weaver(max_strains_scanned=2000)
    result = await _resolve(weaver, "Escherichia coli")
    skip_if_transient(result)  # a BacDive timeout/throttle is green-lightable, not a regression
    assert result.status is WeaveStatus.OK
    values = {s.type_id: s.value for s in result.strands}
    assert values.get("microbe.trait.gram_stain") == "negative"
    assert "rod" in values.get("microbe.trait.cell_shape", "").lower()


async def test_live_unknown_name_is_no_match():
    weaver = build_bacdive_weaver()
    result = await _resolve(weaver, "Notarealus fakenamei")
    skip_if_transient(result)
    assert result.status is WeaveStatus.NO_MATCH


async def test_live_list_and_exact_strain_do_not_confuse_species_scope():
    async with build_bacdive_weaver() as weaver:
        listing = (
            await weaver.execute_batch(
                "list_strains",
                [
                    StrandSet.from_strands(
                        "name", [Strand("organism.scientific_name", "Myroides odoratus")]
                    )
                ],
                requested_outputs=frozenset({"microbe.bacdive.strain_id"}),
                backend="api",
            )
        )[0]
        skip_if_transient(listing)
        assert listing.status is WeaveStatus.OK
        ids = {s.type_id: s.value for s in listing.strands}["microbe.bacdive.strain_id"]
        assert 5621 in ids
        results = await weaver.execute_batch(
            "describe_strain",
            [
                StrandSet.from_strands(str(i), [Strand("microbe.bacdive.strain_id", i)])
                for i in [5621, 999999999]
            ],
            requested_outputs=frozenset({"microbe.bacdive.strain", "microbe.trait.records"}),
            backend="api",
        )
        skip_if_transient(results[0])
        assert results[0].status is WeaveStatus.OK and results[1].status is WeaveStatus.NO_MATCH
        detail = {s.type_id: s.value for s in results[0].strands}["microbe.bacdive.strain"]
        assert detail["strain_id"] == 5621
        assert detail["culture_collection_references"] and detail["sequence_references"]


async def test_live_collection_and_genome_mapping_are_many_to_many():
    from bacdive_weaver.backends.api import BacdiveApiBackend

    backend = BacdiveApiBackend()
    try:
        records = await backend.fetch(
            "map_to_strain",
            [{"culture.collection.id": "DSM 2801"}, {"genome.accession": "GCA_000243275"}],
            requested_outputs=frozenset(),
            groups_to_compute=frozenset({"strains"}),
        )
        assert all(5621 in record.values["microbe.bacdive.strain_id"] for record in records)
        reverse = (
            await backend.fetch(
                "map_from_strain",
                [{"microbe.bacdive.strain_id": 5621}],
                requested_outputs=frozenset(),
                groups_to_compute=frozenset({"identifiers"}),
            )
        )[0]
        assert "DSM 2801" in reverse.values["culture.collection.id"]
        assert "GCA_000243275" in reverse.values["genome.accession"]
    finally:
        await backend.aclose()


async def test_live_16s_accession_and_strain_ecology():
    """#472: a 16S accession finds its strain; the strain says where it was isolated."""
    weaver = build_bacdive_weaver()
    (mapped,) = await weaver.execute_batch(
        "map_to_strain",
        [StrandSet.from_strands("e", [Strand("nucleotide.insdc.accession", "AB681963")])],
        requested_outputs=frozenset({"microbe.bacdive.strain_id"}),
        backend="api",
    )
    skip_if_transient(mapped)
    assert list({s.type_id: s.value for s in mapped.strands}["microbe.bacdive.strain_id"]) == [
        17297
    ]

    (strain,) = await weaver.execute_batch(
        "describe_strain",
        [StrandSet.from_strands("s", [Strand("microbe.bacdive.strain_id", 17297)])],
        requested_outputs=frozenset({"microbe.bacdive.isolation_categories"}),
        backend="api",
    )
    skip_if_transient(strain)
    paths = list(
        {s.type_id: s.value for s in strain.strands}["microbe.bacdive.isolation_categories"]
    )
    assert ["Host Body-Site", "Gastrointestinal tract", "Stomach"] in paths


async def test_live_input_kinds():
    """#536: a strain by collection number, a subspecies, a genus and a renamed species."""
    weaver = build_bacdive_weaver(max_strains_scanned=2000)
    names = [
        "Bacteroides fragilis NCTC 9343",
        "Lactobacillus delbrueckii subsp. bulgaricus",
        "Escherichia",
        "Ruminococcus torques",
    ]
    out = await weaver.execute_batch(
        "describe_traits",
        [StrandSet.from_strands(str(i), [Strand("organism.scientific_name", n)])
         for i, n in enumerate(names)],
        requested_outputs=frozenset({"microbe.trait.records"}),
        backend="api",
    )  # fmt: skip
    for result in out:
        skip_if_transient(result)
    strain, subspecies, genus, renamed = out
    assert strain.status is WeaveStatus.OK
    assert subspecies.status is WeaveStatus.OK
    assert genus.status is WeaveStatus.NO_MATCH and not genus.errors
    assert any("genus" in w for w in genus.warnings)
    assert renamed.status is WeaveStatus.OK
    assert any("Mediterraneibacter torques" in w for w in renamed.warnings)
