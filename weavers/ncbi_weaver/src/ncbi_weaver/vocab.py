"""Strand type IDs and the capability/manifest shape for NCBITaxonWeaver.

Shared by the mapper (which produces these strands) and the weaver (which
declares them in its manifest), so the vocabulary lives in exactly one place.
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

# --- type IDs ---------------------------------------------------------------

ORGANISM_NAME = "organism.name"  # input to ncbi.resolve_name

TAXON_ID = "ncbi.taxon.id"
SCIENTIFIC_NAME = "organism.scientific_name"
TAXON_RANK = "ncbi.taxon.rank"
PARENT_ID = "ncbi.taxon.parent_id"
MATCH_TYPE = "ncbi.taxon.match_type"
REVIEW_REQUIRED = "ncbi.taxon.review_required"
LINEAGE = "ncbi.taxon.lineage"
SPECIES_ID = "ncbi.taxon.species_id"  # species-rank ancestor taxid, derived from lineage
CHILDREN_COUNT = "ncbi.taxon.children_count"  # list_children leaf
CHILDREN_RECORDS = "ncbi.taxon.children_records"  # list_children leaf

GENOME_ACCESSION = "genome.accession"  # the genome join key (list_genomes set output)
ASSEMBLY_COUNT = "genome.assembly.count"
ASSEMBLY_RECORDS = "genome.assembly.records"
ASSEMBLY_TITLE = "genome.assembly.title"
ASSEMBLY_LEVEL = "genome.assembly.level"
ASSEMBLY_ORGANISM = "genome.assembly.organism"
ASSEMBLY_DETAIL = "genome.assembly.detail"
SEQUENCE_COVERAGE = "genome.sequence.coverage"
SEQUENCE_RECORDS = "genome.sequence.records"
CHECKM_COMPLETENESS = "genome.checkm.completeness"
CHECKM_CONTAMINATION = "genome.checkm.contamination"

PROTEIN_QUERY = "protein.query"  # gene symbol input to resolve_gene (shared molecular entry)
GENE_ID = "gene.ncbi.id"  # the NCBI gene join key
GENE_SYMBOL = "gene.symbol"
GENE_NAME = "gene.name"
GENE_TYPE = "gene.type"
GENE_ORGANISM = "gene.organism"
GENE_DETAIL = "gene.detail"
GENE_PRODUCT_COVERAGE = "gene.product.coverage"
GENE_PRODUCTS = "gene.product.records"
GENE_LOCATIONS = "gene.location.records"
GENE_SEQUENCES = "gene.sequence.records"
GENE_PROTEIN_SEQUENCES = "gene.protein.sequence.records"
PROTEIN_SEQUENCE = "refseq.protein.sequence"
PROTEIN_NAME = "refseq.protein.name"
PROTEIN_ORGANISM = "refseq.protein.organism"
REFSEQ_PROTEIN_ID = "refseq.protein.id"  # input to map_to_gene
TAXON_NAMES = "ncbi.taxon.names"
ORTHOLOG_COUNT = "gene.ortholog.count"
ORTHOLOG_RECORDS = "gene.ortholog.records"

# --- output groups ----------------------------------------------------------

NAME_CORE_OUTPUTS = frozenset(
    {TAXON_ID, SCIENTIFIC_NAME, TAXON_RANK, PARENT_ID, MATCH_TYPE, REVIEW_REQUIRED}
)
# species_id is derived from the lineage, so it rides in the same group: requesting it
# triggers the lineage fetch. It lets a species-keyed consumer (e.g. disbiome) be fed a
# strain/subspecies taxid — the planner climbs to the species rank automatically.
LINEAGE_OUTPUTS = frozenset({LINEAGE, SPECIES_ID})

# describe_taxon consumes the taxid, so it does not re-produce ncbi.taxon.id.
TAXID_CORE_OUTPUTS = frozenset({SCIENTIFIC_NAME, TAXON_RANK, PARENT_ID})

WEAVER_ID = "ncbi"
WEAVER_VERSION = "0.5.1"
WEAVER_TITLE = "NCBI Taxonomy resolver (name/taxid -> taxonomy + lineage)"

# Source/license/citation for automatic references — mirrors weaver.spec.toml.
PROVENANCE = Provenance(
    source_url="https://www.ncbi.nlm.nih.gov/taxonomy",
    license="Public Domain",
    citation="https://doi.org/10.1093/nar/gkag1211",
    attribution="NCBI Taxonomy",
    bibtex="@article{ncbi,\n  author = {Haro, Kurtis J and Bolton, Evan E and Fine, Anna M and Kelly, Christopher and Kim, Sunghwan and Landrum, Melissa and Lathrop, Stacy and Rangwala, Sanjida H and Ward, Minghong and Chan, Jessica and Klimke, William and Clough, Emily and Soboleva, Alexandra and Malheiro, Adriana and Murphy, Terence D and Phan, Lon and Pujar, Shashikant and Trawick, Barton W and Schneider, Valerie A and Pruitt, Kim D},\n  title = {Database resources of the National Center for Biotechnology Information in 2027},\n  journal = {Nucleic Acids Research},\n  year = {2026},\n  doi = {10.1093/nar/gkag1211},\n  publisher = {Oxford University Press (OUP)},\n  url = {https://doi.org/10.1093/nar/gkag1211},\n}",
)

RESOLVE_NAME = "ncbi.resolve_name"
DESCRIBE_TAXON = "ncbi.describe_taxon"
DESCRIBE_TAXON_HISTORY = "ncbi.describe_taxon_history"
DESCRIBE_TAXON_NAMES = "ncbi.describe_taxon_names"
LIST_CHILDREN = "ncbi.list_children"
LIST_GENOMES = "ncbi.list_genomes"
DESCRIBE_GENOME = "ncbi.describe_genome"
RESOLVE_GENE = "ncbi.resolve_gene"
DESCRIBE_GENE = "ncbi.describe_gene"
LIST_ORTHOLOGS = "ncbi.list_orthologs"
MAP_TO_GENE = "ncbi.map_to_gene"
DESCRIBE_PROTEIN = "ncbi.describe_protein"

# NCBI Datasets v2 caps batch requests at 1000 taxons; the local backend handles
# any size, so the stricter API limit governs the shared capability.
MAX_BATCH_SIZE = 1000


def resolve_name_capability(*, backends: tuple[str, ...]) -> Capability:
    """The ``ncbi.resolve_name`` capability (organism name -> core + lineage)."""
    return Capability(
        id=RESOLVE_NAME,
        consumes=frozenset({ORGANISM_NAME}),
        produces=NAME_CORE_OUTPUTS | LINEAGE_OUTPUTS,
        output_groups=(
            OutputGroup(id="core", outputs=NAME_CORE_OUTPUTS),
            OutputGroup(id="lineage", outputs=LINEAGE_OUTPUTS),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
        always_computed_groups=frozenset({"core"}),  # core is computed for every answer
    )


def describe_taxon_capability(*, backends: tuple[str, ...]) -> Capability:
    """The ``ncbi.describe_taxon`` capability (tax id -> core + lineage)."""
    return Capability(
        id=DESCRIBE_TAXON,
        consumes=frozenset({TAXON_ID}),
        produces=TAXID_CORE_OUTPUTS | LINEAGE_OUTPUTS,
        output_groups=(
            OutputGroup(id="core", outputs=TAXID_CORE_OUTPUTS),
            OutputGroup(id="lineage", outputs=LINEAGE_OUTPUTS),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
        always_computed_groups=frozenset({"core"}),  # core is computed for every answer
    )


CHILDREN_OUTPUTS = frozenset({TAXON_ID, CHILDREN_COUNT, CHILDREN_RECORDS})


def list_children_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.list_children``: a taxid -> its descendant taxids of a given rank.

    Emits ``ncbi.taxon.id`` as a **set output** (the fan dimension), so a caller can
    fan out one child per descendant — "genus -> all species, each drillable". The
    ``rank`` parameter (default ``species``) selects which descendant rank to return.
    Local dump or NCBI Datasets ``dataset_report?children=true`` walks the subtree.
    """
    return Capability(
        id=LIST_CHILDREN,
        consumes=frozenset({TAXON_ID}),
        produces=CHILDREN_OUTPUTS,
        output_groups=(OutputGroup(id="children", outputs=CHILDREN_OUTPUTS),),
        set_outputs=frozenset({TAXON_ID}),
        lists=frozenset({CHILDREN_RECORDS}),
        parameters=(
            Parameter(
                name="rank",
                type="string",
                default="species",
                description="Descendant rank to return (e.g. species, genus, strain).",
            ),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


LIST_GENOMES_OUTPUTS = frozenset({GENOME_ACCESSION, ASSEMBLY_COUNT, ASSEMBLY_RECORDS})
ASSEMBLY_GROUP = frozenset(
    {
        ASSEMBLY_TITLE,
        ASSEMBLY_LEVEL,
        ASSEMBLY_ORGANISM,
        ASSEMBLY_DETAIL,
        CHECKM_COMPLETENESS,
        CHECKM_CONTAMINATION,
    }
)
SEQUENCES_GROUP = frozenset({SEQUENCE_RECORDS, SEQUENCE_COVERAGE})


def list_genomes_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.list_genomes``: a taxid -> its genome assembly accessions.

    Emits ``genome.accession`` as the set output (fan dimension) — "organism -> every
    assembly, each drillable" — plus a count and compact records. Parameters filter the
    live search (reference genomes only, a specific assembly level, annotated only).
    API-only: NCBI Datasets ``genome/taxon/{taxon}/dataset_report``.
    """
    return Capability(
        id=LIST_GENOMES,
        consumes=frozenset({TAXON_ID}),
        produces=LIST_GENOMES_OUTPUTS,
        output_groups=(OutputGroup(id="genomes", outputs=LIST_GENOMES_OUTPUTS),),
        set_outputs=frozenset({GENOME_ACCESSION}),
        # Records are capped at _CHILDREN_LIMIT; the count is the true total (all pages).
        totals={ASSEMBLY_RECORDS: ASSEMBLY_COUNT},
        parameters=(
            Parameter(
                name="reference_only",
                type="bool",
                default=False,
                description="Only NCBI reference/representative genomes.",
            ),
            Parameter(
                name="annotated_only",
                type="bool",
                default=False,
                description="Only assemblies that have annotation.",
            ),
            Parameter(
                name="assembly_level",
                type="string",
                description="Filter to a level: Complete Genome / Chromosome / Scaffold / Contig.",
            ),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


def describe_genome_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.describe_genome``: one genome accession -> its assembly detail.

    Two output groups folding two endpoints: ``assembly`` (the dataset_report — level,
    organism, stats, gene counts) and ``sequences`` (the per-sequence reports). API-only.
    """
    return Capability(
        id=DESCRIBE_GENOME,
        consumes=frozenset({GENOME_ACCESSION}),
        produces=ASSEMBLY_GROUP | SEQUENCES_GROUP,
        output_groups=(
            OutputGroup(id="assembly", outputs=ASSEMBLY_GROUP),
            OutputGroup(id="sequences", outputs=SEQUENCES_GROUP),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


RESOLVE_GENE_OUTPUTS = frozenset({GENE_ID, GENE_SYMBOL, GENE_NAME, GENE_ORGANISM})
GENE_SUMMARY_GROUP = frozenset(
    {GENE_SYMBOL, GENE_NAME, GENE_TYPE, GENE_ORGANISM, GENE_DETAIL, GENE_LOCATIONS}
)
GENE_SEQUENCES_GROUP = frozenset({GENE_SEQUENCES, GENE_PROTEIN_SEQUENCES})
MAP_TO_GENE_OUTPUTS = frozenset({GENE_ID, GENE_SYMBOL})
PROTEIN_OUTPUTS = frozenset({PROTEIN_SEQUENCE, PROTEIN_NAME, PROTEIN_ORGANISM})
TAXON_NAMES_OUTPUTS = frozenset({TAXON_NAMES})
GENE_PRODUCTS_GROUP = frozenset({GENE_PRODUCTS, GENE_PRODUCT_COVERAGE})
ORTHOLOG_OUTPUTS = frozenset({GENE_ID, ORTHOLOG_COUNT, ORTHOLOG_RECORDS})


def resolve_gene_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.resolve_gene``: a gene symbol (+ taxon) -> its NCBI gene id.

    Consumes ``protein.query`` (a gene symbol is a valid molecular query), so it shares
    the molecular entry point and gives a second path into the gene layer. The ``taxon``
    parameter disambiguates the species (default human, 9606). API-only:
    ``gene/symbol/{symbol}/taxon/{taxon}/dataset_report``.
    """
    return Capability(
        id=RESOLVE_GENE,
        consumes=frozenset({PROTEIN_QUERY}),
        produces=RESOLVE_GENE_OUTPUTS,
        output_groups=(OutputGroup(id="gene", outputs=RESOLVE_GENE_OUTPUTS),),
        parameters=(
            Parameter(
                name="taxon",
                type="string",
                default="9606",
                description="Taxid/name to disambiguate the species (default human).",
            ),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


def describe_gene_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.describe_gene``: one NCBI gene id -> its detail.

    Two output groups folding two endpoints: ``summary`` (dataset_report — symbol, name,
    type, organism, chromosomes, xrefs) and ``products`` (product_report — transcripts +
    proteins). API-only.
    """
    return Capability(
        id=DESCRIBE_GENE,
        consumes=frozenset({GENE_ID}),
        produces=GENE_SUMMARY_GROUP | GENE_PRODUCTS_GROUP | GENE_SEQUENCES_GROUP,
        output_groups=(
            OutputGroup(id="summary", outputs=GENE_SUMMARY_GROUP),
            OutputGroup(id="products", outputs=GENE_PRODUCTS_GROUP),
            OutputGroup(id="sequences", outputs=GENE_SEQUENCES_GROUP),
        ),
        lists=frozenset({GENE_LOCATIONS, GENE_SEQUENCES, GENE_PROTEIN_SEQUENCES}),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


def list_orthologs_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.list_orthologs``: one NCBI gene id -> its ortholog gene ids across taxa.

    Emits ``gene.ncbi.id`` as the set output (the fan dimension) — "this gene -> its
    ortholog in every species, each drillable". The ``taxon_filter`` parameter narrows
    to a clade. API-only: ``gene/id/{id}/orthologs``.
    """
    return Capability(
        id=LIST_ORTHOLOGS,
        consumes=frozenset({GENE_ID}),
        produces=ORTHOLOG_OUTPUTS,
        output_groups=(OutputGroup(id="orthologs", outputs=ORTHOLOG_OUTPUTS),),
        set_outputs=frozenset({GENE_ID}),
        # Records are capped at _CHILDREN_LIMIT; the count is the true total (all pages).
        totals={ORTHOLOG_RECORDS: ORTHOLOG_COUNT},
        parameters=(
            Parameter(
                name="taxon_filter",
                type="string",
                description="Restrict orthologs to this taxid/clade (e.g. 40674 mammals).",
            ),
        ),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


def map_to_gene_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.map_to_gene``: a RefSeq protein accession -> its NCBI gene id.

    Deterministic, one gene per accession. API-only: ``gene/accession/{accs}/dataset_report``,
    which echoes each answer's ``query``.
    """
    return Capability(
        id=MAP_TO_GENE,
        consumes=frozenset({REFSEQ_PROTEIN_ID}),
        produces=MAP_TO_GENE_OUTPUTS,
        output_groups=(OutputGroup(id="gene", outputs=MAP_TO_GENE_OUTPUTS),),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


def describe_protein_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.describe_protein``: a RefSeq protein accession -> its sequence, name and
    organism. API-only: ``protein/accession/{accs}/download`` (FASTA in a zip)."""
    return Capability(
        id=DESCRIBE_PROTEIN,
        consumes=frozenset({REFSEQ_PROTEIN_ID}),
        produces=PROTEIN_OUTPUTS,
        output_groups=(OutputGroup(id="sequence", outputs=PROTEIN_OUTPUTS),),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


def describe_taxon_names_capability(*, backends: tuple[str, ...]) -> Capability:
    """``ncbi.describe_taxon_names``: a taxid -> every name NCBI records for it.

    The scientific name, synonyms, informal and common names, each with its kind and
    authority. API-only: ``taxonomy/taxon/{taxons}/name_report``.
    """
    return Capability(
        id=DESCRIBE_TAXON_NAMES,
        consumes=frozenset({TAXON_ID}),
        produces=TAXON_NAMES_OUTPUTS,
        output_groups=(OutputGroup(id="names", outputs=TAXON_NAMES_OUTPUTS),),
        lists=frozenset({TAXON_NAMES}),
        backends=backends,
        max_batch_size=MAX_BATCH_SIZE,
    )


# What each consumed/produced type means — from the spec's [types] table, else
# weaverkit's key registry. Lets users find fields by meaning. Hand-maintained
# here (ncbi vocab is handwritten); `weaverkit verify` checks it against the spec.
TYPE_DESCRIPTIONS = {
    "gene.detail": "Full record of this gene — symbol, description, type, chromosomes, synonyms, xrefs.",
    "gene.location.records": "Where this gene lies in each annotated assembly — sequence, chromosome, start, end, strand.",
    "gene.name": "The full name of this gene.",
    "gene.protein.sequence.records": "The protein sequences this gene makes — RefSeq accession, isoform, amino acids.",
    "gene.sequence.records": "This gene's nucleotide sequence in each annotated assembly — location and bases.",
    "gene.ncbi.id": "NCBI Gene id for one gene.",
    "gene.organism": "The source organism of this gene.",
    "gene.ortholog.count": "How many orthologs this gene has across organisms.",
    "gene.ortholog.records": "This gene's orthologs — gene id, symbol, organism.",
    "gene.product.coverage": "Completion and observed/returned transcript counts for NCBI product reports.",
    "gene.product.records": "The transcripts and proteins this gene makes — accessions and names.",
    "gene.symbol": "A gene's official symbol, e.g. TP53 — joins gene databases.",
    "gene.type": "What kind of gene this is — protein_coding, ncRNA, pseudo, …",
    "genome.accession": "NCBI genome assembly accession (GCF_/GCA_) — the genome join key.",
    "genome.assembly.count": "How many genome assemblies exist for this organism.",
    "genome.assembly.detail": "Full detail of one assembly — submitter, dates, length/GC/N50, gene counts.",
    "genome.assembly.level": "How complete one assembly is — Complete Genome, Chromosome, Scaffold, or Contig.",
    "genome.assembly.organism": "The source organism of one genome assembly.",
    "genome.assembly.records": "Genome assemblies for this organism — accession, organism, level, RefSeq category.",
    "genome.assembly.title": "The name of one genome assembly.",
    "genome.checkm.completeness": "CheckM estimate of how complete one genome assembly is, in percent.",
    "genome.checkm.contamination": "CheckM estimate of contamination in one genome assembly, in percent.",
    "genome.sequence.coverage": "Completion and observed/returned record counts for NCBI sequence reports.",
    "genome.sequence.records": "The sequences in one genome — name, role, length, RefSeq/GenBank accession.",
    "ncbi.taxon.children_count": "How many child taxa this organism has at the requested rank.",
    "ncbi.taxon.children_records": "This organism's child taxa — taxid, name, rank.",
    "ncbi.taxon.history": "Requested/current taxid, merge chain, deletion and dump history availability.",
    "ncbi.taxon.id": "NCBI Taxonomy id for one organism — the main organism join key.",
    "ncbi.taxon.names": "Every name NCBI records for this taxon — scientific, synonyms, informal and common names, with authority.",
    "ncbi.taxon.lineage": "An organism's ranked lineage, from species up to root.",
    "ncbi.taxon.match_type": "How the name resolved to this taxid — exact, synonym, fuzzy, or taxid.",
    "ncbi.taxon.parent_id": "The parent taxon of this organism.",
    "ncbi.taxon.rank": "An organism's taxonomic rank, e.g. species or genus.",
    "ncbi.taxon.review_required": "Flag: the name match was ambiguous.",
    "ncbi.taxon.species_id": "The species-rank taxid for an organism (a strain/subspecies climbs to its species) — the join key for species-level datasets.",
    "organism.name": (
        "The text you start from — an organism name, scientific or common, that NCBI "
        "resolves (use organism.scientific_name when you already have the exact scientific "
        "name)."
    ),
    "organism.scientific_name": "An organism's canonical scientific name — joins clade-keyed datasets.",
    "protein.query": "The text you start from — a gene symbol, protein name, or accession.",
    "refseq.protein.id": "NCBI RefSeq protein accession (NP_/XP_) for one protein.",
    "refseq.protein.name": "The name NCBI gives one RefSeq protein.",
    "refseq.protein.organism": "The source organism of one RefSeq protein.",
    "refseq.protein.sequence": "The amino-acid sequence of one RefSeq protein.",
}


# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's
# key table. Lets results be written as CURIEs.
TYPE_STANDARDS = {
    "gene.ncbi.id": TypeStandard(prefix="NCBIGene", category="biolink:Gene", text=False),
    "gene.symbol": TypeStandard(prefix="", category="", text=True),
    "genome.accession": TypeStandard(prefix="ncbi.assembly", category="biolink:Genome", text=False),
    "ncbi.taxon.id": TypeStandard(prefix="NCBITaxon", category="biolink:OrganismTaxon", text=False),
    "ncbi.taxon.parent_id": TypeStandard(
        prefix="NCBITaxon", category="biolink:OrganismTaxon", text=False
    ),
    "ncbi.taxon.rank": TypeStandard(prefix="", category="", text=True),
    "ncbi.taxon.species_id": TypeStandard(
        prefix="NCBITaxon", category="biolink:OrganismTaxon", text=False
    ),
    "organism.name": TypeStandard(prefix="", category="", text=True),
    "organism.scientific_name": TypeStandard(prefix="", category="", text=True),
    "protein.query": TypeStandard(prefix="", category="", text=True),
    "refseq.protein.id": TypeStandard(prefix="refseq", category="biolink:Protein", text=False),
}

# How each API backend's provider wants to be asked — from [backend.<name>]
# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).
REQUEST_POLICIES = {
    "api": RequestPolicy(
        rate=3,
        rate_with_key=10,
        max_in_flight=4,
        chunk_size=250,
        retry_attempts=4,
        retry_statuses=(429, 500, 502, 503, 504),
        max_retry_wait=60.0,
        policy_url="https://github.com/ncbi/datasets#rate-limits",
    ),
}


def build_manifest(*, backends: tuple[str, ...]) -> WeaverManifest:
    """The NCBI weaver manifest, declaring each capability for the wired backends.

    Genome/gene capabilities are API-only (they hit the live NCBI
    Datasets service), so they appear only when the ``api`` backend is wired.
    """
    capabilities = [
        resolve_name_capability(backends=backends),
        describe_taxon_capability(backends=backends),
    ]
    if "local" in backends:
        capabilities.append(
            Capability(
                id=DESCRIBE_TAXON_HISTORY,
                consumes=frozenset({TAXON_ID}),
                produces=frozenset({"ncbi.taxon.history"}),
                output_groups=(
                    OutputGroup(id="history", outputs=frozenset({"ncbi.taxon.history"})),
                ),
                backends=("local",),
                max_batch_size=MAX_BATCH_SIZE,
            )
        )
    capabilities.append(list_children_capability(backends=backends))
    if "api" in backends:
        capabilities.append(list_genomes_capability(backends=("api",)))
        capabilities.append(describe_genome_capability(backends=("api",)))
        capabilities.append(resolve_gene_capability(backends=("api",)))
        capabilities.append(describe_gene_capability(backends=("api",)))
        capabilities.append(list_orthologs_capability(backends=("api",)))
        capabilities.append(map_to_gene_capability(backends=("api",)))
        capabilities.append(describe_taxon_names_capability(backends=("api",)))
        capabilities.append(describe_protein_capability(backends=("api",)))
    return WeaverManifest(
        weaver_id=WEAVER_ID,
        version=WEAVER_VERSION,
        title=WEAVER_TITLE,
        provenance=PROVENANCE,
        type_descriptions=dict(TYPE_DESCRIPTIONS),
        type_standards=dict(TYPE_STANDARDS),
        capabilities=tuple(capabilities),
    )
