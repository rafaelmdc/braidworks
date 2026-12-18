# Contributing to ncbi_weaver

NCBI Taxonomy resolver (name/taxid → taxonomy + lineage). Source:
https://www.ncbi.nlm.nih.gov/taxonomy (Public Domain). Kind: `resolver`.
Capabilities: ncbi.resolve_name, describe_taxon, list_children, list_genomes, describe_genome, resolve_gene, describe_gene, list_orthologs. weaver_id: `ncbi`.

> **NCBI runs on the shared `braidworks.core` runtime** like every weaver (#552): core's
> `BackendDispatchWeaver` and mappers, and `ApiBackend` for the Datasets v2 backend. What
> is its own: a typed `TaxonMatch` that both backends resolve into (so local and API emit
> identical shapes), turned into a core `ResolverRecord` at the edge (`records.py`), and a
> **hand-written** `vocab.py` (not generated). So the generic "regenerate vocab with
> `weaverkit new --force`" recipe does **not** apply here: edit `vocab.py` and the
> backends directly, keeping the manifest in sync with `weaver.spec.toml` (`weaverkit
> verify` and the conformance tests check that).

After any change, re-verify (runs golden against the mini fixture — no 1.2 GB build):

```bash
weaverkit verify --spec weaver.spec.toml --package ncbi_weaver --strict
make test
```

## Conform-via-manifest contract

`weaverkit verify` only requires that `MANIFEST` matches `weaver.spec.toml`,
fingerprints are real, and golden passes — not that you use the shared runtime. So
when you extend ncbi_weaver, keep `weaver.spec.toml` and `vocab.py` in lockstep and
the rest is your call.

## Add an output / capability

1. Add the `type_id` to the right `[[capability.group]].outputs` in `weaver.spec.toml`
   **and** mirror it in `vocab.py` (hand-written here). New leaf outputs → catalog in
   `weaverkit.keys.OUTPUT_KEYS`; new join keys → `SHARED_KEYS`.
2. Produce it in the backends (`backends/local.py`, `backends/datasets_v2.py`) by
   filling the typed `TaxonMatch`, and emit it in `mapper.py`.
3. Add a `[[golden]]` whose input resolves in the mini fixture
   (`src/ncbi_weaver/fixture.py`, the *Faecalibacterium* clade).

## Backends

- `local` — SQLite built from the NCBI taxdump via `setup.py` (delegates the generic
  download/build/lock/publish to `braidworks.core.localdb`; only `db_is_valid` /
  `_build` are taxonomy-specific).
- `api` — NCBI Datasets v2 (`datasets_v2.py`), injectable `httpx.AsyncClient`.
- `build_ncbi_weaver(...)` is both the configured builder (consent-gated DB
  acquisition) and — called with no backend args — the zero-config introspection
  weaver that `weaverkit verify` / entry-point discovery use; `build_ncbi_weaver_fixture()`
  backs golden with the tiny deterministic DB.

## Expansion notes

- The `datasets_v2` API JSON shapes were validated against a fake; the live E2E
  (`tests/test_e2e_live.py`, `BRAIDWORKS_RUN_LIVE=1`) is the way to confirm against
  real NCBI — run it after API-touching changes.
- Could later adopt the shared core runtime if the custom `TaxonMatch` richness stops
  earning its keep; for now it stays custom on purpose, as the divergent reference.
