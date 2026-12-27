# MONDO: capability matrix (#463, #476)

Checked 2026-12-25. Files in [`weavers/mondo_weaver/upstream.toml`](../../../../weavers/mondo_weaver/upstream.toml).

MONDO is local data, built from its release files. The `v2026-12-01` release has 29
files; Braidworks reads `mondo.obo` and, when the user supplies it, Mondo's SSSOM
mappings. Listed: 2 used, 1 later, 8 skip. The add, whether a disease is rare, is built from
`mondo.obo`'s subset tags (#603), which also cover the ClinGen subset and obsoletion candidates.

| Decision | What |
| --- | --- |
| used | `mondo.obo` (names, parents, ancestors, definitions, history, cross references); SSSOM mappings when supplied |
| built | **whether a disease is rare**, and every subset tag: from the OBO file already read |
| later | names in other languages |
| skip | the same ontology in OWL, JSON, base, simple and table forms; the rare, ClinGen and obsoletion-candidate files (the OBO's subset tags carry them); release diffs and metadata |

Competitors: ToolUniverse has a Mondo tool group; TogoID converts MONDO ids; MyDisease.info
may build on MONDO (not confirmed).

Literature: Vasilevsky et al. 2022, *Mondo: Unifying diseases for the world, by the world*,
medRxiv preprint (not peer reviewed). doi:10.1101/2022.04.13.22273750.

## Add list for #476

1. Whether a disease is rare (subset membership from `mondo.obo`).
