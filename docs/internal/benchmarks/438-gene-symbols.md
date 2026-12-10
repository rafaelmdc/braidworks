# Gene symbols from published spreadsheets (#438)

Excel turns some gene symbols into dates: `SEPT2` becomes 2 September and shows as
`2-Sep`, `MARCH1` as `1-Mar`. About 31% of papers with Excel gene lists carry such
names (Abeysooriya et al. 2021, *PLoS Comput Biol* 17:e1008984,
[doi:10.1371/journal.pcbi.1008984](https://doi.org/10.1371/journal.pcbi.1008984)).
Lists also carry symbols HGNC has since replaced (`CTGF`, now `CCN2`).

`ncbi.resolve_gene` (`braidworks-ncbi` 0.3.10) now:

- recognises a date in the shapes spreadsheets write (`2-Sep`, `Sep-02`,
  `2006-09-02`, `9/2/2006`), turns it back into the symbols that could have made it
  (`SEPT2`, `SEP2`) and offers the genes NCBI gives those symbols **for review**;
- offers a symbol that NCBI resolves to a gene with a different official symbol (an
  alias or previous symbol: `SEPT2` -> SEPTIN2 and SEPTIN6) for review instead of
  accepting it;
- resolves a symbol directly only when it is one gene's current official symbol.

The check is in the weaver, so `braidworks.get`, `braidworks get` and the browser all
apply it.

## The gold set

[438-gene-symbols-gold.json](438-gene-symbols-gold.json): 284 items from 25 human
supplementary spreadsheets.

- **Files:** Abeysooriya et al. list 5,085 supplementary files with converted gene
  names ([GeneNameErrors2020](https://github.com/markziemann/GeneNameErrors2020),
  commit `572b04c`). Human files were taken in a fixed random order (seed 438), one
  per paper, keeping only articles open access under a Creative Commons licence
  (23 CC BY, 1 CC BY-NC, 1 CC BY-NC-ND), downloaded from the PMC Open Access bucket.
  3 papers were skipped for their licence and 4 because the flagged file had no date
  in a gene column.
- **Items:** in each file, the column where most cells are current HGNC symbols; from
  it up to 10 cells Excel turned into dates (written as Excel shows them, `2-Sep`),
  5 symbols HGNC lists only as previous symbols or aliases, and 3 current symbols as
  controls. Mixed-case symbols (mouse style) were left out.
- **Answers:** the NCBI Gene id of the gene HGNC gives the original symbol: the
  current symbol, or the gene whose previous symbol it is (`2-Sep` -> `SEPT2` ->
  SEPTIN2). 9 items HGNC does not settle that way were decided by hand
  ([438-gene-symbols-review.tsv](438-gene-symbols-review.tsv)); `STRA13`, a previous
  symbol of two genes, is expected to go to review.

| Group | n |
|---|---|
| date (Excel) | 117 |
| outdated (previous symbol or alias) | 97 |
| current symbol | 70 |

## Results

Measured 2026-12-10; runs and scored tables in
[438-gene-symbols-results.json](438-gene-symbols-results.json).

| System | Correct | Flagged (right answer offered) | Wrong | No answer |
|---|---|---|---|---|
| braidworks | 71 | 210 (210) | **1** | 2 |
| togoid | 70 | 0 (0) | **0** | 214 |
| ncbi-esearch | 151 | 15 (15) | **0** | 118 |

Per group (correct / flagged / wrong / no answer):

| Group (n) | braidworks | togoid | ncbi-esearch |
|---|---|---|---|
| date (117) | 0 / 117 / 0 / 0 | 0 / 0 / 0 / 117 | 0 / 0 / 0 / 117 |
| outdated (97) | 1 / 93 / 1 / 2 | 0 / 0 / 0 / 97 | 90 / 6 / 0 / 1 |
| current (70) | 70 / 0 / 0 / 0 | 70 / 0 / 0 / 0 | 61 / 9 / 0 / 0 |

Systems: Braidworks (`ncbi.resolve_gene`, NCBI API, human); TogoID (`hgnc_symbol` ->
`hgnc` -> `ncbigene`); plain NCBI search (E-utilities `esearch` on Gene,
`<symbol>[Gene Name] AND 9606[Taxonomy ID]`: one hit is an answer, several a choice).

- **Dates:** Braidworks flags all 117 and offers the right gene for each. TogoID and
  NCBI's search cannot read a date and give nothing; a user would have to spot the
  error themselves.
- **Outdated symbols:** NCBI's search resolves 90 of 97 to the right gene on its own;
  Braidworks offers 93 for review, each with the right gene. That is the trade: an
  alias is accepted by NCBI's search and checked by a person in Braidworks. TogoID
  knows only current symbols.
- **Current symbols:** Braidworks and TogoID resolve all 70; NCBI's search sends 9 to a
  choice, because other genes list the same symbol as an alias.
- Braidworks' one wrong answer, `LINC00443`, is where HGNC and NCBI disagree: HGNC
  lists it as a previous symbol of ARGLU1-DT (283483), NCBI still gives it to gene
  100874173. Its two misses, `TRNL1` and `KIAA1804`, are aliases NCBI does not list.

### Bugs this found in Braidworks (fixed in 0.3.10)

- `resolve_gene` read only the first page of NCBI's report (20 genes) for a batch of
  up to 100 symbols, so in any larger batch most symbols came back as no match.
- One report whose echoed query NCBI gives as the taxon (`9606`, seen for PTP4A3 and
  VPS4A) failed its whole chunk of 100 symbols. Such a report is now skipped.
- A single gene offered for review did not appear as a candidate, so the reviewer saw
  an empty choice. It is now a candidate, as for organism names.

## Rebuild it

```bash
uv run --with openpyxl --with xlrd python -I tools/benchmark_gene_symbols.py sample \
  --cache bench/gene-files --out bench/gene-candidates.json
UV_NO_SYNC=1 uv run python tools/benchmark_gene_symbols.py gold \
  --candidates bench/gene-candidates.json --out docs/internal/benchmarks/438-gene-symbols-gold.json
G=docs/internal/benchmarks/438-gene-symbols-gold.json
for s in braidworks togoid ncbi-esearch; do
  UV_NO_SYNC=1 uv run python tools/benchmark_gene_symbols.py run --gold $G --system $s \
    --out bench/gene-run-$s.json
done
UV_NO_SYNC=1 uv run python tools/benchmark_gene_symbols.py table --gold $G bench/gene-run-*.json \
  --markdown --out docs/internal/benchmarks/438-gene-symbols-results.json
```

The downloaded spreadsheets are not kept in the repository; the gold file records the
article, file, sheet and column of every item.
