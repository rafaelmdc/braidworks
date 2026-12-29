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
    RequestPolicy,
    TypeStandard,
    WeaverManifest,
)

WEAVER_ID = "bacdive"
WEAVER_VERSION = "0.2.13"
WEAVER_TITLE = "BacDive type-strain phenotypes (scientific name -> microbe traits)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://bacdive.dsmz.de",
    license="CC-BY-4.0",
    citation="https://doi.org/10.1093/nar/gkab961",
    attribution="BacDive (DSMZ)",
    bibtex="@article{bacdive,\n  author = {Reimer, Lorenz Christian and Sardà Carbasse, Joaquim and Koblitz, Julia and Ebeling, Christian and Podstawka, Adam and Overmann, Jörg},\n  title = {BacDive in 2022: the knowledge base for standardized bacterial and archaeal data},\n  journal = {Nucleic Acids Research},\n  year = {2021},\n  volume = {50},\n  number = {D1},\n  pages = {D741–D746},\n  doi = {10.1093/nar/gkab961},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/nar/gkab961},\n}",
)

# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning.
TYPE_DESCRIPTIONS = {
    "culture.collection.id": "Collection-prefix and strain number (e.g. DSM 2801); BacDive produces and consumes observed references with multiplicity.",
    "genome.accession": "NCBI genome assembly accession (GCF_/GCA_) — the genome join key.",
    "microbe.bacdive.antibiotic_resistance": "A strain's antibiotic resistance tests — substance, resistant or sensitive, concentration.",
    "microbe.bacdive.identifier_evidence": "Raw collection/genome reference evidence and unparsed tokens; no guessed aliases or accession versions.",
    "microbe.bacdive.isolation_categories": "Where a strain was isolated, as BacDive's category paths (e.g. Host > Mollusca).",
    "microbe.bacdive.strain": "One exact BacDive strain's taxonomy, source traits and observed collection/genome references.",
    "microbe.bacdive.strain_coverage": "Strain listing scope: input, source endpoint and what the listing covers.",
    "microbe.bacdive.strain_id": "BacDive strain record integer ID; list_strains produces and describe_strain consumes it.",
    "microbe.trait.cell_shape": "This microbe's cell shape — rod, coccus, …",
    "microbe.trait.gram_stain": "This microbe's Gram stain — positive or negative.",
    "microbe.trait.motility": "Whether this microbe can move.",
    "microbe.trait.optimum_ph": "The pH this microbe grows best at.",
    "microbe.trait.optimum_temp": "The temperature this microbe grows best at.",
    "microbe.trait.oxygen_tolerance": "How this microbe relates to oxygen — aerobe, anaerobe, facultative, …",
    "microbe.trait.records": "Selected strain identity, scope and raw phenotype evidence with conflicts.",
    "microbe.trait.spore_formation": "Whether this microbe forms spores.",
    "nucleotide.insdc.accession": "INSDC nucleotide accession (GenBank/EMBL/DDBJ).",
    "organism.scientific_name": "An organism's canonical scientific name — joins clade-keyed datasets.",
}

# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table or the spec's [keys]. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "culture.collection.id": TypeStandard(
        prefix="",
        category="biolink:OrganismTaxon",
        text=False,
        reason="Values span many culture collections (DSM, ATCC, JCM ...), each with its own prefix, so one key cannot name one.",
    ),
    "genome.accession": TypeStandard(
        prefix="ncbi.assembly", category="biolink:Genome", text=False, reason=""
    ),
    "microbe.bacdive.strain_id": TypeStandard(
        prefix="bacdive", category="biolink:OrganismTaxon", text=False, reason=""
    ),
    "nucleotide.insdc.accession": TypeStandard(
        prefix="insdc", category="biolink:NucleicAcidEntity", text=False, reason=""
    ),
    "organism.scientific_name": TypeStandard(prefix="", category="", text=True, reason=""),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=2,
        rate_with_key=None,
        max_in_flight=4,
        chunk_size=100,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=60.0,
        policy_url="https://api.bacdive.dsmz.de/",
        retry_budget=None,
    ),
}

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
                id="describe_traits",
                consumes=frozenset({"organism.scientific_name"}),
                produces=frozenset(
                    {
                        "microbe.trait.cell_shape",
                        "microbe.trait.gram_stain",
                        "microbe.trait.motility",
                        "microbe.trait.optimum_ph",
                        "microbe.trait.optimum_temp",
                        "microbe.trait.oxygen_tolerance",
                        "microbe.trait.records",
                        "microbe.trait.spore_formation",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="morphology",
                        outputs=frozenset(
                            {
                                "microbe.trait.cell_shape",
                                "microbe.trait.gram_stain",
                                "microbe.trait.motility",
                                "microbe.trait.spore_formation",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="physiology", outputs=frozenset({"microbe.trait.oxygen_tolerance"})
                    ),
                    OutputGroup(
                        id="growth",
                        outputs=frozenset(
                            {"microbe.trait.optimum_ph", "microbe.trait.optimum_temp"}
                        ),
                    ),
                    OutputGroup(id="evidence", outputs=frozenset({"microbe.trait.records"})),
                ),
                backends=backends,
                max_batch_size=50,
            ),
            Capability(
                id="list_strains",
                consumes=frozenset({"organism.scientific_name"}),
                produces=frozenset(
                    {"microbe.bacdive.strain_coverage", "microbe.bacdive.strain_id"}
                ),
                output_groups=(
                    OutputGroup(
                        id="strains",
                        outputs=frozenset(
                            {"microbe.bacdive.strain_coverage", "microbe.bacdive.strain_id"}
                        ),
                    ),
                ),
                backends=backends,
                max_batch_size=50,
                set_outputs=frozenset({"microbe.bacdive.strain_id"}),
            ),
            Capability(
                id="describe_strain",
                consumes=frozenset({"microbe.bacdive.strain_id"}),
                produces=frozenset(
                    {
                        "microbe.bacdive.antibiotic_resistance",
                        "microbe.bacdive.isolation_categories",
                        "microbe.bacdive.strain",
                        "microbe.trait.cell_shape",
                        "microbe.trait.gram_stain",
                        "microbe.trait.motility",
                        "microbe.trait.optimum_ph",
                        "microbe.trait.optimum_temp",
                        "microbe.trait.oxygen_tolerance",
                        "microbe.trait.records",
                        "microbe.trait.spore_formation",
                    }
                ),
                output_groups=(
                    OutputGroup(id="identity", outputs=frozenset({"microbe.bacdive.strain"})),
                    OutputGroup(
                        id="morphology",
                        outputs=frozenset(
                            {
                                "microbe.trait.cell_shape",
                                "microbe.trait.gram_stain",
                                "microbe.trait.motility",
                                "microbe.trait.spore_formation",
                            }
                        ),
                    ),
                    OutputGroup(
                        id="physiology", outputs=frozenset({"microbe.trait.oxygen_tolerance"})
                    ),
                    OutputGroup(
                        id="growth",
                        outputs=frozenset(
                            {"microbe.trait.optimum_ph", "microbe.trait.optimum_temp"}
                        ),
                    ),
                    OutputGroup(id="evidence", outputs=frozenset({"microbe.trait.records"})),
                    OutputGroup(
                        id="ecology",
                        outputs=frozenset(
                            {
                                "microbe.bacdive.antibiotic_resistance",
                                "microbe.bacdive.isolation_categories",
                            }
                        ),
                    ),
                ),
                backends=backends,
                max_batch_size=100,
                lists=frozenset(
                    {
                        "microbe.bacdive.antibiotic_resistance",
                        "microbe.bacdive.isolation_categories",
                    }
                ),
            ),
            Capability(
                id="map_to_strain",
                consumes=frozenset(
                    {"culture.collection.id", "genome.accession", "nucleotide.insdc.accession"}
                ),
                produces=frozenset(
                    {"microbe.bacdive.strain_coverage", "microbe.bacdive.strain_id"}
                ),
                output_groups=(
                    OutputGroup(
                        id="strains",
                        outputs=frozenset(
                            {"microbe.bacdive.strain_coverage", "microbe.bacdive.strain_id"}
                        ),
                    ),
                ),
                backends=backends,
                max_batch_size=100,
                set_outputs=frozenset({"microbe.bacdive.strain_id"}),
                consumes_any=True,
            ),
            Capability(
                id="map_from_strain",
                consumes=frozenset({"microbe.bacdive.strain_id"}),
                produces=frozenset(
                    {
                        "culture.collection.id",
                        "genome.accession",
                        "microbe.bacdive.identifier_evidence",
                    }
                ),
                output_groups=(
                    OutputGroup(
                        id="identifiers",
                        outputs=frozenset(
                            {
                                "culture.collection.id",
                                "genome.accession",
                                "microbe.bacdive.identifier_evidence",
                            }
                        ),
                    ),
                ),
                backends=backends,
                max_batch_size=100,
                set_outputs=frozenset({"culture.collection.id", "genome.accession"}),
            ),
        ),
    )
