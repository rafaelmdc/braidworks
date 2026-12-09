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
| Disbiome (literature reports) | 16 / 19 (84%) | 60 / 134 (45%) | 6.6 | 0.0013 |
| GMrepo (metagenome abundances) | 5 / 6 (83%) | 54 / 96 (56%) | 3.9 | 0.4 |

- **Reproduced** in Disbiome. GMrepo points the same way but has too few oxygen-tolerant
  species with enough samples to be significant on its own.
- **By MONDO disease group** (panel B), the gap is largest for digestive diseases
  (92% vs 40% of reports elevated) and absent for nervous system diseases (67% vs 64%).
- **Coverage.** 835 of 916 names resolved (371 genera, 349 species, 82 families). BacDive
  oxygen tolerance exists for 179 of them (species only); 177 species have both an oxygen
  class and faecal reports. 125 of 198 disease names map to MONDO by name; MONDO has
  MedDRA cross-references (Disbiome's disease codes) almost only for rare diseases.
- One run, 2026-12-09: the main query took 501 s cold and 40 s with a warm lookup cache
  (after #514; before it, a warm rerun took as long as a cold one). The record is in
  [oxygen-tolerance-environment.json](oxygen-tolerance-environment.json) and the
  per-species table in [oxygen-tolerance-species.csv](oxygen-tolerance-species.csv).

## Bugs the case study found (all fixed)

| PR | Source | What was wrong |
|---|---|---|
| #506, #507 | core | A step that accepts alternative inputs was tied to one: Disbiome never ran for genera, then (regression) every such query failed preflight. A skipped step's reason blamed an unrelated source; unclassified errors hid the source's message. |
| #508 | GMrepo | Setup failed: six species listed twice with different name punctuation. |
| #509, #512 | BacDive | Species with subspecies, renamed or split species failed as "conflicting" responses. |
| #510 | GTDB | Species of large genera were never found: the free-text search's first page filled with other species. |
| #514 | core | A fallback backend's answer was cached but never read back, so a warm rerun took as long as a cold one. |
