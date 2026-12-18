# One required way to write an API backend, checked by verify

Status: built 2026-12-18 (P1.16.6, PRs #553, #554, #556, #557, #558, #559 and step 4). Follows #550
(`2026-12-17-request-execution-design.md`), which built the shared pieces.

## Why

#550 put batching, limits and retries in core, but only 3 of the 11 API sources use all of
it. The rest still copy the same code:

| Copied pattern | Where |
| --- | --- |
| a private `_InvalidResponse` exception | 11 sources |
| an `except (httpx.HTTPError, json.JSONDecodeError, …)` tuple | 28 places |
| a not-found block (`is_not_found_status` → miss) | 26, in 9 sources |
| a hand-written `for start in range(0, len(ids), CHUNK)` loop | 7 |
| a per-id `map_bounded` loop | 9 |
| a private retry loop (Wikidata) | 1 |

Each copy decides on its own what a failure means, so two sources can report the same
upstream problem differently, and nothing stops a new source from adding another copy.
The owner wants the framework to leave no choice, the way Rust does: the right way is the
only way that loads.

## Goals

- One base class, `ApiBackend`, that every API backend must extend. It owns `fetch`, the
  HTTP client, batching, limits, retries and failure handling. A source writes only how
  to ask for a chunk of ids and how to read the answer.
- Breaking the rules fails as early as Python allows: when the class is defined, then in
  `weaverkit verify` and the conformance tests, then in `make lint`.
- No opt-out. When a source does not fit, the base class gets a new hook (a reviewed core
  change every source then shares).
- Behaviour unchanged: same found / not found / error status for every input, same values.

## Non-goals

- Local backends. Local data already goes through `braidworks setup` and `[[local_data]]`.
  They are covered only by the shared rules below (no `gather`, no raw clients).
- Removing the `ensure_*` shims (#539). That is a breaking removal and stays at P4.
- Semgrep, pytest-archon or other new checkers. `verify`, Ruff and import-linter cover it.

## Anti-goals

- A base class that grows into a framework inside the framework. It stays one level deep
  and small: a final `fetch`, the client, and `lookup`.
- Changing error *status* while standardising error *text*. Error messages become
  `"<source> error: <exception>"`; tests that pin an old message are updated, tests that
  pin a status are not.

## Approaches considered

1. **Optional base class, checks enforce outcomes.** Easier to keep working for odd
   sources, but leaves two ways to write a backend. Rejected by the owner.
2. **Required base class, checked at class definition and in verify (chosen).** One way.
   Odd shapes push changes into core, which is the right pressure inside a framework.
3. **Checkers only (Semgrep or AST rules, no base class).** Catches copies after the fact
   but does not remove them; every source still writes its own fetch.

## Design

### The source's side

```python
class PdbeApiBackend(ApiBackend):
    source = "pdbe"                       # limiter and error label
    request_policy = REQUEST_POLICIES["api"]
    default_base_url = "https://www.ebi.ac.uk/pdbe/api"

    def fingerprint(self) -> str: ...

    @handles("describe_structure")
    async def describe_structure(self, batch: Batch) -> list[LookupRecord]:
        async def summaries(chunk: list[str]) -> dict[str, dict]:
            resp = await self.http.post("/pdb/entry/summary", content=",".join(chunk))
            resp.raise_for_status()
            return {...}                  # {id: payload}; raise InvalidResponse on bad shape
        ids = batch.keys("pdb.id")
        found = await self.lookup(ids, summaries)
        return batch.records(ids, found, lambda query, row: _describe(row))
```

- **`@handles("<capability>")`** marks one async method per capability. The base's final
  `fetch` routes `capability_id` to it and raises `UnsupportedCapability` otherwise.
- **`self.http`** is the `PacedHTTPClient` built from `request_policy` (final property).
- **`self.lookup(ids, request, *, chunk_size=None, source=None, expected=())`** is
  `fetch_chunks` with the policy filled in: distinct ids, sorted, chunked (capability
  `chunk_size`, else the policy's), sent together within the source's limit; a 400/404
  means not found; an expected failure becomes an error for that chunk's ids only. It
  returns a `Found` (payloads and failures by id). A handler may call it several times
  (a list, then its details); failures accumulate per id.
- **`batch`** carries `queries`, `groups`, `requested_outputs`, `params` and
  `capability_id`, plus `keys(field)` (one normalised key per query) and
  `records(keys, found, build, *, on_error=None)` (one record per query, in order: error,
  miss, or `build(query, payload)`).
- **`InvalidResponse(ValueError)`** in core replaces the 11 private classes. JSON and
  Unicode decode errors are `ValueError`s already, so the except tuples go away.
- Paging and job polling are sequential by nature and live inside a `request` function
  (`lookup` with chunk size 1). Polling waits use a core `wait_until` helper, not a raw
  `asyncio.sleep`.
- Constructor arguments the sources take today (`max_concurrency`, keys, windows) stay.
  `max_concurrency` becomes an override of the policy's `max_in_flight`.

### What the base class enforces

`ApiBackend.__init_subclass__` raises `TypeError` when a subclass:
- overrides `fetch`, `http`, `lookup` or `_client_for` (also `@typing.final`);
- has no `@handles` method, or a handler that is not `async`, or two handlers for one id;
- does not set `source` (a non-empty string) or `request_policy` (a `RequestPolicy`).

`fetch` also checks at run time that the handler returned exactly one record per query.

### Checks outside the class

**`weaverkit verify`** (new `weaverkit/patterns.py`, also run by a repo test over every
source and by `WeaverConformanceTests.test_api_backends_use_the_base`):
- every backend with a `[backend.<name>]` policy in the spec is an `ApiBackend`, and
  every `ApiBackend` has one; its handled ids match the spec's capabilities for it;
- in a package's `backends/` modules and the package modules they import, it flags:

| Rule | Flags | Use instead |
| --- | --- | --- |
| `BW001` | `asyncio.gather`, `TaskGroup`, `create_task`, `map_bounded` | `self.lookup` |
| `BW002` | `for … in range(0, len(x), n)` chunk loops | `self.lookup` |
| `BW003` | constructing `httpx.AsyncClient`/`Client` or `PacedHTTPClient` | `self.http` |
| `BW004` | a class named `*InvalidResponse*` | `braidworks.core.InvalidResponse` |
| `BW005` | `is_not_found_status`, `except httpx.HTTPStatusError` | `self.lookup` |
| `BW006` | `asyncio.sleep`, `time.sleep` | policy retries, `wait_until` |

There is no allow-comment. During steps 2–3 the rules are warnings; step 4 makes them
errors (`verify` and `verify --strict` both fail).

**Ruff `banned-api` (TID251)** bans the same calls with the same messages, so editors flag
them; `per-file-ignores` exempt core, weaverkit, tests and fixtures.

**import-linter** (dev dependency, `make lint`): core imports no source and no weaverkit;
sources do not import each other.

### Wikidata's retry

Its private loop exists for an elapsed-time budget and for retrying truncated SPARQL
JSON. The budget becomes a policy field (`retry_budget`, seconds); retrying a malformed
answer is kept only if a live run shows it is needed, as a `lookup(..., retry_invalid=…)`
hook.

## Delivery

1. **Core and scaffold.** `InvalidResponse`, `Batch`, `Found`, `handles`, `ApiBackend`,
   `wait_until`; scaffold templates generate `ApiBackend` subclasses with one handler
   per capability; tests. Core 0.52.0, weaverkit 0.30.0.
2. **Checks as warnings.** `weaverkit/patterns.py` and verify wiring, the conformance test
   (warning), the repo test, Ruff TID251, import-linter.
3. **Migrations,** smallest first, about four sources per PR (Wikipedia, GTDB, AlphaFold,
   PDBe; Reactome, STRING, QuickGO, BacDive; UniProt, Wikidata, NCBI). Each: existing
   tests green (status unchanged), its batching test, live E2E, patch bump, core floor.
   `answer_each` is adopted by at least three local backends or deleted.
4. **Errors and docs.** Warnings become errors; `implementing-backends.md`, `AGENTS.md`,
   PITFALLS; benchmark rerun; "As built" note here.

## Calls made while building step 1

- Overriding an owned method, a sync handler, two handlers for one capability and a bad
  `kind` fail when the class is defined. A missing `source`, `request_policy` or handler
  fails when the backend is constructed, so a shared intermediate base class is possible.
- To replace an inherited handler, redefine it under the same name; a second name for the
  same capability is refused.
- `kind = "resolver"` makes `batch.records` return `ResolverRecord` misses and errors.
- A capability's `chunk_size` from the spec is passed explicitly to `self.lookup` (the
  scaffold writes it in); core does not carry per-capability sizes at run time.
- `retry_budget` moves to step 3 with Wikidata, its only user.
- `lookup` also reports a `TimeoutError` (from `wait_until`) as an error for its ids.

## Calls made while building step 2

- A module counts as an API backend when it uses core's HTTP plumbing (`ApiBackend`,
  `HTTPClientLifecycle`, `http_pacing`) or builds an HTTP client. Importing `httpx` for an
  exception type (Agora's local backend) does not count. The scan follows same-package
  imports but not the package `__init__` (its public re-exports) or `fixture.py`.
- Ruff does not ban `httpx.AsyncClient`: constructors take one as a type. `verify` flags
  building one (BW003). Unmoved backends are listed in `per-file-ignores`; each line goes
  when its source moves.
- import-linter allows four lazy imports from core to weaverkit (`braidworks demo`,
  `serve`, Session's demo), listed by name so a new one fails.
- NCBI's tests do not run `WeaverConformanceTests` at all. It gets the suite when it moves
  in step 3.
- The conformance check warns with `BackendPatternWarning`; step 4 makes it fail.

## Calls made while building step 3, batch 1 (Wikipedia, GTDB, AlphaFold, PDBe)

- `lookup` no longer treats every `ValueError` as a bad response: only `InvalidResponse`,
  JSON and Unicode decode errors (plus HTTP, network and timeouts). A plain `ValueError`
  from inside the HTTP layer is a bug and propagates, as Wikipedia's and AlphaFold's tests
  require. Source exceptions for bad data (`GenomeFormatError`, `DetailFormatError`) now
  extend `InvalidResponse`; QuickGO's and Reactome's private class became an alias of it
  until they move. `InvalidResponse` lives in `backend_support` (re-exported from core).
- New hook `ApiBackend.get_if_found(url)`: `None` on a 400/404, for a follow-up request
  where "not there" is not a miss (GTDB's taxon history, its representative-genome
  search). Sources no longer check statuses themselves.
- `source` must be the weaver id: it keys the shared limiter and `BRAIDWORKS_RATE_LIMITS`.
  `verify` checks it. Readable labels go to `lookup(..., source="PDBe API")`.
- `max_concurrency` constructor arguments now default to `None` (the policy decides) and
  override `max_in_flight` when given.
- GTDB's and AlphaFold's response tests called capabilities their specs do not have
  (`describe_taxonomy`, `describe_structure`); the old backends answered any id. They now
  call the real ones. A request for an unknown capability raises `UnsupportedCapability`.
- `lookup` deduplicates ids, so AlphaFold now asks once per distinct accession (it asked
  once per query before).
- NCBI's `verify` already fails on main (its hand-written vocab's type descriptions drifted
  from the spec), unnoticed because NCBI runs no conformance tests. Fixed when NCBI moves.

## Calls made while building step 3, batch 2 (Reactome, STRING, QuickGO, BacDive)

Three more hooks in core, each for a shape more than one source has:
- `client_headers`: headers the client the base builds sends (Reactome and QuickGO ask for
  JSON).
- A `request` may return an `InvalidResponse` as one id's payload when only that id
  failed; `lookup` records it as that id's error. Used for STRING's ambiguous identities,
  QuickGO's incomplete reverse coverage and per-term hierarchy errors, and BacDive's
  non-binomial names.
- `scan(ids, request)`: one chunk at a time, in order, so a source can stop early. BacDive
  scans a species' strains for the smallest type strain and stops when it finds it, so
  large species do not cost ten requests instead of one.

Also:
- `lookup` sorts ids natively when they compare (integer strain ids in numeric order) and
  as text only for mixed kinds.
- A 404 inside a request can mean different things. BacDive's strain records for ids the
  listing named must exist, so a 404 there stays an error (`get_if_found` then
  `InvalidResponse`), as before; a 404 for an exact strain id asked for is a miss.
- QuickGO's spec declared `chunk_size = 1` for `list_gene_products`, but the code has
  always sent 10 terms per query, and the output's `query_scope` depends on it; the spec
  now says 10.
- QuickGO's hierarchy step keeps treating `KeyError`, `TypeError` and `ValueError` as
  errors for its terms (`expected=`), as it did.
- Tests that reached into private methods (`_string_ids`, `_http`) now check the same
  facts through `fetch` and `http`. Chunk-order assertions became size assertions, since
  chunks go out together.

## Calls made while building step 3, batch 3a (UniProt, Wikidata)

Core hooks, each answering a test that pins the old behaviour:
- `lookup(..., all_or_nothing=True)`: UniProt's reviewed and full mapping jobs only make
  sense as a pair; one failing cancels and drains the other (it never keeps running).
- `lookup(..., not_found_is_miss=False)`: a 404 from a job endpoint or the SPARQL service
  is a failed request, never "no match".
- `lookup(..., retry_invalid=True)`: Wikidata's query service sometimes returns a
  truncated 200 (the "reptilia JSONDecodeError crash"); the chunk is asked again within
  the policy's attempts. The retry budget covers each HTTP request; repeated parse
  retries are bounded by the attempts, not the budget.
- `RequestPolicy.retry_budget` (seconds, spec `[backend.<name>] retry_budget`): one
  request's attempts and waits together never take longer; a slow attempt is cut at the
  budget, and a server asking to wait past it ends the retries at once
  (`RetryBudgetExceeded`, an `httpx.HTTPError`). Wikidata declares `retry_attempts = 4`,
  `max_retry_wait = 90`, `retry_budget = 90`, its old loop's numbers, and its private
  retry loop is gone.
- `follow_redirects` (UniProt's ID-mapping results redirect) and `wait_until(...,
  attempts=)` (UniProt's job poll budget counts tries).
- Paired jobs and per-target jobs now run together rather than one after another, so
  tests that pinned submission order compare as sets.

## Step 3, batch 3b: NCBI, the test of the API

The owner's rule: NCBI is a good test of whether the API is well built; where it fits,
rework it to match, and lose no functionality. Proof method: before any change, every
NCBI capability (both backends, full and minimal outputs, parameters; 26 cases, 104
results) was run against real NCBI responses recorded into a cassette, then replayed
after each phase. Phase A (structure) matched byte for byte. Phase B (the API backend)
matched in 100 of 104 results; the other 4 differ only in the exception's class name
inside an error message (`_InvalidResponse` became core's `InvalidResponse`).

Gaps NCBI exposed, now in core:
- `ResolverRecord.warnings`: a resolver source could not report a limitation.
- A flagged answer (fuzzy or `requires_review`) shows the reviewer what accepting it
  means: the record's candidates, else the answer itself (#403's lesson, now for every
  resolver).
- `map_record`, the default mapper of `BackendDispatchWeaver`: one weaver can mix
  resolver and lookup capabilities (NCBI; Wikidata had its own copy of this switch,
  now deleted).

NCBI now: both backends implement `fetch`; the API backend is an `ApiBackend` with one
`@handles` for its eight capabilities, routed through the same `records.answer` the local
backend uses; its typed `TaxonMatch` stays (it keeps local and API output identical) and
becomes a `ResolverRecord` at the edge (`records.taxon_record`). Its own `dispatch.py` and
`mapper.py` are compatible wrappers over core (they are public names on PyPI). Seven
copies of a paged-report loop became one `_report_pages` helper; `_enrich`,
`_distinct_queries`, private chunk loops and status checks became `lookup` calls with the
same error text. Ancestor lookups pass integer ids so chunks keep taxid order.

NCBI also runs `WeaverConformanceTests` for the first time (both backends wired; golden
on the fixture DB), which found its hand-written vocab had drifted: no
`always_computed_groups`, an outdated `organism.name` description. Both fixed.

Found, not changed (pre-existing, recorded in the baseline): for an invalid taxid
(999999999) the local backend says no match while the API reports an error, for
`list_children` and `list_genomes`, because NCBI answers with an error entry that has no
node. Worth a follow-up.

## As built (step 4)

All eleven API sources extend `ApiBackend`; `weaverkit verify` and
`WeaverConformanceTests.test_api_backends_use_the_base` now fail on any finding (rules
BW001–BW006, the wiring check, `source` equal to the weaver id). The Ruff ban has no
per-file exceptions left; import-linter keeps core free of sources and sources
independent.

Core hooks added on the way, each for a shape at least one source needed and others can
use: `get_if_found`, `client_headers`, `follow_redirects`, per-id failures,
`scan`, `all_or_nothing`, `not_found_is_miss`, `retry_invalid`,
`RequestPolicy.retry_budget`, `wait_until(attempts=)`, `ResolverRecord.warnings`, review
candidates for flagged answers, `map_record`.

Speed, live (`tools/benchmark_speed.py api`, 2026-12-18), against the #550 numbers:

| Lookup | #550 | Now |
| --- | --- | --- |
| NCBI, 2,000 names | 17.9 s, 1,969 found, 8 requests | 17.9 s, 1,969 found, 8 requests |
| QuickGO, 2,000 GO terms | 1,688 found | 11.1 s (cold), 1,688 found, 40 requests |
| Wikidata, 1,000 names | 6.2 s, 610 found | 5.7–27.1 s, 610 found, 5 requests |

Wikidata's query service varied from 3 to 7 s per request during the runs. An A/B with
the code from before #558, alternating three times: old 12.0 / 6.6 / 9.7 s, new 27.1 /
10.2 / 5.7 s, the same 5 requests 3 at once; the old code lost a whole chunk in two of
its three runs (477 and 491 found), the new code found all 610 every time.

## Left to the builder

Names of private helpers, the exact `Found` shape, how `keys` normalises (strip by
default, a callable for case), and which existing tests need message updates.
