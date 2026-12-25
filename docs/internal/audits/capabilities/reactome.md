# Reactome: capability matrix (#463, #469)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/reactome_weaver/upstream.toml`](../../../../weavers/reactome_weaver/upstream.toml).

## Calls

Reactome's Content Service offers **126 calls**: 5 used, **1 add**, 16 later, 104 skip.
Most serve the website: diagrams, image and file exports, icons, curators, search widgets.

| Decision | What |
| --- | --- |
| used | a protein's pathways, entries by id, an event's participants, a pathway's contained events, the database version |
| **add** | **the reactions a protein takes part in**, linking a protein straight to `reaction.reactome.id` |
| later | a pathway's ancestors (its top-level pathway), orthology, free-text search, complexes, disease annotations, cross references |
| skip | website diagrams, exports and widgets; other forms of lookups we make; bulk lists; IntAct interactions (STRING covers interactions) |

## Not in this API: the Analysis Service

Reactome's pathway **enrichment analysis** is a separate service, not part of the Content
Service listed above. ToolUniverse exposes it. Whether Braidworks should run analyses at
all is #481's decision, so it is not counted here.

## Competitors

BioServices has a Reactome module; ToolUniverse has Reactome tool groups for content,
analysis and interactors; BioContextAI's knowledgebase server reaches Reactome.

## Literature

- Milacic et al. 2024, *The Reactome Pathway Knowledgebase 2024*, Nucleic Acids Research
  52(D1):D672–D678. doi:10.1093/nar/gkad1025.

## Add list for #469

1. The reactions a protein takes part in (`GET /data/mapping/{resource}/{identifier}/reactions`).
