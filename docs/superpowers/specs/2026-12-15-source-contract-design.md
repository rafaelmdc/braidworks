# One source contract: transport + mapper (design, Disbiome pilot)

## Why

#434 measured that keeping sources working costs far more than adding them (median
160 hand-written lines for a first version, 734 today). Each backend does three jobs
at once: getting raw data (transport), turning it into Braidworks fields (mapping), and
plumbing (batching, missing/no-match/error handling, list sizes, fingerprints). Where a
source has both a local and an API backend, the mapping is written twice and can
disagree. P1.18 (#462) will touch every source; it should land on a smaller shape.

## Design

Composition, not inheritance. Each source writes two small parts; core owns the rest.

- **`Transport`** (strategy, per backend): `async get(capability, queries, params) ->
  list[Raw]`, one raw result per query: the source's own records (a list), or a
  no-match, or an error. Also `is_configured()` and `fingerprint()`. Local transports
  read stored records; API transports call the source; both return the *same raw
  shape*.
- **`Mapper`** (data mapper, per source): `map(capability, query, raw, groups, params) ->
  LookupRecord`: a plain function of the raw records, used by every transport, so local
  and API answers are identical by construction.
- **`SourceBackend`** (template method, in core): a `BackendBase` built from one
  transport and one mapper. It batches, calls the transport once per batch, maps each
  result, and turns transport errors and no-matches into the standard records.
- **Transport decorators** (later, in core): `Paced`, `Retrying`, `Cached`, and
  `Recording` (stores every raw response; a local snapshot is a recorded API crawl).
  Not part of the pilot.
- **Generic transports** (later): a configured `HttpTransport` for plain REST lookups
  and a `SqliteTransport` for stored records, so simple sources write only a mapper.

Non-goals: a query language in the spec; deep class hierarchies; forcing sources that
do search (NCBI fuzzy names, GTDB tree placement) into a generic transport: they keep
a custom transport and still share the mapper and backend.

## Pilot: Disbiome

- Keep the current local database (built by #446). Split `backends/local.py` into a
  `LocalTransport` (SQL that returns stored association records) and one mapper.
- Add an `api` backend: an `ApiTransport` that reads the same records from the
  Disbiome API, with the same mapper.
- Core: `braidworks.core.source` with `Transport`, `Mapper`, `SourceBackend`.

**Gate (decide with numbers before moving any other source):**
1. Hand-written lines for Disbiome's backends, before and after.
2. The API backend is a transport plus the existing mapper, with no mapping of its own.
3. Local and API answers are equal for the same inputs (a test over the fixture, and
   one live check).
4. All existing Disbiome tests pass unchanged in intent.

If the code does not clearly shrink, stop and keep only a shared local-backend base.
