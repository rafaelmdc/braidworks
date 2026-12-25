# BacDive: capability matrix (#463, #472)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/bacdive_weaver/upstream.toml`](../../../../weavers/bacdive_weaver/upstream.toml).

## Calls

BacDive publishes no API definition; its calls are listed by hand from its
[API page](https://api.bacdive.dsmz.de/): **10 calls**, 4 used, **1 add**, 5 skip.

| Decision | What |
| --- | --- |
| used | a strain's record; strains of a taxon; strains for a culture collection number; strains for a genome accession (all version 2) |
| **add** | **strains for a 16S rRNA sequence accession** |
| skip | the version 1 forms of the five calls: BacDive froze them at their April 2025 content, and new releases reach version 2 only |

BacDive needs no registration since February 2026.

## Fields: the second add

A strain record has about 820 field paths. Braidworks returns the whole record inside
`microbe.trait.records`, and seven traits as their own fields: Gram stain, cell shape,
motility, oxygen tolerance, spore formation, optimum temperature and pH. Two more are
worth their own fields:

| Field | Section | Decision |
| --- | --- | --- |
| isolation source categories (host, environment, site) | Isolation, sampling and environmental information | **add**: where a strain lives, central to microbiome work |
| antibiotic resistance | Physiology and metabolism | **add** |
| metabolite utilisation and production, enzymes, API tests | Physiology and metabolism | later: many tests per strain; the raw record carries them |
| GC content, risk group | Sequence information; Interaction and safety | later |

Inputs by genus, subspecies, strain or renamed species are #536.

## Competitors

ToolUniverse has a BacDive tool group (per its catalog). None of the other tools checked
covers BacDive.

## Literature

- Schober et al. 2025, *BacDive in 2025: the core database for prokaryotic strain data*,
  Nucleic Acids Research 53(D1):D748–D756. doi:10.1093/nar/gkae959.

## Add list for #472

1. Strains for a 16S rRNA sequence accession (`GET /v2/sequence_16s/{seq_acc_num}`).
2. A strain's isolation source categories, as a field.
3. A strain's antibiotic resistance, as a field.
