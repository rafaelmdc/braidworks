# UniProt: capability matrix (#463, #465)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/uniprot_weaver/upstream.toml`](../../../../weavers/uniprot_weaver/upstream.toml).

## Calls

UniProt publishes one API definition per service (UniProtKB, ID mapping, UniRef, UniParc,
proteomes, UniSAVE); the support services (taxonomy, keywords, diseases, locations,
citations, databases, annotation rules) publish none and are listed by hand. **63 calls**:
5 used, **1 add**, 16 later, 41 skip.

| Decision | What |
| --- | --- |
| used | UniProtKB search (resolve and describe), ID mapping (run, status, results) |
| **add** | **an accession's status**: merged, demerged or deleted (UniSAVE) |
| later | UniRef clusters, UniParc sequences, proteomes, gene-centric isoforms, version history, publications, keywords, diseases, locations |
| skip | download (stream) forms, single-entry forms of the batched search, NCBI-mirrored taxonomy, citations, annotation rules |

## Fields

`describe_protein` returns the name, gene, organism, review status, function, length and
sequence, and annotation records with UniProt's comments (function, subcellular location,
disease) and features (domains, sites). That covers what protein analyses take from
UniProt. Keywords and cross references are not returned as fields; cross references are
reached through `map_from_accession`.

## Competitors

BioServices has a UniProt module (search with chosen columns); MyGene.info builds on UniProt;
ToolUniverse has UniProt tools (UniProtKB, UniRef, UniParc, per its catalog). TogoID converts
UniProt accessions, isoforms, mnemonics and proteomes.

## Literature

- The UniProt Consortium 2025, *UniProt: the Universal Protein Knowledgebase in 2025*,
  Nucleic Acids Research 53(D1):D609–D617. doi:10.1093/nar/gkae1010. Describes the 2025
  restriction of UniProtKB's unreviewed entries to reference proteomes, which is why
  accession status matters.

## Add list for #465

1. An accession's status, merged, demerged or deleted (`GET /unisave/{accession}/status`).
