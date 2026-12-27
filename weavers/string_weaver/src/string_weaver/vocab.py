"""Capabilities and manifest for the weaver — generated from weaver.spec.toml.

The manifest is the machine-readable mirror of the spec; keep them in sync
(``weaverkit verify`` checks this). Edit the spec and regenerate rather than
hand-editing capabilities here.
"""

from __future__ import annotations

from braidworks.core import (
    Capability,
    OutputGroup,
    Parameter,
    Provenance,
    TypeStandard,
    WeaverManifest,
)
from braidworks.core.request_policy import RequestPolicy

WEAVER_ID = "string"
WEAVER_VERSION = "0.3.7"
WEAVER_TITLE = "STRING protein-protein interactions (accession -> partners + scores)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://string-db.org",
    license="CC-BY-4.0",
    citation="https://doi.org/10.1093/nar/gkac1000",
    attribution="STRING (Szklarczyk et al.)",
    bibtex="@article{string,\n  author = {Szklarczyk, Damian and Kirsch, Rebecca and Koutrouli, Mikaela and Nastou, Katerina and Mehryary, Farrokh and Hachilif, Radja and Gable, Annika L and Fang, Tao and Doncheva, Nadezhda T and Pyysalo, Sampo and Bork, Peer and Jensen, Lars J and von Mering, Christian},\n  title = {The STRING database in 2023: protein–protein association networks and functional enrichment analyses for any sequenced genome of interest},\n  journal = {Nucleic Acids Research},\n  year = {2022},\n  volume = {51},\n  number = {D1},\n  pages = {D638–D646},\n  doi = {10.1093/nar/gkac1000},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/nar/gkac1000},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "protein.interaction.count": "How many interaction partners this protein has in total (all of them, not only those listed).",
    "protein.interaction.coverage": "STRING request scope: network type, score threshold, species and request limit.",
    "protein.interaction.partners": "Every protein this protein interacts with, most confident first.",
    "protein.interaction.records": "This protein's interactions — partner, combined score, per-channel subscores.",
    "protein.uniprot.accession": "UniProt accession for one protein — the main protein join key.",
    "string.id": "Taxon-scoped STRING protein ID; produced by STRING interactions and UniProt mapping.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "protein.uniprot.accession": TypeStandard(
        prefix="UniProtKB", category="biolink:Protein", text=False
    ),
    "string.id": TypeStandard(prefix="string", category="biolink:Protein", text=False),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=1,
        rate_with_key=None,
        max_in_flight=1,
        chunk_size=100,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=60.0,
        policy_url="https://string-db.org/help/api/",
    ),
}

# Ids per request for a capability whose endpoint differs from its backend's
# policy ([[capability]] chunk_size); ApiBackend uses it for that capability.
CHUNK_SIZES = {"list_interactions": 10}


def build_manifest(*, backends: tuple[str, ...]) -> WeaverManifest:
    """Declare every capability for the wired-in backends."""
    return WeaverManifest(
        weaver_id=WEAVER_ID,
        version=WEAVER_VERSION,
        title=WEAVER_TITLE,
        provenance=PROVENANCE,
        type_descriptions=dict(TYPE_DESCRIPTIONS),
        type_standards=dict(TYPE_STANDARDS),
        capabilities=(
            Capability(
                id="list_interactions",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset(
                    {
                        "protein.interaction.count",
                        "protein.interaction.coverage",
                        "protein.interaction.partners",
                        "protein.interaction.records",
                        "string.id",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="summary",
                        outputs=frozenset(
                            {
                                "protein.interaction.count",
                                "protein.interaction.coverage",
                                "protein.interaction.partners",
                                "string.id",
                            }
                        ),
                    ),
                    OutputGroup(id="full", outputs=frozenset({"protein.interaction.records"})),
                ),
                backends=backends,
                max_batch_size=25,
                set_outputs=frozenset({"string.id"}),
                totals={"protein.interaction.partners": "protein.interaction.count"},
                lists=frozenset({"protein.interaction.records"}),
                parameters=(
                    Parameter(
                        name="required_score",
                        type="int",
                        enum=(),
                        default=None,
                        description="Upstream confidence threshold 0..1000; omitted preserves provider default",
                    ),
                    Parameter(
                        name="network_type",
                        type="string",
                        enum=(
                            "functional",
                            "physical",
                            "regulatory",
                        ),
                        default="functional",
                        description="Functional association, physical interaction, or directed regulatory network (with sign)",
                    ),
                    Parameter(
                        name="max_partners",
                        type="int",
                        enum=(),
                        default=None,
                        description="Stop downloading after this many partners per protein; omitted fetches all (then the total is known)",
                    ),
                    Parameter(
                        name="species",
                        type="int",
                        enum=(),
                        default=None,
                        description="Optional positive NCBI taxon constraint applied to mapping and partners",
                    ),
                ),
            ),
        ),
    )
