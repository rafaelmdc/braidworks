# Weaver spec reference


Complete worked examples live in [`tests/fixtures/`](../tests/fixtures) (lookup,
resolver, and bulk). `weaverkit verify --spec ...` reports every field problem at
once, so write a draft and let it guide you. The fields:

**`[weaver]`**

| field | required | notes |
|---|---|---|
| `db_name` | yes | `^[a-z][a-z0-9_]*$`; the package becomes `<db_name>_weaver`. |
| `title`, `version`, `license`, `source_url` | yes | non-empty metadata. |
| `fingerprint_source` | yes | what versions the data (release tag / dump date / checksum); never `"unknown"`. |
| `source_sample` | yes | a **real** snippet of the source (anti-hallucination guard). |
| `backends` | yes | e.g. `["local"]`, `["local", "api"]`. |
| `weaver_id` | no | join namespace if it differs from `db_name` (ncbi_weaver's is `ncbi`). |
| `kind` | no | `"lookup"` (default, clean id→data) or `"resolver"` (fuzzy/ambiguous + candidates). |
| `api_key` | no | `"none"` (default) / `"optional"` / `"required"` — drives the API backend stub. |
| `citation`, `attribution` | no | DOI/reference and provider credit, emitted through manifest provenance. Fill them when source attribution requires them. |
| `bibtex` | no | One BibTeX entry for the paper `citation` names, keyed by the weaver id (`@article{<weaver_id>, ...}`), with the same DOI. Exports write it to the `.bib` file; without it they build a short `@misc` from `citation`. `verify` checks the key and the DOI, and warns when it is missing. |

**`[[capability]]`** (one or more) — `id`, `consumes` (registered shared keys),
optional `backends` / `max_batch_size` / `cost`, optional `always_computed_groups`
(group ids always computed internally, e.g. `["core"]`), optional `set_outputs`
(produced join keys that are one→many — the weaver emits a *list* and the executor
may fan out one child per value under `ExpandPolicy`; must be a subset of `produces`,
e.g. `["pathway.reactome.id"]`), optional `consumes_any` (bool — interpret `consumes`
as *alternatives*: any one input suffices and the planner routes from each one
independently, rather than the default *conjunction* of all inputs; the backend
dispatches on whichever input is present — e.g. a UniProt ID-mapping
`{gene id, ensembl id, pdb id, …} → accession`), one or more `[[capability.group]]`
(`id` + `outputs`, disjoint across groups), and optional `[[capability.parameter]]`
blocks (per-query knobs — filters/sort/thresholds — `name`, `type` ∈
`string|int|float|bool`, optional `enum`/`default`/`description`; surfaced as
`--param` in the CLI and threaded to the backend's `fetch` as `params`).

**`lists`** (optional, per capability) — the produced outputs that are lists, e.g.
`lists = ["pathway.reactome.names"]`. Maps to `Capability.lists`. They read back as a
`braidworks.Listing` (a `list` with `.total` and `.complete`), complete unless the
backend returned a partial `Listing`; exports add a `<list>.total` column. `set_outputs`
and `totals` keys count as lists without being repeated here.

**`totals`** (optional, deprecated) — `{ "<list type>" = "<count type>" }`, e.g.
`totals = { "structure.pdb.ids" = "structure.pdb.count" }`. Keeps an existing `.count`
output working as an alias: core derives the count from the list's size (omitted when
the size is unknown), so the backend no longer writes it. Both must be outputs of the
capability, in one output group (or the count in `always_computed_groups`). Every
produced `*.count` must be declared here (`verify` rejects one that is not). Don't add
new ones; name other counts for what they count, e.g.
`microbe.disease.experiment_count`.

A golden example can check a list's true size with `"<list>.total" = N` in `expect`.

**`[bulk]`** (optional) — `backend` (must be one of `backends`), `archive_url`,
`filename`: triggers the generated `setup.py` + `<db>-ensure` CLI for a multi-GB
local DB.

**`[types]`** (optional) — `"type.id" = "one-line meaning"` for types this weaver
consumes or produces. Every such type is described automatically from the key
registry (`weaverkit.keys.SHARED_KEYS` / `OUTPUT_KEYS`); add an entry here only to
override that text for this source. The resolved descriptions are generated into
`vocab.py` as `TYPE_DESCRIPTIONS` and shipped on the manifest
(`WeaverManifest.type_descriptions`), so users can search fields by meaning without
weaverkit installed. `verify` rejects entries for types the weaver does not use and
warns about types with no description anywhere, or a `vocab.py` generated before
descriptions existed.

**`[keys]`** (optional) — `"key.name" = "one-line meaning"` for new shared keys this
weaver introduces. A capability's `consumes` must be a registered key
(`weaverkit.keys.SHARED_KEYS`) or one declared here, so a weaver built outside this
repository can bring its own join key without editing weaverkit. A declared key must be
lowercase dotted words (`drug.name`), must not already be registered, must be consumed or
produced by a capability, and needs a description. Its description is used like a
registry entry: it goes into `vocab.py` and the key index (`make index`). When a key is
meant for many weavers, register it in `keys.py` instead.

A key's entry can also say which identifier standard it follows, so results can be
written as CURIEs (`CHEBI:15377`): use an inline table with `description` plus
`prefix` (the Biolink prefix, else Bioregistry's preferred one) and optionally
`category` (a Biolink class, `biolink:ChemicalEntity`); or `text = true` for names and
free text; or `reason` when the identifiers have no registered prefix. A new key whose
name ends in `.id`, `.ids`, `.accession`, `.group` or `_id` must give one of these.
`verify` rejects an entry that gives only a `category`, or `text = true` together with
a prefix, category or reason, rather than dropping part of it.

```toml
[keys]
"drug.chembl.id" = { description = "ChEMBL compound id.", prefix = "CHEMBL.COMPOUND", category = "biolink:Drug" }
"drug.brand_name" = { description = "A drug's brand name.", text = true }
```

**`[[golden]]`** (optional for `verify`; `--strict` requires ≥1) — `capability`,
`input` (keys ⊆ that capability's consumes), `expect` (keys ⊆ its produces). Under
`--strict` each runs against a fixture (`build_<package>_fixture()`) or an
already-configured backend, so pick inputs resident in that data.

A golden with **`miss = true`** (and no `expect`) is a *negative control*: the source must
answer no match for its input. Give every API source one (`X0X0X0`, `Notarealus
fakenamei`): `weaverkit watch` (#456) runs the goldens live, and when every known answer
turns into a miss while the control still misses, an endpoint quietly went away. Live,
the watch judges a positive golden by its fields, not its values (those move upstream);
exact values are checked offline only.


## `[[retired]]`: a source, or part of it, shut down for good (#461)

Optional. `since` (YYYY-MM-DD) and `reason` are required; `backends` (default: the whole
source) and `replacement` are optional. Routes leave the retired part out and
`braidworks doctor` shows the date and reason. See
[maintain a weaver](../../docs/how-to/maintain-a-weaver.md#retire-a-source).

## `[watch]`: what else the provider publishes (#456)

Optional. Tells `weaverkit watch` where the provider announces change, beyond its
answers:

```toml
[watch]
backend = "api"            # default; the backend these signals belong to
version_url = "https://api.ncbi.nlm.nih.gov/datasets/v2/version"   # text or JSON
version_header = "x-uniprot-release"   # or: a response header carrying the release
openapi_url = "https://www.ncbi.nlm.nih.gov/datasets/docs/v2/openapi3/openapi3.docs.yaml"
```

A new release is logged as expected data change. From the OpenAPI definition (JSON or
YAML) only the operations the source calls are kept in its baseline: an operation or
parameter removed, or a parameter newly required, opens a notice before a known answer
breaks; an operation marked `deprecated` opens a deprecation notice. URLs must be
`https://`.

## `[backend.<name>]`: how the provider wants to be asked (#550)

One table per API backend; the keys are the fields of `braidworks.core.RequestPolicy`.

| Key | Meaning | Default |
| --- | --- | --- |
| `rate` | requests per second, from the provider's published policy | none |
| `rate_with_key` | requests per second when the user supplies an API key | `rate` |
| `max_in_flight` | requests at once, shared by the whole process | 2 |
| `chunk_size` | ids per request (1: the endpoint takes one id) | 1 |
| `retry_attempts` | attempts per request on 429/5xx and network errors (1: no retry) | 4 |
| `retry_statuses` | HTTP statuses that are retried | 429, 500, 502, 503, 504 |
| `max_retry_wait` | the longest wait, in seconds, a `Retry-After` can ask for | 60 |
| `retry_budget` | the most seconds one request may take, all attempts and waits together; a server asking to wait longer ends the retries | none |
| `policy_url` | where the numbers come from | none (verify warns) |

A `[[capability]]` may set `chunk_size` when its endpoint takes a different number of
ids per request than the backend's (a paginated list, a per-id lookup). `verify` warns
when a backend that sends requests declares no policy or `policy_url`, and when a
capability's `max_batch_size` is smaller than its chunk size.
