# ![Braidworks. Connect biological databases.](docs/assets/readme-banner.svg)

Give Braidworks the identifiers you have and the fields you need. It finds a route through your installed sources and records where the results came from.

[Quickstart](#quickstart) · [Explore the source network](https://rafaelmdc.github.io/braidworks/network/braidworks-network.html) · [Documentation](https://rafaelmdc.github.io/braidworks/)

## One Python query across three databases

Given two human gene symbols, collect their experimental structures, Gene Ontology terms, and pathways in one table. UniProt supplies the accession that connects each symbol to the three sources.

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

| Gene | PDBe structures | QuickGO terms | Reactome pathways |
| --- | --- | --- | --- |
| TP53 | **321** · `9r2q`, `9u4d`, … | **131** · `GO:0000122`, `GO:0000785`, … | **46** · Activation of NOXA and translocation to mitochondria, … |
| BRCA1 | **33** · `8rs8`, `4igk`, … | **78** · `GO:0000151`, `GO:0000152`, … | **28** · Meiotic synapsis, … |

*Query run on 5 December 2026.*

Each row keeps its input and status. Inspect `result.route` for the lookups that ran, `result.references` for source citations, and `result.missing` for requested fields that came back empty. See [your first analysis in Python](docs/tutorials/first-analysis-in-python.md) for a walkthrough.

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

## Explore the network

The network connects 16 source adapters across 57 capabilities. Zoom in to see how shared identifiers connect protein structures and pathways, genome taxonomy, microbial traits, and disease associations.

[![Zoomed-in Braidworks network connecting multiple source adapters and their shared identifiers, with overall network counts at right](docs/assets/readme-network-explorer.png)](https://rafaelmdc.github.io/braidworks/network/braidworks-network.html)

[Open the interactive network](https://rafaelmdc.github.io/braidworks/network/braidworks-network.html) to follow the threads or inspect a source.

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
