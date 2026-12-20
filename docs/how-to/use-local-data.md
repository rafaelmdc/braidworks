# Use local data

Some sources can answer from a copy of their data on your machine instead of their
web API. A local copy is faster for large batches, works offline, and pins the exact
data a run used. Every source sets up its local data the same way, with one command.

Sources that need no local data (UniProt, STRING and the other API sources) skip this
page entirely.

## See what can be set up

```bash
braidworks setup --list
```

```text
disbiome/disbiome    missing   run: braidworks setup disbiome
faprotax/faprotax    ready     release 1.2.12, ships with the package
mondo/mondo          ready     release releases/2026-11-01, built 2026-11-10 (39 days ago)  ! newer release: releases/2026-12-01
```

Each dataset is `missing`, `ready` (with its release and age) or `invalid`
(built by an earlier Braidworks: set it up again with `--refresh`). When a newer release
is out, the line says so, and `--refresh` gets it. Looking for newer releases asks each
source over the network; `--offline` skips that. In Python,
`bw.setup_status()` returns the same table as plain data. In the browser, the
**Sources** page has a **Local data** panel with the same list.

## Set up a source

<!-- run: skip: downloads every source; the README runs `braidworks setup ncbi` -->
```bash
braidworks setup ncbi              # shows download size, built size and licence, then asks
braidworks setup ncbi --yes        # without asking
braidworks setup --all --yes       # every source that can be set up without your own files
```

In Python, `bw.setup("ncbi")` does the same; calling it is consent to download. In the
browser, press **Set up** next to the dataset. Setting up again reuses a ready dataset
at once; `--refresh` rebuilds it from the newest upstream release.

What each source needs:

| Source | Command | Notes |
| --- | --- | --- |
| NCBI Taxonomy | `braidworks setup ncbi` | |
| MONDO | `braidworks setup mondo` | |
| Disbiome | `braidworks setup disbiome` | built from the Disbiome API |
| GMrepo | `braidworks setup gmrepo` | `--param profile_phenotypes=...` to choose phenotypes |
| GTDB | `braidworks setup gtdb` | the crosswalk and both reference trees, per release |
| Wikipedia | `braidworks setup wikipedia --param month=YYYYMM` | one file per month; defaults to the newest built |
| AGORA | `braidworks setup agora --accept-licence` | CC BY-NC 4.0, which you must accept |
| AlphaFold | `braidworks setup alphafold --param organism=human --from archive=/path/to/archive.tar` | archives you download yourself; registered where they are, not copied |
| FAPROTAX | nothing to do | ships with the package |

## Answer only from local data

By default (`local_first`) Braidworks asks the local copy first, and the web API when
the local copy is missing, has no data, or fails. For a reproducible run, use
`local_only`: it never reaches the network, and a source whose local data is missing
stops the run with a message naming the setup command.

<!-- run: first
braidworks setup ncbi
printf 'Escherichia coli\nBacteroides fragilis\n' > taxa.txt
-->
```bash
braidworks get --in-file taxa.txt --in-type organism.name \
  --want ncbi.taxon.id --policy local_only --format tsv > taxonomy.tsv
```

```python
import braidworks as bw

with bw.Session(backend="local_only") as session:
    result = session.get(["Escherichia coli"], have="organism.name", want="ncbi.taxon.id")
```

Every row's `sources` column says which backend answered and why it fell back
(`ncbi: api (local: no match)`). The command line prints the totals after the summary
(`answered by ncbi: 812 local, 4 api`), `result.backends` gives them in Python, and a
run report says when a run mixed local and live data.

## Check it

```bash
braidworks setup --verify          # re-hash every ready dataset
```

Each dataset records its release, what it was built from, and a content id computed
from the rows themselves. Two builds of the same data have the same id, and a run
records that id as the source's version. `--verify` recomputes it and reports any
dataset that changed since it was built. `braidworks doctor` shows each source as ready
or not, and the age of the data you have set up.

NCBI republishes its taxonomy every day, so your copy is reported as old only once it is
more than 30 days behind. AGORA2, Disbiome and GMrepo publish no releases, and an AlphaFold
archive is your own file, so only their age is shown.

## Install a pre-built snapshot

Building takes time and memory. A published snapshot replaces the build with a download:

<!-- run: skip: needs a published snapshot (#482) -->
```bash
braidworks setup ncbi --snapshot 10.5281/zenodo.123456   # a Zenodo DOI, record link or folder
```

Braidworks keeps the snapshot only if its checksum matches and its rows hash to the
content id recorded when it was built, so it answers exactly as a local build of the
same data would. Cite the snapshot's DOI to pin the data a result came from.

To make one, build the data, then pack it:

<!-- run: skip: packs several GB; core's snapshot tests cover it -->
```bash
braidworks setup ncbi --pack deposit/ncbi   # each dataset gzipped, plus braidworks-snapshot.json
```

Upload the folder's files to one Zenodo record per source, under that source's licence.
Only data whose licence lets anyone republish it can be packed:

| Source | Licence | Snapshot |
| --- | --- | --- |
| NCBI Taxonomy | Public Domain | yes |
| MONDO | CC BY 4.0 | yes |
| GTDB | CC BY-SA 4.0 | yes, under CC BY-SA 4.0 |
| Wikipedia pageviews | CC0 1.0 | yes |
| Disbiome, GMrepo | no stated licence | no: build from the source |
| AGORA | CC BY-NC 4.0 | no: build from the source |
| AlphaFold | CC BY 4.0 | no: built from archives you download yourself |
| FAPROTAX | ships with the package | not needed |

## Work offline or somewhere else

- `--from taxdump=taxdump.tar.gz` builds from a file you already have, for a machine
  without network access or a dump you keep (`taxdump` is NCBI's input).
- `--path DIR` builds into another folder. In Python, pass the same file to the
  source's configured builder ([builder configuration](../reference/weaver-configuration.md)).
- Data goes to the per-user cache folder (`~/.cache/braidworks/` on Linux), or to the
  folder named by `BRAIDWORKS_DATA_DIR`.
- Keep the data on a local disk: SQLite over NFS is unsafe, so on a cluster copy it to
  local scratch.
- Never commit it: databases and dumps are multi-GB and git-ignored (`*.sqlite`,
  `*.tar.gz`, `/data/`).

## When you replace data a program has open

A running program keeps answering from the data it opened; reopen it (a new
`bw.Session`, or restart `braidworks serve`) to use a rebuilt copy. Builds take a lock,
so two setups of the same dataset never collide; don't delete lock files while one may
run. NCBI keeps the name matches you reviewed in a separate file that survives a
rebuild. The details are in the [local-data reference](../reference/local-data.md).

Lookup caches and saved runs are separate files you name yourself; see
[cache and saved runs](cache-and-resume.md).
