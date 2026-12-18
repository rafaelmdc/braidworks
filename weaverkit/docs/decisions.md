# weaverkit design decisions

ADR-style record of the architectural decisions behind weaverkit. Most were forced
by reshaping the real `ncbi_weaver` onto the backbone (the migration acted as an
acceptance test) — that surfaced the difference between a *toy* weaver and a real
one with two backends, a multi-GB dataset, and resolver semantics.

**Unifying principle (read this first).** weaverkit defines a thin **contract** and
stays agnostic about **implementation**:

- **Contract** (weaverkit owns it): the manifest (capabilities / consumes /
  produces / output groups), shared-key reachability, map-shaped strands
  (`type_id → value`), the `is_configured` / fingerprint / golden conventions, and
  the `build_<package>()` introspection entry point.
- **Implementation** (the weaver owns it): typed domain records, custom dispatch,
  how a backend fulfills a request, fixtures. A weaver may use the generated
  plumbing *or* bring its own, as long as it **conforms to the contract**.

This principle settles B, G, and F. E is the exception: "done" must be a hard,
reproducible rule, not a freedom.

---

## Already implemented (during the migration)

These are decided and landed; listed for completeness.

- **A — always-computed groups.** A capability may declare
  `always_computed_groups` (e.g. a resolver always computes `core` before
  `lineage`); the shared mapper unions them into `computed_groups` so the cache key
  isn't under-reported. Lives as a field on the core `Capability`; the fact is
  declared in the spec, the mechanism is shared.
- **Shared runtime (maximize reuse).** The domain-neutral 80% of a weaver lives in
  `braidworks-core` — `BackendDispatchWeaver`, `map_lookup`/`map_resolver`,
  `LookupRecord`/`ResolverRecord`/`MatchStatus`/`Candidate`, and `BackendBase`. The
  scaffold generates a *thin* weaver that imports them (vocab + thin glue + backend
  stubs), instead of copying the machinery into every package. A bug fix in the
  runtime now propagates to all weavers (rather than needing a template-and-copies
  edit). "Bring your own plumbing" was available (ncbi_weaver) until #552: the shared
  runtime is now required, and NCBI runs on it; what does not fit gets a hook in core.
- **C/D — two-builder convention.** `build_<package>()` is the zero-config
  *introspection* builder that `verify` calls (backends present, possibly
  unconfigured); a domain-named builder (e.g. `build_ncbi_weaver(...)`) is the
  *configured* one. `weaver_id` may differ from the package name freely.
- **H — backbone backend construction.** Backends construct cheaply and never raise
  for missing data; `is_configured()` reports data presence; the dispatch gates on
  it. The hard "build it" error lives in the configured builder path.
- **I — graceful verify.** A misnamed builder yields a fix-oriented `BuilderNotFound`
  message, not a traceback.
- **K — fingerprint guard.** `backend_fingerprint` returns `unconfigured:<backend>`
  unless `is_configured()`, because `fingerprint()` may read the data source.

---

## B — Request interpretation lives in the dispatcher; fulfillment strategy in the backend

**Decision.** The dispatcher pre-resolves the *interpretation* of a request and
hands the backend a normalized instruction; the backend owns only the *strategy*
for fulfilling it.

**Why.** Today backends receive raw `requested_outputs` and must re-derive
`triggered_groups` and the "empty means all" rule — logic that already lives
authoritatively on `Capability`. Duplicating it into every backend means each can
get it subtly wrong, independently. Split by the *kind* of knowledge:

- **Request protocol** (which groups are triggered; empty = all) → **dispatcher**.
  It passes a resolved `groups_to_compute: frozenset[str]` (already expanded).
- **Data strategy** (lineage is a JOIN locally but a second API call remotely) →
  **backend**, keyed off declared group membership, never off re-parsing the request.

`requested_outputs` is still passed for output filtering, but backends stop
interpreting the request protocol.

## E — `--strict` is "logic proven against a declared fixture"; data availability never changes the outcome

**Decision.** Three formally separated regimes:

1. **`verify`** — structural only (manifest / reachability / fingerprints). Golden
   *may* skip; that's fine (it doesn't claim done-ness).
2. **`verify --strict`** — no placeholders **+ golden runs against a required
   fixture**. A synthetic fixture dataset is **first-class** (the preferred
   substrate): golden tests the mapping/resolution logic, not dataset completeness.
   "Skipped because no external data" is **invalid** under `--strict` (you owe a
   fixture) — not a silent pass.
3. **live / E2E** — opt-in, environment-gated (e.g. `BRAIDWORKS_RUN_LIVE`), tests
   production data. **Never** part of `--strict`.

**Why.** Tying "done" to whether production data happened to be present in CI makes
it non-reproducible, which defeats the purpose. Production-data correctness is a
separate concern and must not masquerade as definition-of-done.

## G — Dynamic `values` map at the core boundary; typed records in the weaver

**Decision.** Keep the generic mapper keyed by `type_id → value` (`values:
dict[str, Any]`). Typed domain records (like ncbi_weaver's `TaxonMatch`) live in
the **weaver**, projected into the map only at the mapper seam.

**Why.** A typed record *in core* would force core to know domain types — breaking
the domain-neutrality invariant. But typing shouldn't be lost: rich weavers keep a
typed intermediate and flatten at the edge. The shared `values`-dict records
(`LookupRecord` / `ResolverRecord` in core) stay the fine default for simple
weavers. ("Bring your own typed record, project
at the seam" is blessed, same as B.)

## F — Produced non-shared fields are visible outputs but not join-eligible

**Decision.** Visibility ≠ join-eligibility. Non-shared produced fields are allowed
as opaque/leaf outputs, are already visible in the index's `produces` column, and
become consumable by another weaver only when **promoted to a shared key** (a
deliberate edit to `keys.py`).

**Why.** "Join keys" (must be registered for reachability) and "leaf/payload
outputs" (emitted, nothing joins on them) are different things; forcing every
produced field into the shared registry would pollute it and blur its one job.
Deliberate promotion is how we avoid accidental islands and naming drift.

**Resolution:** implemented `weaverkit.keys.OUTPUT_KEYS` (a naming catalog of leaf
outputs) + `is_known_output()`; `weaverkit index` prints a non-failing advisory for
produced fields in neither `OUTPUT_KEYS` nor `SHARED_KEYS`. Catalog membership grants
no join-eligibility — promote to `SHARED_KEYS` for that.

---

## H — A capability is one typed edge; `consumes_any` collapses interchangeable inputs

**Decision.** The planner routes on **typed edges** (`consume → produce`), so each
routable edge is a capability — you can't fold N typed mappings into one capability by
parameterising the output type (the planner can't read a *parameter* to know what comes
out). Two refinements keep this from forcing edge-explosion on hub-shaped sources:

1. **Route by requested output.** One capability with one `consumes` and *many*
   `produces` already routes per output — `build_graph` emits one edge per produced type,
   and the executor passes the step's `output_types` as `requested_outputs`, so the
   backend picks its behaviour (e.g. the UniProt `to` db) from *what was asked for*.
2. **Route by present input (`consumes_any`).** For the symmetric case — many
   interchangeable *inputs* → one output — set `consumes_any`: `consumes` becomes a set
   of **alternatives**, `build_graph` emits an edge from *each* one, and the backend
   dispatches on whichever input strand is present.

A "hub" source (e.g. UniProt ID-mapping, ~100 db pairs through the accession hub) is then
**two directional capabilities** — `*_to_<hub>` (`consumes_any` over the sources) and
`*_from_<hub>` (routes by requested output) — not one opaque param-tool and not 20 edges.

**Why not one capability spanning both directions.** A single `{8 ids} → {12 ids}`
capability would make `build_graph` claim direct one-step edges the source can't do
(e.g. `gene id → kegg id`, which actually needs two hops through the hub). Splitting by
direction keeps the graph honest, so the planner composes the real multi-hop route.

**Default stays conjunctive.** Without `consumes_any`, multi-`consumes` means *all
required* (AND) and such capabilities are still **not** projected into the routing graph —
unchanged behaviour. See `Capability.consumes_any`, `registry.build_graph`, and the
`uniprot_weaver` `map_to_accession` / `map_from_accession` capabilities.

---

## Resulting work

See `weaverkit/docs/backlog.md` for the concrete, prioritized tickets these
decisions produce.
