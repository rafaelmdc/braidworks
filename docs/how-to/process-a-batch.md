# Process a batch from the command line

Look up many inputs in one run and export a table. This guide assumes you can already
[run a single query](run-queries.md). Commands run from the checkout with `uv run`.

## Pass a few IDs as arguments

List the values after `get` and name their field once with `--have`:

```bash
uv run braidworks get P04637 P38398 Q9Y6K9 --have protein.query \
    --want protein.name,structure.pdb.ids --format tsv > structures.tsv
```

Each ID becomes one row, labelled by the ID. A repeated ID stays a separate row.

## Read one ID per line from a file

<!-- run: first
printf 'P04637\nP38398\n' > accessions.txt
-->
```bash
uv run braidworks get --in-file accessions.txt --in-type protein.query \
    --want protein.name,structure.pdb.ids --format tsv > structures.tsv
```

Create `accessions.txt` with your identifiers first. Blank lines and `#` comments are
skipped. For a supplied gene-symbol list, use [`examples/genes.txt`](../../examples/genes.txt)
with `--param organism=9606`.

## Read a table whose rows start from different fields

For CSV or TSV, use field names as headers. This file starts some rows from a query and
others from an exact accession:

<!-- run: save inputs.csv -->
```csv
protein.query,protein.uniprot.accession
P04637,
,P38398
```

Save it as `inputs.csv`, then run:

```bash
uv run braidworks get --in-file inputs.csv \
    --want structure.pdb.ids --format csv > structures.csv
```

Empty cells are absent inputs. Each result row is labelled by its input row's
values: `P04637` for a row with one value, `protein.query=P04637; protein.uniprot.accession=…`
for a row with several. Rows are grouped by the input fields they have and
planned before execution starts. Read stdin with `--in-file -` (for example from
another command in a pipeline).

## Apply the same setting or value to every row

A source option, such as the species for gene symbols, applies to every row. Set it
with `--param`:

```bash
uv run braidworks get --in-file examples/genes.txt --in-type protein.query \
    --param organism=9606 --want protein.name --format csv
```

`--have TYPE=VALUE` is different: it adds an input field with that value to every ID
or row (a row's own value wins). It matters only when a step starts from that field,
and it never sets a source option: `--have ncbi.taxon.id=9606` does **not** restrict
gene symbols to human, `--param organism=9606` does.

## Read a column from a spreadsheet

Point `--in-file` at a `.csv`, `.tsv` or Excel `.xlsx` file and name the column that
holds your IDs, with its field:

<!-- run: first python
import pandas as pd

samples = pd.DataFrame({"Gene": ["TP53", "BRCA1"], "Taxon": ["9606", "9606"]})
samples.to_csv("samples.csv", index=False)
samples.to_excel("samples.xlsx", sheet_name="Genes", index=False)
-->
```bash
uv run braidworks get --in-file samples.xlsx --sheet Genes \
    --column Gene=protein.query --want protein.name --format csv
```

`--column` repeats for several columns; a bare `--column Gene` takes its field from
`--in-type`. Without `--sheet`, the first sheet is read. Gene symbols Excel turned into
dates are read as Excel shows them (`2-Sep`), and formula cells Excel never calculated
are reported on stderr.

## Choose the export

| Consumer | Format |
|---|---|
| Spreadsheet or pandas | `--format csv` or `--format tsv` |
| Structured analysis (with provenance and candidates) | `--format json` |
| Line-by-line processing | `--format jsonl` |

To keep where the data came from, save to files instead of printing:

```bash
uv run braidworks get --in-file samples.csv --column Gene=protein.query \
    --want protein.name --out results.xlsx            # Results + Sources sheets, results.bib
uv run braidworks get --in-file samples.csv --column Gene=protein.query \
    --want protein.name --out results.csv --include results   # just the table
```

`--out` writes every part unless `--include` narrows it: `results` (the table), `sources`
(route, versions, dates, references) and `bib` (BibTeX). The format comes from the file
name, or from `--format csv|tsv|xlsx`.

Data go to stdout; progress, the summary line and diagnostics go to stderr. Every
format keeps unresolved, review and error rows. Before using the table, check each
row's `status` and `missing` columns as described in [reading results](check-results.md);
add `--strict` to make the run fail when any row is unresolved or needs review.

## Make one table per field

Save a query as JSON if you want to extract several tables from the same lookup:

```bash
uv run braidworks get TP53 BRCA1 --have protein.query --param organism=9606 \
    --want structure.pdb.ids,go.term,pathway.reactome.names --format json > proteins.json
uv run braidworks table structure.pdb.ids proteins.json > structures.tsv
uv run braidworks table go.term proteins.json > go-terms.tsv
uv run braidworks table pathway.reactome.names proteins.json > pathways.tsv
```

`table` emits one row per returned value. It preserves the input position and
status, as well as `parent` for expanded rows. A missing field has an empty value
and `missing=true`. An empty list also has an empty value, with `missing=false`.
For list fields, `total` and `complete` describe coverage. A blank total means
the source could not determine the size. Use `--format csv` to change the
delimiter. [Command reference](../reference/cli/table.md)

Omit the filename to read the result from stdin. Use `--format lines` for just
the nonempty scalar values, one per line, with no header. For example, to feed
returned PDB IDs into a second lookup:

<!-- run: live -->
```bash
uv run braidworks table structure.pdb.ids --format lines < proteins.json \
    | uv run braidworks get --in-file - --in-type pdb.id --want structure.pdb.title --format tsv
```
