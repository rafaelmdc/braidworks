# Local data: one standard architecture for every source (#446: #448, #449, folds in #447 follow-ups, prepares #450)

## Intent

Local data is Braidworks' main reproducibility claim and today its hardest part to use.
Every source that reads local data should acquire, describe, check and identify it the
same way, through one architecture in core, so that:

- a user sets up any source with one command and checks what they have in one table;
- a run's recorded version of local data depends only on the data's content, so a
  downloaded snapshot and a local build of the same release match, and a saved run can
  be checked against the data a user has;
- new sources get all of this by construction (weaverkit), not by copying.

This replaces adapters over today's per-source code: owner decision 2026-12-15,
"bigger, but much better long term".

## Today (what the code does)

- `braidworks.core.localdb.ensure_local_db` already owns consent, a cross-process
  `BuildLock`, a disk precheck and an atomic publish; each source supplies `is_valid`
  and `build`. `download`, `md5_file`, `fetch_remote_md5` are shared.
- Each source records provenance its own way (NCBI: `metadata` table keys such as
  `source_dump_md5`, `taxonomy_build_version`; others differ), decides validity its own
  way, and has its own `ensure_*` options (weavers/*/src/*/setup.py, 180–850 lines).
- `source_identity.SourceIdentity.fingerprint` hashes metadata **plus file stamps**
  (device, inode, size, mtime): a rebuild or copy of identical data changes the
  fingerprint. This is the generation guard and stays, but it is not a content identity.

## Architecture

### Core: `braidworks.core.localdata` (domain-neutral)

- **`LocalDataset`** declaration (frozen, `to_json`/`from_json`):
  `source` (weaver id), `name`, `description`, `licence`, `licence_acceptance`
  (bool), `size_bytes` (approximate, built), `download_bytes`, `backends` (which of the
  source's backends it feeds), `params` (core `Parameter`s with defaults/enum),
  `inputs` (named upstream inputs: URL, optional published checksum or checksum URL;
  may be overridden by a local file), `filename` (may include `{release}` or param
  placeholders), `interface_version`.
- **Inputs have a kind.** `file`: a URL (optional published checksum) or a local file
  the user supplies. `crawl`: a source function that queries an API and writes a
  canonical JSON/JSONL snapshot file (sorted keys, no floats-as-NaN); core keeps that
  file, hashes it like any input, and feeds it to `build`. Crawls make API-built
  sources reproducible and snapshottable (#450). Crawl settings (e.g. GMrepo's
  acquisition policy, profile phenotypes) are params and part of the recipe.
- **`build(inputs: dict[str, Path], params: dict, out: Path, report) -> BuildInfo`**:
  the only source-specific code: turn the fetched inputs into the artifact at `out`.
  Returns `BuildInfo(release, details)`; today's build code moves here largely
  unchanged.
- **Artifact kinds.** SQLite artifacts carry their metadata in a table; other
  artifacts (GTDB Newick trees, AlphaFold archives, bundled files) carry the same
  schema in a sidecar `<artifact>.braidworks.json`. Decided now: changing where the
  metadata lives later would be a breaking change.
- **Standard metadata** written by core into every artifact (table
  `braidworks_local_data`, or the sidecar): `interface_version`, `id_version`, `source`,
  `dataset`, `release`, `built_at`, `builder_version` (source package version),
  `inputs` (name, kind, URL, size, sha256), `params`, `recipe_id`, `content_id`, and,
  when a licence needed acceptance, `licence` and `licence_accepted_at` (no personal
  data).
- **Two ids, each honest about what it covers.**
  - `recipe_id` = sha256 of the canonical JSON of (source, dataset, release, sorted
    input sha256s, params, id_version): *how* it was made.
  - `content_id` = sha256 computed by core at publish over the artifact's **normalized
    content**: for SQLite, every user table's rows in primary-key order through a
    canonical row encoding, excluding `braidworks_local_data`; for other artifacts, the
    file bytes. *What* it contains, whoever built it and with whatever builder.
    (Disbiome and GMrepo already hash normalized rows; this generalises that.)
  - Canonical serialization: JSON, sorted keys, UTF-8, no NaN/inf, local files hashed
    by content never by path; `id_version` versions the algorithm separately from
    `interface_version`.
- **Fingerprint** a run records for a local backend = `"local:" + sha256(sorted
  (dataset, content_id))` over the datasets that feed it. File stamps remain only the
  in-session generation guard (`SourceBinding`). A snapshot and a local build match
  exactly when their data matches.
- **`braidworks setup --verify`** re-hashes an artifact's content and compares it with
  the stored `content_id`, catching edits made after the build.
- **Status** (`DatasetStatus`, JSON): `state` in {`missing`, `ready`, `invalid`},
  `path`, `writable`, `release`, `built_at`, `size_bytes`, `recipe_id`, `content_id`,
  `stale_temp`
  (leftover build folders found). Offline: reads the metadata table only; validity =
  core checks (table present, interface version known) plus an optional source
  `check(conn)`.
- **Operations**: `datasets(source)`, `status(source=None)`, `setup(source, dataset=None,
  params=None, path=None, refresh=False, accept_licence=False, progress=None,
  inputs=None)`. Setup = resolve inputs (download with retry and resume, verify
  checksum when published) → `ensure_local_db` pipeline (lock, disk check sized from
  `size_bytes`, atomic publish, stale-temp cleanup) → write metadata. `install`
  (pre-built artifact + checksum, URL/DOI/file) is reserved for #450; the declaration
  and metadata already support it.
- **Data folders**: `BRAIDWORKS_DATA_DIR` unchanged: the one write root (tests and CI
  keep isolation). Read-only extra folders (`BRAIDWORKS_DATA_PATH`) are deferred to
  #450, which is what needs them; the design leaves room for them.
- **Discovery**: a `braidworks.local_data` entry point per source, named with the same
  id as its `braidworks.weavers` entry point, pointing at a light `local_data()`
  function (no factory import). `verify` checks the two ids match. Sources without
  local data expose nothing; bundled data (FAPROTAX) declares a dataset with
  `bundled=True`.

### Sources

| Source | Datasets | Notes |
|---|---|---|
| NCBI | taxonomy | reference migration; first |
| Disbiome | disbiome | |
| MONDO | mondo | SSSOM mapping release is an input |
| GTDB | crosswalk, trees | `release` param; filename carries the release |
| Wikipedia | pageviews | `month` param, default latest complete month; `{month}` in the filename, one file per month |
| GMrepo | gmrepo | API crawl input; acquisition and profile options become params (comma-separated strings until `Parameter` gains lists) |
| AGORA | reactions db | archive + crawl inputs; per-model SBML cache files each get a sha256 manifest entry so they count in the fingerprint |
| AlphaFold | archives | user-supplied archives as `file` inputs (sidecar metadata); no download in this work |
| FAPROTAX | bundled | always ready |

Old entry points (`ensure_*_db`, `ncbi-weaver ensure`) become thin shims over
`setup`, so existing code and docs keep working. Fixtures stay outside.

### Surfaces

- CLI: `braidworks setup <source> [--dataset D] [--param k=v] [--path DIR]
  [--from name=FILE] [--yes] [--accept-licence] [--refresh]`, `--all` (excludes
  datasets that need user-supplied inputs), `--list` (status table, `--format json`).
  Before downloading it shows download size, built size and licence, and asks unless
  `--yes`; licences that require acceptance also need `--accept-licence` (recorded).
- Python: `bw.setup(...)`, `bw.setup_status()` (JSON-able).
- Every "not set up" message, `doctor`, and the `local_only` planning error print the
  exact `braidworks setup <source>` command.
- Browser: a Set up button per source on the Sources page, last, on the same JSON;
  reopens sources after a build.
- MCP `sources` tool includes dataset status.

### weaverkit (#449)

- Spec section `[[local_data]]` mirroring `LocalDataset`; the scaffold generates the
  declaration and a `build()` stub; generated docs and `implementing-backends.md`
  describe the one way; `PITFALLS.md` lists audit findings.
- `verify` fails a weaver with a local backend that declares no dataset, a dataset
  feeding no declared backend, or a built database without the metadata table.
- Conformance test (added deliberately per AGENTS.md).

## One-time change

Local fingerprints change from file-stamp generations to content ids for every
migrated source: caches miss once, and saved runs made before the change see their
source as changed and refuse to resume (as designed; `run_store` already does this).
Existing databases are **not** upgraded in place (that would invent ids the builder
never produced, and rewrite files mid-session): they are reported `invalid` with the
exact rebuild command. Shipped in one planned release with a changelog line; the run
archive's note that local fingerprints are not content checksums is reworded.

## Out of scope

`remove`, `outdated`/update checks (offline status first), a `building` state,
cancellation beyond Ctrl-C, credentials, AlphaFold downloads, list-typed parameters,
read-only data folders and Zenodo publishing (#450; its redistribution gate will read
each dataset's `licence`).

## Order

1. **The ids first:** core `localdata` (declarations, metadata, recipe and content ids,
   verify) proven on NCBI (file input) and Disbiome (crawl input) with the key tests:
   two builds from the same inputs at different paths and times give equal ids;
   changing one row, or the builder's output for the same inputs, changes
   `content_id`; editing after build fails `--verify`; a saved run made against build A
   refuses build B and resumes against a rebuild of A. Then the CLI/Python surface and
   messages. Disk checks for crawls of unknown size use a declared upper bound.
2. Migrate MONDO, GTDB, Wikipedia, GMrepo, AGORA, AlphaFold, FAPROTAX.
3. weaverkit spec section, scaffold, verify, docs, conformance (#449).
4. Browser button; MCP status.
5. #450 snapshots build on `install`.
