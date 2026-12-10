# Weekly live-run drift log (#436)

The weekly Live E2E run (`.github/workflows/live.yml`) tests every source against
its real service. From the week of 2026-12-14 each scheduled run on `main` adds one
row per source to [live-runs.tsv](../live-runs.tsv): `passed`, `failed` (the
upstream changed, or the weaver broke against it), `unavailable` (the service was
unreachable and the test skipped) or `not run`.

Earlier runs were added from the logs GitHub still keeps (90 days, from 2026-09-14).
Of the 24 live runs since 2026-06-15, 7 passed; the 15 before 2026-09-14 have no
per-source log left.

## So far

Live runs from 2026-09-14 to 2026-12-07: 9 runs.

| Source | Ran | Passed | Failed | Unreachable | Not run | Breaks | Days to fix |
|---|---|---|---|---|---|---|---|
| agora | 9 | 5 | 4 | 0 | 0 | 1 | 56 |
| alphafold | 5 | 5 | 0 | 0 | 4 | 0 | - |
| bacdive | 5 | 5 | 0 | 0 | 4 | 0 | - |
| disbiome | 5 | 5 | 0 | 0 | 4 | 0 | - |
| faprotax | 5 | 5 | 0 | 0 | 4 | 0 | - |
| gmrepo | 5 | 5 | 0 | 0 | 4 | 0 | - |
| gtdb | 5 | 0 | 5 | 0 | 4 | 1 | open since 2026-11-09 |
| mondo | 0 | 0 | 0 | 0 | 9 | 0 | - |
| ncbi | 0 | 0 | 0 | 0 | 9 | 0 | - |
| pdbe | 0 | 0 | 0 | 0 | 9 | 0 | - |
| quickgo | 0 | 0 | 0 | 0 | 9 | 0 | - |
| reactome | 0 | 0 | 0 | 0 | 9 | 0 | - |
| string | 0 | 0 | 0 | 0 | 9 | 0 | - |
| uniprot | 0 | 0 | 0 | 0 | 9 | 0 | - |
| wikidata | 0 | 0 | 0 | 0 | 9 | 0 | - |
| wikipedia | 0 | 0 | 0 | 0 | 9 | 0 | - |

"Breaks" counts the times a source went from passing (or the first run) to failing.
"Days to fix" runs from the first failing run to the next passing one. There were no
live runs between 2026-10-05 and 2026-11-09, so AGORA's 56 days is an upper bound.

- **AGORA** (2026-09-14 to 2026-10-05): the model download returned 404, then a
  truncated file. Fixed by 2026-11-09.
- **GTDB** (from 2026-11-09): a tree-placement test fails for one of three organisms.
  Still open; fixing it is #409.

## Nine sources were never tested

Until this change, `make test` stopped at the first package that failed. Packages
run in alphabetical order, so AGORA's break (September) and then GTDB's (November)
kept every later source from running: MONDO, NCBI, PDBe, QuickGO, Reactome, STRING,
UniProt, Wikidata and Wikipedia have no live result in three months. The live
workflow now runs `make -k test KEEP_GOING=1`, which tests every source and fails at
the end.

## Update or rebuild

```bash
uv run python tools/live_log.py summary     # the table above
uv run python tools/live_log.py backfill    # re-read every live run GitHub still keeps
```
