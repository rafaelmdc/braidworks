# Benchmark: live API drift vs a pinned snapshot (#407)

The same query, 10,000 NCBI species names → taxon id, scientific name, rank and lineage,
run against two pinned local snapshots of NCBI Taxonomy and against the live NCBI
Datasets API. Each run records the source fingerprint Braidworks reports for it.

| Run | Source | Fingerprint Braidworks records |
|---|---|---|
| A, A′ | snapshot built from NCBI's dump of 2026-11-05 (run twice) | `local-generation-e2dc17bb…` |
| B | snapshot built from NCBI's dump of 2026-12-09 | `local-generation-77adef6f…` |
| C | live API, 2026-12-09 | `ncbi_weaver-api-96708…` |
| D | live API, 2026-12-14, saved as an RO-Crate | `ncbi_weaver-api-96708…` |

| Comparison | Identical | Changed |
|---|---|---|
| A vs A′: same snapshot, run twice | **10,000** | 0 |
| A vs B: snapshots five weeks apart | 9,993 | 7 |
| A vs C: old snapshot vs live API | 9,993 | 7 (the same 7) |
| B vs C: same-day snapshot vs live API | **10,000** | 0 |
| B vs D: snapshot vs live API five days later | 9,994 | 6 |

- **A pinned snapshot gives the same answer every time,** and its fingerprint is tied to
  the dump's checksum, so a rerun can be checked against the record.
- **Live data drifts:** in five weeks, 7 of 10,000 names changed (below). The live API
  matched the same day's snapshot on all 10,000, so the backends agree when the data does.
- **What the record captures, and what it does not.** A snapshot's fingerprint pins the
  data. The live API's fingerprint names the endpoint, not the data: a run next month
  would carry the same fingerprint over different answers. Only the date tells live runs
  apart, so a reproducible analysis should pin a snapshot. Run D shows it: five days
  after C, the live API gave 6 different lineages (*Arcobacter* sp. AF1441, an *Aegla*
  and four *Dolichoderus* specimens) under the same fingerprint as C.

**From RO-Crates (#443).** On 2026-12-14 the two snapshots (A, B) and the live API (D)
were run again and each saved as an RO-Crate; `compare` read only the crates. The
snapshot comparison came out exactly as before (A vs B: the same 7 names), and the crates
record each run's source version, package versions (`braidworks-core` 0.43.0,
`braidworks-ncbi` 0.3.12) and start time. The counts are in
[407-drift-crates.json](407-drift-crates.json); each crate is 1.2 MB and passes the
RO-Crate validator (Process Run Crate 0.6), so they are rebuilt with the commands below
rather than kept in the repository.

The 7 changes between the 2026-11-05 and 2026-12-09 dumps:

| Name | What changed |
|---|---|
| *Cordulegaster sarracenia* | moved to a new genus: new taxon id 3906548, now *Zoraena sarracenia* |
| *Grateloupia californica* | renamed *Phyllymenia californica* (same taxon id) |
| Cladocopium sp. T83840-1 | described as *Cladocopium proximale* |
| Geastrum sp. T74864-3 | described as *Geastrum villopannosum* |
| Pseudoacaryochloris sp. SNI-TA23-BJ45 | now a strain of *Pseudoacaryochloris cystiformans* (rank species → strain) |
| Cryptocephalus sp. IBE-JGZ-700, Cryptocephalus sp. JGZ-2021-7 | lineage changed |

**Bugs this benchmark found (fixed).** The first live runs disagreed with the snapshot
on 1,485, then 535, names. The causes were in the API backend: names with underscores
were normalized before being asked for (`Serratia sp. INBio_4362E` stopped matching),
names with "/" broke the fuzzy lookup's URL (#515), and a name that is one taxon's
scientific name and another's synonym went to review instead of resolving (#516). The
first live run also hit transient errors that did not recur.

## Rerun it

```bash
UV_NO_SYNC=1 uv run ncbi-weaver build-db --download --dump bench/taxdump.tar.gz --db bench/ncbi.sqlite
UV_NO_SYNC=1 uv run python tools/benchmark_drift.py run --names docs/internal/benchmarks/407-drift-names.json \
  --db bench/ncbi.sqlite --out bench/snapshot-YYYY-MM-DD.crate.zip
UV_NO_SYNC=1 uv run python tools/benchmark_drift.py run --names docs/internal/benchmarks/407-drift-names.json \
  --api --out bench/live-YYYY-MM-DD.crate.zip
UV_NO_SYNC=1 uv run python tools/benchmark_drift.py compare bench/*.crate.zip --out drift.json
```

Each run is saved as an RO-Crate (#443), and `compare` reads nothing else: the answers
come from the crate's results table, and the source version, package versions and date
from its `ro-crate-metadata.json`, which the RO-Crate validator accepts.

The 10,000 names are [407-drift-names.json](407-drift-names.json) (the first 10,000 of
#402's seeded sample). The run metadata and per-pair counts are in
[407-drift.json](407-drift.json). Snapshot runs used `braidworks-ncbi` 0.3.6, whose
local backend is unchanged in 0.3.8; the live run used 0.3.8. Repeating the live run at a
later date adds a second live point; the comparison then shows the API's own drift.
