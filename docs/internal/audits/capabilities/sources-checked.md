# Capability audit: what was checked, and where (#463)

Working record for the capability matrix. Read 2026-12-23 unless noted. Each source's
table goes in its own file next to this one.

## Upstream APIs, from the providers' own definitions

| Source | Operations | Used by Braidworks | Definition |
| --- | --- | --- | --- |
| NCBI Datasets | 111 | 10 | `openapi3.docs.yaml` (YAML) |
| GTDB | 42 | 4 | `gtdb-api.ecogenomic.org/openapi.json` |
| AlphaFold DB | 10 | 1 | `alphafold.ebi.ac.uk/api/openapi.json` |
| UniProt (UniProtKB) | 3 | 1 | `rest.uniprot.org/uniprotkb/api/docs` (covers UniProtKB only) |
| Reactome | — | — | moved to `ContentService/openapi.json` (the old address is 404) |

Sources without a published definition (PDBe, QuickGO, STRING, BacDive, Disbiome,
GMrepo, MONDO, Wikidata, Wikipedia, AGORA/VMH, FAPROTAX) are compared with their
documentation pages instead.

## Competitors, per their documentation

| Tool | Covers among our sources | Read from |
| --- | --- | --- |
| ToolUniverse | NCBI (Gene, Datasets, Nucleotide), UniProt, PDBe, RCSB PDB, AlphaFold, QuickGO/GO, Reactome (content, analysis, interactors), STRING, GTDB, BacDive, Disbiome, GMrepo, MONDO, Wikidata, Wikipedia | tool catalog (category names verbatim; per-tool pages not yet read) |
| BioServices | NCBI (EUtils), UniProt, PDB, PDBe, QuickGO, Reactome, STRING | module list |
| TogoID | identifier conversion for NCBI Gene/Taxonomy/Assembly, UniProt, PDB, GO, Reactome, MONDO, MeSH, HGNC | dataset configuration |
| MyGene.info (BioThings) | gene annotation built from NCBI, Ensembl, UniProt | docs |
| biomaRt | Ensembl only; NCBI gene ids and GO ids as attributes | vignette |
| gget | NCBI Virus (`virus`), PDB (`pdb`); Ensembl-centred otherwise | README (module table incomplete) |
| BioMCP | none of ours named; clinical and variant sources | MCP tool reference |
| BioContextAI | STRING, Reactome (its knowledgebase server) | registry page |

**Not covered by any competitor checked:** FAPROTAX, AGORA/VMH.

**Closest competitor:** ToolUniverse, which reaches 15 of our 16 sources one tool at a
time. Its per-tool pages are read source by source in each table.
