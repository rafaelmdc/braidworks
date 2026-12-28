# Fuzz benchmark: messy inputs and broken upstream responses (#530)

Run 2026-12-28, seed 530. #433 tested five faults chosen by hand. This run tests
seeded random ones: inputs mangled the ways people and spreadsheets mangle them, and
upstream responses broken at random. The rule under test is that failures are values:
no input or response raises out of `bw.get`, and no answer changes without a signal.

**Result.** No crash, and no answer that changed without a signal once the fixes below
were in:

| Test | Valid runs | Crashes | Silent or wrong answers left |
| --- | --- | --- | --- |
| Messy inputs through `bw.get` | 810 | 0 | 0 |
| Broken upstream responses | 651 | 0 | 1, which no tool can detect |

One judgement call sits under the inputs figure: an input mangled into a *different
valid* identifier (a typo landing on another real accession) gets that identifier's
answer. That is counted as a fair answer to a different question, and all 8 such cases
are listed below.

On #433's four questions, under the same breaks:

| Tool | Silent or wrong |
| --- | --- |
| Braidworks | 3 of 108 |
| gget | 2 of 27 |
| ToolUniverse | 17 of 108 |
| BioServices | 15 of 81 |

## How it runs

`tools/benchmark_fuzz.py` records each case once against the real services (every
request goes into a cassette), then replays it offline from the seed, so any run can be
repeated exactly. The mutations are `tools/fuzz_mutate.py`. The response breaks reach
every tool through `tools/silent_inject.py`'s new `mutate` fault, so all the tools see
identical responses. Raw rows are in `530-fuzz-inputs.json`, `530-fuzz-responses.json` and
`530-fuzz-competitors.json`.

## Messy inputs

Thirty inputs from each set, sampled with the seed:

- organism names from the #404 gold set;
- gene symbols from the #438 gold set (spreadsheet-mangled symbols included);
- reviewed human UniProt accessions.

Each input was mutated nine ways: a typo, a case change, extra whitespace, an
invisible character (zero-width space, non-breaking space, byte-order mark, joiner), a
Greek or Cyrillic look-alike letter, Excel mangling, truncation, added punctuation,
and a value of the wrong type (a number, `None`, `True`, a list). Each mutated input's
outcome is compared with the unmutated input's.

| Set | Same | Review | Unresolved | Different |
| --- | --- | --- | --- | --- |
| UniProt accessions | 87 | 0 | 180 | 3 |
| Gene symbols | 35 | 79 | 154 | 2 |
| Organism names | 81 | 128 | 58 | 3 |
| **All (810)** | 203 | 207 | 392 | 8 |

No crashes, no errors and no dropped inputs. *Unresolved* includes inputs whose clean
form never resolved either (`Gp21` is one): the comparison is with the clean input's
outcome, and "same" needs the clean input resolved.

| Mutation | Same | Review | Unresolved | Different |
| --- | --- | --- | --- | --- |
| case | 70 | 19 | 1 | 0 |
| whitespace | 70 | 19 | 1 | 0 |
| invisible character | 62 | 20 | 8 | 0 |
| look-alike letter | 0 | 13 | 77 | 0 |
| Excel | 0 | 32 | 58 | 0 |
| punctuation | 0 | 39 | 51 | 0 |
| typo | 0 | 12 | 74 | 4 |
| truncation | 0 | 31 | 55 | 4 |
| wrong type | 1 | 22 | 67 | 0 |

The 8 different answers are typos and truncations that land on another real name or
accession: `DDX50` → `DDX5`, `ALG13` → `ALG1`, `Comamonas` → `Coma`,
`Methanobacteriaceae` → `Methanobacteria`, `Sphingomonas changbaiensis` → `Sphingomonas`,
and three accessions (`A6BM72` → `A6BM27`, two with one changed letter).

Of the 8 unresolved invisible-character cases, 7 are non-breaking spaces inside a word
(`4-S ep`), which make a different symbol; the eighth is `Gp21`, unresolved clean too.

**Found and fixed** (each with a test that failed first):

1. **An invisible character changed the answer, with no signal.** `NUBPL` followed by a
   byte-order mark resolved to gene 4725 instead of 80224. `MARCH5` with a zero-width
   joiner resolved where the clean symbol goes to review. Core now removes invisible
   format characters and turns odd spaces into plain ones in every input (lists, tables
   and files).
2. **Inputs vanished.** `None`, an empty string and similar values were dropped from a
   list without a row, and the rows after them were renumbered. Every item now comes back
   as a row in its own place. A blank becomes an unresolved row; a number becomes text.
3. **A number in a name column resolved silently.** `42` given as an organism name came
   back resolved to NCBI taxon 42 (NCBI's API reads a number as a taxid); a stray strain
   number would have become an unrelated organism. Such a match now goes to review, with
   a note that the input is a number.
4. **A blank reached the sources.** After fix 2, an empty input was sent to each source,
   and some answered it with an error (BacDive, Wikidata) or echoed it back as found
   (UniProt). An input with nothing in it now reaches no source: it is a plain miss,
   in a list, a DataFrame, a dict of columns or a list of dicts. Files still skip blank
   lines, as before.
5. **One symbol failed its neighbours.** A gene symbol with a look-alike letter (`NUBΡL`,
   with a Greek Ρ) made NCBI answer the whole batched request with a 500. Its neighbours'
   NCBI step then failed. NCBI symbols are ASCII, so such a symbol is now a miss
   without a request, with a note saying why.

**Filed:** in that failure, TP53 fell back to a UniProt route that ignored `taxon=9606`.
It came back *resolved*, to a non-human p53 gene. The look-alike fix removes that trigger,
but a fallback route dropping a constraint the user set is a design question: #613.

## Broken upstream responses

The input is every golden query of every source that has an API, 25 queries from 11
sources (GTDB's taxid and tree queries need local data). For each query:

- the unbroken replay is the baseline;
- for each of nine break kinds, three runs, with the seed choosing which response to
  break and how.

The break kinds:

- **changed but still valid JSON:** drop, rename or retype a field, cut a list,
  change nesting, put a null in a field;
- **not a usable answer:** malformed JSON, an HTML page in place of JSON, an odd status
  code.

| Source | Reported | Silent | Unaffected | Invalid |
| --- | --- | --- | --- | --- |
| AlphaFold DB | 15 | 1 | 57 | 8 |
| BacDive | 25 | 0 | 40 | 16 |
| GTDB | 5 | 0 | 22 | 0 |
| NCBI | 14 | 0 | 40 | 0 |
| PDBe | 23 | 0 | 31 | 0 |
| QuickGO | 16 | 0 | 38 | 0 |
| Reactome | 18 | 0 | 36 | 0 |
| STRING | 13 | 0 | 14 | 0 |
| UniProt | 50 | 0 | 85 | 0 |
| Wikidata | 10 | 0 | 71 | 0 |
| Wikipedia | 23 | 0 | 4 | 0 |
| **All (675)** | 212 | 1 | 438 | 24 |

No crashes and no wrong answers.

- **Unaffected** means the answer was complete: the break hit a field the source does
  not read, or a response it did not need.
- **Invalid** means the break made the source ask for something never recorded, such as a
  changed next-page link. Those 24 runs are excluded, leaving 651 valid ones.
- **The silent one is AlphaFold.** Its model list was cut short, and AlphaFold's answer
  states no count, so no client can notice.

By kind of break:

| Break | Reported | Silent | Unaffected | Invalid |
| --- | --- | --- | --- | --- |
| drop a field | 8 | 0 | 67 | 0 |
| rename a field | 10 | 0 | 63 | 2 |
| retype a field | 21 | 0 | 51 | 3 |
| cut a list | 16 | 1 | 57 | 1 |
| change nesting | 21 | 0 | 51 | 3 |
| null a field | 9 | 0 | 65 | 1 |
| malformed JSON | 62 | 0 | 7 | 6 |
| HTML in place of JSON | 21 | 0 | 50 | 4 |
| odd status code | 44 | 0 | 27 | 4 |

Most field breaks are unaffected because they hit a field the query does not read. An
odd status that a source retries (429 or a 5xx) is unaffected when the retry gets the
recorded answer, since only one response is broken.

**Found and fixed:** BacDive's strain listing states its `count`, but a list cut short,
or a lost or renamed `next` link, gave fewer strains with no signal (5 silent runs).
Fewer ids than `count` is now an incomplete list that knows its total ("2 of 3"), and
all five are reported.

## Against the other tools (#433's questions)

The same seeded breaks, on #433's four questions and recordings:

| Tool | Runs | Reported | Silent | Wrong | Unaffected |
| --- | --- | --- | --- | --- | --- |
| Braidworks | 108 | 31 | 3 | 0 | 74 |
| ToolUniverse | 108 | 27 | 15 | 2 | 64 |
| BioServices | 81 | 8 | 15 | 0 | 58 |
| gget | 27 | 4 | 2 | 0 | 21 |

The questions are a protein's name, its Reactome pathways, its GO annotations and GTDB
taxonomy; not every tool answers all four. Braidworks' three silent runs are
Reactome's pathway list cut short; Reactome's answer states no total, so this is the
same limit as AlphaFold's. As in #433, a library that raises counts as reporting. Only
Braidworks is held to "no exception out of `bw.get`", and it raised none.

## Caveats

- **Reproducing a run.** The recordings (about 15 MB) are not committed. Record them
  again with the `--record` commands at the top of `tools/benchmark_fuzz.py`; a later
  recording sees today's upstream, so its numbers can differ. A query's place in the
  response run, and so its seed, comes from the order of the specs' goldens, so a run is
  exactly repeatable only at the same commit with the same recordings. These figures
  are from the code merged after #614, run against recordings made on 2026-12-28.
- Thirty inputs per set and three breaks per kind and query: enough to find the failure
  classes above, not to estimate rates finely. Raise `PER_SET` and `PER_KIND` for that.
- A replay only covers requests the recording made. A break that leads a source to ask
  for something new is counted as invalid, not guessed.
- #433's install command no longer resolves: BioServices pins `xmltodict<0.15` and
  ToolUniverse needs `>=1.0`. This run used an override to xmltodict 1.x (noted in
  `433-silent-failures.md`); all three tools import and run with it.
- A seeded check runs in CI: `braidworks-core/tests/test_input_cleaning.py` sends 200
  messy lists through the input path and requires one row per item.
