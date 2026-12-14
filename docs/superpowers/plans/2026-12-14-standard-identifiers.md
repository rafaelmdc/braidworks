# Standard identifiers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (owner chose inline execution). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every identifier key carries a Bioregistry/Biolink prefix and Biolink category (or a reason), checked in CI, and results can be written as CURIEs in Python, the CLI and the browser.

**Architecture:** `weaverkit.keys.KEY_STANDARDS` is the source of truth. Each weaver copies the entries for its types into `vocab.py` (`TYPE_STANDARDS`), which reaches `WeaverManifest.type_standards`; core merges them per registry and renders CURIEs, knowing only two strings per key.

**Tech Stack:** Python 3.12, braidworks-core, weaverkit, openpyxl, FastAPI page; `bioregistry` + `biolink-model` as weaverkit test dependencies only.

**Spec:** docs/superpowers/specs/2026-12-14-standard-identifiers-design.md

## Global Constraints

- Prefix form: Biolink's prefix when the Biolink model has one for the Bioregistry resource; else Bioregistry's preferred prefix, else its normalized prefix.
- Core stays domain-neutral: `TypeStandard(prefix: str = "", category: str = "", text: bool = False)`; no key names in core.
- No key is renamed; CURIEs are off unless asked for (`curies=True`, `--curies`, a browser tick); the `input` column is never prefixed.
- A value already starting with `<prefix>:` (case-insensitive) is not prefixed again; lists map element-wise; dicts untouched.
- Versions: braidworks-core 0.41.0; weaverkit 0.22.0 with `braidworks-core>=0.41.0`; every weaver patch-bumped (three sites) with `braidworks-core>=0.41.0`; braidworks-meta patch with the new floor.
- Plain copy in UI and docs. Never edit generated vocab by hand except `ncbi_weaver` (hand-written).
- CLI docs are generated under Python 3.12 (scratch venv) because CI uses 3.12.

## Review Focus

1. A value that already carries a different-case prefix (`go:0006915`, `Mondo:…`): kept as is, not doubled.
2. An int value (`ncbi.taxon.id = 9606`) and a list of ids (`structure.pdb.ids`): `NCBITaxon:9606`, each element prefixed.
3. Two installed weavers declaring different standards for one key: first wins, one warning naming both; no crash.
4. An old manifest/JSON without `type_standards`: loads, CURIE option leaves those keys raw.
5. A key with a reason and no prefix (`culture.collection.id`): never prefixed, reason shown in the docs and `braidworks keys`.

---

### Task 1: Core — TypeStandard, manifests, merge, curie()

**Files:** Modify `braidworks-core/src/braidworks/core/capability.py`, `braidworks-core/src/braidworks/core/catalog.py`; create `braidworks-core/src/braidworks/core/curie.py`; bump `braidworks-core/pyproject.toml` to 0.41.0. Test: `braidworks-core/tests/test_type_standards.py`.

**Interfaces — Produces:**
- `TypeStandard(prefix: str = "", category: str = "", text: bool = False)` with `to_json()` (omits defaults) / `from_json()`.
- `WeaverManifest.type_standards: dict[str, TypeStandard]` (JSON key `type_standards`, written only when non-empty).
- `type_standards(registry) -> dict[str, TypeStandard]` in `catalog.py`; first manifest wins, a `UserWarning` names both weavers on disagreement.
- `curie(prefix: str, value: Any) -> Any` in `curie.py`; `curie_row(row: dict, standards: Mapping[str, TypeStandard]) -> dict` (skips `input`, `row`, `status` and keys with no prefix).

- [ ] Tests: round-trip with and without standards; old manifest JSON loads; merge + disagreement warning; `curie("NCBITaxon", 9606) == "NCBITaxon:9606"`, `curie("GO", "go:0006915") == "go:0006915"`, list element-wise, dict untouched, `curie("", "x") == "x"`; `curie_row` leaves `input`.
- [ ] Watch them fail; implement; pass; commit.

### Task 2: weaverkit — KEY_STANDARDS and its checks

**Files:** Modify `weaverkit/src/weaverkit/keys.py` (`KeyStandard(kind, prefix="", category="", reason="")`, `KEY_STANDARDS`), `weaverkit/pyproject.toml` (test deps `bioregistry`, `biolink-model`; version 0.22.0, core floor 0.41.0). Test: `weaverkit/tests/test_key_standards.py`.

**Interfaces — Produces:** `KEY_STANDARDS: dict[str, KeyStandard]`; `KeyStandard.as_type_standard() -> TypeStandard | None` (None for `kind="value"`).

- [ ] Tests: every `SHARED_KEYS` entry has a standard; every `OUTPUT_KEYS` name ending `.id`, `.ids`, `.accession`, `.group` has one; identifier entries have a prefix or a reason, never both empty; each prefix normalizes in Bioregistry, is not deprecated (unless its replacement is the one written), and equals the Biolink prefix-map form when Biolink has one; each category is a class in `biolink_model`.
- [ ] Fill the table from the spec's starting assignments; correct rows the checks reject and say why in a comment. Commit.

### Task 3: weaverkit — specs, verify, scaffold, conformance

**Files:** `weaverkit/src/weaverkit/spec.py` (`type_standards(spec) -> dict[str, TypeStandard]`; `[keys]` inline-table form with `description`, `prefix`, `category`, `text`, `reason`; `standard_problems(spec) -> list[str]`), `scaffold.py` (writes `TYPE_STANDARDS` and `type_standards=dict(TYPE_STANDARDS)`), `conformance.py` (manifest vs spec, like `type_descriptions`), `cli.py` (verify reports problems), `docs/spec-reference.md`. Tests in `weaverkit/tests/test_spec_standards.py`.

- [ ] Tests: `type_standards` for a fixture spec uses `KEY_STANDARDS`, spec `[keys]` overrides for its own keys; plain-string `[keys]` still parses; a new key named `*.id` with no prefix/text/reason is a verify error; scaffolded vocab contains `TYPE_STANDARDS` and builds a manifest whose standards equal `type_standards(spec)`; conformance flags a mismatch.
- [ ] Implement; pass; commit.

### Task 4: Weavers — TYPE_STANDARDS in every vocab

**Files:** each `weavers/*/src/*/vocab.py` (via safe regeneration into a scratch dir and copying the `TYPE_STANDARDS` block and manifest line; `ncbi_weaver` by hand), each weaver's spec/pyproject/vocab version (patch) and core floor `>=0.41.0`; `braidworks-meta/pyproject.toml`.

- [ ] `make test` for weavers, `weaverkit verify --spec … --package …` for each weaver; conformance must pass with standards present. Commit.

### Task 5: Output — Python, CLI, Sources, `braidworks keys`

**Files:** `braidworks-core/src/braidworks/_result.py` (`curies: bool = False` on `to_csv`, `to_pandas`, `to_json`, `save`, `to_excel`), `core/excel_output.py` (`export_files(..., curies=False)`; Sources gains a "Columns" block: column, prefix, Biolink category), `core/cli.py` (`--curies` on `get`; `braidworks keys` prints prefix and category). Tests: `braidworks-core/tests/test_curie_output.py`.

- [ ] Tests: a result whose registry declares `ncbi.taxon.id → NCBITaxon` writes `NCBITaxon:9606` in CSV/xlsx/JSON with `curies=True` and `9606` without; `input` unchanged; Sources lists the column's prefix/category; `braidworks get … --curies --format csv` prints CURIEs; `braidworks keys` shows the prefix.
- [ ] Implement; pass; regenerate CLI/API docs (3.12); commit.

### Task 6: Browser

**Files:** `weaverkit/src/weaverkit/serve.py` (`ExportRequest.curies: bool = False`; run payload includes `standards: {type_id: prefix}`), `_lookup_ui.py` (download-panel tick "Write IDs as CURIEs (NCBITaxon:9606)"; the on-screen table follows the same tick). Tests in `weaverkit/tests/test_serve_excel.py`.

- [ ] Tests: `/api/export` with `curies: true` gives prefixed CSV; without it raw; run payload carries the prefixes. JS passes `node --check`.
- [ ] Implement; pass; commit.

### Task 7: Docs and comparison

**Files:** `weaverkit` index generator (keys-index prefix + category columns; `make index`), new `docs/reference/standard-identifiers.md` (rule, table, keys with no prefix and why, Bioregistry proposal candidates), mkdocs nav, `docs/how-to/work-in-python.md` / `use-the-browser.md` (CURIE option), #408 comparison table row "Standard identifiers".

- [ ] `make index`, `make docs-check` (3.12 for CLI docs), `make lint`, `make test`; commit.
