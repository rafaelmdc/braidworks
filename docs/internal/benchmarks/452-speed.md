# Speed audit (#452) and parallelism audit (#547)

Measured 2026-12-17 on one Linux machine (Python 3.13, 20 cores). Raw numbers:
[452-speed.json](452-speed.json), from `tools/benchmark_speed.py`. API timings depend on
the provider's load; the Wikidata comparison alternates old and new code three times.

## Where it was slow (#452)

| Place | Before | After | What changed |
| --- | --- | --- | --- |
| Core, per row (50k rows, a source that does no work) | 113 µs | 56 µs | `copy_json` instead of `copy.deepcopy` for query state (#454); the source's version read once per run, not per row |
| Local NCBI, 1,000 names | 0.64 ms/name, 1 connection, 9 file checks per name | 0.14 ms/name, 1 connection per batch | the version was re-read for every row, opening the database each time (#453) |
| Local NCBI, 10,000 names | 1.60 ms/name | 0.18 ms/name | same, plus each candidate's lineage read once per batch |
| QuickGO, 2,000 GO terms | 29.7 s, 200 requests, 744 found | 10–14 s, 39 requests, 1,667 found | batches of 100 (were 10); older GO ids now map to their current term instead of failing their whole request |
| PDBe, Reactome describe | batches of 25 | batches of 100–200 | each request holds that many ids; fewer requests (not timed live) |
| Content id, NCBI taxonomy (verify, pack, install) | 46.6 s | 34–38 s | rows encoded with one reused encoder, plain values skip the type checks, hashed in blocks; same id (pinned by a test) |
| Start-up (`import braidworks`, `braidworks --help`) | 0.21–0.39 s | unchanged | networkx and httpx are about half; lazy imports would save ~0.1 s, not worth it now |
| Other local backends (Disbiome, MONDO, GTDB, AGORA, FAPROTAX) | 2–3 queries per batch | unchanged | already batched (`tools/benchmark_weaver_work.py`) |
| API backends | | unchanged | all batch or send concurrently; Wikidata's test now proves it |

Not changed, recorded for later:

- **NCBI build: 1.95 GB peak memory**, 3 min 16 s wall of which ~77 s CPU (the rest is
  NCBI's download server). Lowering the peak means streaming names during the build.
- **Names shared by thousands of taxa.** NCBI has 8,513 taxa named "environmental
  samples"; each such query builds 8,513 candidates with their lineages (~0.4 s). The
  answer (needs review) is right; capping the candidates would change what reviewers see.
- **BacDive** batches 50 ids while one request holds 100; not measured (needs a login).

## Where running work in parallel pays off (#547)

What runs at the same time already: independent plan steps, local lookups in a thread
per source (SQLite releases the interpreter lock), and per-id API calls up to each
source's `max_concurrency`. Rates stay paced per source whatever runs at once.

| Place | One at a time | In parallel | Decision |
| --- | --- | --- | --- |
| NCBI API, 2,000 names (8 requests of 250) | 71 s, 9 s per request | 33–36 s, 4 at once | **done**: chunks sent together up to `max_concurrency` (4), still paced at NCBI's rate; NCBI slows each request when several arrive, so 2× not 4× |
| Wikidata, 1,000 names (5 SPARQL requests) | 13.5–15.0 s | 5.5–7.6 s, 3 at once | **done**: the query service allows 5 per client; we use 3 |
| Executor sub-batches of one step | | | **kept one at a time**: each backend knows its upstream's limits and sends its own chunks together; doing it in the executor too would multiply concurrency against sources with no rate limit |
| Executor checkpoint chunks (10,000 rows) | | | **kept**: they are the resume points of a long run |
| STRING | | | **kept**: STRING asks clients to wait between calls |
| Content id: sorting tables ahead in threads | 34.6 s | 35–38 s | **measured, no gain**: turning rows into Python values needs the interpreter lock, so reader threads compete with the encoder. Hashing tables separately would change the id's definition and invalidate everyone's data |
| Building local data, gzip of snapshots | | | **not now**: builds wait mostly on downloads; packing is a rare maintainer step |
| Free-threaded Python (3.13t/3.14t) | | | a later option for the content id and mapping rows; no dependency on it |

Results are the same either way: same rows found, same content ids.
