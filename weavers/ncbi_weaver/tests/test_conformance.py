"""Conformance tests for ncbi_weaver — the weaver must match its spec.

This wires up weaverkit's WeaverConformanceTests, which checks the manifest,
reachability, fingerprints, request policies and the API backend's shape, and runs the
spec's golden examples (skipping when the backend is not configured). Do not weaken
these — they are the contract. NCBI ran without them until #552, and its hand-written
vocab had drifted from the spec.
"""

from __future__ import annotations

from pathlib import Path

from ncbi_weaver import DatasetsV2Backend, NCBITaxonWeaver, factory

from weaverkit import WeaverConformanceTests

SPEC = str(Path(__file__).resolve().parent.parent / "weaver.spec.toml")


class TestConformance(WeaverConformanceTests):
    """Both backends wired, so the whole manifest and the API backend are checked; the
    local one reads the offline fixture DB, where the golden examples run."""

    spec_path = SPEC
    golden_backend = "local"

    def build_weaver(self):
        fixture = factory.build_ncbi_weaver_fixture()
        return NCBITaxonWeaver({"local": fixture._backends["local"], "api": DatasetsV2Backend()})
