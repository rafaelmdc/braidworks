# Benchmark: organism-name resolution accuracy (#403)

1,000 organism names with known right answers, sent to Braidworks and to three
baselines. Each answer is scored as **correct**, **flagged** (the system says the answer
needs checking: a review item, a fuzzy or partial match), **wrong** (a confident wrong
answer) or **no answer**.

| System | Correct | Flagged (right answer offered) | Wrong | No answer |
|---|---|---|---|---|
| Braidworks, local dump | 650 | 350 (350) | **0** | 0 |
| Braidworks, NCBI API | 648 | 251 (162) | **0** | 101 |
| NCBI Datasets, exact lookup | 474 | 0 | 100 | 426 |
| NCBI Datasets, top suggestion | 164 | 532 (13) | 0 | 304 |
| Global Names Verifier (NCBI) | 365 | 325 (186) | 105 | 205 |

Per group (correct / flagged / wrong / no answer):

| Group (n) | Braidworks local | Braidworks API | NCBI exact | NCBI suggestion | Global Names |
|---|---|---|---|---|---|
| exact name (150) | 150 / 0 / 0 / 0 | 150 / 0 / 0 / 0 | 150 / 0 / 0 / 0 | 7 / 96 / 0 / 47 | 116 / 30 / 0 / 4 |
| formatting (150) | 150 / 0 / 0 / 0 | 150 / 0 / 0 / 0 | 76 / 0 / 0 / 74 | 3 / 83 / 0 / 64 | 58 / 10 / 0 / 82 |
| strain suffix (150) | 0 / 150 / 0 / 0 | 0 / 150 / 0 / 0 | 0 / 0 / 0 / 150 | 0 / 150 / 0 / 0 | 63 / 75 / 0 / 12 |
| typo (200) | 0 / 200 / 0 / 0 | 0 / 99 / 0 / 101 | 0 / 0 / 0 / 200 | 0 / 99 / 0 / 101 | 0 / 189 / 0 / 11 |
| synonym or common name (150) | 150 / 0 / 0 / 0 | 148 / 2 / 0 / 0 | 148 / 0 / 0 / 2 | 15 / 104 / 0 / 31 | 28 / 21 / 9 / 92 |
| ambiguous (100) | 100 / 0 / 0 / 0 | 100 / 0 / 0 / 0 | 0 / 0 / 100 / 0 | 39 / 0 / 0 / 61 | 0 / 0 / 96 / 4 |
| no match (100) | 100 / 0 / 0 / 0 | 100 / 0 / 0 / 0 | 100 / 0 / 0 / 0 | 100 / 0 / 0 / 0 | 100 / 0 / 0 / 0 |

## What it shows

- **Braidworks gave no confident wrong answers**, with either backend. When it cannot
  be sure it says so: typos, strain names and homonyms go to review or come back
  unanswered. The baselines that answer homonyms (*Lunularia* is both a liverwort and an
  animal genus) pick one taxon without saying so: NCBI's exact lookup in 100 of 100
  cases, Global Names in 96.
- **The local backend offers the right answer for every name it flags.** All 200 typos
  and 150 strain names go to review with the right species as the first candidate, so
  a reviewer accepts instead of searching. It answers nothing on its own that it is not
  sure of.
- **The API backend is limited by NCBI's API for typos.** NCBI's `taxon_suggest` ignores
  everything after the genus and returns the genus's best-known species, and NCBI's
  `espell` returns no corrections for these names, so the right species is offered for
  only 10 of 200 typos (Global Names: 124). Strain names are fine: the binomial is looked
  up exactly and offered for review, 150 of 150. For typo-heavy lists, use the local
  dump.
- NCBI's `taxon_suggest` is an autocomplete, not a resolver: for many exact species
  names its top hit is a neighbouring species, though it reports what it matched.

## Bugs the benchmark found in Braidworks (fixed)

The first run of the Braidworks API backend gave **100 confident wrong answers**, one
for every homonym. NCBI returns one report per taxon for such a name; the backend kept
the last. It also missed names typed with underscores or extra spaces, and drew 429s by
pacing requests at 5/s where NCBI allows 3/s without an API key. Fixed in #502
(homonyms go to review; names normalized like the local backend) and #503 (pace at
NCBI's limit).

The first table also showed flagged typos and strain names with no useful candidate.
Three causes, fixed together (`braidworks-ncbi` 0.3.6): the local fuzzy search scored
only the first 1,000 names sharing a six-letter prefix, so most species of large genera
(*Astragalus* has thousands) were never considered; there was no rule for strain labels;
and a single suggestion flagged for review was not shown as a candidate, so the reviewer
could not see it. Before: the right species was offered for 6 (local) and 13 (API) of
the 350 typos and strain names. After: 350 and 160. The tables above are after all
fixes.

## The gold set

[403-names-gold.json](403-names-gold.json): drawn from the NCBI taxonomy dump of
2026-11-05 with seed 403. Every expected answer is an NCBI taxon id, `needs_review` or
`no_match`.

| Group | How it is made | Right answer |
|---|---|---|
| exact name | a species' scientific name, unique in NCBI | that taxon |
| formatting | the same in lower case, upper case, with underscores or extra spaces | that taxon |
| strain suffix | `<species> strain BW123` and similar, checked not to exist in NCBI | the species |
| typo | one substitution, deletion, insertion or swap in the epithet, checked not to exist | the species |
| synonym or common name | a synonym, common or equivalent name NCBI gives to exactly one species | that taxon |
| ambiguous | a scientific name NCBI gives to several taxa | review |
| no match | an invented binomial whose genus does not exist | no answer |

**Scoring.** A review item is *flagged*, and so is a baseline answer that the baseline
itself marks as uncertain: an NCBI suggestion whose matched term is not the name asked
for, and a Global Names match other than `Exact`. For an ambiguous name, flagging it is
the correct answer and picking a taxon is wrong. For a no-match name, no answer is
correct and any answer is wrong. "Right answer offered" counts flags whose candidates
include the expected taxon.

**Caveats.** The gold set comes from NCBI's own names, and Braidworks wraps NCBI, so the
synonym group favours NCBI-based systems; Global Names reads its own copy of NCBI and is
slightly behind it. The typo and strain groups are synthetic. The baselines were run as a
user would call them, with their defaults.

## Rerun it

```bash
UV_NO_SYNC=1 uv run python tools/benchmark_names.py gold --out bench/gold.json
for s in braidworks-local braidworks-api ncbi-exact ncbi-suggest gnverifier; do
  UV_NO_SYNC=1 uv run python tools/benchmark_names.py run \
    --gold bench/gold.json --system $s --out bench/run-$s.json
done
UV_NO_SYNC=1 uv run python tools/benchmark_names.py table --gold bench/gold.json bench/run-*.json
```

The runs and the scored table are in [403-names-results.json](403-names-results.json).
Measured on 2026-12-09 (Braidworks rows with `braidworks-ncbi` 0.3.6).
