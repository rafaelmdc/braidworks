# Wikidata: capability matrix (#463, #477)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/wikidata_weaver/upstream.toml`](../../../../weavers/wikidata_weaver/upstream.toml).

## Calls

**76 calls**: Braidworks reads Wikidata through `api.php` (`wbgetentities`) and the SPARQL
query service, listed by hand; Wikidata's REST API (71 calls, from its definition) reaches
the same items. 2 used, 3 later, 71 skip.

| Decision | What |
| --- | --- |
| used | items by QID (`wbgetentities`); the SPARQL query service |
| later | find items by label (`wbsearchentities`, the REST search and suggest) |
| skip | the REST forms of reads we already make in batches; every editing call; lexemes |

## Fields: the add

`describe_taxon` already fetches each item's claims but exposes only its scientific-name
claims (in `wikidata.identity`). **Add** the taxon's **identifiers in other databases**,
from the same claims: GBIF (P846), iNaturalist (P3151), EOL (P830), ITIS (P815), IUCN
(P627). Wikidata is where these meet; no other source here links them. Later: IUCN
conservation status (P141).

## Competitors

ToolUniverse has a Wikidata SPARQL tool (a general query tool, per its catalog).

## Literature

- Waagmeester et al. 2020, *Wikidata as a knowledge graph for the life sciences*, eLife
  9:e52614. doi:10.7554/eLife.52614.

## Add list for #477

1. A taxon's identifiers in other databases (GBIF, iNaturalist, EOL, ITIS, IUCN), from the
   claims `describe_taxon` already reads.
