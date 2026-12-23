# AlphaFold DB: capability matrix (#463, #467)

Checked 2026-12-23. Every call, with its decision and reason, is in
[`weavers/alphafold_weaver/upstream.toml`](../../../../weavers/alphafold_weaver/upstream.toml).

## Calls

The AlphaFold DB API offers **10 calls**: 1 used, **1 add**, 7 later, 1 skip.

| Decision | What |
| --- | --- |
| used | `GET /prediction/{qualifier}`: a protein's models, read by all three capabilities |
| **add** | **AlphaMissense variant-effect scores** for a protein's residues (`/annotations`); the model record already links them |
| later | predicted complexes, search by sequence, kinase and phosphorylation predictions |
| skip | the 3D-Beacons summary of the same models |

## Fields

The model record also carries the sequence, version history and confidence fractions.
Braidworks exposes the model id, mean pLDDT, the confidence bands, the model and PAE files
and the version, which covers what structure analyses take from it.

## Competitors

ToolUniverse has an AlphaFold tool group (per its catalog). gget's README, as read, lists no
AlphaFold module; its full module list could not be read. BioServices does not cover
AlphaFold DB.

## Literature

- Varadi et al. 2024, *AlphaFold Protein Structure Database in 2024: providing structure
  coverage for over 214 million protein sequences*, Nucleic Acids Research 52(D1):D368–D375.
  doi:10.1093/nar/gkad1011.

## Add list for #467

1. AlphaMissense variant-effect scores for a protein (`GET /annotations/{qualifier}.json`).
