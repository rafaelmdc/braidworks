# STRING: capability matrix (#463, #470)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/string_weaver/upstream.toml`](../../../../weavers/string_weaver/upstream.toml).

## Calls

STRING publishes no API definition; its 20 calls are listed by hand from its
[API documentation](https://string-db.org/help/api/): 2 used, 10 later, 8 skip.

| Decision | What |
| --- | --- |
| used | map identifiers to STRING ids; a protein's interaction partners |
| later | the network among a set of proteins, enrichment, PPI enrichment, set descriptions (whether Braidworks runs set-level analyses is #481); functional terms (QuickGO and UniProt give them); homology |
| skip | images and figures, website links, API keys, job housekeeping, the version (the watch reads it) |

## Parameters and fields: the add

`list_interactions` takes `network_type` with `functional` and `physical`. STRING 12.5 adds
**`regulatory`**: directed rows (source to target) with a regulatory sign, built from
experimental, database and text-mining evidence. **Add** it as a third value, with the
direction and sign in the interaction records. The records already carry STRING's
evidence channels (neighbourhood, fusion, co-occurrence, experiments, databases, text
mining).

## Competitors

BioServices has a STRING module; ToolUniverse has STRING tools; BioContextAI's
knowledgebase server reaches STRING.

## Literature

- Szklarczyk et al. 2025, *The STRING database in 2025: protein networks with
  directionality of regulation*, Nucleic Acids Research 53(D1):D730–D737.
  doi:10.1093/nar/gkae1113. Introduces the regulatory network and the three network types.

## Add list for #470

1. The regulatory network: `network_type = "regulatory"` for `list_interactions`, with each
   interaction's direction and sign.
