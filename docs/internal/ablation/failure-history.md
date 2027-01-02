# From failure to rule to check: the repository's history (P2.5, #415)

Qualitative evidence for the agent-workflow paper. Several rules in
[`AGENTS.md`](../../../AGENTS.md) and [`PITFALLS.md`](../../../weaverkit/docs/PITFALLS.md) were
written after something went wrong while weavers were being built, most of them by an agent.
This page traces each rule back to the failure that produced it and forward to the check that
now enforces it.

## Sources

- Git history of `main` to 2027-01-01. Of its 683 commits, 385 carry a
  `Co-Authored-By: Claude` trailer; agent co-authorship starts on 2026-06-06, four days after
  the first commit.
- Two working notes kept while the first weavers were built, later deleted once their
  findings were folded into weaverkit:
  - `docs/bacdive-build-notes.md` (9 findings, first from-scratch weaver, commit `0f3946a`);
  - `docs/molecular-weavers-build-notes.md` (21 findings across six weavers, last in
    `2ab82b5^`).
- Issue bodies for the later rules (#312, #350, #550, #552, #566, #463, #530).

## Failure types

Each row is one kind of failure, the first time the record shows it, the rule written after
it, and what checks the rule now. "Silent" means the failure gave a plausible-looking result
instead of an error.

| # | Failure type | What happened (first seen) | Silent | Rule | Check now |
| --- | --- | --- | --- | --- | --- |
| 1 | A miss read as an error | STRING answers 404 for an identifier it cannot map; the backend's `except httpx.HTTPError` turned "no match" into an error. Found by the live test, not the mocks (molecular notes #8, #9; again for PDBe #15 and AlphaFold #17). | no | "An HTTP 400/404 is a miss, not an error"; `ApiBackend.lookup` decides it (PITFALLS 10) | verify rule **BW005** (no hand-written status decisions), Ruff banned-api, conformance; `lookup` owns the mapping (#43, #552) |
| 2 | Large batches silently empty | A big Wikidata SPARQL `VALUES` batch made a GET URL the service refused, so every batch over a few dozen names returned all no-match: 0 of 305 names resolved (`0323e62`). | **yes** | Backends honor the batch through `self.lookup`, chunked to the provider's limit (AGENTS.md Boundaries) | `[backend.<name>]` `chunk_size` in the spec; generated conformance check of requests per batch (#550, #563) |
| 3 | One call per input | Several backends looped one HTTP request per query, so one gene's 632 orthologs became 632 serial calls and a 120 s timeout (`caa4f20`, #104). | no (slow) | "Backends must honor the batch — bulk the upstream calls" | a `*_batches_many_into_one_request` test per API backend; **BW001**, **BW002** (no hand-made concurrency or chunking) |
| 4 | Hand-copied request plumbing | After #550 only 3 of 11 API sources used the shared batching; still copied were 11 private invalid-response classes, 28 except tuples, 26 not-found blocks, 7 chunk loops and Wikidata's own retry (#552). | partly | "An API backend extends `ApiBackend`; declare the provider's limits" | verify rules **BW001–BW007**, conformance, Ruff, import-linter, with no opt-out (#554, #564) |
| 5 | A cut list that looks complete | Lists were sliced for display, and `.count` meant different things per source: STRING showed 25 partners with count 25 while p53 has 2,396; Disbiome counted experiments next to a list of diseases (#312, #350). | **yes** | "Return the whole list; never slice for display"; `Listing(total=…)`; one meaning for `.count` (PITFALLS 12) | verify rejects an undeclared `.count`; golden `<list>.total`; results show "25 of 321" (`8507a0e`, `772b31a`) |
| 6 | Ids that fail to join | A producer emitted `ncbi.taxon.id` as an int and a consumer held a string, so cache keys differed and joins silently failed (`4080b7e`). | **yes** | One canonical value type per shared key | weaverkit parity test between the key registry and core's canonical types |
| 7 | Cache never invalidates | A fingerprint of `""` or `"unknown"` disables cache invalidation; an `unconfigured:` fingerprint also crashed the golden test instead of skipping it (`4080b7e`). | **yes** | "Never return `unknown` (or empty) from a fingerprint" (PITFALLS 3) | conformance rejects empty, `unknown` and unconfigured fingerprints; verify requires real ones |
| 8 | A drift test that never runs | The scaffold's live test shipped with a `TODO-real-input` placeholder; it is skipped without `BRAIDWORKS_RUN_LIVE=1`, so an unfilled test passed `--strict` (molecular notes #2). | **yes** | "Fill in the live E2E" (PITFALLS 13; AGENTS.md step 4) | `verify --strict` fails while the placeholder remains (`a332c0c`) |
| 9 | Upstream changes unseen | CI mocks every response, so a source that changes its answers turns a backend into all no-match while tests stay green (AGENTS.md, molecular notes #9). | **yes** | "Run the live E2E after touching any `api` backend" | weekly live run and `weaverkit watch` against recorded baselines, one issue per broken source (#456, #567, #568) |
| 10 | Invented schema | A backend written from a guessed response shape. Named as a risk when the spec format was designed (`958b0d6`), not as an observed incident. | **yes** | "`source_sample` must be real" (PITFALLS 6) | validate requires a non-empty `source_sample`; whether it is real is not checked. Condition D of the ablation tests its value. |
| 11 | Weaver not discoverable | The scaffold omitted the entry-point block; it was added by hand four times in four weavers (molecular notes #1, #6, #10, #14). | no | "The scaffold generates the entry-point block — don't remove it" | the scaffold generates it (`a332c0c`) |
| 12 | Workspace broken by a half-made weaver | A spec saved under `weavers/` before scaffolding made every `uv run` fail, because the `weavers/*` glob expects a `pyproject.toml` (BacDive notes #2). | no | "Keep the spec outside `weavers/` until you scaffold" | none; documented only |
| 13 | Generated file edited by hand | Regenerating an implemented package overwrote its backends, factories and tests; hand edits to `vocab.py` drifted from the spec (`5b6e59d`, `936568b`). | no | "Don't hand-edit generated `vocab.py`"; safe regeneration | verify checks `vocab.py` against the spec |
| 14 | Private downloads and build times | Local sources wrote their own download and `ensure_*` scripts and stored build times inside the data, so identical data got different ids (#449, #566). | partly | "Local data goes through `braidworks setup`" (PITFALLS 14) | verify checks `[[local_data]]`; every local backend extends `LocalBackend` (#543, #566) |
| 15 | Calls the provider offers, unlisted | No record of which of a provider's calls a weaver uses, skips or should add, so gaps were found by hand in the capability audit (#463). | no | every weaver keeps `upstream.toml` | verify fails on undecided calls; `--strict` requires the file; the watch logs new provider calls (#580) |
| 16 | Declared floors that do not install | Packages declared lower library and core versions than they worked with (#459). | no | raise the floor, don't pin the job | `oldest` CI job and `make floors-check` (#573) |
| 17 | Messy input changes an answer | An invisible character in a gene symbol changed its answer silently; blank list items were dropped and the rest renumbered (#530, `8be67ce`). | **yes** | inputs are cleaned in core; every list item keeps its row | seeded fuzz check in CI |
| 18 | Release forgotten | The manual tag step after a version bump was forgotten (molecular notes #21). | no | "Do NOT create git tags by hand" | CI creates the missing tags after checks pass (`a332c0c`, `0e02732`) |

## What the record shows

- **Most rules came from something that happened.** 17 of the 18 rows start from an observed
  failure with a commit, note or issue behind it. Row 10 (`source_sample`) was a design
  decision made in advance.
- **The costly failures are the silent ones.** Seven of the 17 observed failures gave a
  plausible-looking result instead of an error: an empty batch, a cut list, a failed join, a
  cache that never cleared, a skipped test, an unseen upstream change, a changed answer (row
  10, the invented schema, would be silent too). These are the failures the ablation's
  primary measure, the silent-wrong rate, was designed to catch.
- **Rules became checks in steps.** The usual order is a note in the build log, then a
  sentence in `AGENTS.md` or `PITFALLS.md`, then a scaffold change or a `verify` rule. Rows
  1 and 4 show the whole path: a 404 special-cased by hand in one weaver (June), a shared
  helper and a written pattern (#43), then a base class that owns the decision and a verify
  rule that fails on a copy (#552).
- **The same lesson, learned repeatedly, was the signal to automate it.** The entry-point
  block was added by hand four times before the scaffold generated it; 404-as-miss was
  rediscovered in three weavers before it moved into core.
- **Live tests found what mocks could not.** Rows 1 and 9 were found only against the real
  service. That is why the live test became part of the definition of done, and why
  condition D of the ablation adds one.

## Limits

- **Attribution is noisy.** A `Co-Authored-By: Claude` trailer says an agent helped write a
  commit, not that the agent caused the failure it fixes. Some failures (rows 6, 16, 18)
  would happen to any author.
- **The record is what was written down.** Failures fixed without a note or a telling commit
  message are missing, so the table undercounts.
- **No counterfactual.** The table shows that rules followed failures, not that the rules
  prevent them. The ablation (#414) is the test of that, and on its eight sources even the
  plain agent made no silent errors.
- **Some checks are weak.** Row 10 checks only that `source_sample` is non-empty, and row 12
  has no check at all.
