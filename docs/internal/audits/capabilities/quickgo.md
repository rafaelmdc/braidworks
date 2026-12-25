# QuickGO: capability matrix (#463, #468)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/quickgo_weaver/upstream.toml`](../../../../weavers/quickgo_weaver/upstream.toml).

## Calls

QuickGO's API docs load one definition per service (found in the page's
`moduleMapping.json`): ontology and gene products are read from theirs; the annotation
service's definition comes back empty, so its five calls are listed by hand. **47 calls**:
5 used, **1 add**, 27 later, 14 skip.

| Decision | What |
| --- | --- |
| used | annotation search (a protein's GO terms, a term's gene products), GO terms by id, their ancestors, complete records and paths |
| **add** | **GO slims**: map a protein's terms to a short, broad set; how annotation results are usually summarised |
| later | children and descendants, term history and former ids (for terms in older papers), cross references, search by words, ECO evidence terms, annotation statistics, co-occurring terms |
| skip | curator tools (annotation extensions, constraints, guidelines), images, the whole ontology, file downloads |

## Competitors

BioServices has a QuickGO module; ToolUniverse has QuickGO and Gene Ontology tool groups;
biomaRt returns GO ids as gene attributes.

## Literature

- The Gene Ontology Consortium 2023, *The Gene Ontology knowledgebase in 2023*, Genetics
  224(1):iyad031. doi:10.1093/genetics/iyad031.

## Add list for #468

1. GO slims: map a protein's GO terms to a slim (`GET /ontology/go/slim`).
