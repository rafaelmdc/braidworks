"""Each key's standard prefix and category travel in manifests; CURIEs are built from them (#442)."""

from __future__ import annotations

import pytest
from braidworks.core.capability import TypeStandard, WeaverManifest
from braidworks.core.catalog import type_standards
from braidworks.core.curie import curie, curie_row
from braidworks.core.registry import BraidRegistry
from tests.helpers import make_weaver, resolve_name_capability

TAXON = TypeStandard(prefix="NCBITaxon", category="biolink:OrganismTaxon")


def test_type_standard_round_trips_and_omits_defaults():
    assert TypeStandard.from_json(TAXON.to_json()) == TAXON
    assert TypeStandard(text=True).to_json() == {"text": True}
    assert TypeStandard.from_json({}) == TypeStandard()


def test_manifest_carries_standards_only_when_set():
    m = WeaverManifest("w", "1.0.0", type_standards={"ncbi.taxon.id": TAXON})
    assert WeaverManifest.from_json(m.to_json()) == m
    assert m.to_json()["type_standards"] == {
        "ncbi.taxon.id": {"prefix": "NCBITaxon", "category": "biolink:OrganismTaxon"}
    }
    old = WeaverManifest("w", "1.0.0")
    assert "type_standards" not in old.to_json()
    assert WeaverManifest.from_json(old.to_json()).type_standards == {}


def _weaver(weaver_id, standards):
    weaver = make_weaver(resolve_name_capability(), weaver_id=weaver_id)
    weaver._manifest = WeaverManifest(
        weaver_id, "1.0.0", weaver.MANIFEST.capabilities, type_standards=standards
    )
    return weaver


def test_registry_merges_standards_and_warns_on_disagreement():
    reg = BraidRegistry()
    reg.register(_weaver("ncbi", {"ncbi.taxon.id": TAXON}))
    reg.register(_weaver("other", {"ncbi.taxon.id": TypeStandard(prefix="taxon")}))
    with pytest.warns(UserWarning, match="ncbi.*other|other.*ncbi"):
        merged = type_standards(reg)
    assert merged["ncbi.taxon.id"] == TAXON


def test_curie_prefixes_once_and_maps_lists():
    assert curie("NCBITaxon", 9606) == "NCBITaxon:9606"
    assert curie("GO", "GO:0006915") == "GO:0006915"
    assert curie("GO", "go:0006915") == "go:0006915"
    assert curie("pdb", ["1abc", "2xyz"]) == ["pdb:1abc", "pdb:2xyz"]
    assert curie("pdb", {"id": "1abc"}) == {"id": "1abc"}
    assert curie("", "x") == "x"
    assert curie("pdb", None) is None
    assert curie("pdb", "") == ""


def test_curie_row_leaves_input_and_unprefixed_keys():
    row = {"input": "9606", "row": 1, "status": "resolved", "ncbi.taxon.id": 9606, "x": "y"}
    standards = {"ncbi.taxon.id": TAXON, "input": TAXON, "x": TypeStandard(text=True)}
    assert curie_row(row, standards) == {
        "input": "9606",
        "row": 1,
        "status": "resolved",
        "ncbi.taxon.id": "NCBITaxon:9606",
        "x": "y",
    }


def test_curie_keeps_a_listings_size():
    from braidworks.core.listing import Listing

    out = curie("pdb", Listing(["1abc"], total=5))
    assert isinstance(out, Listing)
    assert (list(out), out.total) == (["pdb:1abc"], 5)
    partial = curie("pdb", Listing(["1abc"], total=None, complete=False))
    assert partial.complete is False


def test_a_no_prefix_reason_travels_with_the_standard():
    standard = TypeStandard(category="biolink:Disease", reason="Not registered.")
    assert standard.to_json() == {"category": "biolink:Disease", "reason": "Not registered."}
    assert TypeStandard.from_json(standard.to_json()) == standard
