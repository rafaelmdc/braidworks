# Benchmark: NCBI API vs local dump (#402)

The same organism-name lookup (`organism.name` → `ncbi.taxon.id`), sent through
`braidworks.Session(sources="ncbi", backend=...)` with `api_only` and with `local_only`,
for 10,000 and 100,000 names. No lookup cache.

![Time to resolve N organism names, local dump vs NCBI API](402-backends.svg)

| Names | Backend | Time | Names / s | Resolved | Errors | HTTP requests |
|---|---|---|---|---|---|---|
| 10,000 | local dump | 5 s | 1,981 | 10,000 | 0 | 0 |
| 10,000 | NCBI API | 5.2 min | 32 | 10,000 | 0 | 40 (all 200) |
| 100,000 | local dump | 41 s | 2,433 | 100,000 | 0 | 0 |
| 100,000 | NCBI API | 50 min | 34 | 99,000 | 1,000 | 400 (399 × 200, 1 × 502) |

- **Speed.** The local dump is 60–75× faster, and its time grows only with the number
  of names. The API run is bound by NCBI's response time, about 7 s for each request
  of 250 names. There were no rate-limit (429) responses and almost no pacing waits.
- **Failures.** At 100,000 names, one of 400 requests returned 502. With
  `braidworks-ncbi` 0.3.2 that one failure cost 1,000 rows, because batches were nested;
  0.3.3 limits a failed request to its own 250 names. The local runs had no failures.
- **Agreement.** Where both answered, they agree on 9,999 of 10,000 and 98,989 of
  99,000 names. The local dump was built on 2026-11-05 and the API serves NCBI's
  current taxonomy, so a few names moved between the two.
- **A bug the benchmark found.** Before `braidworks-ncbi` 0.3.2, every API batch of
  more than about 700 names failed: the weaver sent 1,000 names per request, and NCBI's
  gateway gives up after about 20 s (100 names 4.3 s, 250 6.9 s, 500 13.2 s, 1,000
  fails). The first 10,000-name API run returned 10,000 errors. Fixed in #500.

**Best case for the API.** The names are exact NCBI scientific names, which the API
resolves in batched requests. Misspelled or common names go through per-name fuzzy
lookups (`taxon_suggest`) on the API, so a messy name list would widen the gap.

**Verdict for the decision point:** local is clearly better at this scale, so the claim
stays.

## Rerun it

```bash
UV_NO_SYNC=1 uv run python tools/benchmark_backends.py sample --out bench/names.json
for n in 10000 100000; do for b in local_only api_only; do
  UV_NO_SYNC=1 uv run python tools/benchmark_backends.py run \
    --names bench/names.json --n $n --backend $b --out bench/$b-$n.json
done; done
UV_NO_SYNC=1 uv run python tools/benchmark_backends.py figure bench/*-*.json \
  --out docs/internal/benchmarks/402-backends.svg \
  --summary docs/internal/benchmarks/402-backends.json
```

`sample` draws 100,000 distinct species names from the local NCBI dump (seed 402, out of
2,497,998). The local runs need the dump (`uv run ncbi-weaver ensure`). Each result in
[402-backends.json](402-backends.json) records the environment: date, Python, platform,
CPU count, package versions and the local dump's build metadata. The figure is
regenerated from that file alone.

Measured on 2026-12-08 (local runs, `braidworks-ncbi` 0.3.1) and 2026-12-09 (API runs,
0.3.2). The local backend did not change between those versions.
