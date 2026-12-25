# AGORA2 / VMH: capability matrix (#463, #479)

Checked 2026-12-25. Calls in [`weavers/agora_weaver/upstream.toml`](../../../../weavers/agora_weaver/upstream.toml).

AGORA is local data, built from the AGORA2 SBML archive; single models come from VMH's
service. VMH's services are listed from its [API migration page](https://vmh.life/apiMigration)
(VMH asks bulk and repeated extraction to use its REST API or SPARQL). **11 entries**:
2 used, **1 add**, 4 later, 4 skip.

| Decision | What |
| --- | --- |
| used | the AGORA2 SBML archive; one model's SBML |
| **add** | **a microbe's carbon sources and fermentation products** (VMH fermentation handler) |
| later | body sites, reaction formulas, metabolites, SPARQL |
| skip | the same models as MATLAB files, a microbe's reactions (the models carry them), model statistics, VMH's human-metabolism handlers |

Competitors: none of the tools checked covers AGORA2 or VMH.

Literature: Heinken et al. 2023, *Genome-scale metabolic reconstruction of 7,302 human
microorganisms for personalized medicine*, Nature Biotechnology 41:1320–1331.
doi:10.1038/s41587-022-01628-0.

## Add list for #479

1. A microbe's carbon sources and fermentation products (`getFermentationHandler`).
