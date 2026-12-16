# Choose and set up data sources

Install the sources your fields need, prepare any that read local data, and check
that each one is ready. The [source catalogue](../reference/sources.md) lists every
source with what it is for and what it needs.

## Check what is installed and ready

```bash
braidworks doctor
```

From a checkout, prefix commands with `uv run`. `doctor` lists each installed source as
ready, partly ready (for example, ready through its web API but not its local data) or
needing setup, and names sources in the repository that are not installed. A query
whose field comes from a source that is not set up still returns the row; its
`why_missing` column says "*source* is not set up on this machine".

## Install the sources you need

[Install everything](install.md#install-everything) unless you need a small
environment; [install only some sources](install.md#install-only-some-sources)
explains how to name them. Not sure which source provides a field? [Find a field](find-a-field.md).

## Set up a source that needs local data

Sources that read local data are set up the same way, with one command:

```bash
braidworks setup --list            # each dataset: missing, ready or invalid, and its release
braidworks setup ncbi              # shows download size, built size and licence, then asks
braidworks setup --all --yes       # every source with local data, without asking
```

In Python, `bw.setup("ncbi")` does the same, and `bw.setup_status()` returns the table
as plain data. Calling `bw.setup` is consent to download.

- `--from taxdump=taxdump.tar.gz` builds from a file you already have (an offline
  machine, or a dump you keep).
- `--param name=value` sets a dataset's option.
- `--path DIR` builds somewhere else; pass the same path to the source's configured
  builder in Python ([builder configuration](../reference/weaver-configuration.md)).
- `--verify` re-hashes each ready dataset and reports any that changed since they were
  built.

Data goes to the per-user cache folder (`~/.cache/braidworks/` on Linux), or to the
folder named by `BRAIDWORKS_DATA_DIR`. Each dataset records its release, when it was
built, what it was built from, and a content id computed from the data itself: two
builds of the same data have the same id, which is what a run records as the source's
version.

Every source with local data uses this command: NCBI, Disbiome, MONDO, GTDB (its
crosswalk and both reference trees, per release), Wikipedia (one file per month,
`--param month=YYYYMM`), GMrepo (`--param profile_phenotypes=...`) and AGORA (licensed
CC BY-NC, so it also needs `--accept-licence`). FAPROTAX's data ships inside the
package. AlphaFold archives are large files you download yourself: register each one
where it is with `braidworks setup alphafold --param organism=human --from
archive=/path/to/archive.tar` (nothing is copied), and AlphaFold uses every registered
archive by default. `--all` skips datasets that need your own files. Data built by an earlier Braidworks shows as `invalid` and is
rebuilt with `braidworks setup <source> --refresh`. Lookup caches and saved runs are
separate files you name yourself; see [cache and saved runs](cache-and-resume.md).

## Use a pre-built snapshot

Building takes time and memory. A published snapshot replaces the build with a download:

```bash
braidworks setup ncbi --snapshot 10.5281/zenodo.123456   # a Zenodo DOI, record link or folder
```

Braidworks keeps the snapshot only if its checksum matches and its rows hash to the
content id recorded when it was built, so it answers exactly as a local build of the
same data would, and runs record the same version. Cite the snapshot's DOI to pin the
data a result came from.

To make one, build the data, then pack it:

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

## Know which backend answered

A source with local data can usually answer from its web API too. By default
(`backend="local_first"`) Braidworks asks the local copy first and the API when the
local copy has no data, does not answer, or fails. Every row's `sources` column says
which answered and why it fell back:

```text
ncbi: local
ncbi: api (local: no match)
```

The command line prints the totals after the summary (`answered by ncbi: 812 local, 4
api`), `result.backends` gives them in Python, and a run report says when a run mixed
local and live data.

For a reproducible run, use `backend="local_only"` (`--backend local_only`): it never
reaches the network, and a source whose local data is missing stops the run with a
message instead of answering from the API.

## Check the setup worked

Run `braidworks doctor` again: the source should now show as ready. Then run one
query that uses it and check that `why_missing` is empty.

## Cite the sources you used

`braidworks references` prints the citation for every installed source, and each
result keeps the references of the sources it drew on (`result.cite()` in Python, the
**Sources to cite** panel in the browser). Data keep their providers' licences and
terms; see [versions and attribution](../reference/sources.md#versions-and-attribution).
