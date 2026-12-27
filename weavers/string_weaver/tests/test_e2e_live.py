"""Live end-to-end test for string_weaver against the real api API.

Opt-in: set ``BRAIDWORKS_RUN_LIVE=1`` to enable (makes real network calls). Run it
after changes that touch the api backend's request/parse code, to confirm the live
schema still matches what the offline tests assume. Replace the TODO input/asserts
with a known-truth example from the real source.
"""

from __future__ import annotations

import os

import pytest
from braidworks.core import Strand, StrandSet, WeaveStatus, skip_if_transient
from string_weaver import build_string_weaver

RUN_LIVE = os.environ.get("BRAIDWORKS_RUN_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
pytestmark = pytest.mark.skipif(
    not RUN_LIVE, reason="live E2E disabled; set BRAIDWORKS_RUN_LIVE=1 (real network calls)"
)


async def _interactions(weaver, accession):
    ss = StrandSet.from_strands("e1", [Strand("protein.uniprot.accession", accession)])
    return (
        await weaver.execute_batch(
            "list_interactions",
            [ss],
            requested_outputs=frozenset(
                {
                    "string.id",
                    "protein.interaction.partners",
                    "protein.interaction.count",
                    "protein.interaction.records",
                }
            ),
            backend="api",
        )
    )[0]


async def test_live_tp53_has_interaction_partners():
    """Drift detector: P04637 (human TP53) returns scored interaction partners.

    Structural truth (not a fixed partner list): every partner is listed and the list
    is complete (TP53 has thousands of partners), scores are in [0,1], and MDM2 — TP53's canonical regulator — is among
    them. Confirms the live STRING JSON still maps to our leaves.
    """
    weaver = build_string_weaver()
    result = await _interactions(weaver, "P04637")
    skip_if_transient(result)
    assert result.status is WeaveStatus.OK
    produced = {s.type_id: s.value for s in result.strands}
    strands = {s.type_id: s for s in result.strands}
    partners = produced["protein.interaction.partners"]
    records = produced["protein.interaction.records"]
    assert len(partners) == len(records) == produced["protein.interaction.count"] > 1000
    sized = strands["protein.interaction.partners"]
    assert (sized.total, sized.complete) == (len(partners), True)
    assert len(produced["string.id"]) == produced["protein.interaction.count"]
    assert all(0.0 <= r["score"] <= 1.0 for r in records)
    assert "MDM2" in partners
    # the fan dimension: distinct partner names as protein.query (chains into uniprot)
    queries = produced["string.id"]
    assert all(identifier.startswith("9606.") for identifier in queries)
    assert len(queries) == len(set(queries))


async def test_live_unknown_accession_is_no_match():
    weaver = build_string_weaver()
    result = await _interactions(weaver, "X0X0X0")
    skip_if_transient(result)
    assert result.status is WeaveStatus.NO_MATCH


async def test_live_pinned_service_reports_expected_release():
    weaver = build_string_weaver()
    backend = weaver._backends["api"]
    response = await backend.http.get("/json/version")
    response.raise_for_status()
    assert response.json()[0]["string_version"] == "12.5"
    assert response.json()[0]["stable_address"] == "https://version-12-5.string-db.org"
    await backend._client.aclose()


async def test_live_physical_scope_with_score_and_species():
    async with build_string_weaver() as weaver:
        result = (
            await weaver.execute_batch(
                "list_interactions",
                [
                    StrandSet.from_strands(
                        "physical", [Strand("protein.uniprot.accession", "P04637")]
                    )
                ],
                requested_outputs=frozenset(
                    {"protein.interaction.coverage", "protein.interaction.records"}
                ),
                params={"network_type": "physical", "required_score": 700, "species": 9606},
                backend="api",
            )
        )[0]
        skip_if_transient(result)
        assert result.status is WeaveStatus.OK
        values = {s.type_id: s.value for s in result.strands}
        assert values["protein.interaction.coverage"]["network_type"] == "physical"
        assert all(
            r["score"] >= 0.7 and r["taxon_id"] == 9606
            for r in values["protein.interaction.records"]
        )


async def test_live_regulatory_network():
    """#470: TP53's regulatory network has signed, directed edges."""
    (result,) = await build_string_weaver().execute_batch(
        "list_interactions",
        [StrandSet.from_strands("e", [Strand("protein.uniprot.accession", "P04637")])],
        requested_outputs=frozenset({"protein.interaction.records"}),
        backend="api",
        params={"network_type": "regulatory"},
    )
    skip_if_transient(result)
    assert result.status is WeaveStatus.OK
    records = list({s.type_id: s.value for s in result.strands}["protein.interaction.records"])
    assert {r["direction"] for r in records} == {"regulates", "regulated by"}
    assert {"positive", "negative"} <= {r["sign"] for r in records}
    assert any(r["partner"] == "MDM2" for r in records)
