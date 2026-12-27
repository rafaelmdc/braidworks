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

WEAVER_ID = "agora"
WEAVER_VERSION = "0.4.6"
WEAVER_TITLE = (
    "AGORA2 metabolic reconstructions (NCBI taxid -> reconstruction + reaction repertoire)"
)

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://www.vmh.life",
    license="CC-BY-NC-4.0",
    citation="https://doi.org/10.1038/s41587-022-01628-0",
    attribution="AGORA2 / Virtual Metabolic Human (VMH), Heinken et al., Nat Biotechnol 2023 (data CC BY-NC 4.0)",
    bibtex="@article{agora,\n  author = {Heinken, Almut and Hertel, Johannes and Acharya, Geeta and Ravcheev, Dmitry A. and Nyga, Malgorzata and Okpala, Onyedika Emmanuel and Hogan, Marcus and Magnúsdóttir, Stefanía and Martinelli, Filippo and Nap, Bram and Preciat, German and Edirisinghe, Janaka N. and Henry, Christopher S. and Fleming, Ronan M. T. and Thiele, Ines},\n  title = {Genome-scale metabolic reconstruction of 7,302 human microorganisms for personalized medicine},\n  journal = {Nature Biotechnology},\n  year = {2023},\n  volume = {41},\n  number = {9},\n  pages = {1320–1331},\n  doi = {10.1038/s41587-022-01628-0},\n  publisher = {Springer Science and Business Media LLC},\n  url = {https://doi.org/10.1038/s41587-022-01628-0},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "genome.accession": "NCBI genome assembly accession (GCF_/GCA_) — the genome join key.",
    "microbe.agora.artifact": "Observed local SBML structural status; release verification and remote availability remain explicit.",
    "microbe.agora.carbon_sources": "The carbon sources a microbe uses, per VMH — metabolite id and name.",
    "microbe.agora.coverage": "AGORA crosswalk release and lookup scope.",
    "microbe.agora.fermentation_products": "What a microbe's fermentation produces, per VMH — metabolite id and name.",
    "microbe.agora.genome_listing": "Exact model-to-assembly source associations from the pinned crosswalk.",
    "microbe.agora.reaction_listing": "Processed-model reaction repertoire with full fan and database source identity.",
    "microbe.agora.reconstruction": "One release-qualified model's source taxid/genome associations.",
    "microbe.agora.reconstruction_id": "Release-qualified AGORA reconstruction ID; list_reconstructions produces and describe_reconstruction consumes it.",
    "microbe.agora.reconstructions": "Every reconstruction record for this organism from the bundled crosswalk.",
    "microbe.metabolism.reactions": "The reaction repertoire of this organism's AGORA2 reconstruction(s) — a list of {reconstruction_id, abbreviation, subsystem, ec, kegg, rhea}.",
    "microbe.metabolism.reconstruction": "This organism's AGORA2 genome-scale metabolic reconstruction(s) — a list of {reconstruction_id, gcf_id} (the source RefSeq genome).",
    "microbe.metabolism.sbml": "The genome-scale metabolic model (AGORA2 SBML) for this microbe — a local path per reconstruction (lazily downloaded per model), the substrate for community-flux / seed-set metabolic-complementarity analysis.",
    "ncbi.taxon.id": "NCBI Taxonomy id for one organism — the main organism join key.",
    "reaction.vmh.id": "Observed VMH reaction abbreviation; produced by AGORA list_reactions and consumed by describe_reaction.",
    "reaction.vmh.record": "VMH reaction annotation and observed model membership with database provenance.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "genome.accession": TypeStandard(
        prefix="ncbi.assembly", category="biolink:Genome", text=False, reason=""
    ),
    "microbe.agora.reconstruction_id": TypeStandard(
        prefix="",
        category="",
        text=False,
        reason="AGORA reconstructions have no registered identifier space.",
    ),
    "ncbi.taxon.id": TypeStandard(
        prefix="NCBITaxon", category="biolink:OrganismTaxon", text=False, reason=""
    ),
    "reaction.vmh.id": TypeStandard(
        prefix="vmh.reaction", category="biolink:MolecularActivity", text=False, reason=""
    ),
}

# How each API backend's provider wants to be asked: add [backend.<name>]
# to the spec (rate, max_in_flight, chunk_size, policy_url) and regenerate.
REQUEST_POLICIES: dict = {}

# Ids per request for a capability whose endpoint differs from its backend's
# policy ([[capability]] chunk_size); ApiBackend uses it for that capability.
CHUNK_SIZES = {}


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
                id="describe_metabolic_reconstruction",
                consumes=frozenset({"ncbi.taxon.id"}),
                produces=frozenset(
                    {
                        "microbe.metabolism.reactions",
                        "microbe.metabolism.reconstruction",
                        "microbe.metabolism.sbml",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="core", outputs=frozenset({"microbe.metabolism.reconstruction"})
                    ),
                    OutputGroup(
                        id="reactions", outputs=frozenset({"microbe.metabolism.reactions"})
                    ),
                    OutputGroup(id="model", outputs=frozenset({"microbe.metabolism.sbml"})),
                ),
                backends=tuple(b for b in ("local",) if b in backends),
                max_batch_size=50,
            ),
            Capability(
                id="list_reconstructions",
                consumes=frozenset({"genome.accession", "ncbi.taxon.id"}),
                produces=frozenset(
                    {
                        "microbe.agora.coverage",
                        "microbe.agora.reconstruction_id",
                        "microbe.agora.reconstructions",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="reconstructions",
                        outputs=frozenset(
                            {
                                "microbe.agora.coverage",
                                "microbe.agora.reconstruction_id",
                                "microbe.agora.reconstructions",
                            }
                        ),
                    ),
                ),
                backends=tuple(b for b in ("local",) if b in backends),
                max_batch_size=50,
                set_outputs=frozenset({"microbe.agora.reconstruction_id"}),
                consumes_any=True,
                lists=frozenset({"microbe.agora.reconstructions"}),
            ),
            Capability(
                id="describe_metabolism",
                consumes=frozenset({"microbe.agora.reconstruction_id"}),
                produces=frozenset(
                    {"microbe.agora.carbon_sources", "microbe.agora.fermentation_products"}
                ),
                output_groups=(
                    OutputGroup(
                        id="metabolism",
                        outputs=frozenset(
                            {"microbe.agora.carbon_sources", "microbe.agora.fermentation_products"}
                        ),
                    ),
                ),
                backends=tuple(b for b in ("metabolism",) if b in backends),
                max_batch_size=50,
                lists=frozenset(
                    {"microbe.agora.carbon_sources", "microbe.agora.fermentation_products"}
                ),
            ),
            Capability(
                id="describe_reconstruction",
                consumes=frozenset({"microbe.agora.reconstruction_id"}),
                produces=frozenset(
                    {
                        "microbe.agora.artifact",
                        "microbe.agora.reconstruction",
                        "microbe.metabolism.reactions",
                        "microbe.metabolism.sbml",
                    }
                ),
                output_groups=(
                    OutputGroup(id="identity", outputs=frozenset({"microbe.agora.reconstruction"})),
                    OutputGroup(id="artifact", outputs=frozenset({"microbe.agora.artifact"})),
                    OutputGroup(
                        id="reactions", outputs=frozenset({"microbe.metabolism.reactions"})
                    ),
                    OutputGroup(id="model", outputs=frozenset({"microbe.metabolism.sbml"})),
                ),
                backends=tuple(b for b in ("local",) if b in backends),
                max_batch_size=50,
            ),
            Capability(
                id="list_genomes",
                consumes=frozenset({"microbe.agora.reconstruction_id"}),
                produces=frozenset({"genome.accession", "microbe.agora.genome_listing"}),
                output_groups=(
                    OutputGroup(
                        id="genomes",
                        outputs=frozenset({"genome.accession", "microbe.agora.genome_listing"}),
                    ),
                ),
                backends=tuple(b for b in ("local",) if b in backends),
                set_outputs=frozenset({"genome.accession"}),
            ),
            Capability(
                id="list_reactions",
                consumes=frozenset({"microbe.agora.reconstruction_id"}),
                produces=frozenset({"microbe.agora.reaction_listing", "reaction.vmh.id"}),
                output_groups=(
                    OutputGroup(
                        id="reactions",
                        outputs=frozenset({"microbe.agora.reaction_listing", "reaction.vmh.id"}),
                    ),
                ),
                backends=tuple(b for b in ("local",) if b in backends),
                set_outputs=frozenset({"reaction.vmh.id"}),
            ),
            Capability(
                id="describe_reaction",
                consumes=frozenset({"reaction.vmh.id"}),
                produces=frozenset({"reaction.vmh.record"}),
                output_groups=(
                    OutputGroup(id="reaction", outputs=frozenset({"reaction.vmh.record"})),
                ),
                backends=tuple(b for b in ("local",) if b in backends),
            ),
        ),
    )
