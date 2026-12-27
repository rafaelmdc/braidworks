"""The shared-key registry — the canonical strand type_ids weavers may consume.

Reachability guardrail: a weaver is only useful if some other weaver produces a
type it consumes. By requiring every ``consumes`` entry to be a registered shared
key, an agent cannot accidentally build an "island" weaver keyed on a private,
unconnectable type. To add a genuinely new bridge key, add it here in the same PR
(a deliberate, reviewable act) — see docs/internal/weaver-roadmap.md §1 for the join model.
"""

from __future__ import annotations

from dataclasses import dataclass

from braidworks.core.capability import TypeStandard

# type_id -> one-line description (what it identifies / who produces it).
SHARED_KEYS: dict[str, str] = {
    "microbe.agora.reconstruction_id": "Release-qualified AGORA reconstruction ID; list_reconstructions produces and describe_reconstruction consumes it.",
    "microbe.bacdive.strain_id": "BacDive strain record integer ID; list_strains produces and describe_strain consumes it.",
    # Entry point
    "organism.name": "The text you start from — an organism name, scientific or common, that NCBI resolves (use organism.scientific_name when you already have the exact scientific name).",
    # Organism layer (ncbi_weaver / gtdb_weaver)
    "ncbi.taxon.id": "NCBI Taxonomy id for one organism — the main organism join key.",
    "ncbi.taxon.species_id": "The species-rank taxid for an organism (a strain/subspecies climbs to its species) — the join key for species-level datasets.",
    "organism.scientific_name": "An organism's canonical scientific name — joins clade-keyed datasets.",
    "ncbi.taxon.lineage": "An organism's ranked lineage, from species up to root.",
    "ncbi.taxon.rank": "An organism's taxonomic rank, e.g. species or genus.",
    "gtdb.taxon.id": "GTDB genome-based taxonomy id for one organism.",
    "wikidata.qid": "Wikidata item id (Qxxxx) for one taxon — joins Wikidata/Wikipedia datasets.",
    "wikipedia.title": "English Wikipedia article title for one taxon — the pageviews join key.",
    # Molecular layer (uniprot_weaver hinge + hubs)
    "protein.query": "The text you start from — a gene symbol, protein name, or accession.",
    "protein.uniprot.accession": "UniProt accession for one protein — the main protein join key.",
    "string.id": "Taxon-scoped STRING protein ID; produced by STRING interactions and UniProt mapping.",
    "gene.ncbi.id": "NCBI Gene id for one gene.",
    "gene.ensembl.id": "Ensembl gene id for one gene.",
    "gene.symbol": "A gene's official symbol, e.g. TP53 — joins gene databases.",
    "gene.hgnc.id": "HGNC id for one human gene.",
    "protein.ensembl.id": "Ensembl protein id for one protein.",
    "refseq.protein.id": "NCBI RefSeq protein accession (NP_/XP_) for one protein.",
    "nucleotide.insdc.accession": "INSDC nucleotide accession (GenBank/EMBL/DDBJ).",
    "go.term": "A Gene Ontology term id.",
    "enzyme.ec": "An Enzyme Commission (EC) number.",
    "chem.chebi.id": "A ChEBI chemical id.",
    "reaction.reactome.id": "Reactome reaction-like event stable identifier; produced by recursive pathway listing and consumed by describe_reaction.",
    "reaction.vmh.id": "Observed VMH reaction abbreviation; produced by AGORA list_reactions and consumed by describe_reaction.",
    "reaction.rhea.id": "A Rhea reaction id.",
    "pathway.reactome.id": "A Reactome pathway id.",
    "pathway.kegg.id": "A KEGG pathway id.",
    "protein.interpro.id": "An InterPro entry id.",
    "protein.pfam.id": "A Pfam family id.",
    "pdb.id": "A PDB / PDBe structure id.",
    "culture.collection.id": "Collection-prefix and strain number (e.g. DSM 2801); BacDive produces and consumes observed references with multiplicity.",
    "metagenome.run_id": "Observed sequencing run accession; produced and consumed by GMrepo run workflows.",
    "genome.accession": "NCBI genome assembly accession (GCF_/GCA_) — the genome join key.",
    "structure.alphafold.model_id": "Version-qualified AlphaFold entry (entryId@vN); produced by list_models, consumed by describe_prediction.",
    # Disease layer (mondo_weaver) — entry points + the unified disease join key
    "disease.mesh.id": "A MeSH descriptor id for a disease (e.g. D003093) — an entry point "
    "for disease-ontology lookups; produced by MeSH-coded microbe–disease datasets.",
    "disease.disbiome.id": "Provider disease identity produced by Disbiome and consumed by exact disease describe/reverse traversal.",
    "disease.meddra.id": "A MedDRA id for a disease (e.g. 10009888) — an entry point for "
    "disease-ontology lookups; produced by MedDRA-coded microbe–disease datasets (Disbiome).",
    "disease.name": "A disease name (e.g. 'ulcerative colitis') — a free-text entry point that "
    "resolves to a disease ontology term via label/synonym matching.",
    "disease.mondo.id": "MONDO Disease Ontology id for one disease — the unified disease "
    "join key that harmonizes MeSH / MedDRA / DOID / OMIM identities.",
}


# Catalog of produced *leaf/payload* outputs that are NOT join keys (nothing
# consumes them) — descriptive fields a weaver emits. Unlike SHARED_KEYS this is a
# naming catalog, not a reachability gate: membership grants no join-eligibility,
# it just keeps output names consistent across weavers (so we don't drift between
# e.g. ``ncbi.taxon.parent_id`` and ``ncbi.parent_taxon_id``). To make a leaf output
# a real join target, *promote* it into SHARED_KEYS (a deliberate edit). See
# weaverkit/docs/decisions.md (Decision F).
OUTPUT_KEYS: dict[str, str] = {
    "gtdb.genome.identity": "Observed GTDB genome-specific identity, distinct from species/tree assertions.",
    "gtdb.genome.quality": "Observed GTDB genome-specific quality, distinct from species/tree assertions.",
    "gtdb.genome.synonyms": "Observed GTDB genome-specific synonyms, distinct from species/tree assertions.",
    "gtdb.genome.history": "Observed GTDB genome-specific history, distinct from species/tree assertions.",
    "structure.pdb.entities": "Observed PDBe entities detail with provider identity and availability.",
    "structure.pdb.assemblies": "Observed PDBe assemblies detail with provider identity and availability.",
    "gtdb.taxon.releases": "GTDB names like this taxon used by earlier releases but not the current one — name, first and last release.",
    "go.slim.ids": "The GO slim terms a GO term falls under — broad terms that summarise it.",
    "protein.alphamissense.residues": "AlphaMissense per residue — position, amino acid, mean predicted pathogenicity (0–1).",
    "protein.alphamissense.detail": "Which AlphaFold model the AlphaMissense scores belong to, and where its full substitution table is.",
    "protein.ligand.ids": "PDB chemical component ids of every small molecule seen bound to this protein.",
    "protein.ligand.records": "Every small molecule seen bound to this protein — id, name, PDB entries, role.",
    "structure.pdb.ligands": "Observed PDBe ligands detail with provider identity and availability.",
    "structure.pdb.mappings": "Observed PDBe mappings detail with provider identity and availability.",
    "structure.pdb.residues": "Observed PDBe residues detail with provider identity and availability.",
    "structure.pdb.coordinates": "Observed PDBe coordinates detail with provider identity and availability.",
    "disease.ontology.external_mappings": "Release-matched typed SSSOM records and source provenance.",
    "go.reverse.annotations": "Observed exact-term reverse annotations, including negative evidence.",
    "go.reverse.coverage": "Bounded reverse annotation query pagination: pages retrieved, cap and why it stopped.",
    "go.term.hierarchy": "Source paths, ancestors, directional replacements and term history.",
    "pathway.reactome.evidence": "Observed Reactome curation, literature and inference assertions.",
    "pathway.reactome.reactions": "Recursive reaction-like event listing: every reaction, its count and source.",
    "reaction.reactome.records": "Every Reactome reaction a protein takes part in — id, name, class, species, disease flag.",
    "reaction.reactome.detail": "Source reaction participants, literature, curation and inference assertions.",
    "disease.ontology.definition": "Observed MONDO definition text; absent definitions remain unknown.",
    "disease.ontology.subsets": "The MONDO subsets a disease is tagged with — rare, nord_rare, clingen, obsoletion_candidate, …",
    "disease.mondo.rare": "Whether MONDO tags this disease as rare.",
    "disease.ontology.history": "MONDO current/obsolete status with observed replacement/consider targets and source release identity.",
    "wikidata.identity": "Requested/current QID, observed redirect and scientific-name source claims.",
    "wikidata.taxon.xrefs": "A taxon's ids in other databases (NCBI Taxonomy, GBIF, iNaturalist, EOL, ITIS), keyed by Bioregistry prefix.",
    "wikidata.localized": "Localized label/description with requested and actual language plus explicit English fallback.",
    "microbe.agora.reconstruction": "One release-qualified model's source taxid/genome associations.",
    "microbe.agora.reconstructions": "Every reconstruction record for this organism from the bundled crosswalk.",
    "microbe.agora.fermentation_products": "What a microbe's fermentation produces, per VMH — metabolite id and name.",
    "microbe.agora.carbon_sources": "The carbon sources a microbe uses, per VMH — metabolite id and name.",
    "microbe.agora.coverage": "AGORA crosswalk release and lookup scope.",
    "microbe.agora.genome_listing": "Exact model-to-assembly source associations from the pinned crosswalk.",
    "microbe.agora.reaction_listing": "Processed-model reaction repertoire with full fan and database source identity.",
    "reaction.vmh.record": "VMH reaction annotation and observed model membership with database provenance.",
    "microbe.agora.artifact": "Observed local SBML structural status; release verification and remote availability remain explicit.",
    "go.term.relations": "Observed typed term children and obsoletion; parents/replacements not inferred.",
    "pathway.reactome.hierarchy": "Direct observed hasEvent children with distinct pathway/reaction types.",
    "pathway.reactome.participants": "Typed provider participant references with numeric IDs scoped to observed release.",
    "ncbi.taxon.history": "Requested/current taxid, merge chain, deletion and dump history availability.",
    "microbe.bacdive.strain": "One exact BacDive strain's taxonomy, source traits and observed collection/genome references.",
    "microbe.bacdive.identifier_evidence": "Raw collection/genome reference evidence and unparsed tokens; no guessed aliases or accession versions.",
    "microbe.bacdive.isolation_categories": "Where a strain was isolated, as BacDive's category paths (e.g. Host > Mollusca).",
    "microbe.bacdive.antibiotic_resistance": "A strain's antibiotic resistance tests — substance, resistant or sensitive, concentration.",
    "microbe.bacdive.strain_coverage": "Strain listing scope: input, source endpoint and what the listing covers.",
    "gtdb.genome.representative": "Selected species representative accession with source/release provenance; not necessarily the input strain.",
    "microbe.abundance.run_listing": "Acquired GMrepo runs and exact metadata filters with retained-scope coverage.",
    "microbe.abundance.run": "One acquired GMrepo sequencing run, metadata and taxonomic profile evidence.",
    "microbe.abundance.taxon_listing": "The taxa found in one phenotype's gut metagenomes — prevalence and abundance, most prevalent first.",
    "microbe.abundance.phenotype_listing": "Observed source MeSH phenotype identities for a taxon.",
    "microbe.abundance.run_metadata": "Observed bounded GMrepo run listing metadata with selection and profile acquisition coverage.",
    "microbe.ecology.evidence": "Ordered FAPROTAX rule operations, references and attributes; putative affiliation evidence.",
    "structure.pdb.quality": "Observed entry-level PDBe quality metrics with method, availability and missing-value semantics.",
    "wikipedia.pageviews.series": "Ordered observed monthly bins; absent months are not measured zero.",
    "wikipedia.pageviews.title": "Supplied English Wikipedia article key and explicit redirect policy.",
    "structure.alphafold.confidence": "Observed PAE/pLDDT references with model version, coverage and metric semantics.",
    "structure.alphafold.models": "Every observed AlphaFold model of this protein, with its record.",
    "structure.alphafold.model_coverage": "Model enumeration scope (API-only, or the archive sources scanned).",
    # wikidata_weaver / wikipedia_weaver leaf outputs
    "organism.vernacular_names": "Common (vernacular) names for one taxon, from Wikidata.",
    "wikidata.sitelinks": "Language/site links associated with a Wikidata taxon item.",
    "wikipedia.pageviews": "English-Wikipedia pageview subtotal; compare only matching measurement scopes.",
    "wikipedia.pageviews.measurement": "Pageview period, project, access, agent and observed/requested monthly-bin coverage.",
    # ncbi_weaver leaf outputs
    "ncbi.taxon.parent_id": "The parent taxon of this organism.",
    "ncbi.taxon.match_type": "How the name resolved to this taxid — exact, synonym, fuzzy, or taxid.",
    "ncbi.taxon.review_required": "Flag: the name match was ambiguous.",
    "ncbi.taxon.children_count": "How many child taxa this organism has at the requested rank.",
    "ncbi.taxon.children_records": "This organism's child taxa — taxid, name, rank.",
    # gtdb_weaver leaf output (gtdb.taxon.id is a shared join key — see SHARED_KEYS)
    "gtdb.lineage": "This organism's GTDB genome-based, rank-normalized lineage — "
    "an ordered list of {rank, name} from domain to species.",
    "gtdb.tree.rootpath": "This organism's path from the root of the GTDB reference tree "
    "to its species-representative leaf — an ordered list of [node_id, cumulative_depth]. "
    "Two paths give a patristic distance via their deepest shared node (gtdb_weaver.cophenetic).",
    # genome assembly outputs (ncbi_weaver list_genomes / describe_genome)
    "genome.assembly.count": "How many genome assemblies exist for this organism.",
    "genome.assembly.records": "Genome assemblies for this organism — accession, organism, level, RefSeq category.",
    "genome.assembly.title": "The name of one genome assembly.",
    "genome.assembly.level": "How complete one assembly is — Complete Genome, Chromosome, Scaffold, or Contig.",
    "genome.assembly.organism": "The source organism of one genome assembly.",
    "genome.assembly.detail": "Full detail of one assembly — submitter, dates, length/GC/N50, gene counts.",
    "genome.sequence.records": "The sequences in one genome — name, role, length, RefSeq/GenBank accession.",
    "genome.sequence.coverage": "Completion and observed/returned record counts for NCBI sequence reports.",
    "genome.checkm.completeness": "CheckM estimate of how complete one genome assembly is, in percent.",
    "genome.checkm.contamination": "CheckM estimate of contamination in one genome assembly, in percent.",
    # NCBI gene outputs (ncbi_weaver resolve_gene / describe_gene / list_orthologs)
    # (gene.symbol is a shared join key — see SHARED_KEYS — consumed by uniprot map_to_accession)
    "gene.name": "The full name of this gene.",
    "gene.type": "What kind of gene this is — protein_coding, ncRNA, pseudo, …",
    "gene.organism": "The source organism of this gene.",
    "gene.detail": "Full record of this gene — symbol, description, type, chromosomes, synonyms, xrefs.",
    "gene.product.records": "The transcripts and proteins this gene makes — accessions and names.",
    "gene.product.coverage": "Completion and observed/returned transcript counts for NCBI product reports.",
    "gene.ortholog.count": "How many orthologs this gene has across organisms.",
    "gene.ortholog.records": "This gene's orthologs — gene id, symbol, organism.",
    "gene.sequence.records": "This gene's nucleotide sequence in each annotated assembly — location and bases.",
    "gene.protein.sequence.records": "The protein sequences this gene makes — RefSeq accession, isoform, amino acids.",
    "refseq.protein.sequence": "The amino-acid sequence of one RefSeq protein.",
    "refseq.protein.name": "The name NCBI gives one RefSeq protein.",
    "refseq.protein.organism": "The source organism of one RefSeq protein.",
    "gene.location.records": "Where this gene lies in each annotated assembly — sequence, chromosome, start, end, strand.",
    "ncbi.taxon.names": "Every name NCBI records for this taxon — scientific, synonyms, informal and common names, with authority.",
    # microbe trait outputs (example_weaver / bacdive_weaver / future trait weavers)
    "microbe.trait.gram_stain": "This microbe's Gram stain — positive or negative.",
    "microbe.trait.records": "Selected strain identity, scope and raw phenotype evidence with conflicts.",
    "microbe.trait.optimum_temp": "The temperature this microbe grows best at.",
    "microbe.trait.metabolism": "How this microbe gets energy — aerobe, anaerobe, …",
    "microbe.trait.cell_shape": "This microbe's cell shape — rod, coccus, …",
    "microbe.trait.motility": "Whether this microbe can move.",
    "microbe.trait.spore_formation": "Whether this microbe forms spores.",
    "microbe.trait.oxygen_tolerance": "How this microbe relates to oxygen — aerobe, anaerobe, facultative, …",
    "microbe.trait.optimum_ph": "The pH this microbe grows best at.",
    # microbe ecological-function outputs (faprotax_weaver)
    "microbe.ecology.functional_groups": "FAPROTAX ecological/metabolic functional "
    "groups this microbe's clade is affiliated with (e.g. methanotrophy, nitrification, "
    "sulfate_respiration).",
    # microbe–disease association outputs (disbiome_weaver)
    "microbe.disease.identities": "Distinct Disbiome disease identities and observed MedDRA code/level; no name equivalence.",
    "microbe.disease.taxa": "Exact reverse disease association evidence, publications, rank and full observed taxid fan.",
    "disease.disbiome.record": "One provider disease identity with retained source records.",
    "microbe.disease.coverage": "Exact source taxid and reported rank; no ancestor or descendant inference.",
    "microbe.disease.names": "The diseases this microbe is linked to.",
    "microbe.disease.count": "How many distinct diseases this microbe is linked to (the length of microbe.disease.names).",
    "microbe.disease.experiment_count": "How many disease-association experiments mention this microbe (one disease can have several).",
    "microbe.disease.associations": "This microbe's disease links — disease, elevated/reduced, "
    "method, sample, host.",
    "microbe.disease.records": "Full Disbiome experiment rows linking this microbe to diseases.",
    # microbe abundance/ecology outputs (gmrepo_weaver) — measured from curated gut metagenomes
    "microbe.abundance.overview": "This microbe's global gut-metagenome abundance summary — "
    "percent of all samples it occurs in, its median relative abundance, and how many "
    "phenotypes it appears in (GMrepo).",
    "microbe.abundance.phenotype_names": "The gut-metagenome phenotypes (diseases/health) "
    "this microbe is reported prevalent in (GMrepo).",
    "microbe.abundance.count": "How many phenotypes this microbe has a GMrepo abundance record for (the length of microbe.abundance.phenotype_names).",
    "microbe.abundance.association_count": "How many GMrepo phenotype-association rows mention this microbe (a phenotype can have several).",
    "microbe.abundance.coverage": "GMrepo taxon association acquisition outcome and completeness.",
    "microbe.abundance.associations": "This microbe's per-phenotype abundance signal — mesh_id, "
    "phenotype, sample count, prevalence %, and median relative abundance (GMrepo).",
    "microbe.abundance.records": "Full GMrepo abundance rows for this microbe — the global "
    "overview plus every per-phenotype prevalence/abundance record.",
    "microbe.abundance.sample_profiles": "Per-run taxonomic profiles for a phenotype (GMrepo) — "
    "the sample × taxon relative-abundance matrix (run_id, ncbi_taxon_id, rank, relative_abundance) "
    "that feeds compositional co-occurrence inference (SparCC/SPIEC-EASI).",
    "microbe.metabolism.sbml": "The genome-scale metabolic model (AGORA2 SBML) for this microbe — "
    "a local path per reconstruction (lazily downloaded per model), the substrate for "
    "community-flux / seed-set metabolic-complementarity analysis.",
    # disease-ontology outputs (mondo_weaver) — the disease-side feature source
    "disease.ontology.name": "The MONDO term name for this disease.",
    "disease.ontology.mapping.records": "Observed MONDO mapping relations and source evidence.",
    "disease.ontology.parents": "This disease's direct is-a parents in MONDO — a list of "
    "{mondo_id, name}.",
    "disease.ontology.ancestors": "This disease's full is-a ancestor lineage in MONDO (up to "
    "the root), a list of {mondo_id, name} — the disease-hierarchy feature / similarity basis.",
    "disease.ontology.depth": "This disease's minimum is-a distance to a MONDO root "
    "(how specific the term is).",
    # AGORA2 metabolic-reconstruction outputs (agora_weaver)
    "microbe.metabolism.reconstruction": "This organism's AGORA2 genome-scale metabolic "
    "reconstruction(s) — a list of {reconstruction_id, gcf_id} (the source RefSeq genome).",
    "microbe.metabolism.reactions": "The reaction repertoire of this organism's AGORA2 "
    "reconstruction(s) — a list of {reconstruction_id, abbreviation, subsystem, ec, kegg, rhea}.",
    # uniprot_weaver leaf outputs (descriptive protein-entry fields)
    "protein.name": "This protein's recommended name.",
    "protein.gene": "The gene that codes for this protein.",
    "protein.organism": "The organism this protein comes from.",
    "protein.function": "What this protein does — UniProt's curated summary.",
    "protein.sequence": "Canonical UniProtKB entry amino-acid sequence; produced by describe_protein.",
    "protein.annotation.records": "Structured UniProtKB comments/features/references and observed evidence/release metadata.",
    "protein.length": "This protein's length in amino acids.",
    "protein.reviewed": "Whether this entry is reviewed (Swiss-Prot) or not (TrEMBL).",
    "protein.uniprot.status": "Whether this UniProt accession is active, or was merged, demerged or deleted.",
    "protein.uniprot.replaced_by": "The current UniProt accessions an inactive accession was merged or demerged into.",
    # UniProt ID-mapping outputs (uniprot_weaver map_to/from_accession)
    "protein.uniprot.mapping.count": "How many ids this protein mapped to.",
    "protein.uniprot.mapping.records": "The ids this protein mapped to — id plus reviewed/db.",
    "orthodb.group": "This protein's OrthoDB orthologous-group id.",
    "eggnog.group": "This protein's eggNOG orthologous-group id.",
    "chembl.id": "This protein's ChEMBL target id.",
    "drugbank.id": "DrugBank ids of the drugs that target this protein.",
    # protein-protein interaction outputs (string_weaver)
    "protein.interaction.partners": "Every protein this protein interacts with, most confident first.",
    "protein.interaction.count": "How many interaction partners this protein has in total (all of them, not only those listed).",
    "protein.interaction.coverage": "STRING request scope: network type, score threshold, species and request limit.",
    "protein.interaction.records": "This protein's interactions — partner, combined score, "
    "per-channel subscores.",
    # Gene Ontology annotation outputs (quickgo_weaver), grouped by GO aspect
    "go.molecular_function": "The molecular functions this protein is annotated with.",
    "go.biological_process": "The biological processes this protein takes part in.",
    "go.cellular_component": "Where in the cell this protein acts.",
    "go.count": "How many distinct GO terms are annotated to this protein (all of them; omitted when retrieval was incomplete).",
    "go.records": "Deduplicated GO term inventory — GO id, name, aspect.",
    "go.annotation.records": "Source annotation rows, retaining evidence, qualifiers and references.",
    "go.annotation.coverage": "Pagination coverage, source counts and page-cap completeness.",
    # one GO term's detail (quickgo_weaver describe_go_term — consumes go.term)
    "go.term.name": "The name of this GO term.",
    "go.term.aspect": "This GO term's aspect — molecular_function, biological_process, or cellular_component.",
    "go.term.definition": "What this GO term means.",
    "go.term.detail": "Full detail of this GO term — name, aspect, definition, synonyms.",
    # experimental-structure outputs (pdbe_weaver)
    "structure.pdb.ids": "Experimental PDB structures of this protein.",
    "structure.pdb.count": "How many PDB structures cover this protein.",
    "structure.pdb.records": "This protein's PDB structures — id, method, resolution, coverage.",
    # one PDB structure's detail (pdbe_weaver describe_structure — consumes pdb.id)
    "structure.pdb.title": "The title of one PDB structure.",
    "structure.pdb.method": "How one PDB structure was solved.",
    "structure.pdb.release_date": "When one PDB structure was released.",
    "structure.pdb.detail": "Full detail of one PDB structure — title, method, dates, authors.",
    # predicted-structure outputs (alphafold_weaver)
    "structure.alphafold.entry_id": "This protein's AlphaFold model id.",
    "structure.alphafold.mean_plddt": "The AlphaFold model's mean pLDDT confidence, 0–100.",
    "structure.alphafold.model_url": "Where to download this protein's AlphaFold model.",
    "structure.alphafold.pae_image_url": "The AlphaFold model's predicted-aligned-error plot.",
    "structure.alphafold.version": "Which AlphaFold model version this is.",
    "structure.alphafold.records": "Full AlphaFold model metadata — id, confidence, URLs.",
    # biological-pathway outputs (reactome_weaver)
    "pathway.reactome.names": "The Reactome pathways this protein takes part in.",
    "pathway.reactome.count": "How many Reactome pathways this protein is in.",
    "pathway.reactome.records": "This protein's Reactome pathways — stable id, name, in-disease flag.",
    # one Reactome pathway's detail (reactome_weaver describe_pathway — consumes pathway.reactome.id)
    "pathway.reactome.display_name": "The name of one Reactome pathway.",
    "pathway.reactome.species": "The species of one Reactome pathway.",
    "pathway.reactome.in_disease": "Whether one Reactome pathway is disease-associated.",
    "pathway.reactome.detail": "Full detail of one Reactome pathway — name, species, disease flag, type.",
}


def is_shared_key(type_id: str) -> bool:
    """Whether ``type_id`` is a registered, connectable shared key."""
    return type_id in SHARED_KEYS


def is_known_output(type_id: str) -> bool:
    """Whether ``type_id`` is a known output — a shared key or a catalogued leaf.

    Used for the (advisory, non-failing) output-name check: a produced type_id that
    is neither a shared key nor catalogued is a naming-drift risk worth flagging.
    """
    return type_id in SHARED_KEYS or type_id in OUTPUT_KEYS


@dataclass(frozen=True)
class KeyStandard:
    """Where a key sits in the shared identifier standards (#442).

    ``kind`` is ``"identifier"`` (a registered id space), ``"text"`` (a name or free
    text) or ``"value"`` (a structured or measured value). An identifier's ``prefix``
    is its CURIE prefix in the Biolink form when the Biolink model has one, else
    Bioregistry's preferred prefix; ``category`` is a Biolink class. An identifier with
    no registered prefix says why in ``reason``.
    """

    kind: str
    prefix: str = ""
    category: str = ""
    reason: str = ""

    def as_type_standard(self) -> TypeStandard | None:
        """The domain-neutral form a manifest carries (``None`` for plain values)."""
        if self.kind == "value":
            return None
        if self.kind == "text":
            return TypeStandard(text=True)
        return TypeStandard(prefix=self.prefix, category=self.category, reason=self.reason)


def _id(prefix: str, category: str = "") -> KeyStandard:
    return KeyStandard("identifier", prefix, category)


def _no_prefix(reason: str, category: str = "") -> KeyStandard:
    return KeyStandard("identifier", "", category, reason)


# A key named like this holds identifiers, so a new one must declare its standard.
IDENTIFIER_ENDINGS = (".id", ".ids", ".accession", ".group", "_id")

_TEXT = KeyStandard("text")
_VALUE = KeyStandard("value")
_TAXON = "biolink:OrganismTaxon"

# Every shared key, and every output key that holds identifiers. Checked against
# Bioregistry and the Biolink model by tests/test_key_standards.py.
KEY_STANDARDS: dict[str, KeyStandard] = {
    "microbe.agora.reconstruction_id": _no_prefix(
        "AGORA reconstructions have no registered identifier space."
    ),
    "microbe.bacdive.strain_id": _id("bacdive", _TAXON),
    "organism.name": _TEXT,
    "ncbi.taxon.id": _id("NCBITaxon", _TAXON),
    "ncbi.taxon.species_id": _id("NCBITaxon", _TAXON),
    "ncbi.taxon.parent_id": _id("NCBITaxon", _TAXON),
    "organism.scientific_name": _TEXT,
    "ncbi.taxon.lineage": _VALUE,
    "ncbi.taxon.rank": _TEXT,
    "gtdb.taxon.id": _id("gtdb", _TAXON),
    "wikidata.qid": _id("WIKIDATA"),
    "wikipedia.title": _TEXT,
    "protein.query": _TEXT,
    "protein.uniprot.accession": _id("UniProtKB", "biolink:Protein"),
    "string.id": _id("string", "biolink:Protein"),
    "gene.ncbi.id": _id("NCBIGene", "biolink:Gene"),
    "gene.ensembl.id": _id("ENSEMBL", "biolink:Gene"),
    "gene.symbol": _TEXT,
    "gene.hgnc.id": _id("HGNC", "biolink:Gene"),
    "protein.ensembl.id": _id("ENSEMBL", "biolink:Protein"),
    "refseq.protein.id": _id("refseq", "biolink:Protein"),
    "nucleotide.insdc.accession": _id("insdc", "biolink:NucleicAcidEntity"),
    "go.term": _id("GO"),
    "go.slim.ids": _id("GO"),
    "enzyme.ec": _id("EC", "biolink:MolecularActivity"),
    "chem.chebi.id": _id("CHEBI", "biolink:ChemicalEntity"),
    "reaction.reactome.id": _id("REACT", "biolink:MolecularActivity"),
    "reaction.vmh.id": _id("vmh.reaction", "biolink:MolecularActivity"),
    "reaction.rhea.id": _id("RHEA", "biolink:MolecularActivity"),
    "pathway.reactome.id": _id("REACT", "biolink:Pathway"),
    "pathway.kegg.id": _id("KEGG.PATHWAY", "biolink:Pathway"),
    "protein.interpro.id": _id("interpro", "biolink:ProteinFamily"),
    "protein.pfam.id": _id("PFAM", "biolink:ProteinFamily"),
    "pdb.id": _id("pdb"),
    "structure.pdb.ids": _id("pdb"),
    "protein.ligand.ids": _id("pdb.ligand", "biolink:ChemicalEntity"),
    "culture.collection.id": _no_prefix(
        "Values span many culture collections (DSM, ATCC, JCM ...), each with its own "
        "prefix, so one key cannot name one.",
        _TAXON,
    ),
    "metagenome.run_id": _id("insdc.run"),
    "genome.accession": _id("ncbi.assembly", "biolink:Genome"),
    "structure.alphafold.model_id": _no_prefix(
        "Bioregistry has no AlphaFold DB prefix yet; a candidate to propose."
    ),
    "structure.alphafold.entry_id": _no_prefix(
        "Bioregistry has no AlphaFold DB prefix yet; a candidate to propose."
    ),
    "disease.mesh.id": _id("MESH", "biolink:Disease"),
    "disease.disbiome.id": _no_prefix(
        "Disbiome's disease ids are internal to Disbiome and not registered.", "biolink:Disease"
    ),
    "disease.meddra.id": _id("MEDDRA", "biolink:Disease"),
    "disease.name": _TEXT,
    "disease.mondo.id": _id("MONDO", "biolink:Disease"),
    "orthodb.group": _id("orthodb", "biolink:GeneFamily"),
    "eggnog.group": _no_prefix(
        "Bioregistry marks eggNOG's prefix as deprecated and names no replacement.",
        "biolink:GeneFamily",
    ),
    "chembl.id": _id("CHEMBL.TARGET", "biolink:Protein"),
    "drugbank.id": _id("DRUGBANK", "biolink:Drug"),
}
