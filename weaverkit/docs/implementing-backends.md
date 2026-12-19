# Implementing a weaver backend

This is the reference for the `# TODO` spots in a scaffolded weaver's
`src/<db>_weaver/backends/<backend>.py`. The scaffold generates everything else;
you implement a backend by filling in three things — `is_configured`,
`fingerprint`, and `fetch` — plus adding golden examples to the spec.

Each generated `# TODO` links to the matching section below. Read only the section
you're working on; the [wiring overview](#how-it-all-wires-together) explains how
your backend fits the rest and is the same for every weaver. Skim
[PITFALLS.md](PITFALLS.md) first — the short list of mistakes that recur.

**Two worked references, by altitude:**

- **`weavers/example_weaver/`** — the canonical *minimal* one: a `lookup` weaver,
  `ncbi.taxon.id → traits` from a ~5-row bundled CSV, ~80 lines you can read in a
  minute. It is literally `weaverkit new` + the three TODOs filled in, and it
  passes `weaverkit verify --strict`. **Copy this shape.** Start at
  `weavers/example_weaver/src/example_weaver/backends/local.py`.
- **`weavers/ncbi_weaver/`** — the *advanced, real-world* one you graduate to: a
  `resolver` (fuzzy matching, candidates), two backends (local SQLite + a live
  API), and a multi-GB bulk DB. Far more code; reach for it once the minimal
  pattern is clear.

---

## Builders: introspection vs configured vs fixture

The generated `factory.py` follows a two-builder convention (decisions.md C/D):

- **`build_<package>()`** — the **zero-config introspection** builder `weaverkit
  verify` calls. It wires every declared backend *present but possibly
  unconfigured*, never raises for missing data, and gives a manifest-complete
  weaver to inspect. The scaffold generates this for you.
- **a configured builder** (you write it, usually domain-named, e.g.
  `build_ncbi_weaver(...)`) — takes real config (db paths, API keys, injected
  clients) and may raise if nothing is usable. A commented skeleton sits at the
  bottom of the generated `factory.py`.
- **`build_<package>_fixture()`** (optional) — only if no backend reads bundled
  data; lets `verify --strict` run golden against a tiny deterministic dataset
  (see [golden under `--strict`](#golden-under---strict-provide-a-fixture-the-build_package_fixture-hook)).

`weaver_id` may differ from the package name (ncbi_weaver's is `ncbi`); verify
always targets `build_<package>()`.

## Connectivity: aim to connect, but an island is still allowed

A weaver is most useful when it *links* — when some other weaver produces a key it
consumes, so results can flow from one to the next. So always try to connect:
pick `consumes` keys from the shared-key registry (`weaverkit/src/weaverkit/keys.py`)
and, where you have a choice, prefer an input that another weaver already produces.
`weaverkit index` shows you which keys are in play (the `unmet_inputs` column flags
consumed keys nothing currently produces).

But sometimes a source simply can't connect — its only sensible input isn't produced
by anything else yet. **That is fine.** Keep the weaver: it can still retrieve real
information when called directly with that input, and a future weaver may produce the
key and link it in later. An unmet input is a hint, not an error — `verify` does not
fail on it. The one hard rule stays: the input must still be a *registered* shared key
(add the new bridge key to `keys.py` in the same PR), so the door to connecting is
open even if nothing walks through it today.

## How it all wires together

One capability call flows through the **shared runtime** in `braidworks-core` — your
backend is the only custom link. The generated weaver is thin: it subclasses core's
`BackendDispatchWeaver` and picks a shared mapper; it does not copy this machinery.

```
StrandSet(s)
   │   (core BackendDispatchWeaver.execute_batch)
   │   pulls each consumed type_id off the StrandSet
   ▼
queries: list[{consumed_type_id: value}]        one dict per input entity
   │   (your backend — the only part you write)
   ▼
YourBackend.fetch(...) -> list[LookupRecord]    one record per input, in order
   │   (core map_lookup / map_resolver)
   │   keeps only requested outputs; sets status from found/error
   ▼
list[WeaveResult]                               one per input, in order
```

What this means for you:

- You never build `WeaveResult`/`Strand` objects or worry about output groups,
  requested-output filtering, or status codes — the shared **mapper** does that from
  your record. Your job is only: *look it up, fill the record.*
- The **dispatch** guarantees `fetch` is only called with the backend selected and
  configured; an unconfigured backend raises `BackendUnavailable` upstream.
- The **manifest** (in the generated `vocab.py`) is generated from
  `weaver.spec.toml`, so capabilities/`consumes`/`produces`/groups already match the
  spec. Don't hand-edit `vocab.py` — change the spec and regenerate.

The neutral record you fill is **`braidworks.core.LookupRecord`** (import it; don't
define your own):

```python
@dataclass
class LookupRecord:  # from braidworks.core
    query: dict[str, Any]  # the input you were given (echo it back)
    found: bool = False  # True on a hit
    values: dict[str, Any] = ...  # produced type_id -> value (hits only)
    error: str | None = None  # per-entity failure message (data problems != exceptions)
```

---

## lookup vs resolver weavers

The spec's `kind` field decides which shared record + mapper the generated weaver
uses (`map_lookup` vs `map_resolver`, both in `braidworks.core`) — pick it up front,
it changes what `fetch` returns:

- **`kind = "lookup"`** (default) — clean ID→data. The input already identifies the
  record exactly (a taxid, an accession). `fetch` returns `LookupRecord`s, flat:
  `found` / `values` / `error`. Most weavers are this.
- **`kind = "resolver"`** — fuzzy/ambiguous matching (names → ids, like
  `ncbi_weaver`). `fetch` returns `ResolverRecord`s carrying a `MatchStatus`
  (`RESOLVED` / `FUZZY_UNIQUE` / `AMBIGUOUS` / `NO_MATCH` / `ERROR`), an optional
  `score`, a `requires_review` flag, and a list of `Candidate`s for the ambiguous
  case. `map_resolver` turns these into `OK` / `AMBIGUOUS` (with `candidates`) /
  `NO_MATCH` / `ERROR` and sets `requires_review`. (`MatchStatus`, `Candidate`,
  `ResolverRecord` are all in `braidworks.core`.)

The `fetch` contract below is written for `lookup`; the resolver differences are
called out inline. Everything else (dispatch, manifest, registration, the cache
contract) is identical and shared from core.

### Always-computed groups (`always_computed_groups`)

The mapper reports `computed_groups` — the output groups actually computed — as part
of the **cache key**. Normally that's just the groups whose outputs were requested.
But some backends compute a group *unconditionally*: a resolver, for instance,
always resolves the name → id (`core`) before it can fetch `lineage`, even when the
caller asked only for lineage. If that internal work isn't reported, the cache key
under-counts what was computed.

Declare it per capability in the spec — don't hand-edit the mapper:

```toml
[[capability]]
id = "resolve_name"
consumes = ["organism.name"]
always_computed_groups = ["core"]   # always computed, even if only lineage is asked
```

The generated `vocab.py` puts `always_computed_groups` on the core `Capability`, and
the shared mapper unions it into `computed_groups`. (This only affects the reported
`computed_groups`/cache key — it does *not* emit the group's strands unless they were
requested.)

---

## is_configured

`is_configured()` reports whether this backend can actually run *in this instance*
— the DB file exists and opened, or the API base URL / key is present. The
generated stub hardcodes `self._configured = False`; set it from a real check in
`__init__` (or lazily).

- While it returns `False`, the dispatch raises `BackendUnavailable` rather than
  calling `fetch`, and the conformance **golden tests skip** this backend (they
  need real data). That's why a freshly scaffolded weaver is green but inert.
- Keep it cheap and side-effect-free — it may be called just to decide routing.

```python
def __init__(self, db_path: Path | None = None) -> None:
    self._db_path = db_path or default_db_path()
    self._configured = self._db_path.exists()
```

---

## API keys

If a backend talks to a remote API that needs a key, you don't wire the key
plumbing by hand — declare it once in the spec and the scaffold generates it. Set
the weaver-level `api_key` field:

```toml
[weaver]
# ...
api_key = "required"   # "none" (default) | "optional" | "required"
```

- **`none`** (default) — no key. Every backend gets the plain stub.
- **`required`** — the API is unusable without a key.
- **`optional`** — the API works without a key, but one unlocks more (higher rate
  limits, private data).

When `api_key` is `optional` or `required`, every **non-`local`** backend (the
`local` backend reads a bundled/built file, so it never needs a key) is stamped
from the API variant instead of the plain stub. That variant:

- defines `API_KEY_ENV = "<DB_NAME>_API_KEY"` (e.g. `UNIPROT_API_KEY`) and reads
  the key in `__init__` with **explicit-arg-then-environment** precedence:

  ```python
  def __init__(self, api_key: str | None = None) -> None:
      self._api_key = api_key or os.environ.get(API_KEY_ENV)
  ```

- wires `is_configured()` to the declared need, so routing and the golden-test skip
  behave correctly out of the box:
  - `required` → `return self._api_key is not None` (unconfigured, and golden tests
    skip, until the env var is set);
  - `optional` → `return True` (the backend always runs; the key just improves it).

You implement only the call itself, in `fetch`: send `self._api_key` with each
request using whatever scheme the API expects, e.g.
`headers={"Authorization": f"Bearer {self._api_key}"}`. The key is already loaded;
don't re-read the environment in `fetch`.

`api_key` is also surfaced in `weaverkit index` (the `api_key` column), so the key
requirements of every weaver are visible at a glance.

---

## fingerprint

`fingerprint()` returns a **stable, version-specific** string identifying the data
this backend serves. It is part of the cache key, so the rule is two-sided:

- it must **change when the underlying data changes** (new dump, new release), and
- it must be **identical for identical data** (don't put a timestamp-of-now in it).

Never return `""` or `"unknown"` — that silently disables cache invalidation, and
`weaverkit.conformance.check_fingerprints` rejects it. The spec's
`fingerprint_source` field records *what* versions the data (a release tag, a dump
date, a checksum); derive the fingerprint from that.

```python
def fingerprint(self) -> str:
    # local bulk file: tie to the release recorded at build time
    return f"madin-local-{self._release_tag}"  # e.g. "madin-local-v1.2.0"


def fingerprint(self) -> str:
    # live API with no version surface: name the contract, not "live"-of-now
    return "uniprot-api-rest-v1"
```

If your local backend builds a DB from a dump, record the source version at build
time (e.g. in a metadata table) and read it here — mirror `ncbi_weaver`'s
`source_dump_md5` approach.

---

## fetch

`fetch` is the lookup. An API backend does not write it: `ApiBackend` implements it
and calls your `@handles` methods (see [Extend `ApiBackend`](#extend-apibackend-write-handlers-not-fetch)),
holding them to the same contract. A local backend writes `fetch` directly. Contract:

```python
async def fetch(
    self,
    capability_id: str,
    queries: list[dict[str, Any]],
    *,
    requested_outputs: frozenset[str],
    groups_to_compute: frozenset[str],
) -> list[LookupRecord]:    # ResolverRecord for kind="resolver"
```

Hard rules:

- **One record per input query, in the same order.** The dispatch aligns results
  to inputs positionally — never drop, reorder, de-duplicate, or merge. If a
  source API returns results keyed by id, re-expand to input order (see
  `BaseWeaver._reorder_by_key` in core for the pattern).
- **Hit:** `record.found = True` and `record.values = {produced_type_id: value, …}`.
  Only include keys this capability *produces* (see the spec); the mapper filters
  to the requested subset and ignores extras. Values must be JSON-serializable
  (str/int/float/bool/list/dict).
- **Miss:** `record.found = False`. A miss is a normal data outcome (`NO_MATCH`),
  **not** an error.
- **Per-entity failure:** `record.error = "<why>"`. Do **not** raise for data
  problems — failures are values. Reserve exceptions for structural faults
  (misconfiguration), which should surface from `is_configured`/construction.

Parameters you can use:

- `capability_id` — which capability is running, if this backend serves more than
  one. Branch on it when a backend answers several capabilities differently.
- `requested_outputs` — the externally requested type_ids. Optional optimization:
  skip computing expensive `values` nobody asked for. (Correctness doesn't depend
  on it — the mapper filters anyway — but it can save work.)
- `groups_to_compute` — the **resolved** set of triggered output-group ids (the
  dispatch computed it from `requested_outputs` via `Capability.triggered_groups`).
  Gate expensive paths on membership in it — `if "lineage" in groups_to_compute:` —
  instead of re-deriving group semantics from `requested_outputs` yourself. This is
  the dispatcher-owns-interpretation / backend-owns-fulfillment split (decisions.md B).
  Gating only earns its keep when a group costs an **extra** call/query/computation.
  If a single lookup already returns the whole record (typical of a one-call API
  row), just fill every produced value and let the mapper drop the unrequested ones —
  branching on the group set would add complexity for no saving.

Example (local SQLite, single-input capability keyed on `ncbi.taxon.id`):

```python
async def fetch(self, capability_id, queries, *, requested_outputs, groups_to_compute):
    records: list[MadinRecord] = []
    for q in queries:
        taxid = q.get("ncbi.taxon.id")
        row = self._lookup(taxid)  # your DB access
        if row is None:
            records.append(MadinRecord(query=q, found=False))
            continue
        records.append(
            MadinRecord(
                query=q,
                found=True,
                values={
                    "microbe.trait.metabolism": row["metabolism"],
                    "microbe.trait.gram_stain": row["gram_stain"],
                    "microbe.trait.optimum_temp": row["optimum_tmp"],
                },
            )
        )
    return records
```

Multiple consumed keys: a `query` dict carries all of them, e.g.
`{"organism.scientific_name": "...", "ncbi.taxon.lineage": [...]}`. Use whichever
the source needs.

**Batching API calls.** When the source has a multi-id endpoint, batch to cut round
trips — but **confirm the multi-id syntax against the live service**, because docs
often say "up to N ids" without showing the separator. It varies: NCBI Datasets
takes a JSON array in a POST body; BacDive's `GET /fetch/{ids}` wants
**semicolon**-joined ids (`/fetch/12;34;56`) and 404s on comma-joined. A quick live
probe settles it; bake the confirmed form into the backend and note it in a comment.

**Resolver variant** (`kind = "resolver"`): instead of `found`, set
`record.status` to a `MatchStatus` and, for the ambiguous case, populate
`record.candidates` with `Candidate(values=…, score=…)`; set `record.score` /
`record.requires_review` for fuzzy single matches. The generated `fetch` stub and
mapper already reflect this — see [lookup vs resolver](#lookup-vs-resolver-weavers).

---

## Fetch patterns (HTTP backends)

Recurring shapes that came up building the molecular weavers (UniProt, STRING,
QuickGO, PDBe, AlphaFold, Reactome). Reach for these so a new backend is
deterministic and classifies failures the same way as its neighbours.

### Extend `ApiBackend`: write handlers, not `fetch`

Every API backend extends `braidworks.core.ApiBackend` (#552; the scaffold generates it).
The base class owns `fetch`, the HTTP client and batching, and refuses a subclass that
overrides them: the class fails when it is defined. You write one `@handles` method per
capability:

```python
class PdbeApiBackend(ApiBackend):
    source = "pdbe"  # the limiter's and error messages' label
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = "https://www.ebi.ac.uk/pdbe/api"

    def fingerprint(self) -> str: ...

    @handles("describe_structure")
    async def describe_structure(self, batch: Batch) -> list[LookupRecord]:
        async def summaries(chunk: list[str]) -> dict[str, dict]:
            resp = await self.http.post("/pdb/entry/summary", content=",".join(chunk))
            resp.raise_for_status()
            body = resp.json()
            if not isinstance(body, dict):
                raise InvalidResponse("summary response must be an object")
            return {pid: rows[0] for pid, rows in body.items() if rows}

        ids = batch.keys("pdb.id")
        found = await self.lookup(ids, summaries)
        return batch.records(ids, found, lambda query, row: LookupRecord(query, True, {...}))
```

- `self.http` is the paced client built from the policy. Don't construct clients.
- `self.lookup(ids, request, chunk_size=None, source=None)` deduplicates, chunks, sends the
  chunks together within the source's limit, and returns a `Found`: payloads and, for a
  failed chunk, an error per id. A 400/404 is a miss. Call it more than once for a list
  and its details; merge with `found | more`.
- `batch.records(ids, found, build)` gives one record per query, in order: an error, a
  miss, or `build(query, payload)`. Set `kind = "resolver"` for resolver weavers.
- Raise `braidworks.core.InvalidResponse` when a response has the wrong shape. Don't
  define your own exception, catch HTTP errors or check `is_not_found_status`. `lookup`
  reports HTTP and network failures, `InvalidResponse`, JSON and Unicode decode errors and
  timeouts as errors for that chunk; any other exception, a plain `ValueError` included, is
  a bug and propagates. Pass `expected=(YourError,)` for a source-specific failure that
  should be an error value (GTDB's conflicting classifications).
- `self.get_if_found(url)` is for a follow-up request where "not there" is not a miss: it
  returns `None` on a 400/404 (a genome with no taxon history).
- `source` is the weaver id: it keys the shared limiter and `BRAIDWORKS_RATE_LIMITS`. Pass a
  readable label to `lookup(..., source="PDBe API")` for error messages.
- When only one id of a chunk failed (an ambiguous match), return `InvalidResponse("...")`
  as that id's payload; `lookup` makes it that id's error.
- More `lookup` options: `all_or_nothing=True` for requests that only make sense together
  (the first failure cancels the rest), `not_found_is_miss=False` where a 400/404 never
  means "no match" (a job API, a query service), `retry_invalid=True` to ask again when an
  answer does not parse.
- `self.scan(ids, request)` asks one chunk at a time, in order, so you can stop early.
- Class settings for the client the base builds: `client_headers`, `follow_redirects`,
  `timeout`. A spec's `retry_budget` caps the total time of one request's retries.
- Page through results with `self.paginate(url, next_page=..., max_pages=..., label=...)`:
  you say how to find the next page (a token in the body, a `Link` header, a page number);
  core owns the page budget, repeated pages and a missing later page (an error, never
  absence). `at_limit="stop"` makes the budget a reported truncation (`pager.truncated`)
  instead of an error. Poll a job with `braidworks.core.wait_until`. Both run inside a
  `request` function.

`weaverkit verify` and the conformance tests check the wiring: a backend with a
`[backend.<name>]` policy extends `ApiBackend`, an `ApiBackend` has one, and its handlers
match the spec's capabilities for it. They also read the backend's code, and the package
modules it imports, for the hand-written copies the base class replaces:

| Rule | Flags | Use instead |
| --- | --- | --- |
| `BW001` | `asyncio.gather`, `create_task`, `TaskGroup`, `map_bounded` | `self.lookup` |
| `BW002` | `for … in range(0, len(ids), n)` chunk loops | `self.lookup` |
| `BW003` | building an `httpx` client or a `PacedHTTPClient` | `self.http` |
| `BW004` | a class named `*InvalidResponse*` | `braidworks.core.InvalidResponse` |
| `BW005` | `is_not_found_status`, `except httpx.HTTPStatusError` | `self.lookup` |
| `BW006` | `asyncio.sleep`, `time.sleep` | the policy's retries, `wait_until` |
| `BW007` | a `while` loop that makes requests (hand-written paging) | `self.paginate` |

There is no comment to switch a rule off: when a source does not fit, core gets a new
hook. Ruff's `banned-api` flags the same calls in `backends/` as you type. A finding fails
`weaverkit verify` and the conformance tests, so CI fails too.

### Declare the provider's limits; let core batch, limit and retry

Don't write chunk loops, concurrency limits or retries in a backend. Declare how the
provider wants to be asked, once, in the spec:

```toml
[backend.api]
rate = 5                 # requests per second (the provider's published policy)
rate_with_key = 10       # when the user supplies an API key
max_in_flight = 4        # requests at once, shared by the whole process
chunk_size = 250         # ids per request (1: the endpoint takes one id)
policy_url = "https://..."   # where these numbers come from
```

A capability whose endpoint takes a different number of ids per request (a paginated
list, a per-id lookup) says so with `chunk_size` in its `[[capability]]`. The generated
`vocab.py` carries it as `CHUNK_SIZES`; the backend sets `chunk_sizes = CHUNK_SIZES` and
`self.lookup` uses it for that capability (an explicit `chunk_size=` is for a second
endpoint inside the same handler). `verify` checks the backend's sizes match the spec.
Every request is retried, POST included (the endpoints in use are reads); a backend that
calls an endpoint with side effects sets `retry_attempts = 1`. Streamed downloads are
paced but take no in-flight slot and are not retried.

The generated `vocab.py` carries it as `REQUEST_POLICIES`; the backend sets
`request_policy = REQUEST_POLICIES["api"]`, and `self.http` (the client `ApiBackend`
builds) applies it to every request (pagination and polling included):
retries on 429/5xx and network errors with backoff, honouring `Retry-After`; an
in-flight limit shared by every step and session in the process, which halves on 429/503
and grows back to the declared limit, never above it; and the rate. Users lower the
limit with `--max-in-flight` or `bw.Session(max_in_flight=...)`, or per source with
`BRAIDWORKS_RATE_LIMITS=ncbi:api=3/2` (rate/in-flight).

Batch with `self.lookup`. You write one function, "ask for these ids in one request and
return `{id: payload}`"; core deduplicates, chunks, sends the chunks together, makes a
failed chunk an error for its own ids only, a 400/404 a miss, and `batch.records` keeps
the input order. HTTP errors, `InvalidResponse`, bad JSON and timeouts become per-chunk
errors; anything else is a bug and propagates.
`verify` warns when an API backend declares no policy or `policy_url`, or when a
capability's `max_batch_size` is smaller than its chunk size; conformance checks each
backend uses the policy its spec declares. Examples: `quickgo_weaver`'s
`_describe_terms`, `reactome_weaver`'s `_describe_pathways`.

### HTTP status → outcome (4xx-as-not-found)

A web API signals "no data for this identifier" with a status code, and you must
**not** lump that in with real failures. The shared rule (it held across every bio
API so far): **400/404 → `NO_MATCH`** (an unmappable/unknown identifier), while
**5xx and network/timeout → error**. `self.lookup` applies it, so the line is identical
everywhere and a backend never writes it:

```python
async def request(ids: list[str]) -> dict[str, Any]:
    resp = await self.http.get(f"/items/{','.join(ids)}")
    resp.raise_for_status()  # a 404 here: lookup records a miss for these ids
    return {row["id"]: row for row in resp.json()["items"]}


found = await self.lookup(ids, request)
```

Say otherwise only where the source means otherwise: `self.get_if_found(url)` returns
`None` for a follow-up part that may be absent (a genome with no taxon history), and
`lookup(..., not_found_is_miss=False)` makes a 404 an error where it never means "no
match" (submitting a job, a SPARQL query service).

The trap (build-notes #8): a blanket `except httpx.HTTPError` turns a 404 *miss* into
a spurious `record.error` → `ERROR`. STRING's live "unknown id → NO_MATCH" test only
passed once the 400/404 branch existed; mocks couldn't catch it, the live E2E did.
Note empty-but-200 (`results: []`) is already a clean miss via `found=False` — the
status rule is specifically about non-2xx "not found" (QuickGO, #13).

### Deterministic representative / canonical selection

When a query is ambiguous and you must pick **one** answer, the source's own
relevance ranking is often unstable across calls — pin a deterministic choice
yourself. UniProt escalates accession → exact-gene → free-text and then picks
`max(annotation_score)` with the accession as a tiebreak (`_pick`); AlphaFold prefers
the canonical `AF-{acc}-F1` id with a lowest-id fallback (`_pick`). Rule: sort by a
**total order** with an id as the final tiebreak, so the same input always yields the
same representative. Document any surprise (e.g. a bare cross-species symbol resolves
to the best-annotated *ortholog*, not necessarily human).

### Dedup → order → return it all, and say when retrieval stopped early

The house shape for "list" outputs (STRING partners, QuickGO terms, PDBe structures,
Reactome pathways): dedup to distinct entities by a stable id, sort by a deterministic
total order, and return **everything you retrieved**. Never slice for display:
presenters shorten long lists on screen. Declare the list in the spec's `lists` so it
reads back as a `Listing`. When retrieval itself is bounded (a page cap, a request
limit) and may have cut the list, say so with the value itself:

```python
from braidworks import Listing

values["structure.pdb.ids"] = Listing(ids, total=hit_count)  # source reports N
values["go.term"] = Listing(terms, total=None, complete=False)  # stopped early
values["pathway.reactome.names"] = names  # the whole list
```

Clients show "25 of 321" / "25+". Never silently drop items, and never put list
sizes in a `coverage` blob — the `Listing` is their one home.

### Bounded pagination

Use `self.paginate` (above); what follows is why it behaves as it does.

For an endpoint that pages (QuickGO returns ~1 row per annotation evidence), loop
`page`/`limit` up to a **cap**, accumulate, and `log()` when you truncate at the cap —
no silent limits. See `quickgo_weaver`'s `_all_annotations` (cap 10×200).

---

## golden examples (in the spec, not the code)

Add known input→output pairs to `weaver.spec.toml` so conformance can prove the
backend actually returns the right data:

```toml
[[golden]]
capability = "resolve_traits"
input  = { "ncbi.taxon.id" = "562" }       # keys must be in the capability's consumes
expect = { "microbe.trait.gram_stain" = "negative" }   # keys must be in its produces
```

`WeaverConformanceTests.test_golden_examples` runs each one through `execute` on the
configured backend and checks every `expect` key comes back with the expected value.
They **skip** (in plain `verify`) while the backend is unconfigured, so add them
alongside `fetch`. Pick inputs whose answers are stable and you can verify.

### Golden under `--strict`: provide a fixture (the `build_<package>_fixture()` hook)

`verify --strict` (definition-of-done) must *run* golden, reproducibly, without
external data (see [decisions.md](decisions.md) Decision E). It picks the data to
run against in this order:

1. `build_<package>_fixture()` in your `factory.py`, if present — a builder that
   returns a weaver wired against a **tiny, deterministic dataset** (committed or
   synthesized at call time; no download, no network). This is the preferred path
   for any weaver whose real backend needs a large or external source.
2. otherwise, an already-configured backend on `build_<package>()` — e.g. a backend
   that reads a small *bundled* dataset (like `example_weaver`'s CSV).

If neither is runnable, `--strict` fails with an actionable message — "skipped, no
data" is **not** a pass. Your golden inputs must be resident in whatever fixture/
bundled data you point at. `ncbi_weaver` is the worked example:
`build_ncbi_weaver_fixture()` builds a ~6-species SQLite from inline dumps
(`weavers/ncbi_weaver/src/ncbi_weaver/fixture.py`), and its golden uses organisms from that
clade — so `verify --strict` is green with no 1.2 GB build.

---

## Advanced: a typed domain record, projected at the seam

Every weaver runs on the shared runtime in `braidworks-core` (`BackendDispatchWeaver`,
`map_record` over `LookupRecord`/`ResolverRecord`, `BackendBase`, and `ApiBackend` for
API backends). NCBI used to be the "bring your own plumbing" exception, with its own
dispatch and mapper; moving it onto the shared runtime (#552) found four gaps in core
(resolver warnings, review candidates for a flagged answer, mixed record kinds in one
weaver, retry budgets), which core now has. A weaver that needs something the runtime
cannot express gets a new hook in core, not its own copy.

What stays yours is **typing where your logic lives**. The generic mapper is keyed by
`type_id → value` (it must stay domain-neutral). If you want real typing, keep a typed
intermediate in your weaver and turn it into a record only at the edge: NCBI resolves
both its backends into a typed `TaxonMatch` (so local and API emit identical shapes)
and `ncbi_weaver.records.taxon_record` turns it into a `ResolverRecord`.

Either way, the contract is unchanged: one record
per input in order, miss-is-data, never-`unknown` fingerprints, emit only produced
`type_id`s, and `is_configured()` reflecting data presence.

---

## Local data

A backend that reads a local copy of a source (a database built from a dump, a crawl
of the source's API, an archive the user downloads) declares it once and lets
Braidworks do the rest, the same way for every source. Declare it in the spec:

```toml
[[local_data]]
name = "traits"
description = "Microbe traits, built from the provider's dump."
filename = "traits-{release}.sqlite"   # {param} placeholders name the file
size_bytes = 1_000_000                 # shown before download; sizes the disk check
content_exclude = ["meta"]             # tables (or "meta[key]" rows) that vary between
                                       # identical builds: build time, random ids, logs

  [[local_data.input]]
  name = "dump"
  url = "https://example.org/dump.tar.gz"   # or kind = "crawl", fetched by your fetch()

  [[local_data.parameter]]
  name = "release"
  default = "2026"
```

`[bulk]` still works as shorthand for one dataset built from one download. The
scaffold generates `local_data.py` (the declaration, a provider and its entry point in
`pyproject.toml`) and a local backend that extends `braidworks.core.LocalBackend`, the
local counterpart of `ApiBackend`. It owns `fetch` (running your handlers off the event
loop, one record per query), readiness, the fingerprint (the content id `braidworks
setup` records), and a read-only session with the generation guard, and refuses a
subclass that overrides them. Each capability is one sync `@handles` method that reads
from the session it is given:

```python
class TraitsLocalBackend(LocalBackend):
    source = "traits"  # the weaver id: `braidworks setup traits`
    fingerprint_key = DATASET.name

    def data_is_valid(self, path):  # the source's own check: built, readable
        return path is not None and db_is_valid(path)

    @handles("describe_traits")
    def describe_traits(self, batch, con):
        def lookup(taxid):
            row = con.execute("SELECT ... WHERE taxid = ?", (taxid,)).fetchone()
            return {"microbe.trait.records": ...} if row else None  # None: a miss

        return self.each(batch, "ncbi.taxon.id", lookup)  # once per distinct input
```

`self.each` looks each distinct input up once and keeps the input order; raising
`InvalidResponse` fails that input only. Data that is not one built database has a
setting: `bundled_release` for data shipped in the package (FAPROTAX), `data_optional`
for a source that answers without it (AGORA's reaction database), no path for data that
is not a database (AlphaFold's archives), and `source_identity()` when the fingerprint
combines several parts. `verify` checks every backend extends `ApiBackend` or
`LocalBackend` with handlers matching the spec. You implement only:

- **`latest_release(dataset, client)`** (optional): return a
  `braidworks.core.releases.LatestRelease` naming the newest release upstream, the same
  way `build` names the one it made. Read something small (a header, a version file), never
  the data. Set `pinned` when this package names the release it builds or ships: the weekly
  watch then opens an issue when a newer one is out. `doctor` and `setup --list` use it too.
- **`build(dataset, inputs, params, out, report)`** in `local_data.py`: turn the fetched
  inputs (`inputs[name]` is a local file) into the database at `out`, and return
  `BuildInfo(release=...)` with the upstream release.
- **`fetch(dataset, data_input, params, dest, report)`**, only for `crawl` inputs: query
  the API and write what it returns to `dest` as one canonical file
  (`braidworks.core.localdata.canonical_json`). Core hashes it and keeps it next to the
  data.
- **The backend's `@handles` methods**: select each input's rows from the session and
  turn them into fields with one `project(rows, groups)` function, with `self.each` doing
  the per-input loop. Share `project` with every backend that reads the same rows, so
  local and API answers cannot drift apart.

Core does the rest: downloads (with published checksums), consent and licence
acceptance, the lock, the disk check, the atomic publish, a metadata table in every
database, a **content id** computed from the rows (the fingerprint runs record, equal
for every copy of the same data), status, `braidworks setup --verify`, and the
`braidworks setup <source>` command. A fixture database is made valid with
`braidworks.core.localdata.stamp(path, dataset, release="fixture")`.
`weaverkit verify` checks the declarations: each names the weaver as its source, feeds a
declared backend, matches the spec, and is registered in `braidworks.local_data`.

Worked examples: `weavers/disbiome_weaver/src/disbiome_weaver/local_data.py` (a crawl),
`weavers/ncbi_weaver/src/ncbi_weaver/local_data.py` (a download with a published MD5),
`weavers/gtdb_weaver/src/gtdb_weaver/local_data.py` (several datasets, file artifacts).

## HTTP ownership and configuration

Use core HTTPClientLifecycle for adapters that lazily own or borrow an injected
httpx client. Initialize ownership with _configure_client and call _ensure_open
before request access. Keep request and biological policies in the source adapter.
Expose existing source options explicitly through the public builder; reject
unknown names with reject_unknown_options. New scaffolds do this for their empty
configuration contract. Raise the core floor to 0.21.5 when using this API.
See [configuration and lifetime](../../docs/reference/weaver-configuration.md) for closing
weavers, injected clients and effective endpoint identity.

### Keep support metadata when disabling backends

Generated weavers expose `declared_manifest()` using all backend names from the spec.
Their active `MANIFEST` contains only enabled backends and omits capabilities with none.
Keep this distinction when extending the constructor: the full declaration lets callers
understand that an operation needs a disabled backend instead of appearing unsupported.
The declaration hook must perform no I/O. Handwritten adapters can keep the default hook
when their active manifest already describes their entire implementation.

Shared dispatch checks capability/backend compatibility before pacing or fetching.
An unknown capability raises `UnsupportedCapability`; a known operation with a disabled
or incompatible backend raises `BackendUnavailable`. Backend readiness remains a separate
execution check, so an enabled but unconfigured backend can trigger ordinary fallback.
