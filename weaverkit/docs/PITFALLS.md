# Pitfalls — the short list

The handful of mistakes that actually recur when building a weaver. Each is a
do/don't pair. Keep this list short; if it grows, the important ones get lost.

1. **fetch must return one record per input, in order.**
   Don't drop misses, reorder, de-duplicate, or merge. Do append exactly one
   `Record` per query in the same order — a miss is `found=False` (or
   `MatchStatus.NO_MATCH`), still in its slot. The dispatch aligns by position.

2. **A miss is data, not an error.**
   Don't raise when a lookup finds nothing. Do return `found=False` /
   `NO_MATCH`. Reserve exceptions for *structural* faults (misconfiguration),
   surfaced via `is_configured` / construction — not per-entity data outcomes.

3. **Never return `""` or `"unknown"` from `fingerprint()`.**
   That silently disables cache invalidation (conformance rejects it). Do return
   a stable, version-specific string that changes iff the data changes (release
   tag, dump date, content checksum).

4. **Don't hand-edit `vocab.py`.**
   It's generated from `weaver.spec.toml`. Edit the spec and re-run
   scratch generation and selective vocab copying; `verify` checks the two stay in sync.
   Never force-regenerate an implemented package: backends/factories/tests are overwritten.
   See [safe regeneration](safe-regeneration.md).

5. **`consumes` must be a registered shared key (but an unmet key is OK).**
   Don't invent a private input type. Do pick from `weaverkit/src/weaverkit/keys.py`,
   or add a genuinely new bridge key there in the same PR. Aim to consume something
   another weaver produces — but if nothing produces it *yet*, keep the weaver
   anyway; it still retrieves data, and may link in later. Connect when you can;
   an island is allowed.

6. **`source_sample` must be real.**
   Don't invent a plausible-looking schema. Do paste an actual snippet of the
   source — it's the anti-hallucination guard proving the schema was observed.

7. **Emit only this capability's produced type_ids.**
   `record.values` keys should be the produced `type_id`s from the spec (the
   mapper filters to the requested subset). Don't stuff raw source column names
   in — map them to the spec's output type_ids.

8. **Don't weaken the contract/conformance tests to go green.**
   If `WeaverConformanceTests` or the contract tests fail, fix the code. Changing
   a check is a deliberate, reviewed act with justification — never a quiet edit
   to pass CI.

9. **Don't commit data artifacts.**
   Databases, dumps, and archives are git-ignored. A bulk source belongs behind
   `ensure_<db>_db` (downloaded into the user cache), not in the repo. (A *tiny*
   bundled sample like `example_weaver`'s 5-row CSV is fine.)

10. **An HTTP 400/404 is a miss, not an error — and `lookup` decides it.**
    `ApiBackend.lookup` turns a 400/404 into a miss and 5xx/network/timeouts into an
    error for that chunk's ids; never catch `httpx.HTTPStatusError` or call
    `is_not_found_status` yourself (verify rule BW005). Two cases need you to say what a
    404 means: a follow-up request for an optional part (`self.get_if_found(url)` →
    `None`), and an endpoint where a 404 never means "no match", like a job API or a
    query service (`lookup(..., not_found_is_miss=False)`). (A blanket error bit STRING;
    mocks missed it, the live E2E caught it.)

11. **Make ambiguous picks deterministic.**
    Don't trust the API's relevance ranking to be stable — it isn't. Do sort by an
    explicit total order with an id as the final tiebreak, so the same input always
    yields the same representative. For "list" outputs: dedup by stable id, sort, and
    return them all.

12. **Cap a list only with a `Listing` that says so.**
    Don't slice a list for display (`[:10]`, `[: self._limit]`) or put its size in a
    `coverage` dict. Do return everything retrieved; when a retrieval bound (page cap,
    `max_partners`) may have cut it, return `Listing(items, total=n)` or
    `Listing(items, total=None, complete=False)`. A plain list claims to be complete.
    Pin the true size with a golden `"<list>.total" = N` and in the live E2E.

13. **Fill in the live-E2E (`tests/test_e2e_live.py`).**
    Don't ship the `"TODO-real-input"` placeholder — it's skipped without
    `BRAIDWORKS_RUN_LIVE=1`, and `--strict` now flags it. Do replace it with a real
    known-truth example; the live test is your schema-drift detector.

14. **Local data goes through `braidworks setup`, not a private script.**
    Don't write your own download, lock, or `ensure_*` function, open a new connection
    per lookup, or record the build time inside the data. Do declare `[[local_data]]`,
    implement only `build` (and `fetch` for a crawl), and list in `content_exclude`
    anything that changes between identical builds, so the content id stays honest.
    Everything that changes answers must stay inside the id.

See also: [implementing-backends.md](implementing-backends.md) (per-function
contracts, incl. the **Fetch patterns** section) and
[AGENTS.md](../../AGENTS.md) (the full boundaries).
