# PDBe: capability matrix (#463, #466)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/pdbe_weaver/upstream.toml`](../../../../weavers/pdbe_weaver/upstream.toml).

## Calls

PDBe documents **197 calls**: 8 used, **1 add**, 71 later, 117 skip. Its definition
describes version 2 of the API (`/pdbe/api/v2`); the unversioned paths Braidworks calls
return identical answers (checked on `pdb/entry/summary/1tup`).

| Decision | What |
| --- | --- |
| used | best structures for a protein (batched and single), entry summary, assemblies, molecules, ligands, quality scores, SIFTS mappings |
| **add** | **the small molecules bound to a protein** across its structures (PDBe-KB) |
| later | ligands as an entity (compound calls), domain mappings (Pfam, InterPro, CATH, SCOP), an entry's status (obsolete and superseded ids), publications, complexes, variants, Rfam |
| skip | single-entry forms of the batched calls, detailed validation tables, per-residue detail, viewer data (PISA, topology, 3D-Beacons, FunPDBe, LLM summaries), GO and EC (QuickGO and UniProt cover them) |

## Competitors

BioServices has PDB and PDBe modules; ToolUniverse has PDBe API, PDBe search and RCSB PDB
tool groups; gget fetches a structure file by PDB id (`pdb`).

## Literature

- Varadi et al. 2022, *PDBe-KB: collaboratively defining the biological context of
  structural data*, Nucleic Acids Research 50(D1):D534–D542. doi:10.1093/nar/gkab988.
  The aggregated, per-protein views the ligand call draws on.

## Add list for #466

1. The small molecules bound to a protein (`GET /uniprot/ligands/{uniprot_accession}`).
