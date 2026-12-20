# Self-maintenance: detect, explain, repair, prove (P1.17)

Status: approved in conversation 2026-12-18, after one independent audit (its nine findings
are folded in below). Parent issue #455; this design covers #456 in full and fixes the
seams #457 (agent repair) and #458 (local data releases) plug into.

## Why

Upstream sources change without telling anyone. About half of the bioinformatics web
tools published in 2010 were unreachable ten years later (Kern et al., NAR 2020). Today
the weekly live run (`.github/workflows/live.yml`) only records *that* a source's live
tests failed (`docs/internal/live-runs.tsv`, `tools/live_log.py`); nothing says *what*
changed, and nobody is told. The goal is a loop: **detect** an upstream change, **explain**
it (what changed, broke, or is just new data), **repair** it (an agent PR, #457), **prove**
it (the same contract and live tests as a human fix; a maintainer merges).

## What "an upstream change" means here

| Signal | Example | Seen through |
| --- | --- | --- |
| reachability | host gone, TLS expired, 5xx for weeks | statuses and errors across runs |
| structure | a field renamed, retyped, moved | the shape of real JSON responses vs a recorded baseline |
| meaning | a known answer changes or disappears | the spec's golden examples run live |
| protocol | auth now required, new limits, redirects, `Deprecation` (RFC 9745) / `Sunset` (RFC 8594) | statuses and headers |
| declared | a new release number, a changed OpenAPI spec | version endpoints/headers, published specs (oasdiff) |
| local data | a new NCBI dump, MONDO or GTDB release (#458) | provider release files |

## Goals, non-goals, anti-goals

- Goals: one verdict per source per run, with an explanation a person (or agent) can act
  on; an issue only when action is needed; history usable for the paper.
- Non-goals (here): #459 dependency floors and #460 docs as tests stay separate CI jobs;
  retiring sources is #461 (it consumes the `gone` verdict).
- Anti-goals: false alarms (an alarm nobody trusts is worse than none); storing upstream
  values in the repo; letting untrusted upstream text steer an agent.

## Approaches considered

1. **Contract testing (Pact).** Needs the provider to run our contracts; third-party
   providers never will. Rejected.
2. **Specs only (OpenAPI diff).** Describes what an API should return, not what it does,
   and most of our providers publish none. Kept as one later signal, not the base.
3. **Observe real traffic and compare to baselines, decide by behaviour (chosen).** The
   pattern schema-drift monitors use, adapted: behaviour (known answers) decides whether a
   source broke; shape diffs explain why.

## Design: five small parts

```
Probe ──► Observation ──► Detector(s) vs Baseline ──► Finding ──► Classifier ──► Verdict ──► Sink(s)
                                                                   ▲
                                                     Run history (live-runs.tsv)
```

Each part has one job and talks to the next only through plain data (dataclasses that
round-trip through JSON). A new signal is a new Probe/Detector pair; nothing else changes.

### Run

`Run(id, commit, date, trigger)`; `trigger` is `schedule`, `dispatch` or `test`. Every
Observation, Finding and Verdict carries its run id.

### Probe → Observation

Two probes in step 1:

- **`GoldenProbe`** runs each source's spec `[[golden]]` examples live, inside
  `weaverkit watch`, and emits **known-answer Observations** (input, expected, got,
  status) directly. Each golden is a positive control. A source should also have a
  negative control (an id that must be a miss, like PDBe's `X0X0X0`); `watch` adds one
  per capability from the spec (`[[golden]]` with `expect = {}` marks it). Sources with a
  single golden get more as part of step 1a.
- **`TrafficProbe`** records the HTTP traffic of a probe run (the goldens, and the pytest
  live suite).

**The recorder is opt-in.** The weekly job runs the whole test suite, mock tests
included, in the same processes, so an always-on recorder would write mock shapes into
baselines. Recording happens only inside `braidworks.core.observe(sink)` (a context
manager), which `GoldenProbe` and the live-test fixture use. Each pytest process appends
JSONL to `$BRAIDWORKS_OBSERVE_DIR`; `watch` merges the files. The offline test switches it
on deliberately against mocks.

**Where:** inside `PacedHTTPClient`'s `paced()` (`http_pacing.py`), after `_with_policy`.
That's the one choke point every `ApiBackend` request passes, after retries are resolved.
Each **traffic Observation** holds:
- the key: `(source, backend, capability, method, host, path template)`. The path
  template replaces id-like segments (digits, accessions, comma lists, job ids) with
  `{id}`. The capability comes from a new context var `ApiBackend.fetch` sets, which also
  follows requests into concurrent chunks. `paginate`'s `label` is kept as an optional
  name.
- the status, content type and body size;
- the retry and throttle counts;
- selected headers: `Deprecation`, `Sunset`, `Link`, `Retry-After` and version headers
  such as `x-uniprot-release`. They're captured from day one; the detector that reads
  `Deprecation` and `Sunset` comes in step 2.
- the body shape, for JSON bodies under a size cap only. Non-JSON, oversized and streamed
  bodies (PDBe's SIFTS `.xml.gz`) get status, headers and size only.

Known gaps, accepted: AGORA's local backend calls `httpx` directly for model downloads,
and GTDB's release check uses `urllib`. Both are local-data paths, covered by #458.

### Baseline

Baselines are kept per source, per traffic key, in the repo (`weavers/<src>/watch/`), so
every change is a reviewable diff.
- **Format:** a normalized subset of JSON Schema (`type`, `properties`, `items`,
  `additionalProperties`). Shapes are inferred by core's own `shape_of` (about 100
  lines; see the rulings below), then normalized:
  - an object whose keys look like ids (`{"P04637": {…}}`), or that has many keys of one
    type, becomes `additionalProperties` (a map, not fixed fields);
  - an empty array means "items unknown", not a change;
  - null to a type is additive;
  - "required" and "removed" are judged only on fields present in every sample.
- **Samples:** merged over every request of a run, and over runs when recorded.
- **Updates:** baselines are created and refreshed only by `weaverkit watch --record`,
  through a PR a person reviews; never by the weekly auto-commit.

### Detectors → Findings

Detectors are stateless: they compare one run's Observations with the baseline and
nothing else.
- `KnownAnswerDetector`: a golden that no longer matches, or that is now a miss.
- `ShapeDetector`: a field removed or retyped (severity *breaking*), or added (*additive*).
- `ProtocolDetector`: a newly seen 401/403, a new host after a redirect, throttling.
- `ReachabilityDetector`: an unreachable host, TLS errors, 5xx.

A Finding is `(run, source, backend, key, kind, severity, path, detail)`. Its `path` is a
field path limited to `[\w.\-\[\]]` and capped in length; its `detail` is short and never
holds an upstream value.

### Classifier → Verdict

The Classifier is the only part that reads history: the drift log,
`docs/internal/live-runs.tsv`, which gains `verdict` and `finding_keys` columns. There is
no second store. Its rules are an **ordered decision table**, with one test per row:

| # | When | Verdict |
| --- | --- | --- |
| 1 | a newly seen 401/403 | **broke** (auth) |
| 2 | a positive control fails or is a miss, and its negative control behaves | **broke** |
| 3 | every positive and negative control is a miss (an endpoint silently gone: `lookup` reads 400/404 as a miss) | **broke** |
| 4 | a file a source's local setup downloads is gone (#572) | **broke** |
| 5 | unreachable or 5xx in this run and the previous two | **gone** |
| 6 | unreachable, 5xx, 429 or a timeout in this run only | **transient** |
| 7 | `Deprecation`/`Sunset` seen (step 2) | **deprecated** |
| 8 | a breaking shape finding with behaviour still passing | **notice** |
| 9 | a newer release of local data than the one this repository names (step 3) | **new release** |
| 10 | a known answer changed while shape and behaviour hold | **data changed** |
| 11 | additive shape findings only | **additive** |
| 12 | otherwise | **healthy** |

Behaviour decides whether a source broke; the shape diff explains it. A breaking shape
change that hasn't broken behaviour yet (row 7) is a **notice**: worth fixing before it
bites. A source whose science changed (a taxon renamed) is **data changed**, shown in the
run summary because a spec golden needs updating.

### Sinks

Sinks share an interface; a `FakeSink` serves the tests. In step 1:

- **`SummarySink`:** the run's verdicts and findings in the job summary, always.
- **`DriftLogSink`:** a row per source in `live-runs.tsv`, with the verdict and finding
  keys.
- **`IssueSink`:**
  - one issue per source and backend for **broke** and **gone** (label `upstream-break`)
    and for **notice** and **deprecated** (label `upstream-notice`);
  - matched by a hidden marker (`<!-- upstream-watch:pdbe:api -->`) among the bot's open
    issues with that label, through the API (`gh issue list --label … --json body`), not
    search, which lags;
  - a repeat edits the body; it comments only when the set of findings changes;
  - it closes only issues it opened, after 2 healthy runs;
  - the issue holds a summary, a fenced field-path diff, the failing golden (capability
    and input), a command to reproduce, the run link, and a machine-readable JSON block
    of the findings. No upstream values or long error text ever go in.
- **Additive** and **data changed** are logged only.

**When it runs:** issues are opened only on `schedule` on `main`. `workflow_dispatch`
defaults to a dry run that writes the job summary only. The workflow gains
`issues: write`.

### Repair (#457) seams, decided now

- Issues and labels made with the workflow's `GITHUB_TOKEN` do not trigger other
  workflows. The agent therefore starts through `workflow_dispatch` (or
  `repository_dispatch`), which `IssueSink` calls after opening a `broke` issue, or through
  a GitHub App token. It starts only for issues the bot opened.
- The agent reads only the issue's JSON block (paths, kinds, the golden, the command),
  never free text. It follows a playbook, opens a PR, and never merges. A check fails any
  agent PR that changes the contract tests.

## Delivery

- **1a. Observe and explain:**
  - `Run`, `observe()` (opt-in), the recorder in `paced()`, the capability context var,
    path templates;
  - `GoldenProbe` with negative controls, plus more goldens where a source has only one;
  - shape inference and normalization, baselines, `weaverkit watch` (and
    `--record`);
  - the stateless detectors;
  - `watch` writes the job summary and nothing else.
- **1b. Decide and tell:**
  - the Classifier decision table, the drift-log columns, `IssueSink` (dedupe, edit,
    auto-close, dry run);
  - workflow permissions, wired into the weekly run.
- **2. More signals:** `Deprecation`/`Sunset`, version endpoints and headers, OpenAPI
  diffs where providers publish a spec.
- **3. #458:** local-data releases as another Probe and Detector.
- **4. #457:** agent repair.

## Done when (#456)

- **Offline:**
  - mock A records a baseline;
  - mock B (a field renamed, so the golden misses) gives **broke** and an issue with the
    right diff;
  - mock C (only values differ) gives no issue;
  - mock D (a field added) gives **additive**.
- **Live:** two consecutive real weekly runs across all sources open zero issues (the
  false-alarm check), and the drift log carries verdicts.

## Rulings taken while building 1a

- **Own shape inference instead of `genson`.** The recorder lives in core, which has no
  runtime dependencies besides `httpx`; inference with the normalization rules above is
  about 100 lines (`braidworks.core.observe.shape_of`). Cost if wrong: swapping in
  `genson` later changes only `shape_of`, since baselines are plain JSON Schema.
- **Live known answers are judged by fields, not values.** The spec goldens were written
  against the offline fixtures, so live values differ (counts grow, pageviews move,
  lists change). Live, a known answer holds when the source answers and produces every
  expected field; exact values stay the rule offline, in conformance. Each field's value
  is kept in the baseline as a 12-character digest, and a value that moved since the
  baseline is a `data` finding (log only), never breaking.
- **Only answers that held at baseline are judged.** The baseline records which goldens
  held live when it was recorded. A golden that never could (GTDB's taxid golden: only
  its local backend takes a taxid) is then ignored instead of alarming every week, and
  no per-golden backend tag is needed.
- **Negative controls are `miss = true` goldens** (one per API source), also run offline
  by conformance against the fixtures.
- **Baselines include the live tests' answers.** `make watch-record` runs the live tests
  with `BRAIDWORKS_OBSERVE_DIR` set (the pytest plugin `braidworks-observe` records only
  `test_e2e_live` modules), then the golden probes, so the weekly run's endpoints are all
  known.
- **Path templates** replace a segment with `{id}` when it is one of the batch's inputs
  (or one word of a multi-word input), has a digit, a comma, a space or underscore, or is
  an all-caps code; version segments (`v2`, `rest_v1`) and plain words stay.

## Rulings taken while building 1b

- **GitHub behind an `IssueTracker` interface.** `GhTracker` uses the `gh` CLI with the
  workflow's token; tests use a fake. The sink lists only the bot's issues
  (`--author app/github-actions` in Actions) and matches them by the hidden marker.
- **Finding ids in the JSON block are 12-character digests.** They exist only to tell
  whether the findings changed (comment or not); the readable fields sit beside them.
- **Field paths are cut to a plain alphabet and 120 characters** before they reach an
  issue (`safe`), since field names are upstream-controlled.
- **A dry run shows the issue text it would post** in the job summary, so a manual run
  checks the whole path without touching GitHub.
- **A source's drift-log verdict is the one decided by the earliest rule** across its
  backends (every source has one API backend today).

## Rulings taken while building step 2

- **What providers offer (checked 2026-12-19).** Releases: UniProt (`x-uniprot-release`
  header), NCBI Datasets, Reactome, GTDB and STRING (version endpoints; STRING's is the
  current release, since sources query a pinned one). OpenAPI: UniProt (UniProtKB),
  NCBI Datasets (YAML only, so weaverkit depends on `pyyaml`), Reactome, GTDB, AlphaFold.
  None found for PDBe, QuickGO, BacDive, Wikidata or Wikipedia. No source sends
  `Deprecation` or `Sunset` today; the headers stay watched.
- **Declared in a `[watch]` spec table**, so sources outside this repo can declare theirs.
- **Only the operations a source calls are kept**, matched against its recorded endpoint
  keys (most specific OpenAPI path wins); NCBI's 570 KB definition reduces to ten
  operations.
- **One `Evidence` object per run** feeds the detectors, so a new signal is a field, not
  another parameter on every detector.
- **A signal that cannot be read is listed in the summary, never judged.** A moved
  version or definition URL is ours to fix, not a change in the source's answers.
- **A release change is `data`; the definition's removals are `breaking` findings, read
  as `notice` while answers hold** (rule 7); `deprecated: true` on a used operation and
  `Deprecation`/`Sunset` headers give `deprecated` (rule 6, any detector).

## Rulings taken while building step 3 (#458)

- **One optional hook, `latest_release(dataset, client)`**, on each source's local-data
  provider, asked through `braidworks.core.releases`. `doctor`, `setup --list` and the
  weekly watch share it. Implemented for NCBI, MONDO, GTDB, FAPROTAX and Wikipedia; AGORA2,
  Disbiome and GMrepo publish no releases.
- **An issue only where this repository names a release** (GTDB's default, FAPROTAX's
  bundled file), labelled `upstream-release`. The others get the newest release at every
  `setup`, so theirs is listed in the job summary; an issue would ask for nothing.
- **NCBI counts as behind after 30 days**, since it republishes its dump daily.
- **Not built: publishing a snapshot for a new release (#450).** Publishing is the
  owner's decision.
- **Download addresses are checked too (#572).** VMH moved AGORA2's archive and nothing
  noticed: only APIs and release names were watched. The weekly watch now asks for every
  file a local setup downloads and stops before the content. A 404 or a web page in the
  file's place is **broke**; an outage or refusal is only noted. Crawled APIs are not
  covered by this check.
- **Provider notices** are listed in `docs/internal/upstream-notices.md`.

## Left to the builder

The exact id-segment patterns, the size cap, which headers count as version headers per
source, the JSON block's field names, and the issue's wording.
