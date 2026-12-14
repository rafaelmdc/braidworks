# Case study: oxygen tolerance of gut microbes that rise in disease (#406)

The notebook
[oxygen-tolerance-in-disease.ipynb](../../../notebooks/case-studies/oxygen-tolerance-in-disease.ipynb)
reproduces a published result end to end from public databases, in one Braidworks query
over seven sources.

**Published result.** Gut bacteria enriched in disease are more often oxygen-tolerant,
while depleted ones are mostly strict anaerobes (Duvallet et al., *Nat Commun* 2017,
doi:10.1038/s41467-017-01973-8; the "oxygen hypothesis", Rigottier-Gois, *ISME J* 2013,
doi:10.1038/ismej.2013.80).

![Oxygen tolerance of species enriched or depleted in disease](oxygen-tolerance-in-disease.svg)

**Route.** 916 organism names that Disbiome reports from human faeces → NCBI Taxonomy →
BacDive (oxygen tolerance), FAPROTAX (functional groups), GTDB (genome taxonomy) →
Disbiome (reports elevated or reduced in disease). GMrepo is an independent check;
MONDO groups the diseases.

| | Oxygen-tolerant species enriched | Strict anaerobes enriched | Odds ratio | Fisher p |
|---|---|---|---|---|
| Disbiome (literature reports) | 16 / 19 (84%) | 67 / 147 (46%) | 6.4 | 0.0026 |
| GMrepo (metagenome abundances) | 5 / 6 (83%) | 57 / 101 (56%) | 3.9 | 0.4 |

- **Reproduced** in Disbiome. GMrepo points the same way but has too few oxygen-tolerant
  species with enough samples to be significant on its own.
- **By MONDO disease group** (panel B), the gap is largest for digestive diseases
  (89% vs 41% of reports elevated) and absent for nervous system diseases (67% vs 65%).
- **Coverage.** 857 of 916 names resolved (372 species, 371 genera, 82 families, 11
  orders). GTDB splits 158 of the NCBI taxa across several GTDB species and pauses them
  for a choice; the notebook takes the GTDB species with the most genomes and resumes.
  58 names stay paused because NCBI has more than one match. BacDive oxygen tolerance
  exists for 193 of them (species only); 191 species have both an oxygen class and
  faecal reports. 125 of 199 disease names map to MONDO by name; MONDO has
  MedDRA cross-references (Disbiome's disease codes) almost only for rare diseases.
- One run, 2026-12-14: the main query took 427 s cold and 166 s with a warm lookup
  cache. The record is in
  [oxygen-tolerance-environment.json](oxygen-tolerance-environment.json), the
  per-species table in [oxygen-tolerance-species.csv](oxygen-tolerance-species.csv), and
  the full result as Excel, with a Sources sheet, in
  [oxygen-tolerance-full.xlsx](oxygen-tolerance-full.xlsx), with its citations in
  [oxygen-tolerance-full.bib](oxygen-tolerance-full.bib). The run's report (#445),
  with the outcome per step, the errors by message, a summary of each field and a
  methods paragraph, is [oxygen-tolerance-report.html](oxygen-tolerance-report.html); it
  opens offline and carries the RO-Crate.

## Bugs the case study found (all fixed)

| PR | Source | What was wrong |
|---|---|---|
| #506, #507 | core | A step that accepts alternative inputs was tied to one: Disbiome never ran for genera, then (regression) every such query failed preflight. A skipped step's reason blamed an unrelated source; unclassified errors hid the source's message. |
| #508 | GMrepo | Setup failed: six species listed twice with different name punctuation. |
| #509, #512 | BacDive | Species with subspecies, renamed or split species failed as "conflicting" responses. |
| #510 | GTDB | Species of large genera were never found: the free-text search's first page filled with other species. |
| #514 | core | A fallback backend's answer was cached but never read back, so a warm rerun took as long as a cold one. |
