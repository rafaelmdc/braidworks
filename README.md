# ![Braidworks. Connect biological databases.](docs/assets/readme-banner.svg)

Give Braidworks the identifiers you have and the fields you need. It finds a route through your installed sources and records where the results came from. The same query interface works with web APIs and supported local database snapshots, so large batches can run against data on disk.

[Quickstart](#quickstart) · [Explore the source network](https://rafaelmdc.github.io/braidworks/network/braidworks-network.html) · [Documentation](https://rafaelmdc.github.io/braidworks/)

## One Python query across three databases

Pass two human gene symbols and ask for experimental structures, Gene Ontology terms, and pathways.

```python
import braidworks as bw

result = bw.get(
    ["TP53", "BRCA1"],
    have="protein.query",
    want=[
        "structure.pdb.ids",
        "go.term",
        "pathway.reactome.names",
    ],
    organism="9606",
)
result.to_pandas()
```

![Route from the human TP53 gene symbol through UniProt accession P04637 to PDBe structures, QuickGO terms, and Reactome pathways.](docs/assets/readme-route.svg)

<!-- example: start (make readme-example) -->
`result.to_pandas()` returns one row per gene, with a list in each requested field. Both genes resolved in this run on 20 December 2026. The table shows the first item of each list alongside the list's size.

| Gene | PDBe structures | QuickGO terms | Reactome pathways |
| --- | --- | --- | --- |
| TP53 | `9r2q`<br>321 structures | `GO:0000122`<br>131 terms | Activation of NOXA and translocation to mitochondria<br>46 pathways |
| BRCA1 | `8rs8`<br>33 structures | `GO:0000151`<br>78 terms | Meiotic synapsis<br>28 pathways |
<!-- example: end -->

Inspect `result.route` for the lookups that ran, `result.references` for source citations, and `result.missing` for requested fields that came back empty. [Python walkthrough](docs/tutorials/first-analysis-in-python.md)

## Quickstart

With Python 3.12+ and [uv installed](https://docs.astral.sh/uv/getting-started/installation/), set up the checkout and try a lookup:

```bash
git clone https://github.com/rafaelmdc/braidworks.git
cd braidworks
uv sync --all-extras
uv run braidworks get TP53 --have protein.query --param organism=9606 --want protein.name
```

Open `uv run python` to try the Python example. It uses public APIs and needs an internet connection. The checkout install includes pandas and the browser interface. Some other sources need local data or configuration. See the [installation guide](docs/how-to/install.md) and [source catalogue](docs/reference/sources.md).

## Run the same query from the terminal

Query the same two genes once, then use `braidworks table` to extract any requested field, one value per row. The formatter reads saved JSON or stdin and leaves the original results available for another table.

![Terminal recording of a Braidworks query saved to proteins.json, followed by separate PDB and Gene Ontology tables](docs/assets/readme-cli-table.gif)

<!-- run: live -->
```bash
uv run braidworks get TP53 BRCA1 \
  --have protein.query --param organism=9606 \
  --want structure.pdb.ids,go.term,pathway.reactome.names \
  --format json > proteins.json

uv run braidworks table structure.pdb.ids proteins.json > structures.tsv
uv run braidworks table go.term proteins.json > go-terms.tsv
uv run braidworks table pathway.reactome.names proteins.json > pathways.tsv
```

Use `--format lines` to pass just the IDs to another command, or feed a JSON result into `table` on stdin. The [batch guide](docs/how-to/process-a-batch.md#make-one-table-per-field) shows both workflows.

<details>
<summary>Find a field and preview its route</summary>

Search by meaning, then see which sources can connect your input to that field. `path` shows the plan before any lookup runs.

![Braidworks CLI demo searching for microbial functional groups and planning a route from an organism name through NCBI Taxonomy to FAPROTAX](docs/assets/readme-cli-demo.gif)

```bash
uv run braidworks find "microbial functional groups" --limit 1
uv run braidworks path --from organism.name \
  --to microbe.ecology.functional_groups
```

</details>

## Run large batches against local data

Where a weaver has both backends, you can switch between a web API and a prepared local dump with the same input fields, output fields, and result format. For large batches, local lookups avoid the network round trips and API rate limits that can dominate runtime. Backend coverage depends on the source and the fields you request.

For example, build a SQLite database from the NCBI taxonomy dump, then resolve a file of organism names against it:

<!-- run: first
printf 'Escherichia coli\nBacteroides fragilis\n' > taxa.txt
-->
```bash
uv run braidworks setup ncbi
uv run braidworks get --in-file taxa.txt --in-type organism.name \
  --want ncbi.taxon.id --policy local_only --format tsv > taxonomy.tsv
```

`taxa.txt` contains one name per line. `local_only` requires a local route. The default, `local_first`, prefers local steps when available and can use APIs for the rest. [Use local data](docs/how-to/use-local-data.md) · [Local backend availability](docs/reference/sources.md#backends)

## Explore the network

Every installed source is one grid. Columns are the shared identifiers that join sources; rows are what each source can do: a ring where it needs an identifier, a square where it returns one. 16 sources and 57 capabilities connect through 36 shared identifiers, from genome taxonomy and microbial traits to disease associations, proteins and structures.

[![The Braidworks source grid, threading a route from an organism name to a MONDO disease id through NCBI, GMrepo and MONDO](docs/assets/readme-network-explorer.png)](https://rafaelmdc.github.io/braidworks/network/braidworks-network.html)

[Open the source grid](https://rafaelmdc.github.io/braidworks/network/braidworks-network.html) and click the identifier you have: every identifier you can reach from it is numbered by how many steps away it is, and clicking a second one draws the route as a single thread. The same view, with lookups, saved queries and runs, is in the local browser: `uv run braidworks serve`.

## What you can do next

| Task | Where to start |
| --- | --- |
| Find available fields and routes | Search by meaning with `bw.find("pdb structures")` or inspect a route before fetching with `bw.path(...)`. [Find a field](docs/how-to/find-a-field.md) |
| Follow every related record | Expand the PDB IDs from one protein into separate rows and continue to each structure’s details. [Follow related entities](docs/how-to/follow-related-entities.md) |
| Review ambiguous matches | Inspect `result.review`, record decisions, then resume the affected rows. [Work in Python](docs/how-to/work-in-python.md#resolve-ambiguous-matches) |
| Work with files or the browser | Run a batch from the [CLI](docs/how-to/process-a-batch.md) or build and inspect a query in the [local browser interface](docs/tutorials/first-query-in-the-browser.md). |

## How sources connect

Each source adapter, called a **weaver**, declares the fields it accepts and produces. Braidworks connects adapters through shared identifiers. In the example, the UniProt accession is an output from UniProt and an input to all three downstream sources. The planner builds a route from the adapters and backends available in your environment. [How routes are planned](docs/explanation/how-routes-are-planned.md)

## Project links

[Python API reference](docs/reference/python-api.md) · [CLI reference](docs/reference/cli/index.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

Source data retain their providers’ licenses and attribution requirements. Use `result.cite()` to see what to cite for a query.
