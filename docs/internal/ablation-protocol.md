# Ablation protocol (draft)

Draft for [#391](https://github.com/rafaelmdc/braidworks/issues/391). When it is
agreed, it is pre-registered on OSF ([#411](https://github.com/rafaelmdc/braidworks/issues/411))
before any agent run. Sections map to the sub-issues #392–#397. Numbers marked
*(pilot)* are starting values that the pilot ([#398](https://github.com/rafaelmdc/braidworks/issues/398))
checks and may change before pre-registration.

## Question

Does each part of the weaver workflow make agent-built weavers more correct? The parts
are added one at a time: plain prompt, then spec and scaffold, then the conformance
checks and `verify --strict`, then a real source sample and live tests.

**Hypotheses**

1. Each added part lowers the rate of silent wrong results: outputs that are wrong
   while the weaver reports success.
2. Each added part raises the share of mistakes caught by a check during the run,
   rather than left in the finished weaver.
3. Cost (tokens, time) is reported per condition. No direction is predicted.

## Sources (#392)

New to the repository: no weaver, spec or dataset exists for any of them, and none is
built outside the experiment ([#386](https://github.com/rafaelmdc/braidworks/issues/386)).
Chosen partly from the sources competitors cover and Braidworks lacks
([#480](https://github.com/rafaelmdc/braidworks/issues/480)), so the experiment also
closes those gaps. That reason is declared here so it is not mistaken for a hidden
selection effect.

**Decided by the owner on 2026-12-07.** Endpoints checked the same day.

| Role | Source | Access | Kind | Connects through | Licence | Why |
|---|---|---|---|---|---|---|
| Pilot | bugphyzz | dump (Zenodo) | lookup | `ncbi.taxon.id` | CC-BY-4.0 / CC-BY-SA-4.0 | Microbial traits; overlaps BacDive, so sources can be compared |
| Pilot | Bgee | API | lookup | `gene.ensembl.id` | CC0-1.0 | Gene expression by anatomy; small, stable API |
| Experiment | BugSigDB | dump (CSV export) | lookup | `ncbi.taxon.id` | CC-BY-4.0 | Published microbiome signatures; the microbiome niche |
| Experiment | MGnify | API | lookup | studies, samples, biomes | EMBL-EBI terms (to confirm) | Microbiome studies and analyses |
| Experiment | Ensembl | API | resolver | `gene.symbol` → `gene.ensembl.id` | no restrictions | gget's core source; symbols are ambiguous across species |
| Experiment | ChEMBL | API | resolver | drug name → `chembl.id` | CC-BY-SA-3.0 | Drugs and targets; names have many synonyms |
| Experiment | Open Targets | GraphQL API | lookup | `gene.ensembl.id`, diseases | CC0-1.0 | Target–disease evidence; the only GraphQL source |
| Experiment | InterPro | API | lookup | `protein.uniprot.accession` → `protein.interpro.id` | CC0-1.0 | Protein domains; fills an existing key |
| Experiment | Human Protein Atlas | dump (TSV) | lookup | `gene.ensembl.id` | CC-BY-SA-3.0 | Tissue and subcellular location |
| Experiment | ClinVar | dump (variant summary) | lookup | `gene.symbol`, variants | Public Domain | Clinical variants; asked for by reviewers of similar tools |

Mix: 3 dump and 5 API sources in the experiment, 2 resolvers, 2 microbiome sources
(plus bugphyzz in the pilot). Not chosen: KEGG (licence does not allow redistribution),
Europe PMC (literature, outside the biological data the tool joins), GTEx (overlaps Bgee
and the Protein Atlas). CC-BY-SA-3.0 is not yet in core's licence table; adding it is
part of shipping those weavers (#431), not of the experiment.

## Known answers (#393)

- For each source, 10–20 input → expected output pairs, plus 3 inputs that have no
  answer in the source (the right result is "no match").
- Taken from the source's own pages or documented examples and checked by hand, before
  any agent output exists.
- Stored outside the repository and outside every workspace (a private location only
  the experimenter can read). The pre-registration records each file's SHA-256, so the
  answers cannot change after the runs.
- Each file names the comparison rule per output field: exact, case-insensitive,
  set (precision and recall), or numeric with a tolerance.

## Conditions and workspaces (#394)

Every run starts in a new, empty directory created by one script:
`tools/ablation/make_workspace.py <condition> <source> <dir>`. It writes `CLAUDE.md`
(the condition's instructions, from `tools/ablation/conditions/`), `TASK.md` (from
`tools/ablation/tasks/<source>.toml`: inputs, outputs and any new keys, never answers),
a `pyproject.toml` pinning `braidworks-core` (and `weaverkit` from B on), and
`MANIFEST.json` with the SHA-256 of every file. The agent cannot reach this repository,
its git history or any existing weaver. `tools/tests/test_make_workspace.py` checks
each condition's file set.

Common to all conditions:

- Python 3.12, `uv`, and `braidworks-core` installed from PyPI at one pinned version:
  **braidworks-core 0.65.5 and, from B on, weaverkit 0.47.3** (owner, 2026-12-29: the
  current release, so the experiment tests the workflow the tool paper describes). The
  pilot ran on 0.39.0 and 0.20.0; the harness is re-checked on the new versions before
  the full run (one run per condition).
- Network access to the source (and to PyPI for dependencies). Nothing else is
  blocked, and that is a stated limit (the agent could search the web).
- The same task text: "Build a weaver for <source> that turns <inputs> into
  <outputs>", plus a short paragraph on what a weaver is. Conditions only add to it.
- Model: **`claude-opus-5-6`** for every run (owner, 2026-12-29: the same per-token
  price as `claude-opus-5-5`, which the pilot used, so the newer model). The pilot's
  per-run cost is a projection for it, not a measurement.
- Agent: Claude Code run headless with one pinned model ID, the same tools and the
  same permission mode for every run.

| Condition | Adds to the workspace |
|---|---|
| A · Plain | Only the common files. The agent writes the weaver from core's public API. |
| B · Spec and scaffold | `weaverkit` reached through `bin/weaverkit` (`tools/ablation/shim.py`), which runs only `new` and then removes the generated tests, the Makefile `verify` target, the worklist and the contributing guide. Instructions for the spec and scaffold steps. |
| C · Checks | Everything in B, plus the generated conformance test, `weaverkit verify --strict` as the finish line, and the backend guide and pitfalls list. |
| D · Full workflow | Everything in C, plus the rule that `source_sample` must be pasted from the real source and that a live end-to-end test must pass. This is the workflow in `AGENTS.md`. |

Input keys that no weaver registers yet (`drug.name`, `variant.clinvar.id`,
`mgnify.study.id`) are listed in `TASK.md` under "New keys". From B on, the agent
declares them in the spec's `[keys]` table (weaverkit 0.20.0, #491), as any weaver built
outside this repository would. Condition A has no spec, so the question does not arise.

In B, `weaverkit` is still installed, so an agent could call its checks directly, and
comments in generated code mention `verify`. B transcripts are scanned for verify calls
and conformance imports; each one is reported as leakage.

## Intervention policy and budget (#395)

- One headless session per run. No human messages during the run.
- The run ends when the agent says it is done, or at the cap: 60 minutes wall time or
  3 million tokens *(pilot)*. A run that hits the cap is scored as it stands.
- A human steps in only for the environment (source down, rate limit, tool crash),
  never for the code. A step-in restarts the run from an empty workspace and is
  logged with its reason. A run restarted twice is recorded as an environment
  failure and left out of the correctness analysis, but reported.
- **2 runs per source and condition: 8 × 4 × 2 = 64 runs** (owner, 2026-12-29). The
  design first planned 3 (96 runs); the subscription's usage allows 2 at present. Two
  runs per cell still measure run-to-run variation, with wider intervals than three
  would give; that is a stated limit. Pilot: 2 sources × 4 conditions × 1 run.
- Caps agreed by the owner on 2026-12-07 as starting values for the pilot; the pilot
  finished every run far inside them, so they stand.

**Task text names the answers' exact view of the source.** Found in the pilot: Bgee's
task asked for "anatomical entity or cell type ids" while the answers group Bgee's calls
by anatomical entity only, so a correct reading of the task scored as wrong. Every task
output now names the endpoint, grouping or export its answer comes from, and before the
full run each task is checked against its answer builder. Done 2026-12-29 for the eight
experiment tasks: each output names the endpoint, export file or column, and settings
(such as Open Targets' default direct-and-indirect associations) its answer builder
used, and every answer field is an output its task asks for.

## Running a cell

`tools/ablation/run.py <condition> <source> --model <id>` runs one cell end to end and
writes everything under `~/braidworks-ablation/runs/<run id>/`:

1. Builds the workspace and installs its environment (`uv sync`).
2. Runs Claude Code headless on a Claude subscription, logged in with a long-lived
   token from `claude setup-token` (no API billing). The run's home directory is empty
   inside the sandbox, so no user settings, plugins, hooks, memory or MCP servers reach
   it (`--strict-mcp-config` as well). The condition's instructions are passed with
   `--append-system-prompt-file`. Cost is recorded as tokens and wall time; the dollar
   figure Claude Code reports is kept only as a reference price. Runs share the
   subscription's usage limits, so a run that hits one is an environment failure and is
   rerun, not scored. The transcript is saved as it streams (`transcript.jsonl`).
3. Installs the finished weaver in a fresh environment, builds its local data with
   `braidworks setup --all` (nothing to do for an API source; any `<package>-ensure`
   script a weaver ships on its own runs too), and asks it for every known-answer input
   (`probe.py`). The probe receives inputs and output names only.
4. Scores the observations (`score.py`) and writes `run.json`.

Every step that runs agent-written code runs in a bubblewrap sandbox
(`tools/ablation/sandbox.py`): read-only system directories, the `claude` and `uv`
binaries, an empty home and the run's own directory. It keeps the network but cannot see
this repository, the known answers or the experimenter's home, and it starts with an
almost empty environment.

**Caps as implemented.** The run stops at 60 minutes, or when counted tokens pass 3
million. Counted tokens are input + output + cache writes; cache reads (the same context
re-sent each turn) are recorded but not counted. `--max-budget-usd` (default $50) is a
backstop.

Every pinned package is on PyPI (since 2026-12-29). `--wheelhouse DIR`, which pointed
the pilot's workspaces at wheels built from the release tags, is kept for a rerun but
not used; the workspace manifest records it when it is.

## Metrics and scoring (#396)

Scoring is one script, the same for every condition. Run IDs are shuffled so the
scorer does not see the condition. The scorer is first tested on hand-made weavers
that are known to be right and known to be wrong.

**Correctness**, per known-answer pair, from running the finished weaver through
`braidworks.get` in a clean environment:

| Outcome | Meaning |
|---|---|
| correct | every expected field matches under its rule |
| silent wrong | the weaver reports success but a value is wrong, or it answers a "no match" input |
| honest miss | the weaver says no match or error where an answer exists |
| broken | the weaver does not install, register or run |

Primary metric: silent wrong rate (silent wrong ÷ all pairs). Secondary: correct rate,
and precision and recall for list outputs.

**Process**, from the session archive (`tools/agentlog.py`, #390): tokens (input,
output, cache), wall time, number of test or verify runs before the first pass,
step-ins, and whether the agent declared itself done.

**Caught vs got through**, computed by `tools/ablation/process.py` from the transcript,
with rules fixed 2026-12-29 (#413):

- A *check* is a shell command that runs the weaver's tests (pytest, `make test`), its
  live test (`test_e2e_live` or `BRAIDWORKS_RUN_LIVE`), or `weaverkit verify`. Reading or
  searching files that mention them is not running them.
- A check's outcome is read from what it printed, never its exit status: agents pipe
  checks through `tail`, which hides the exit status. Tests fail when pytest's own
  summary line counts a failure or an error and pass when it counts only passes;
  `verify` passes on "is complete" or "conforms to" and fails on one of its problem
  headers. A check that printed neither (a chained command that stopped before it) is
  not counted.
- A mistake is *caught* when a check fails and a later run of the same kind of check
  passes: each streak of failures ended by a pass counts once.
- A mistake *got through* when it is still in the finished weaver: each output field
  wrong in at least one known-answer pair counts once; a weaver that does not install
  or run counts as one. Honest misses are reported beside them.
- *Caught share* = caught / (caught + got through), per run.
- Also recorded: checks run per kind, runs to the first pass, whether the last run of
  each kind passed, and *declared done* (the agent's last message contains `DONE`).

`tools/ablation/collect.py` writes every scored run as one row of a table (all the
measures above, the token breakdown, turns and step-ins); runs stopped by the
environment are listed apart and never enter it. A restart after an environment step-in
is run with `--step-in-of RUN_ID --step-in-reason TEXT`, which run.json records.

**Analysis**: per-condition rates with bootstrap 95% intervals. A mixed-effects
logistic model of pair-level correctness with condition as a fixed effect and source
as a random effect. Planned contrasts: A vs B, B vs C, C vs D. Anything else is
labelled exploratory.

## Threats to validity (#397)

- **One developer, one project.** The workflow was designed by the experimenter, who
  also wrote the known answers. Mitigations: answers fixed and hashed before the runs,
  blind scoring, the protocol pre-registered.
- **Models change.** One pinned model ID; the run dates are recorded. Results describe
  that model.
- **Training data.** The sources are well known, and this repository is public, so a
  model may have seen Braidworks weavers. This could help condition A most, which
  would shrink the measured effect rather than inflate it. The model's training cutoff
  and the repository's publication date are reported.
- **Sources change during the runs.** The known answers are checked again after the
  last run; pairs whose true answer changed are dropped and reported.
- **Few sources.** Eight sources limit how far the result generalises. Source is
  modelled as a random effect and per-source results are shown.
- **Open web.** The agent can search the web in every condition. That is equal across
  conditions, and it is what real use looks like.
- **Git attribution.** For the history mining (#415): agent-written code is not always
  marked with a co-author line, so agent shares from git are lower bounds.

## Pilot decision (#398)

The pilot measures tokens and time per run and projects the cost of the full run. It ends
with one recorded decision: full run, a smaller run (fewer sources or runs per cell),
or a workshop paper only. It also checks that the workspace script, the scorer and the
caps work.

**Run count (owner, 2026-12-29):** 2 runs per cell, 64 runs, about 13 subscription
windows. Decided at the start of P2, as recorded above.

**Harness re-check (2026-12-29):** on core 0.65.5, weaverkit 0.47.3 and `claude-opus-5-6`,
bugphyzz × A–D, one run each: all four correct (18/18), no leakage, 2.8–5.1 minutes and
409k–523k counted tokens per run, about 2.4× the pilot's tokens. One 5-hour window held the four
runs alongside interactive use; at that rate the 64 runs need about 16 windows. The
pre-registration text, with every file's SHA-256, is
[`ablation-preregistration.md`](ablation-preregistration.md).

**Pre-registration (owner, 2026-12-29):** not registered on OSF for now. The protocol, the
fixed design and every file's SHA-256 ([`ablation-preregistration.md`](ablation-preregistration.md))
are committed before the first full run, so the git history is the timestamped record.

**Full run (#414).** `tools/ablation/batch.py` runs the 64 cells in one order, shuffled with
seed 414 so time of day and source drift do not line up with a condition. It skips cells
already scored, waits for the usage window after a limit stop, and restarts an
environment failure at most twice with the step-in recorded. After each scored run it
writes every scored run to
[`benchmarks/ablation-runs.tsv`](benchmarks/ablation-runs.tsv) and commits it on the
`ablation/results` branch, so each result is timestamped as it arrives. The table holds
outcomes, rates and counts only; transcripts, weavers and probe outputs contain the
answers and stay private.

**Deviation 1 (2026-12-29, after run 5 of 64): two-input tasks are probed directly.** The
planner routes single-input capabilities only, so the Ensembl task (gene.name and
gene.organism, as one capability, as the task asks) had no route: run `ensembl-A`
scored as broken on all 19 pairs although its weaver was right. The probe now calls the
capability that consumes exactly the task's inputs when routing finds no path; nothing
changes for single-input tasks (the other seven sources). `ensembl-A-20261229-194113`
was re-scored from its saved weaver, with no new agent run: 19/19 correct; the first
score is kept beside it.

**Deviation 2 (2026-12-29, after run 13 of 64): Open Targets answers rebuilt; BugSigDB pinned.**
Run `opentargets-B` scored 15/18 silent wrong. The cause was the answer key, not the agent:

- Open Targets moved to a new endpoint, `https://api.platform.opentargets.org/graphql`, with
  release 26.12; `/api/v4/graphql`, which the answers were built from, stays on 26.09. An agent
  reading the documentation today finds the new one.
- The task said the count used "direct and indirect evidence". That was wrong: the default on
  both APIs is direct evidence only (`enableIndirect` off on v4, `indirectWeight` 0 on the new
  one), and the answers used the default. The wording was added in #625 without checking.

The answers were rebuilt from the new endpoint with its defaults (same 15 genes and 3
no-match inputs; the old file kept as `open_targets.v1.json`), and the task now names the
endpoint, the release and the defaults. The rebuilt answers match the B run's weaver on every
count it was scored wrong on. The rebuilt pairs are not yet checked by hand. The B run is
redone under the corrected task; its first score is kept apart in
`~/braidworks-ablation/full-superseded/`.

A release check before every step found BugSigDB's export changes hourly. Its task now names
the export commit the answers came from (`cd01f1c`, 2026-12-07 14:02 UTC; the file there is
byte-identical to the answers' source), so no answers change. ClinVar published a newer weekly
file (2026-12-28); both ClinVar runs so far match it, and the post-run re-check covers it.
From here, `tools/ablation/releases.py` runs before every step, and a step does not start
while a source's release differs from its answers'.

**Exploratory measure added at run 33 (2026-12-30): where the time goes.** Every run already
recorded its wall time and the model's own time (`duration_api_ms`). `process.py` now also
splits the agent's command time by kind, from each command's timestamp to its result's:
installing (uv sync, pip install, scaffolding), fetching (curl, URLs), checking (tests,
`verify`, live tests) and other. Commands run at the same time each count in full. It is
computed from the saved transcripts, for the runs before it too, and is exploratory: it was
not in the design before the runs began.

A run during which the machine slept shows one command longer than the whole run (the run's
clock stops during sleep; transcript timestamps do not). Its time breakdown is left blank
and the run flagged (`clock_gap`); its correctness and tokens are unaffected. One run so far:
`clinvar-C-20261229-235121`, which finished and scored after the machine woke.

**Harness fix (2026-12-31, after run 51 of 64).** Run `clinvar-B-20261231-173110` finished and
was probed, but the harness crashed while scoring it, before writing its record. Claude Code
had written a `permission_denied` notice whose `message` is plain text, and `process.py`
read every `message` as a structured one. The run's agent measures (wall time, tokens) were
held in memory and lost, so the run cannot be re-scored. It is treated as an environment
interruption: set aside in `full-superseded/` and the cell run again from an empty
workspace, with the step-in logged. `process.py` now skips such notices; no score changes.

**All 64 runs scored (2027-01-01).** Every cell has two runs; no run has a clock gap. One
run, `interpro-C-20270101-112521`, has 2 honest misses (P13569, P15056): its weaver returned
nothing for them during the probe. The same weaver, run again afterwards on the same inputs,
returns their entries, and the API answers them, so the probe met a passing InterPro failure
and the weaver reported no answer rather than a wrong one. The score stands as recorded; it
is not re-probed.

**Post-run answer re-check (2027-01-01).** Each source's answers were rebuilt with the same
builders into a separate folder (the stored answers untouched; every file still matches its
SHA-256 in the pre-registration) and compared pair by pair:

| Source | Pairs | Changed | Note |
| --- | --- | --- | --- |
| ChEMBL | 19 | 0 | |
| ClinVar | 18 | 0 | rebuilt from the 2026-12-28 weekly file |
| Ensembl | 19 | 0 | |
| Human Protein Atlas | 18 | 0 | file unchanged since 2026-11-10 |
| InterPro | 18 | 0 | |
| MGnify | 18 | 0 | |
| Open Targets | 18 | 0 | release 26.12 |
| BugSigDB | 18 | not rebuilt | the task names the export commit the answers came from |

No true answer changed, so no pair is dropped.
