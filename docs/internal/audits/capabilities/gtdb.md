# GTDB: capability matrix (#463, #471)

Checked 2026-12-23. Every call, with its decision and reason, is in
[`weavers/gtdb_weaver/upstream.toml`](../../../../weavers/gtdb_weaver/upstream.toml).

## Calls

The GTDB API offers **43 calls**: 4 used, **1 add**, 8 later, 30 skip. (It had 42 on
2026-12-19; `PUT /skani/job` is new.)

| Decision | What |
| --- | --- |
| used | name search and a taxon's representative genomes (taxonomy), a genome's card and taxonomic history |
| **add** | **a taxon's names in earlier releases** |
| later | searches across every release, species-cluster details, a taxon's children, marker genes, the advanced search |
| skip | bulk lists, statistics and plot data, file exports, ANI compute jobs, the service's own metadata |

Local data: Braidworks also builds GTDB's crosswalk and reference trees from the release
files (`braidworks setup gtdb`); those are not API calls.

## Competitors

ToolUniverse has a GTDB tool group (per its catalog; the per-tool page was not read). None
of the other tools checked covers GTDB.

## Literature

- Parks et al. 2022, *GTDB: an ongoing census of bacterial and archaeal diversity through a
  phylogenetically consistent, rank normalized and complete genome-based taxonomy*,
  Nucleic Acids Research 50(D1):D785–D794. doi:10.1093/nar/gkab776. The source's own
  description; it renames taxa between releases, which is why earlier names matter.

## Add list for #471

1. A taxon's names in earlier GTDB releases (`GET /taxon/{taxon}/previous-releases`).

Corrected 2026-12-25: the genomes of a GTDB taxon were listed as an add, but
`describe_gtdb_taxonomy` already calls that endpoint for a taxon's representatives; the
first version of the call-matching mistook it for the taxon search.
