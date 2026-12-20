# Inspect the evidence behind a disease–microbe association

In this lesson, you will inspect a disease record in Disbiome, retrieve its reported
microbial associations from faecal samples, and follow an observation to its publication.
You will save the result with coverage and references for later inspection.

## Install the source

From your Braidworks checkout, run:

```bash
uv sync --all-extras
```

Use Python 3.12+ and uv, as in [installation](../how-to/install.md). This installs every
source, including Disbiome. Disbiome requires
a separately acquired local database; the next script downloads its real source tables
on first use, then reuses the database. Network access is needed for that first build.
The SQLite database occupied about 45 MB in our verification; provider size can change.

## Retrieve a disease record and its observations

Save this complete script as `inspect_disease.py` in the checkout:

<!-- run: save inspect_disease.py -->
```python
import json
from pathlib import Path

import braidworks as bw
from braidworks.core import BraidRegistry
from disbiome_weaver import build_disbiome_weaver_configured

registry = BraidRegistry()
registry.register(
    build_disbiome_weaver_configured(db_path="data/tutorial-disbiome.sqlite", auto_setup=True)
)

with bw.Session(registry=registry) as s:
    disease = s.get(["1"], have="disease.disbiome.id", want="disease.disbiome.record")
    print("Disease:", disease["1"][0]["disease.disbiome.record"])

    associations = s.get(
        ["1"], have="disease.disbiome.id", want="microbe.disease.taxa", sample="Faeces"
    )
    print(associations.summary())
    row = associations["1"][0]
    print("Status:", row["status"], "Missing:", row["missing"])
    print("Reviews:", associations.review, "Errors:", associations.errors)
    observations = row["microbe.disease.taxa"]
    if observations is not None:
        print("Experiments:", observations["experiment_count"])
        taxa = {r["taxid"] for r in observations["records"] if r["taxid"] is not None}
        print("Distinct taxa:", len(taxa))
        for record in observations["records"][:3]:  # every row is returned; show three
            publication = record.get("publication") or {}
            print(record["taxid"], record["direction"], record["method"])
            print(publication.get("title"), publication.get("pubmed_url"))
    Path("disease-associations.json").write_text(
        json.dumps(associations.to_json(), indent=2), encoding="utf-8",
    )
    print(associations.cite())
```

`auto_setup=True` authorizes acquisition into the named local path. The database is
ignored by git; keep it on local disk. The session uses only the registry you built,
and closes the source when the `with` block ends. Run the script:

<!-- run: live -->
```bash
uv run python inspect_disease.py
```

First, check the printed disease identity: provider disease ID `1` described `Autism`
in the verified data. This is a Disbiome identifier, not a MedDRA code; the source
record includes the separate MedDRA identity. Inspect that record before interpreting
its associations.

Next, look for experiment and distinct-taxon counts and the first three observations
with method, direction and publication title. The verified filtered lookup returned
observations including taxid `1591` and a publication titled *Gastrointestinal microbiota
in children with autism in Slovakia.* Counts can change with the acquired source tables.

Check that the status is `resolved`, `missing` is empty, and there are no reviews or
errors for this example. If a requested value is absent, the script still saves its
outcome; inspect that before using the data.
`Faeces` is an exact provider sample filter, not an inferred anatomical classification.

## Inspect the retained evidence

Open `disease-associations.json`. Under `rows`, inspect the `microbe.disease.taxa`
value: it retains experiment records, publication evidence, matched disease IDs,
coverage scope and effective filters. The script prints only three records; the file
retains the returned result. `summary` and `references` sit alongside the rows, and
`result` holds the full engine record, including any review or error.

Notice that experiment count and distinct-taxon count answer different questions.
An elevated or reduced observation is a reported association under its study's
conditions. It does not establish causation, a diagnostic marker, or a treatment
recommendation. Follow the publication and consider study methods and controls.

You now have an evidence trail from provider disease identity to observed associations
and publications. Repeating the script reuses the local database and overwrites the
JSON file; rename the export before repeating if you need to retain it. The four source
tables are acquired independently, so the build does not represent a frozen upstream
snapshot. This `Result` export is not a CLI run archive or resume checkpoint.

For other identifiers and filters, use the
[Disbiome reference](../../weavers/disbiome_weaver/README.md); for more Python recipes,
[Work in Python](../how-to/work-in-python.md). For interpretation of
lookup failures and partial results, use [result interpretation](../how-to/check-results.md).
