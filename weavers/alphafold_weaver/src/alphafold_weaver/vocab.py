"""Capabilities and manifest for the weaver — generated from weaver.spec.toml.

The manifest is the machine-readable mirror of the spec; keep them in sync
(``weaverkit verify`` checks this). Edit the spec and regenerate rather than
hand-editing capabilities here.
"""

from __future__ import annotations

from braidworks.core import (
    Capability,
    OutputGroup,
    Provenance,
    TypeStandard,
    WeaverManifest,
)
from braidworks.core.request_policy import RequestPolicy

WEAVER_ID = "alphafold"
WEAVER_VERSION = "0.3.6"
WEAVER_TITLE = "AlphaFold predicted structure (accession -> model + confidence)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://alphafold.ebi.ac.uk",
    license="CC-BY-4.0",
    citation="https://doi.org/10.1093/nar/gkab1061",
    attribution="AlphaFold DB (Google DeepMind & EMBL-EBI)",
    bibtex="@article{alphafold,\n  author = {Varadi, Mihaly and Anyango, Stephen and Deshpande, Mandar and Nair, Sreenath and Natassia, Cindy and Yordanova, Galabina and Yuan, David and Stroe, Oana and Wood, Gemma and Laydon, Agata and Žídek, Augustin and Green, Tim and Tunyasuvunakool, Kathryn and Petersen, Stig and Jumper, John and Clancy, Ellen and Green, Richard and Vora, Ankur and Lutfi, Mira and Figurnov, Michael and Cowie, Andrew and Hobbs, Nicole and Kohli, Pushmeet and Kleywegt, Gerard and Birney, Ewan and Hassabis, Demis and Velankar, Sameer},\n  title = {AlphaFold Protein Structure Database: massively expanding the structural coverage of protein-sequence space with high-accuracy models},\n  journal = {Nucleic Acids Research},\n  year = {2021},\n  volume = {50},\n  number = {D1},\n  pages = {D439–D444},\n  doi = {10.1093/nar/gkab1061},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/nar/gkab1061},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "protein.alphamissense.detail": "Which AlphaFold model the AlphaMissense scores belong to, and where its full substitution table is.",
    "protein.alphamissense.residues": "AlphaMissense per residue — position, amino acid, mean predicted pathogenicity (0–1).",
    "protein.uniprot.accession": "UniProt accession for one protein — the main protein join key.",
    "structure.alphafold.confidence": "Observed PAE/pLDDT references with model version, coverage and metric semantics.",
    "structure.alphafold.entry_id": "This protein's AlphaFold model id.",
    "structure.alphafold.mean_plddt": "The AlphaFold model's mean pLDDT confidence, 0–100.",
    "structure.alphafold.model_coverage": "Model enumeration scope (API-only, or the archive sources scanned).",
    "structure.alphafold.model_id": "Version-qualified AlphaFold entry (entryId@vN); produced by list_models, consumed by describe_prediction.",
    "structure.alphafold.model_url": "Where to download this protein's AlphaFold model.",
    "structure.alphafold.models": "Every observed AlphaFold model of this protein, with its record.",
    "structure.alphafold.pae_image_url": "The AlphaFold model's predicted-aligned-error plot.",
    "structure.alphafold.records": "Full AlphaFold model metadata — id, confidence, URLs.",
    "structure.alphafold.version": "Which AlphaFold model version this is.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "protein.uniprot.accession": TypeStandard(
        prefix="UniProtKB", category="biolink:Protein", text=False, reason=""
    ),
    "structure.alphafold.entry_id": TypeStandard(
        prefix="",
        category="",
        text=False,
        reason="Bioregistry has no AlphaFold DB prefix yet; a candidate to propose.",
    ),
    "structure.alphafold.model_id": TypeStandard(
        prefix="",
        category="",
        text=False,
        reason="Bioregistry has no AlphaFold DB prefix yet; a candidate to propose.",
    ),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=None,
        rate_with_key=None,
        max_in_flight=4,
        chunk_size=1,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=60.0,
        policy_url="https://alphafold.ebi.ac.uk/api-docs",
    ),
}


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
                id="describe_model",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset(
                    {
                        "structure.alphafold.confidence",
                        "structure.alphafold.entry_id",
                        "structure.alphafold.mean_plddt",
                        "structure.alphafold.model_url",
                        "structure.alphafold.pae_image_url",
                        "structure.alphafold.records",
                        "structure.alphafold.version",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="model",
                        outputs=frozenset(
                            {
                                "structure.alphafold.entry_id",
                                "structure.alphafold.mean_plddt",
                                "structure.alphafold.model_url",
                                "structure.alphafold.pae_image_url",
                                "structure.alphafold.version",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="confidence", outputs=frozenset({"structure.alphafold.confidence"})
                    ),
                    OutputGroup(id="full", outputs=frozenset({"structure.alphafold.records"})),
                ),
                backends=backends,
                max_batch_size=25,
            ),
            Capability(
                id="describe_missense",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset(
                    {"protein.alphamissense.detail", "protein.alphamissense.residues"}
                ),
                output_groups=(
                    OutputGroup(
                        id="missense",
                        outputs=frozenset(
                            {"protein.alphamissense.detail", "protein.alphamissense.residues"}
                        ),
                    ),
                ),
                backends=tuple(b for b in ("api",) if b in backends),
                max_batch_size=25,
                lists=frozenset({"protein.alphamissense.residues"}),
            ),
            Capability(
                id="list_models",
                consumes=frozenset({"protein.uniprot.accession"}),
                produces=frozenset(
                    {
                        "structure.alphafold.model_coverage",
                        "structure.alphafold.model_id",
                        "structure.alphafold.models",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="models",
                        outputs=frozenset(
                            {
                                "structure.alphafold.model_coverage",
                                "structure.alphafold.model_id",
                                "structure.alphafold.models",
                            }
                        ),
                    ),
                ),
                backends=backends,
                max_batch_size=25,
                set_outputs=frozenset({"structure.alphafold.model_id"}),
                lists=frozenset({"structure.alphafold.models"}),
            ),
            Capability(
                id="describe_prediction",
                consumes=frozenset({"structure.alphafold.model_id"}),
                produces=frozenset(
                    {
                        "structure.alphafold.confidence",
                        "structure.alphafold.entry_id",
                        "structure.alphafold.mean_plddt",
                        "structure.alphafold.model_url",
                        "structure.alphafold.pae_image_url",
                        "structure.alphafold.records",
                        "structure.alphafold.version",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="model",
                        outputs=frozenset(
                            {
                                "structure.alphafold.entry_id",
                                "structure.alphafold.mean_plddt",
                                "structure.alphafold.model_url",
                                "structure.alphafold.pae_image_url",
                                "structure.alphafold.version",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="confidence", outputs=frozenset({"structure.alphafold.confidence"})
                    ),
                    OutputGroup(id="full", outputs=frozenset({"structure.alphafold.records"})),
                ),
                backends=backends,
                max_batch_size=25,
            ),
        ),
    )
