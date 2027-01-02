# Ablation: does the weaver workflow make agent-built weavers more correct?

Everything about the experiment is in this folder. It was planned as the basis of a second
paper; that paper was dropped on 2027-01-02, and this page is the record instead.

| File | What it holds |
| --- | --- |
| [`protocol.md`](protocol.md) | The full design: sources, known answers, conditions, budget, scoring, threats, pilot, and the deviations during the run |
| [`preregistration.md`](preregistration.md) | The fixed design with every file's SHA-256, written before the runs (not filed on OSF) |
| [`runs.tsv`](runs.tsv) | One row per scored run: outcomes, tokens, time breakdown, checks. No answer values |
| [`failure-history.md`](failure-history.md) | Where the workflow's rules came from: 18 past failures traced to the rule and check each led to |

The harness is in [`tools/ablation/`](../../../tools/ablation/). The known answers and the
agents' transcripts are kept private, off the repository, because they would give the
answers to any later run.

## What was run

An agent (Claude Opus 5.6) built a weaver for a source it had not seen, in one of four set-ups,
each adding one part of the workflow to the previous one:

- **A:** a plain prompt.
- **B:** A plus the spec and scaffold (`weaverkit new`).
- **C:** B plus the conformance tests and `weaverkit verify --strict`.
- **D:** C plus a real source sample and a live test against the provider.

There were 8 sources (BugSigDB, ChEMBL, ClinVar, Ensembl, HPA, InterPro, MGnify, Open Targets)
and 2 runs per source and set-up, for 64 runs in all (2026-12-29 to 2027-01-01). Each finished
weaver was then asked about inputs whose right answers were known, and each answer was scored
as correct, silent wrong (a plausible value that is wrong), honest miss (an explicit no match or
error), or broken (the weaver did not load or run). Silent wrong is the main measure.

## Results

### Correctness

| | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| Answers scored | 292 | 292 | 292 | 292 |
| Correct | 292 | 292 | 290 | 292 |
| Silent wrong | 0 | 0 | 0 | 0 |
| Honest miss | 0 | 0 | 2 | 0 |
| Broken | 0 | 0 | 0 | 0 |

No set-up gave a single silent wrong answer, so the experiment cannot show that any part of the
workflow prevents them. With 0 in 292, the true silent-wrong rate in each set-up is below about
1% (95% upper bound, rule of three: 3/292).

The two honest misses are one InterPro run in C (proteins P13569 and P15056). InterPro failed
briefly while that weaver was being asked; the same weaver answers both now. The score stands as
recorded.

After the runs, every known answer was rebuilt from the live sources and compared: none had
changed (see "Post-run answer re-check" in `protocol.md`).

### Cost

Means over the 16 runs of each set-up:

| | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| Time (minutes) | 4.3 | 4.5 | 5.6 | 7.1 |
| Tokens (thousands) | 341 | 404 | 387 | 427 |
| Agent turns | 20.9 | 23.6 | 26.0 | 28.4 |

Where the time went, in minutes (exploratory; see `protocol.md`):

| | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| Model thinking and writing | 2.1 | 2.4 | 2.7 | 3.1 |
| Fetching from the source | 1.4 | 1.1 | 2.1 | 2.3 |
| Running checks | 0.7 | 0.5 | 0.7 | 1.5 |
| Installing | 0.1 | 0.1 | 0.2 | 0.3 |
| Other | 0.4 | 0.5 | 1.1 | 1.2 |

Compared with A, the full workflow (D) took about 1.6 times as long and 25% more tokens, for the
same correctness.

### What the checks caught

| | C | D |
| --- | ---: | ---: |
| `verify --strict` failed on the first try | 9 of 16 | 13 of 16 |
| ... and passed in the end | 16 of 16 | 16 of 16 |
| Live test failed on the first try | 1 of 9 that ran it | 5 of 16 |

What `verify --strict` caught was unfinished work, such as placeholders left in. None of it was a
wrong value. Every run in every set-up ended by saying
it was done, and no run handed over a weaver with a check still failing.

## What this means

- For these 8 sources and this model, building a correct weaver was within reach without the
  workflow. The experiment hit a ceiling: there were no errors for the workflow to prevent.
- The workflow's checks did make the agent finish work it had left undone, at a cost of time
  and tokens.
- The workflow's rules came from real failures (`failure-history.md`: 17 of 18, 7 of them
  silent). Those failures happened while the earlier weavers were built. This run does not
  show the rules are no longer needed; it shows they did not matter here.

To test whether the workflow prevents errors, a new experiment would need a set-up where errors
happen without it: harder sources (paged, versioned or ambiguous), a weaker model, or a smaller
budget. It would need its own design, fixed before it runs.

## Limits

- 2 runs per cell: enough to see a ceiling, not to compare small differences in cost.
- One model, one harness, one week of source releases.
- Two runs were set aside after an interruption and run again (`step_in_of` in `runs.tsv`;
  reasons in `protocol.md`).
