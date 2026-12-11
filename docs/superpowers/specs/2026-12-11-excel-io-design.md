# Excel in and out, with a sources sheet and BibTeX (#439)

## Why

Most people who would use Braidworks keep their identifiers in spreadsheets. Today the
browser takes pasted lists and CSV/TSV uploads and gives back CSV/TSV/JSON, and the
CLI and Python do the same. Excel files are not accepted, and no download records where
the data came from. A table that leaves Braidworks should carry its own provenance (the
route, the sources, their versions, the date) and a citation list the user can drop
into a reference manager. The case study (#406) is the first table to ship this way.

## Goals

- Read an `.xlsx` file as input in Python, the CLI and the browser: the user picks the
  sheet and the column (or columns), and says what type each column holds.
- Write an `.xlsx` with two sheets: **Results** (the same columns as `to_csv`) and
  **Sources** (route, references, each source's backend and version or fingerprint, run
  date, Braidworks version).
- Write the citations as BibTeX (`.bib`), one checked entry per source used.
- Gene symbols, accessions and every other identifier stay text in the exported file,
  so Excel never turns `SEPTIN2` or `MARCH1` into a date.
- The same bytes come out of `result.to_excel()`, `braidworks get --format xlsx`, and
  the browser download (apart from the file's own timestamp metadata).
- Round trip: an exported `.xlsx` can be read back in as input, by picking the Results
  sheet and the `input` column and giving its type, as for any workbook. The reader
  does not special-case Braidworks exports.

## Non-goals

- `.xls` (the pre-2007 format), `.ods`, Google Sheets.
- Formatting beyond what keeps data correct: no charts, no colours, no formulas.
- Editing a user's workbook in place. Export writes a new file.
- Looking citations up online at export time (option C, rejected: network-dependent and
  not reproducible).

## Anti-goals (would make this a failure even if it works)

- A gene symbol or ID changed by Excel on the way out or the way in.
- A sources sheet that lists sources the run did not use, or omits one it did.
- A `.bib` entry that names the wrong paper for a source.
- `openpyxl` becoming a hard dependency of `braidworks-core`.

## Constraints

- `braidworks-core` stays domain-neutral and light: `openpyxl` is an optional extra
  (`braidworks-core[excel]`), like `pandas`. The `braidworks` meta-package and the
  `[serve]` extra pull it in, so the browser always has it.
- Specs are the single source of a weaver's provenance (AGENTS.md); generated `vocab.py`
  mirrors them and `verify` checks the two agree. NCBI's `vocab.py` is hand-written.
- Each weaver bumps its version in three places when its spec changes; weavers that
  read the new field raise their `braidworks-core` floor.
- Gold sets and published spreadsheets show what goes wrong today (#438): Excel turns
  `2-Sep`-style symbols into dates on input, which `resolve_gene` already handles when
  it receives the text Excel displays.

## Approaches considered

BibTeX entries were the open choice.

- **A. Build entries from what is there.** Each source's `citation` (usually a DOI) and
  `attribution` become an `@misc`. Small and offline, but entries lack authors and
  titles; a reference manager has to complete them.
- **B. A checked BibTeX entry per source, kept in its spec.** *(Chosen.)* Complete,
  correct citations, written and checked once for 16 sources; a spec field, `verify`
  support, and a version bump for every weaver. A remains the fallback for any weaver
  (for example one outside this repository) that has no entry.
- **C. Look DOIs up at export.** Complete but needs the network and can change between
  runs. Rejected.

Excel input and output had one sensible way each, given the code (below).

## Design

### Provenance: a `bibtex` field

- Spec: `[weaver] bibtex = """@article{...}"""`, optional. One entry; its key is the
  weaver id (`@article{reactome, ...}`), so keys are unique across a run.
- Core: `Provenance.bibtex: str = ""` (beside `citation`), carried into
  `Reference.bibtex`, round-tripping through `to_json`/`from_json`.
- weaverkit: the spec parser reads it; the scaffold writes it into `vocab.py`; `verify`
  checks that the entry parses, that its key is the weaver id, and that its DOI (if
  any) matches the DOI in `citation`, and warns when `bibtex` is empty.
- The 16 in-tree weavers get an entry for the paper their `citation` names, taken from
  doi.org's BibTeX for that DOI and checked field by field (title, authors, journal,
  year, DOI) against the paper's page. That check is the sign-off; the pull request
  lists each entry as checked (owner's choice, 2026-12-11). Changes to `citation` itself:
  - Mondo: the 2022 medRxiv preprint was published as "Mondo: integrating disease
    terminology across communities", *Genetics* 232(4) iyaf215 (2025),
    doi:10.1093/genetics/iyaf215; `citation` moves to it.
  - FAPROTAX keeps its Science paper (doi:10.1126/science.aaf4507), as a normal
    `@article`.
  - NCBI has no `citation` today. It gets one: Sayers et al., "Database resources of
    the National Center for Biotechnology Information", *Nucleic Acids Research*, the
    latest yearly issue (NCBI's recommended citation for its resources as a whole).
    One entry per source, as for the others (owner's choice, 2026-12-11).
  - Wikidata and Wikipedia cite no paper: a `@misc` with the URL and "accessed" date of
    the run is written at export, from `citation`/`attribution` (option A).
- `result.to_bibtex()` returns one `.bib` text: each reference's `bibtex`, or the
  option A `@misc` built from `citation`/`attribution` when it has none, in the same
  order as `result.references`, followed by an `@misc` for Braidworks itself.

### Which sources a run used, and their versions *(builder's calls, settled here)*

- **Fingerprints.** `StepOutcome` (the per-row completion record) gains an optional
  `fingerprint: str | None`, filled from the fingerprint the executor already computes
  for the cache key, including on a cache hit (the cached entry's key holds it).
  `to_json` writes it only when set and `from_json` accepts records without it, so older
  saved runs load; their Sources sheet shows "not recorded" for the version.
- **"Used".** One definition, shared by everything: a source is used when at least one
  row's completion record names it with status `ok` or `no_match`. `result.references`,
  `result.cite()`, `to_bibtex()` and the Sources sheet all follow it, so a source on the
  planned route that never answered is no longer cited. This changes what
  `references`/`cite()` return today (they list every source on the route); the CLI's
  `--references` and the browser's reference list change with them. A run that used
  no source (every call errored) cites none.
- **Run date.** `ExecutionResult` gains `started_at` and `finished_at` (UTC, ISO 8601),
  saved with runs; `resume()` keeps `started_at` and updates `finished_at`. The Sources
  sheet shows both. "Same bytes in all three interfaces" means: for the same result,
  the same workbook apart from the file's own metadata timestamps.

### Excel input

- Python: `bw.get(Path("ids.xlsx"), have=..., sheet="Sheet1", column="Gene")`, and a
  `columns={"Gene": "gene.symbol", "Taxon": "ncbi.taxon.id"}` form for several columns.
  Without `sheet`, the first sheet; without `column`/`columns`, the header row must name
  types, as for CSV today.
- CLI: `--in-file ids.xlsx --sheet NAME --column NAME[=TYPE]` (repeatable). A bare
  `--column Gene` takes its type from `--have` / `--in-type`.
- Browser: dropping an `.xlsx` sends it to a new endpoint that lists sheets and their
  header rows; the page then shows a sheet picker and, for each column, a type picker
  (pre-filled where the header already names a type). The run request carries a new
  `xlsx` batch format: the file (base64), the sheet, and the column → type choices,
  read by the same core reader. The generated CLI/Python code shows the equivalent
  `--in-file file.xlsx --sheet ... --column ...=...` call, and saved runs keep the
  batch as sent.
- Reading cells: strings as written; numbers without a trailing `.0` for whole numbers
  (taxon ids); **date cells as the text Excel displays for them** (`2-Sep`, `1-Mar`),
  using the cell's number format, so #438's date-symbol handling still offers the right
  gene; empty cells skipped as today; formulas read as their cached value.
- One reader in core (`braidworks.core.inputs.read_excel_rows`) serves all three.

### Excel output

- `result.to_excel(path=None)` returns bytes, or writes to `path` and returns `None`
  (as `to_csv` does).
- **Results** sheet: the `to_csv` columns and cell text, every identifier cell written
  as a string with number format `@` (text), header row bold and frozen, column widths
  set for reading. List cells as in CSV (`; `-joined), with the `.total` columns.
- **Sources** sheet, top to bottom:
  - run date (UTC), Braidworks version, what was asked (`have` → `want`, parameters);
  - the route, one line per step (`source.capability`, from → to);
  - one row per source used: source, backend that answered (`api` / `local`), its
    fingerprint (release, dump date or checksum, as the backend reports it), licence,
    citation, attribution requirement;
  - the plain-text reference list (`result.cite()`).
  A source appears if it was called and answered at least one row, as found (`ok`) or
  not found (`no_match`): a "not found" shapes the result, and its version matters to
  reproduce it. A source whose every call errored, or whose step was skipped because
  the value was already present, is not listed as used; errors stay in the Results
  sheet's status column.
- CLI: `braidworks get ... --format xlsx --out results.xlsx` (xlsx requires `--out`),
  and `--bib refs.bib` to write the BibTeX beside any format.
- Browser: "Excel" and "BibTeX" join the download buttons; the server builds them with
  the same functions (`result_table` adds `xlsx` as base64 and `bib` as text).

### Case study

`notebooks/case-studies/oxygen-tolerance-in-disease.ipynb` writes
`oxygen-tolerance-species.xlsx` and `.bib` with `to_excel()` / `to_bibtex()` alongside
the CSV it writes today, and the case-study page links them.

## Left to the builder

- Module layout inside core (`_result.py`, a new `_excel.py`, etc.).
- Column widths, which header styling, and how long cells are wrapped.
- The exact error messages for a missing sheet or column, as long as they name the
  sheets/columns that exist.
- Test fixtures: small `.xlsx` files built in the tests, including date cells made from
  gene symbols.
- How the browser shows the sheet and column pickers, within the existing page style.
