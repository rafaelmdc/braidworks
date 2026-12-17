# Request execution: one built-in way to batch, limit, retry and parallelize API calls

Status: proposal, 2026-12-17. Follows the #452/#547 audits (`docs/internal/benchmarks/452-speed.md`).

## Why

Making two sources send requests in parallel meant rewriting their loops by hand
(NCBI, Wikidata). The audit of all eleven API backends found the same four concerns
handled differently in each:

| Concern | Today |
| --- | --- |
| **Rate** (requests per second) | Central and good: a token bucket per source and backend (`http_pacing`), overridable by `BRAIDWORKS_RATE_LIMITS` and the arq adapter. But each default lives in backend code (`default_rate=`), not the spec, and six sources have none. |
| **How many at once** | Per call, not per source: `map_bounded(limit=...)` with a constructor argument (NCBI, GTDB, BacDive), a constant (`_PARALLEL = 3` in Wikidata) or the default 4. Two steps hitting the same source at once each get their own limit, so 4 + 4 = 8 in flight. |
| **Chunking** (ids per request) | 23 hand-written `for start in range(0, len(ids), CHUNK)` loops in 7 backends; 5 still send chunks one at a time. The executor's `max_batch_size` is set separately and drifted from them (QuickGO: batches of 10, requests of 100). |
| **Retries** | Only Wikidata retries (its own 18-line loop). Everywhere else a passing 429/503 becomes an error for every id in the chunk. Parallel requests make that more likely. |

So "parallel by default" is not yet true, and adding it to a source is ad hoc.

## How other systems do it

- **Scrapy**: per-domain concurrency (`CONCURRENT_REQUESTS_PER_DOMAIN`) plus a delay;
  AutoThrottle adapts the delay to latency, aiming at a target number of requests in
  flight, and the per-domain limit stays the ceiling. Limits belong to the *upstream*,
  not to a call site.
- **Netflix concurrency-limits** (and Envoy's adaptive concurrency): the in-flight limit
  adapts, AIMD like TCP: grow slowly while the server is healthy, cut fast on overload.
- **AWS SDKs**: standard retry (backoff with jitter, retryable statuses) for everyone;
  *adaptive* client-side rate limiting is opt-in, and AWS warns it is a poor default when
  one limiter covers several resources.
- **GraphQL DataLoader**: the batching pattern: callers ask for keys; one batch function
  gets the deduplicated keys and returns one value per key, in order; `maxBatchSize` caps
  a batch. The source writes only the batch function.
- **Resilience4j / Polly**: resilience as composable decorators around one call, in a
  fixed order: retry outermost, then the rate limiter and bulkhead per attempt (each
  retry spends a token), then the call.
- **aiometer**: one call with `max_at_once` and `max_per_second`, the two knobs users need.

Common lesson: limits are **declared per upstream**, enforced **in one shared layer**,
and sources write **only what is specific to them** (how to ask for a chunk and read it).

## Design

Three layers, each one class with one job. A source declares numbers and writes one
function.

### 1. `RequestPolicy`: declared per backend (value object)

In the spec, next to the backend's name:

```toml
[backend.api]
rate = 3                 # requests per second; the provider's published policy
max_in_flight = 4        # requests at once, across the whole process
chunk_size = 250         # ids per request (1 = the endpoint takes one id)
retry = { attempts = 4, statuses = [429, 500, 502, 503, 504] }
policy_url = "https://www.ncbi.nlm.nih.gov/books/NBK25497/"   # where the numbers come from
```

Core has conservative defaults (rate unset, `max_in_flight = 2`, `chunk_size = 1`,
4 attempts on 429/5xx honouring `Retry-After`). Precedence, highest first, as in AWS:
code (`bw.Session(..., max_in_flight=...)`) > environment (`BRAIDWORKS_RATE_LIMITS`,
extended to `ncbi:api=3/4` for rate/in-flight) > spec > core default. The policy reaches
the backend through the generated manifest; nothing is hard-coded in backend code.

### 2. `SourceLimiter`: one per source and backend, process-wide (registry + decorators)

A registry hands out one limiter per `(source, backend)`, shared by every step, call and
session in the process (what `http_pacing` already does for rate). It wraps each HTTP
attempt in a fixed order:

```
retry (backoff + jitter, Retry-After)      outermost: one logical request
  └─ in-flight limit (semaphore, AIMD)     per attempt
       └─ rate (existing token bucket)     per attempt
            └─ send
```

- It lives inside `PacedHTTPClient`, which every API backend already uses, so retries and
  the in-flight limit apply to every request (paginated and job-polling ones too)
  without a backend change.
- **Adaptive, but only downwards**: on 429/503 the in-flight limit halves (never below 1);
  on success it grows by one, never above the declared `max_in_flight`. It can only make
  Braidworks gentler than declared, never more aggressive, which avoids the failure AWS
  warns about.
- Timing of retries, waits and throttles is recorded on the step, so run reports can say
  "NCBI throttled us; 12 requests were retried".

### 3. `ChunkedFetch`: the batching pattern (DataLoader-style template)

One core helper in `braidworks.core.backend_support`, next to `answer_each`:

```python
records = await fetch_chunked(
    queries, key=lambda q: q["ncbi.taxon.id"],
    request=self._dataset_report,   # list[key] -> {key: payload}; the only source code
    policy=self.policy,             # chunk_size; in-flight comes from the SourceLimiter
    to_record=self._to_record,      # (query, payload | None) -> LookupRecord
)
```

It deduplicates and sorts the keys, cuts chunks of `chunk_size`, sends them through the
limiter (as many at once as the limiter allows), turns a failed chunk into an error for
its own ids only, maps 400/404 to misses, and returns one record per query in input
order. `chunk_size = 1` covers single-id endpoints, replacing hand-written
`map_bounded` calls. Pagination stays in the backend, but its requests are limited and
retried by layer 2 automatically.

### Executor

`max_batch_size` stops meaning "the wire unit". The executor hands a backend large
batches (default 1,000); `chunk_size` is the wire unit and the limiter decides how many
go at once. Steps of a plan keep running concurrently; one source's limit is still
respected because the limiter is shared. Checkpoint chunks stay sequential (resume
points).

### weaverkit

- The spec gains `[backend.<name>]`; `validate` checks the numbers; `verify` warns when
  an API backend declares no `rate` or `policy_url`, or when `max_batch_size` is smaller
  than `chunk_size`.
- The scaffold's API backend template calls `fetch_chunked` and leaves one TODO: the
  `request` function.
- `WeaverConformanceTests` gains a generated check per chunked API backend: N inputs make
  ceil(N / chunk_size) requests and never more than `max_in_flight` at once (against a mock
  transport). It replaces the hand-written `test_..._batches_many_into_one_request`.

## Migration

1. Core: `RequestPolicy`, `SourceLimiter` (bulkhead, retry, AIMD) in `PacedHTTPClient`,
   `fetch_chunked`; manifest carries the policy. No backend changes needed for retries
   and the per-source limit to apply.
2. weaverkit: spec, validate, verify, scaffold, conformance check.
3. Move the seven chunked backends (NCBI, Wikidata, QuickGO, PDBe, Reactome, STRING,
   BacDive) and the per-id ones (AlphaFold, GTDB, UniProt, Wikipedia) onto
   `fetch_chunked`, declaring each provider's published limits with `policy_url`.
   Delete their loops, their `map_bounded` calls and Wikidata's private retry.
4. Re-measure with `tools/benchmark_speed.py`; results must be identical.

## Not doing

- CPU parallelism (processes, free-threaded Python): measured, the interpreter lock is
  the limit and the gain is small; revisit with free-threaded Python.
- Coordinating the in-flight limit across processes (arq already shares the rate).
- Time-window batching (DataLoader's scheduler): the executor already batches.

## Costs and risks

- Retries change behaviour: some answers that were errors now succeed after a wait.
  Reports must say a request was retried.
- AIMD adds state per source; it must stay deterministic in what it returns (only timing
  varies), which the "results identical" benchmark check covers.
- Moving eleven backends is the bulk of the work; layer 2 gives retries and per-source
  limits to all of them before any is moved.

## As built (2026-12-17)

Changes from the proposal, decided while building:

- The policy reaches the backend through the generated `vocab.py` (`REQUEST_POLICIES`)
  and a `request_policy` attribute, not the manifest: generated per-source constants
  already live there. `BaseWeaver.request_policy(backend)` exposes it.
- Spec keys are the `RequestPolicy` field names (flat `retry_attempts`,
  `retry_statuses`), one vocabulary.
- A `[[capability]]` may set its own `chunk_size`: one backend often has several
  endpoints with different request sizes (QuickGO annotations 10, terms 100).
- Conformance checks each backend is wired to its declared policy; the limiter, retries
  and chunking are tested once in core rather than generated per backend (a generic test
  cannot know each source's valid ids).
- `fetch_chunks` (maps) sits under `fetch_chunked` (records), for backends that need
  every payload before building records. Only expected failures (HTTP errors,
  `ValueError`) become per-chunk errors; bugs propagate.
- `verify` asks the built weaver which backends send requests (`supports_request_pacing`)
  rather than guessing from names.
- Wikidata keeps its own retry for now: it also retries truncated 200 responses that
  core cannot see, so its policy sets `retry_attempts = 1` to avoid stacking.
- Sources whose describe capability now uses `fetch_chunks` (QuickGO, PDBe, Reactome)
  take executor batches of 1,000 and send their chunks together. NCBI and Wikidata
  already did. BacDive, STRING, UniProt and the list capabilities keep their loops,
  now limited and retried by the shared layer.
