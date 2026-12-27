"""Live end-to-end test for reactome_weaver against the real api API.

Opt-in: set ``BRAIDWORKS_RUN_LIVE=1`` to enable (makes real network calls). Run it
after changes that touch the api backend's request/parse code, to confirm the live
schema still matches what the offline tests assume. Replace the TODO input/asserts
with a known-truth example from the real source.
"""

from __future__ import annotations

import os

import pytest
from braidworks.core import Strand, StrandSet, WeaveStatus, skip_if_transient
from reactome_weaver import build_reactome_weaver

RUN_LIVE = os.environ.get("BRAIDWORKS_RUN_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
pytestmark = pytest.mark.skipif(
    not RUN_LIVE, reason="live E2E disabled; set BRAIDWORKS_RUN_LIVE=1 (real network calls)"
)


async def _pathways(weaver, accession):
    ss = StrandSet.from_strands("e1", [Strand("protein.uniprot.accession", accession)])
    return (
        await weaver.execute_batch(
            "list_pathways",
            [ss],
            requested_outputs=frozenset(
                {
                    "pathway.reactome.id",
                    "pathway.reactome.names",
                    "pathway.reactome.count",
                    "pathway.reactome.records",
                }
            ),
            backend="api",
        )
    )[0]


async def test_live_tp53_pathways():
    """Drift detector: P04637 (human TP53) participates in many Reactome pathways.

    Structural truth: every distinct pathway comes back (no display cap), count equals
    the records and the names, the list knows it is complete, every
    record carries an R- stable id, and they're ordered by stable id (deterministic).
    """
    weaver = build_reactome_weaver()
    result = await _pathways(weaver, "P04637")
    skip_if_transient(result)
    assert result.status is WeaveStatus.OK
    produced = {s.type_id: s.value for s in result.strands}
    strands = {s.type_id: s for s in result.strands}
    records = produced["pathway.reactome.records"]
    assert produced["pathway.reactome.count"] == len(records) > 0
    assert len(produced["pathway.reactome.names"]) == len(records)
    names = strands["pathway.reactome.names"]
    assert (names.total, names.complete) == (len(records), True)
    assert all(r["st_id"].startswith("R-") for r in records)
    assert [r["st_id"] for r in records] == sorted(r["st_id"] for r in records)
    # The fan dimension: the full distinct stId set, deduped + ordered, matching count.
    ids = produced["pathway.reactome.id"]
    assert isinstance(ids, list) and len(ids) == produced["pathway.reactome.count"]
    assert ids == sorted(set(ids)) and all(i.startswith("R-") for i in ids)


async def test_live_malformed_accession_is_no_match():
    weaver = build_reactome_weaver()
    result = await _pathways(weaver, "NOTAREALACC")
    skip_if_transient(result)
    assert result.status is WeaveStatus.NO_MATCH


async def test_live_describe_pathway():
    """Drift detector for the consumer side: one pathway id -> its detail (/data/query)."""
    weaver = build_reactome_weaver()
    ss = StrandSet.from_strands("p1", [Strand("pathway.reactome.id", "R-HSA-69541")])
    result = (
        await weaver.execute_batch(
            "describe_pathway",
            [ss],
            requested_outputs=frozenset(
                {
                    "pathway.reactome.display_name",
                    "pathway.reactome.species",
                    "pathway.reactome.in_disease",
                    "pathway.reactome.detail",
                }
            ),
            backend="api",
        )
    )[0]
    skip_if_transient(result)
    assert result.status is WeaveStatus.OK
    produced = {s.type_id: s.value for s in result.strands}
    assert produced["pathway.reactome.display_name"] == "Stabilization of p53"
    assert produced["pathway.reactome.species"] == "Homo sapiens"
    assert produced["pathway.reactome.detail"]["st_id"] == "R-HSA-69541"


async def test_live_requested_hierarchy_and_typed_participants():
    async with build_reactome_weaver() as weaver:
        results = await weaver.execute_batch(
            "describe_pathway",
            [
                StrandSet.from_strands(pid, [Strand("pathway.reactome.id", pid)])
                for pid in ["R-HSA-69541", "R-HSA-141409"]
            ],
            requested_outputs=frozenset(
                {"pathway.reactome.hierarchy", "pathway.reactome.participants"}
            ),
            backend="api",
        )
        for result in results:
            skip_if_transient(result)
            assert result.status is WeaveStatus.OK
        pathway = {s.type_id: s.value for s in results[0].strands}
        assert pathway["pathway.reactome.hierarchy"]["children"]
        reaction = {s.type_id: s.value for s in results[1].strands}
        records = reaction["pathway.reactome.participants"]["records"]
        assert records and all(r["observed_release"] > 0 and r["type"] for r in records)
        assert any(
            ref.get("identifier") == "Q9Y6D9" for row in records for ref in row["references"] or []
        )


async def test_live_recursive_reactions_and_source_evidence():
    import httpx
    from reactome_weaver.backends.api import ReactomeApiBackend

    async with httpx.AsyncClient(
        base_url="https://reactome.org/ContentService", timeout=30
    ) as client:
        backend = ReactomeApiBackend(client=client)
        listing = (
            await backend.fetch(
                "list_reactions",
                [{"pathway.reactome.id": "R-HSA-109581"}],
                requested_outputs=frozenset(),
                groups_to_compute=frozenset(),
            )
        )[0]
        assert not listing.error, listing.error
        ids = listing.values["reaction.reactome.id"]
        assert "R-HSA-141159" in ids and len(ids) > 5
        assert listing.values["pathway.reactome.reactions"]["count"] == len(ids)
        reaction = (
            await backend.fetch(
                "describe_reaction",
                [{"reaction.reactome.id": "R-HSA-141159"}],
                requested_outputs=frozenset(),
                groups_to_compute=frozenset({"detail"}),
            )
        )[0]
        assert not reaction.error, reaction.error
        detail = reaction.values["reaction.reactome.detail"]
        assert detail["type"] == "Reaction" and detail["is_inferred"] is False
        assert detail["literature"] or detail["summation"]


async def test_live_list_protein_reactions_then_describe_one():
    """#469: p53's reactions, and one of them drilled into."""
    weaver = build_reactome_weaver()
    (listed,) = await weaver.execute_batch(
        "list_protein_reactions",
        [StrandSet.from_strands("e", [Strand("protein.uniprot.accession", "P04637")])],
        requested_outputs=frozenset({"reaction.reactome.id"}),
        backend="api",
    )
    skip_if_transient(listed)
    assert listed.status is WeaveStatus.OK
    ids = list({s.type_id: s.value for s in listed.strands}["reaction.reactome.id"])
    assert len(ids) > 100 and ids == sorted(ids) and "R-HSA-139913" in ids

    (described,) = await weaver.execute_batch(
        "describe_reaction",
        [StrandSet.from_strands("r", [Strand("reaction.reactome.id", "R-HSA-139913")])],
        requested_outputs=frozenset({"reaction.reactome.detail"}),
        backend="api",
    )
    skip_if_transient(described)
    assert described.status is WeaveStatus.OK
