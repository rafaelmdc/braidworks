# What a source costs to add and to keep working (#434)

How much code a source needs, and what it has taken to repair one after its upstream
changed. Measured from this repository's history on 2026-12-10, for the 15 sources built
with the scaffold (`ncbi_weaver`, written by hand on purpose, and `example_weaver` are
left out). The script is shared with #415.

## Numbers for the paper

- **A first version takes about 160 lines of code written by hand** (median; range
  72–565). The nine sources served by an API took 72–232 lines; five that download and
  build a local database took 420–565, most of it the builder (FAPROTAX, a small table
  shipped with the package, took 109). The scaffold wrote another 112–172 lines of
  each, and its tests.
- **Six sources were added in under an hour.** On 2026-06-13 the protein-hub sources
  were committed 7 to 21 minutes apart: UniProt 21:38, STRING 21:59, QuickGO 22:06,
  PDBe 22:18, AlphaFold 22:28, Reactome 22:37.
- **Keeping sources working has cost more than adding them.** Today the same 15
  sources have a median of 734 lines written by hand (range 243–1,510): validation of
  responses, list totals, release identity, local-data builds, review records. The
  scaffold's share of the code fell from 37% to 23%.
- **Four upstream changes have broken a source.** The three that needed new code
  changed 58–226 lines of it in the source's own package; the fourth needed a 6-line
  test change. Two were fixed the day they were found. Two stayed broken 26 and 31
  days because the weekly live run stopped at the first failing source, so no one saw
  them; it now tests every source (#436).

## Code by hand and generated

A line counts as generated when the scaffold, run on the weaver's own spec, writes the
same line in the same place; every other non-blank line of Python was written by hand.
The spec is written by hand and counted on its own.

**Today**

| Source | Spec | Code: generated | Code: by hand | Tests: generated | Tests: by hand |
|---|---|---|---|---|---|
| agora | 124 | 219 | 1052 | 58 | 517 |
| alphafold | 106 | 246 | 623 | 87 | 546 |
| bacdive | 132 | 277 | 718 | 51 | 718 |
| disbiome | 121 | 233 | 802 | 30 | 552 |
| faprotax | 60 | 147 | 243 | 60 | 173 |
| gmrepo | 185 | 231 | 1482 | 61 | 803 |
| gtdb | 103 | 190 | 1510 | 95 | 849 |
| mondo | 122 | 240 | 894 | 67 | 490 |
| pdbe | 126 | 206 | 610 | 85 | 581 |
| quickgo | 245 | 311 | 780 | 85 | 972 |
| reactome | 115 | 235 | 495 | 90 | 629 |
| string | 78 | 208 | 400 | 85 | 501 |
| uniprot | 219 | 353 | 992 | 81 | 1191 |
| wikidata | 120 | 233 | 655 | 87 | 383 |
| wikipedia | 63 | 215 | 734 | 81 | 457 |

**First version** (the weaver as first committed, against that day's scaffold: the
scaffold has changed since, so the script runs the weaverkit of the same commit)

| Source | Added | Spec | Code: generated | Code: by hand | Tests: by hand |
|---|---|---|---|---|---|
| agora | 2026-07-05 | 56 | 114 | 443 | 10 |
| alphafold | 2026-06-13 | 62 | 166 | 120 | 98 |
| bacdive | 2026-06-09 | 71 | 130 | 232 | 189 |
| disbiome | 2026-06-09 | 64 | 112 | 448 | 129 |
| faprotax | 2026-07-05 | 49 | 143 | 109 | 11 |
| gmrepo | 2026-07-08 | 70 | 129 | 565 | 121 |
| gtdb | 2026-07-05 | 51 | 158 | 543 | 23 |
| mondo | 2026-07-08 | 63 | 152 | 420 | 111 |
| pdbe | 2026-06-13 | 55 | 149 | 118 | 101 |
| quickgo | 2026-06-13 | 64 | 163 | 143 | 109 |
| reactome | 2026-06-13 | 48 | 147 | 103 | 91 |
| string | 2026-06-13 | 53 | 155 | 140 | 99 |
| uniprot | 2026-06-13 | 76 | 172 | 200 | 165 |
| wikidata | 2026-06-20 | 40 | 168 | 160 | 16 |
| wikipedia | 2026-06-20 | 37 | 166 | 72 | 12 |

## Repairs after an upstream change

| Source | Upstream change | Broken | Fixed | Days | Code lines changed | Test lines changed |
|---|---|---|---|---|---|---|
| ncbi | NCBI Datasets v2 renamed its taxonomy response fields | 2026-06-09 | 2026-06-09 | 0 | 58 | 25 |
| agora | VMH changed how AGORA2 models are served | 2026-09-14 | 2026-10-10 | 26 | 160 | 51 |
| gtdb | GTDB R232 split NCBI species across GTDB species | 2026-11-09 | 2026-12-10 | 31 | 226 | 120 |
| pdbe | a PDB id the tests used as unknown became a real entry | 2026-12-10 | 2026-12-10 | 0 | 0 | 6 |

"Broken" is the first day the break is known: AGORA's may be earlier, since live runs
before 2026-09-14 left no per-source log. Lines changed are those in the source's own
package (a repair's pull request sometimes fixed other things too), code and tests, not
docs.

## What this does not measure

- **Time to build a source.** Each source arrived in one or two squashed commits, so
  git does not record when its scaffold was made or when `verify --strict` first passed.
  The 2026-06-13 sequence bounds the protein-hub sources only; the others were built over
  sessions the history does not separate. The ablation (P2) times this properly.
- **Who wrote the hand lines.** Most were written by agents working in this repository,
  some by people; the history does not tell them apart (#415 looks at this).
- **Upstream changes no test caught.** Before #436 the live run skipped most sources;
  a change that broke a source silently is not in the table.

## Rerun

```bash
UV_NO_SYNC=1 uv run python tools/benchmark_source_cost.py lines \
    --out docs/internal/benchmarks/434-source-cost.json
uv run python tools/benchmark_source_cost.py table docs/internal/benchmarks/434-source-cost.json
```

`lines` needs `gh` (logged in) for pull-request times, and runs `weaverkit new` into a
scratch directory for each source.
