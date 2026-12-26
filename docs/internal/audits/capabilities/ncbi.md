# NCBI: capability matrix (#463, #464)

Checked 2026-12-23. Every call NCBI Datasets offers, with its decision and reason, is in
[`weavers/ncbi_weaver/upstream.toml`](../../../../weavers/ncbi_weaver/upstream.toml); this page
summarises it and adds what the file cannot hold: fields, competitors and literature.

## Calls

NCBI Datasets v2 offers **111 calls**: 10 used, **3 add**, 34 later, 64 skip.

| Decision | Calls | What |
| --- | --- | --- |
| used | 10 | taxonomy reports and name suggestions, genome and sequence reports, gene reports, products, orthologs |
| **add** | 5 | a gene from a **RefSeq accession** (links `refseq.protein.id`, which UniProt already maps); **every name a taxon has had** (synonyms, common names; GET and POST); **gene and protein sequences** (FASTA; moved from later on 2026-12-26, the gap three competitors cover) |
| later | 32 | genes by locus tag; BioSample and BioProject reports; links; genome annotation; virus and organelle genomes; expression; culture collections |
| skip | 64 | zipped data packages (the same records come through the report calls), POST forms of calls we use, older forms of current calls, whole-taxon dumps, statistics, images, accession checks |

## Fields the used calls return but Braidworks does not expose

| Field | From | Decision |
| --- | --- | --- |
| a gene's position: chromosome, start, end, strand | gene `dataset_report` (`genomic_locations`) | **add**: what biomaRt (`chromosome_name`, `start_position`) and gget `info` give for a gene |
| a genome's CheckM completeness and contamination | genome `dataset_report` (`checkm_info`) | **add**: the standard measure of microbial genome quality (Parks et al. 2015) |
| a gene's summary text | gene `dataset_report` (`summary`) | later: descriptive text, nothing routes on it |
| a gene's Ensembl ids and Swiss-Prot accessions, as keys | gene `dataset_report` | later: carried today inside `gene.detail`; UniProt already routes gene id → accession |

## Competitors for this source

| Tool | What it exposes from NCBI (as documented) |
| --- | --- |
| ToolUniverse | tool groups for NCBI Gene, NCBI Datasets, Nucleotide, Variation, SRA and Pathogen AMR |
| BioServices | E-utilities (search, fetch, summary, link), BLAST, GEO; FASTA, GFF3 or GenBank by accession |
| gget | virus genomes (`virus`); BLAST |
| MyGene.info | gene annotation built from NCBI Entrez Gene, with Ensembl and UniProt |
| biomaRt | NCBI gene ids as an attribute of Ensembl genes |

Braidworks already covers what these use NCBI for in the protein and microbiome cases,
except gene positions and sequences (both now adds) and virus genomes (later).

## Literature

- O'Leary et al. 2024, *Exploring and retrieving sequence and metadata for species across
  the tree of life with NCBI Datasets*, Scientific Data. doi:10.1038/s41597-024-03571-y.
  The source's own description: gene, genome, virus and taxonomy reports and packages.
- Parks et al. 2015, *CheckM: assessing the quality of microbial genomes recovered from
  isolates, single cells, and metagenomes*, Genome Research 25(7):1043–1055.
  doi:10.1101/gr.186072.114. Why CheckM completeness and contamination are worth exposing.
- *Change of Plans: Overview of Bacterial Taxonomy, Recent Changes of Medical Importance,
  and Potential Areas of Impact*, 2023 (PubMed 37408854). Bacterial names change often,
  so older names in published tables need the synonyms report to resolve.

## Add list for #464

1. Gene from a RefSeq protein or nucleotide accession (`GET /gene/accession/{accessions}/dataset_report`).
2. Every name a taxon has had (`GET` and `POST /taxonomy/.../name_report`).
3. A gene's genomic position, from the gene report already called.
4. A genome's CheckM completeness and contamination, from the genome report already called.
5. Gene and protein sequences (`GET /gene/id/{gene_ids}/download`, `GET /protein/accession/{accessions}/download`).
