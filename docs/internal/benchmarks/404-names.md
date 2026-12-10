# Organism names as published: gold standard and results (#404, #405, #435)

The [synthetic benchmark (#403)](403-names.md) draws names from NCBI and derives messy
variants. This set takes names as researchers wrote them in papers, so the mix of
problems is the real one.

[404-names-gold.json](404-names-gold.json) holds 1,581 organism names with the right
NCBI taxon for each.

## Where the names come from

[Disbiome](https://disbiome.ugent.be) (Janssens et al. 2018, *BMC Microbiology* 18:225,
[doi:10.1186/s12866-018-1197-5](https://doi.org/10.1186/s12866-018-1197-5)) records
microbe–disease associations from 1,179 published studies. Its organism table keeps the
name as each paper gave it, with an NCBI taxon id chosen by Disbiome's curators. All
1,584 organisms in the Disbiome build of 2026-12-09 were used; none were sampled out.

## How each answer was checked

- **1,430 names** are NCBI's own name (scientific name, synonym, common or equivalent
  name) for exactly the taxon the curators chose, in the NCBI taxonomy dump of
  2026-11-05. These are taken as checked.
- **151 names** are not, and each was decided by hand. The decision and the reason are
  in [404-names-review.tsv](404-names-review.tsv), one row per name. The build fails if
  a name has neither.
- **3 names** are excluded because their meaning could not be confirmed (listed in the
  gold file under `excluded`).

The curators' id was wrong for 50 of the 151: 47 point to another taxon and 3 give a
taxon for a group label. Most are genus names given the placeholder species "*X* sp." instead of the genus (*Lactobacillus* → 1591
"*Lactobacillus* sp." instead of 1578), plus a few clear errors (*Mycobacterium phlei*
was given the id of *Ralstonia pickettii*). In those rows the expected answer is the
taxon NCBI gives the name, and the note gives the curators' id.

Group and cluster labels (*Clostridium* cluster XIVa, *Bacteroides fragilis* group,
Gp21) have no NCBI taxon, so the right result is no answer (`no_match`). This applies
even where the curators gave the genus.

## Groups

| Group | n | What it is |
|---|---|---|
| exact | 1,249 | NCBI's scientific name, as written |
| synonym | 187 | a name NCBI lists for the taxon: an older name, a common name |
| outdated name | 55 | a former name NCBI lists only with its authority (`Bacteroides vulgatus Eggerth and Gagnon 1933`), or not at all |
| homonym | 29 | a name NCBI gives to more than one taxon; expected is the one the study meant |
| typo | 23 | a misspelling (`Bacteriodes uniformis`, `Streptococcus thermophiles`) |
| group label | 19 | a 16S cluster or informal group; expected is no answer |
| formatting | 13 | a case or spacing variant (`prevotella shahii`) |
| *incertae sedis* | 3 | "X incertae sedis" where NCBI has no such taxon; expected is the parent taxon the curators gave |
| informal | 2 | a plural (`Lactobacilli`) or a SILVA label (`Escherichia-Shigella`) |
| abbreviation | 1 | `CMV`: cytomegalovirus here, cucumber mosaic virus in NCBI |

For a homonym or an abbreviation, the expected answer is the taxon the study meant.
A system that flags the name for review has not answered it, and one that picks the
other taxon has answered it wrongly.

## Caveats

- Braidworks wraps Disbiome, but this set tests only name resolution through NCBI.
  Nothing from Disbiome is used to resolve names.
- The set is mostly exact names (79%), as in Disbiome. Report results per group, not
  only overall.
- Hand decisions were made by one person, using the NCBI dump and the taxonomic
  literature. Each has a note so it can be checked.

## Results (#405)

All 1,581 names sent to Braidworks and four baselines on 2026-12-10. The runs and
the scored tables are in [405-names-results.json](405-names-results.json). Scoring is the
same as in [#403](403-names.md): **correct**, **flagged** (the system says the answer
needs checking), **wrong** (a confident wrong answer) or **no answer**.

| System | Correct | Flagged (right answer offered) | Wrong | No answer |
|---|---|---|---|---|
| braidworks-local | 1497 | 76 (59) | **1** | 7 |
| braidworks-api | 1484 | 78 (41) | **2** | 17 |
| ncbi-exact | 1503 | 0 (0) | **30** | 48 |
| ncbi-esearch | 1469 | 28 (28) | **8** | 76 |
| ncbi-suggest | 316 | 872 (12) | **1** | 392 |
| gnverifier | 900 | 127 (6) | **85** | 469 |

Per group (correct / flagged / wrong / no answer):

| Group (n) | braidworks-local | braidworks-api | ncbi-exact | ncbi-esearch | ncbi-suggest | gnverifier |
|---|---|---|---|---|---|---|
| exact (1249) | 1249 / 0 / 0 / 0 | 1248 / 1 / 0 / 0 | 1248 / 0 / 1 / 0 | 1248 / 1 / 0 / 0 | 249 / 663 / 0 / 337 | 856 / 85 / 66 / 242 |
| synonym (187) | 183 / 4 / 0 / 0 | 182 / 3 / 0 / 2 | 182 / 0 / 2 / 3 | 187 / 0 / 0 / 0 | 47 / 108 / 0 / 32 | 22 / 23 / 2 / 140 |
| outdated name (55) | 38 / 13 / 1 / 3 | 38 / 16 / 1 / 0 | 39 / 0 / 1 / 15 | 4 / 0 / 4 / 47 | 15 / 38 / 0 / 2 | 0 / 11 / 0 / 44 |
| homonym (29) | 0 / 29 / 0 / 0 | 0 / 29 / 0 / 0 | 2 / 0 / 25 / 2 | 0 / 27 / 0 / 2 | 0 / 23 / 0 / 6 | 4 / 2 / 16 / 7 |
| typo (23) | 1 / 20 / 0 / 2 | 1 / 11 / 0 / 11 | 1 / 0 / 0 / 22 | 0 / 0 / 1 / 22 | 1 / 11 / 0 / 11 | 0 / 4 / 0 / 19 |
| group label (19) | 14 / 5 / 0 / 0 | 3 / 16 / 0 / 0 | 19 / 0 / 0 / 0 | 18 / 0 / 1 / 0 | 3 / 16 / 0 / 0 | 18 / 1 / 0 / 0 |
| formatting (13) | 12 / 0 / 0 / 1 | 12 / 1 / 0 / 0 | 12 / 0 / 0 / 1 | 12 / 0 / 0 / 1 | 1 / 12 / 0 / 0 | 0 / 1 / 1 / 11 |
| incertae sedis (3) | 0 / 3 / 0 / 0 | 0 / 0 / 0 / 3 | 0 / 0 / 0 / 3 | 0 / 0 / 0 / 3 | 0 / 0 / 0 / 3 | 0 / 0 / 0 / 3 |
| informal (2) | 0 / 1 / 0 / 1 | 0 / 1 / 0 / 1 | 0 / 0 / 0 / 2 | 0 / 0 / 1 / 1 | 0 / 1 / 0 / 1 | 0 / 0 / 0 / 2 |
| abbreviation (1) | 0 / 1 / 0 / 0 | 0 / 0 / 1 / 0 | 0 / 0 / 1 / 0 | 0 / 0 / 1 / 0 | 0 / 0 / 1 / 0 | 0 / 0 / 0 / 1 |

Systems: Braidworks with the local NCBI dump and with the NCBI API (`braidworks-ncbi`
0.3.9); NCBI Datasets exact lookup (`taxonomy/dataset_report`); plain NCBI search
(E-utilities `esearch` on the taxonomy database, what a user types into NCBI: one hit
is an answer, several are a choice); NCBI Datasets `taxon_suggest`, its top hit;
Global Names Verifier against its NCBI copy. TogoID, named in the plan, converts
identifiers only (its taxonomy input must be digits), so it cannot take a name.

### What it shows

- **Braidworks gave 1 confident wrong answer locally and 2 through the API**, against
  30 for NCBI's exact lookup, 8 for plain NCBI search and 85 for Global Names. NCBI's lookup picks one taxon
  for 25 of the 29 homonyms without saying so; Braidworks sends all 29 to review with
  the right taxon among the candidates.
- The one wrong local answer is NCBI's own: it lists *Gibberella moniliformis* (with
  its authority) under *[Gibberella] fujikuroi* var. *moniliformis*, not under
  *Fusarium verticillioides*. The API backend's second is `CMV`: NCBI's API does not
  say that it matched an acronym, so the API backend cannot send it to review.
- **Typos:** the local backend gives or offers the right taxon for 21 of 23, the API
  backend for 6 (NCBI's API has no fuzzy search to draw on). The best baseline,
  `taxon_suggest`, manages 5.
- **Old names NCBI lists only with their authority** (`Bacteroides vulgatus Eggerth
  and Gagnon 1933`): plain NCBI search finds 4 of 55, because NCBI's own search does
  not match the bare name. Braidworks resolves 38 and flags 13.
- NCBI's `taxon_suggest` is an autocomplete, as in #403: its top hit is often a
  neighbouring name, so it flags most exact names and leaves 392 unanswered.
- Global Names' NCBI copy misses common genera (*Clostridium*, *Bifidobacterium*:
  `NoMatch`) and matches some species to a strain (*Staphylococcus aureus* -> "S.
  aureus PA", 1046575). Those are counted as measured on 2026-12-10.

### Bugs this found in Braidworks (fixed in `braidworks-ncbi` 0.3.9)

First run, local backend: 1,464 correct, 102 flagged (49 with the right candidate),
2 wrong, 13 no answer. Four causes:

1. NCBI stores many former names only with the authority attached, so `Bacteroides
   vulgatus`, `Prevotella copri` and `Eubacterium rectale` matched nothing and the
   fuzzy layer offered a neighbouring species. The resolver now matches a name stored
   as `<name> <authority>` at lookup time, so existing databases need no rebuild.
2. `Firmicutes` was answered confidently with 1783272: the exact-text step found one
   synonym and never saw that NCBI also gives the name to 1239. Exact-text, normalized
   and authority matches are now decided together; more than one taxon goes to review.
3. `CMV` was accepted as cucumber mosaic virus. A match on an acronym alone is now
   offered for review.
4. A typo in the genus (`Bacteriodes uniformis`, `Butiricimonas`) found nothing: the
   fuzzy search only looked inside the input's genus or its six-letter prefix. It now
   also looks up the species epithet, and one-word names sharing three letters.

The synthetic set (#403) gives the same result before and after: 650 correct, 350
flagged with the right candidate, 0 wrong.

## Where sources disagree on a name (#435)

Each name was also resolved through Wikidata and GTDB
([435-names-disagree.json](435-names-disagree.json) lists every name and its kind). A source's answer for the name
is compared with that source's answer for NCBI's taxon (Wikidata by taxid; GTDB by
NCBI's scientific name, since GTDB looks up only its own names).

| System | All 124: answered right / flagged / answered wrong / no answer | The 44 genuine ones |
|---|---|---|
| braidworks-local | 106 / 18 / 0 / 0 | 26 / 18 / 0 / 0 |
| braidworks-api | 106 / 18 / 0 / 0 | 29 / 15 / 0 / 0 |
| ncbi-exact | 107 / 0 / 7 / 10 | 30 / 0 / 6 / 8 |
| ncbi-esearch | 96 / 6 / 1 / 21 | 26 / 6 / 0 / 12 |
| ncbi-suggest | 21 / 68 / 0 / 35 | 3 / 27 / 0 / 14 |
| gnverifier | 26 / 13 / 1 / 84 | 18 / 3 / 0 / 23 |

- **124 names (8%)** get a different answer from Wikidata or GTDB than from NCBI.
  80 of them are old names that Wikidata keeps as their own items (*Ruminococcus
  productus* apart from *Blautia producta*): the same organism under a different
  identity model. The other **44** are genuine: 37 names that one source finds
  ambiguous and the other does not, and 7 names that point to different items.
- GTDB answered only 383 names, almost all species under their current names; where it
  answered, it never disagreed.
- On the 44 genuine disagreements, Braidworks flagged 18 and answered 26, all
  correctly; NCBI's exact lookup answered 6 of them wrongly. Braidworks consults only
  NCBI when it resolves a name, so a disagreement between NCBI and Wikidata is not
  itself a reason for review.

## Rebuild it

Needs the local NCBI and Disbiome databases (see
[choose sources](../../how-to/choose-sources.md)).

```bash
UV_NO_SYNC=1 uv run python tools/benchmark_names.py gold-real \
  --out docs/internal/benchmarks/404-names-gold.json
G=docs/internal/benchmarks/404-names-gold.json
for s in braidworks-local braidworks-api ncbi-exact ncbi-esearch ncbi-suggest gnverifier; do
  UV_NO_SYNC=1 uv run python tools/benchmark_names.py run --gold $G --system $s \
    --out bench/run-$s.json
done
UV_NO_SYNC=1 uv run python tools/benchmark_names.py table --gold $G bench/run-*.json \
  --markdown --out docs/internal/benchmarks/405-names-results.json
UV_NO_SYNC=1 uv run python tools/benchmark_names.py sources --gold $G \
  --ncbi-run bench/run-braidworks-local.json --out bench/sources.json
UV_NO_SYNC=1 uv run python tools/benchmark_names.py disagree --gold $G \
  --sources bench/sources.json bench/run-*.json \
  --out docs/internal/benchmarks/435-names-disagree.json
```

Run the NCBI-backed systems one after another: NCBI allows 3 requests a second without
an API key.
