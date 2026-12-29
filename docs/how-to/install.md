# Install Braidworks

Use Python 3.12+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).
Packages install into a virtual environment; biological database acquisition is a
separate step.

These instructions use the checkout or locally built wheels. They do not assume
that current package versions have been published to PyPI.

## Install everything

```bash
git clone https://github.com/rafaelmdc/braidworks
cd braidworks
uv sync --all-extras
uv run braidworks doctor
uv run braidworks get P04637 --have protein.query \
    --want protein.name,structure.pdb.ids
```

`uv` creates a project-local `.venv` containing core, every source, and the browser
interface (about 60 MB; no biological data). Run commands with `uv run` from the
checkout, or run `source .venv/bin/activate` and use bare commands. `uv run` keeps the
environment in step with the checkout, so after a `git pull` it installs any new
source on the next command.

`braidworks doctor` lists the installed sources, which inputs they accept, and which
ones need a local database or credentials before they can answer. Run it whenever a
query reports "no route".

Installing a local-data source does not acquire its database; see the
[source catalogue](../reference/sources.md). AGORA's archive dependency may require a C compiler
when a compatible wheel is unavailable.

## The core set and add-ons

`pip install braidworks` installs the **core set**: every source that works right after
install, with no large download and no noncommercial licence. That is NCBI, UniProt,
PDBe, AlphaFold DB, QuickGO, Reactome, STRING, GTDB, BacDive, Wikidata, Wikipedia,
MONDO, Disbiome and FAPROTAX. The **add-ons** are AGORA2 (CC BY-NC 4.0, a 2 GB
download) and GMrepo (a long crawl at setup). `pip install "braidworks[all]"` installs
them too. A checkout's `uv sync --all-extras` already has every source.

## Add or remove a source

List what is installed and what can be added, then add or remove by name. Only
published sources in Braidworks' catalogue can be added, so a typo cannot install an
unrelated package:

<!-- run: skip: installs packages into the current environment -->
```bash
braidworks sources list
braidworks sources add gmrepo
braidworks sources add agora --accept-licence   # CC BY-NC 4.0: noncommercial use
braidworks sources remove gmrepo
```

The same from Python, where an added source is usable without restarting:

<!-- run: skip: installs packages into the current environment -->
```python
import braidworks as bw

bw.sources.available()          # published sources not installed yet
bw.sources.add("gmrepo")        # then: braidworks setup gmrepo
bw.sources()                    # installed sources and their readiness
```

`add` installs into the environment Braidworks runs in, with uv when uv made it and pip
otherwise. It prints the licence and attribution rule first; a restricted licence must
be accepted (`--accept-licence`, or `accept_licence=True`). A source that needs local
data still needs `braidworks setup <name>` afterwards.

The catalogue ships with core, so a newly published source appears after a core
release. A weaver from outside the catalogue still works when installed with pip, and
`bw.sources()` lists it, but `braidworks sources` does not manage it. In a uv *project*
(`uv sync`) or a `uv tool` environment, an add lasts until the next `uv sync` or tool
upgrade; add the package to the project's dependencies (`uv add braidworks-gmrepo`) to
keep it.

## From R

The R client, `r/braidworks`, runs the same engine and returns a Bioconductor
`DataFrame` with one row per input:

<!-- run: skip: needs R -->
```r
remotes::install_github("rafaelmdc/braidworks", subdir = "r/braidworks")
library(braidworks)
res <- bw_get(c("TP53", "BRCA1"), have = "protein.query",
              want = c("structure.pdb.ids", "go.term"), organism = "9606")
```

basilisk installs the Python engine the first time it is needed, from the release
the R package pins. Until that release is on PyPI, set `BRAIDWORKS_PYTHON` to the
interpreter of a Python where braidworks is installed (a checkout's `.venv/bin/python`).
Its vignette walks through the README example.

## Start the browser

<!-- run: skip: serves until stopped; the browser app has its own tests -->
```bash
uv run braidworks serve
```

Open the localhost address printed by the server. The browser accepts single inputs,
pasted identifier lists, and CSV/TSV batches. Continue with [usage](run-queries.md).

## Install only some sources

Most users should install everything. If you need a smaller environment, note that
`uv sync --package …` is an *exact* selection: it **removes** every workspace package
you do not name, including sources a previous tutorial installed. Name all the sources
you want to keep in one command, and run commands with `uv run --no-sync` so `uv` does
not reinstall the rest:

<!-- run: skip: would remove the other sources from this environment -->
```bash
uv sync --package uniprot-weaver --package pdbe-weaver \
    --package quickgo-weaver --package string-weaver
uv run --no-sync braidworks doctor
```

## Install built wheels outside the checkout

Build all workspace distributions:

<!-- run: skip: CI's artifacts job builds and installs every package -->
```bash
uv build --all-packages --out-dir /tmp/braidworks-artifacts
```

Then, in a separate directory, install everything from the `braidworks` meta-package
wheel. It contains no code: its requirements pull in core, the browser and the core set
of sources from the same directory (`braidworks[all]` adds the add-ons), and third-party
libraries from PyPI:

<!-- run: skip: CI's artifacts job builds and installs every package -->
```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python \
    --find-links /tmp/braidworks-artifacts braidworks
.venv/bin/braidworks get P04637 --have protein.query \
    --want protein.name,structure.pdb.ids
```

`uvx --find-links /tmp/braidworks-artifacts braidworks get …` runs the same command
without creating an environment. To install fewer sources, name core and the
selected weaver wheels together instead. The glob patterns select the independently
versioned wheel filenames produced above:

<!-- run: skip: CI's artifacts job builds and installs every package -->
```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python \
    /tmp/braidworks-artifacts/braidworks_core-*.whl \
    /tmp/braidworks-artifacts/braidworks_uniprot-*.whl \
    /tmp/braidworks-artifacts/braidworks_pdbe-*.whl
.venv/bin/braidworks get P04637 --have protein.query \
    --want protein.name,structure.pdb.ids
```

Use a fresh artifact directory containing one version per package. Core provides
planning and the CLI; install weavers to add biological sources. `weaverkit` is optional,
and `braidworks-arq` is the separate experimental distributed adapter.

Maintainers can use the [release rehearsal](release.md) to validate distributions
and a clean install. Continue with [usage](run-queries.md) and [reading results](check-results.md).
