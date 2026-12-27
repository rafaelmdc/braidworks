"""Live end-to-end test for alphafold_weaver against the real api API.

Opt-in: set ``BRAIDWORKS_RUN_LIVE=1`` to enable (makes real network calls). Run it
after changes that touch the api backend's request/parse code, to confirm the live
schema still matches what the offline tests assume. Replace the TODO input/asserts
with a known-truth example from the real source.
"""

from __future__ import annotations

import os

import pytest
from alphafold_weaver import build_alphafold_weaver
from braidworks.core import Strand, StrandSet, WeaveStatus, skip_if_transient

RUN_LIVE = os.environ.get("BRAIDWORKS_RUN_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
pytestmark = pytest.mark.skipif(
    not RUN_LIVE, reason="live E2E disabled; set BRAIDWORKS_RUN_LIVE=1 (real network calls)"
)


async def _model(weaver, accession):
    ss = StrandSet.from_strands("e1", [Strand("protein.uniprot.accession", accession)])
    return (
        await weaver.execute_batch(
            "describe_model",
            [ss],
            requested_outputs=frozenset(
                {
                    "structure.alphafold.entry_id",
                    "structure.alphafold.mean_plddt",
                    "structure.alphafold.model_url",
                    "structure.alphafold.records",
                }
            ),
            backend="api",
        )
    )[0]


async def test_live_tp53_canonical_model():
    """Known truth: P04637 -> the canonical AlphaFold model AF-P04637-F1.

    The canonical entry id is exactly stable; mean pLDDT is a 0-100 confidence and the
    model URL points at a real file. Confirms the live JSON still maps to our leaves.
    """
    weaver = build_alphafold_weaver()
    result = await _model(weaver, "P04637")
    skip_if_transient(result)
    assert result.status is WeaveStatus.OK
    produced = {s.type_id: s.value for s in result.strands}
    assert produced["structure.alphafold.entry_id"] == "AF-P04637-F1"
    assert 0.0 <= produced["structure.alphafold.mean_plddt"] <= 100.0
    assert produced["structure.alphafold.model_url"].endswith(".pdb")
    coverage = produced["structure.alphafold.records"]["coverage"]
    assert coverage["uniprot_start"] == 1 and coverage["uniprot_end"] == 393
    assert coverage["sequence_length"] == 393 and coverage["status"] == "full_sequence"


async def test_live_malformed_accession_is_no_match():
    # AlphaFold has near-universal coverage, so a real-but-unmodeled accession is rare;
    # a malformed identifier (400) is the reliable NO_MATCH case.
    weaver = build_alphafold_weaver()
    result = await _model(weaver, "NOTAREALACC")
    skip_if_transient(result)
    assert result.status is WeaveStatus.NO_MATCH


async def test_live_confidence_references_are_source_urls():
    async with build_alphafold_weaver() as weaver:
        inputs = [StrandSet.from_strands("tp53", [Strand("protein.uniprot.accession", "P04637")])]
        result = (
            await weaver.execute_batch(
                "describe_model",
                inputs,
                requested_outputs=frozenset({"structure.alphafold.confidence"}),
                backend="api",
            )
        )[0]
        skip_if_transient(result)
        assert result.status is WeaveStatus.OK
        value = next(
            s.value for s in result.strands if s.type_id == "structure.alphafold.confidence"
        )
        assert value["entry_id"] == "AF-P04637-F1"
        assert value["pae_json_url"].endswith(".json")
        assert value["plddt_json_url"].endswith(".json")
        assert value["coverage"]["uniprot_end"] == 393


async def test_live_model_list_drills_to_source_entry():
    async with build_alphafold_weaver() as weaver:
        inputs = [StrandSet.from_strands("tp53", [Strand("protein.uniprot.accession", "P04637")])]
        result = (
            await weaver.execute_batch(
                "list_models",
                inputs,
                requested_outputs=frozenset({"structure.alphafold.model_id"}),
                backend="api",
            )
        )[0]
        skip_if_transient(result)
        assert result.status is WeaveStatus.OK
        identities = next(
            s.value for s in result.strands if s.type_id == "structure.alphafold.model_id"
        )
        identity = next(value for value in identities if value.startswith("AF-P04637-F1@"))
        exact = [
            StrandSet.from_strands("model", [Strand("structure.alphafold.model_id", identity)])
        ]
        result = (
            await weaver.execute_batch(
                "describe_prediction",
                exact,
                requested_outputs=frozenset(
                    {"structure.alphafold.entry_id", "structure.alphafold.version"}
                ),
                backend="api",
            )
        )[0]
        skip_if_transient(result)
        assert result.status is WeaveStatus.OK
        values = {s.type_id: s.value for s in result.strands}
        assert values["structure.alphafold.entry_id"] == "AF-P04637-F1"
        assert identity.endswith(f"@v{values['structure.alphafold.version']}")


async def test_live_describe_missense():
    """#467: AlphaMissense scores for p53, one per residue."""
    from alphafold_weaver import build_alphafold_weaver
    from braidworks.core import Strand, StrandSet, WeaveStatus, skip_if_transient

    (result,) = await build_alphafold_weaver().execute_batch(
        "describe_missense",
        [StrandSet.from_strands("e", [Strand("protein.uniprot.accession", "P04637")])],
        requested_outputs=frozenset({"protein.alphamissense.residues"}),
        backend="api",
    )
    skip_if_transient(result)
    assert result.status is WeaveStatus.OK
    rows = list({s.type_id: s.value for s in result.strands}["protein.alphamissense.residues"])
    assert len(rows) == 393 and rows[0]["residue"] == "M"
    assert all(0 <= r["mean_score"] <= 1 for r in rows)
