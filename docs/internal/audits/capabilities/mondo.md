# MONDO: capability matrix (#463, #476)

Checked 2026-12-25. Files in [`weavers/mondo_weaver/upstream.toml`](../../../../weavers/mondo_weaver/upstream.toml).

MONDO is local data, built from its release files. The `v2026-12-01` release has 29
files; Braidworks reads `mondo.obo` and, when the user supplies it, Mondo's SSSOM
mappings. Listed: 2 used, **1 add**, 3 later, 5 skip.

| Decision | What |
| --- | --- |
| used | `mondo.obo` (names, parents, ancestors, definitions, history, cross references); SSSOM mappings when supplied |
| **add** | **whether a disease is rare**: the rare-disease subset, tagged in the OBO file already read |
| later | the ClinGen subset, names in other languages, terms that may be obsoleted |
| skip | the same ontology in OWL, JSON, base, simple and table forms; release diffs and metadata |

Competitors: ToolUniverse has a Mondo tool group; TogoID converts MONDO ids; MyDisease.info
may build on MONDO (not confirmed).

Literature: Vasilevsky et al. 2022, *Mondo: Unifying diseases for the world, by the world*,
medRxiv preprint (not peer reviewed). doi:10.1101/2022.04.13.22273750.

## Add list for #476

1. Whether a disease is rare (subset membership from `mondo.obo`).
