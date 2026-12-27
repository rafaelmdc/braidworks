# Capability audit: summary (#462, #463)

Checked 2026-12-23 to 2026-12-25. For each source: every call its provider offers, in
`weavers/<source>_weaver/upstream.toml`, and a page here with fields, competitors and
literature. What was read, and where: [sources-checked.md](sources-checked.md).

## Per source

| Source | Calls | Used | Add | Later | Skip | Adds (now built) |
| --- | --- | --- | --- | --- | --- | --- |
| [NCBI](ncbi.md) | 111 | 14 | 0 | 32 | 65 | gene from a RefSeq accession; every name a taxon has had; gene and protein sequences; *fields:* gene position, CheckM genome quality |
| [UniProt](uniprot.md) | 63 | 5 | 0 | 16 | 42 | an accession's status (merged, deleted) |
| [PDBe](pdbe.md) | 197 | 9 | 0 | 71 | 117 | small molecules bound to a protein |
| [AlphaFold DB](alphafold.md) | 10 | 2 | 0 | 7 | 1 | AlphaMissense variant-effect scores |
| [QuickGO](quickgo.md) | 48 | 7 | 0 | 27 | 14 | GO slims |
| [Reactome](reactome.md) | 126 | 6 | 0 | 16 | 104 | the reactions a protein takes part in |
| [STRING](string.md) | 20 | 2 | 0 | 10 | 8 | *parameter:* the regulatory network type |
| [GTDB](gtdb.md) | 43 | 5 | 0 | 8 | 30 | a taxon's names in earlier releases |
| [BacDive](bacdive.md) | 10 | 5 | 0 | 0 | 5 | strains for a 16S accession; *fields:* isolation source, antibiotic resistance |
| [Disbiome](disbiome.md) | 6 | 4 | 0 | 0 | 2 | none |
| [GMrepo](gmrepo.md) | 14 | 5 | 0 | 5 | 4 | a phenotype's taxa, from data already crawled (both GMrepo calls for it answer empty) |
| [FAPROTAX](faprotax.md) | 2 | 1 | 0 | 0 | 1 | none |
| [MONDO](mondo.md) | 11 | 2 | 0 | 1 | 8 | whether a disease is rare |
| [Wikidata](wikidata.md) | 76 | 2 | 0 | 3 | 71 | *field:* a taxon's identifiers in other databases |
| [Wikipedia](wikipedia.md) | 13 | 1 | 0 | 2 | 10 | none |
| [AGORA2 / VMH](agora.md) | 11 | 3 | 0 | 4 | 4 | a microbe's carbon sources and fermentation products |
| **Total** | **761** | **73** | **0** | **202** | **486** | every add built (#594–#603); counts read from each `upstream.toml` |

Most skips are website support (diagrams, images, widgets), file downloads of reports we
already read, single-entry forms of batched calls, and editing or curator tools.

## Across competitors

| Tool | Reaches of our sources | It has, Braidworks lacks | Braidworks has, it lacks |
| --- | --- | --- | --- |
| ToolUniverse | 15 of 16, one tool each (all but FAPROTAX, AGORA) | Reactome's enrichment analysis; many more sources (Ensembl, RCSB, SRA, variation, AMR, KEGG) | routes across sources from one query; provenance and citations per value; review of ambiguous matches; local data for large batches |
| BioServices | 7 (NCBI E-utilities, UniProt, PDB/PDBe, QuickGO, Reactome, STRING) | KEGG, ChEMBL and other services; sequence downloads | the microbiome sources; cross-source routes; provenance |
| gget | NCBI virus, PDB | sequences (`seq`), BLAST, Enrichr enrichment, expression (ARCHS4, Bgee) | everything outside Ensembl and its modules |
| MyGene.info | gene annotation built from NCBI, Ensembl, UniProt | gene coordinates and annotation from one call | the other entity types; provenance per value |
| biomaRt | Ensembl only (NCBI gene ids, GO ids as attributes) | gene coordinates (`chromosome_name`, `start_position`) and sequences | non-Ensembl sources |
| TogoID | identifier conversion for NCBI, UniProt, PDB, GO, Reactome, MONDO, MeSH, HGNC | conversion among many more identifier types | data beyond identifiers |
| BioMCP | none of ours | clinical trials, variants, articles | all of ours |
| BioContextAI | STRING, Reactome | an MCP registry of 91 servers | provenance; the microbiome sources |

Three gaps recur across competitors:
1. **Sequences** (gget, biomaRt, BioServices). UniProt already returns a protein's
   sequence (`protein.sequence`); NCBI's gene and RefSeq protein sequences are now adds (#464).
2. **Enrichment analysis** (ToolUniverse via Reactome, gget via Enrichr, STRING's own).
   Whether Braidworks runs analyses is #481.
3. **Sources Braidworks does not have** (Ensembl, KEGG, ChEMBL). #480, checked against
   the ablation candidates (#392) first.

## What comes next

Each source's add list was on its issue (#464–#479); all are built and merged (#594–#603). Once built, an add's calls count as *used*, so the Add column is now 0.
