"""The scaffold generator: stamp a whole weaver package from a validated spec.

This is the "deterministic 80%". Given a ``WeaverSpec``, :func:`scaffold` writes a
complete, importable weaver package whose ``MANIFEST`` already matches the spec
exactly (so ``weaverkit.conformance.check_manifest`` passes by construction) and
whose tests already wire up :class:`~weaverkit.conformance.WeaverConformanceTests`.

What it deliberately does *not* do is the novel ~20%: the backend ``fetch`` methods
raise ``NotImplementedError`` and the fingerprints are ``-TODO`` placeholders. Those
are the only spots an agent must edit, and they are marked ``# TODO``. Until they
are filled in, the static conformance checks pass and the golden test skips, giving
a green baseline to build from.

Templates are plain strings using ``{{TOKEN}}`` placeholders (Python's own braces
in the rendered code never collide, since they are single braces). ``vocab.py`` is
generated programmatically from the spec's capabilities rather than from a template,
because it is structured code, not boilerplate.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from weaverkit.capability_docs import END, START, render_capabilities
from weaverkit.spec import WeaverSpec, type_descriptions, type_standards, validate_spec


class ScaffoldError(Exception):
    """The spec, generated artifacts or destination cannot be scaffolded safely."""


def _camel(db_name: str) -> str:
    """``ncbi_gene`` -> ``NcbiGene`` (for class names like ``NcbiGeneWeaver``)."""
    return "".join(part.capitalize() for part in db_name.split("_"))


def _id_camel(name: str) -> str:
    """``resolve_traits`` / ``ncbi.resolve_name`` -> ``ResolveTraits`` / ``NcbiResolveName``."""
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[^0-9a-zA-Z]+", name) if p)


def _frozenset_literal(items: tuple[str, ...]) -> str:
    """Render a deterministic ``frozenset({...})`` literal (sorted)."""
    inner = ", ".join(repr(x) for x in sorted(items))
    return f"frozenset({{{inner}}})"


def _is_api_backend(spec: WeaverSpec, backend: str, local: set[str]) -> bool:
    """Whether the scaffold gives this backend the ApiBackend template."""
    if backend in local:
        return False
    return _backend_needs_key(spec, backend) or backend == "api"


def _backend_needs_key(spec: WeaverSpec, backend: str) -> bool:
    """Whether ``backend`` should get API-key plumbing.

    The weaver declares an ``api_key`` need (``optional``/``required``), and the
    backend is a remote one — i.e. not the bundled ``local`` backend (a local file
    source never needs a key). The bulk backend is handled separately upstream.
    """
    return spec.api_key in ("optional", "required") and backend != "local"


def _api_key_tokens(api_key: str, env_var: str) -> dict[str, str]:
    """Render the api-key-dependent bits of the API backend stub."""
    if api_key == "required":
        return {
            "API_KEY_ENV": env_var,
            "API_KEY_PHRASE": "requires an API key",
            "API_KEY_CONFIGURED_EXPR": "self._api_key is not None",
            "API_KEY_CONFIGURED_COMMENT": (
                f"Requires the key: unconfigured until {env_var} is set "
                "(golden tests skip until then)."
            ),
        }
    # optional: the public API works without a key; one just unlocks more.
    return {
        "API_KEY_ENV": env_var,
        "API_KEY_PHRASE": "can use an optional API key",
        "API_KEY_CONFIGURED_EXPR": "True",
        "API_KEY_CONFIGURED_COMMENT": (
            f"Optional key: the API works without it; set {env_var} for higher "
            "rate limits / private data."
        ),
    }


def _sample_consumes(cap) -> tuple[str, ...]:
    """Consumed keys to put in a generated sample input: one alternative when the
    capability is ``consumes_any`` (any one input suffices), else all consumed keys."""
    return sorted(cap.consumes)[:1] if cap.consumes_any else tuple(cap.consumes)


def _vocab_source(spec: WeaverSpec) -> str:
    """Generate ``vocab.py`` from the spec — the manifest matches the spec exactly."""
    lines: list[str] = [
        '"""Capabilities and manifest for the weaver — generated from weaver.spec.toml.',
        "",
        "The manifest is the machine-readable mirror of the spec; keep them in sync",
        "(``weaverkit verify`` checks this). Edit the spec and regenerate rather than",
        "hand-editing capabilities here.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "from braidworks.core import (",
        "    Capability,",
        "    OutputGroup,",
        *(["    Parameter,"] if any(c.parameters for c in spec.capabilities) else []),
        "    Provenance,",
        *(["    RequestPolicy,"] if spec.backend_policies else []),
        *(["    Retirement,"] if spec.retired else []),
        *(["    TypeStandard,"] if type_standards(spec) else []),
        "    WeaverManifest,",
        ")",
        "",
        f"WEAVER_ID = {spec.resolved_weaver_id!r}",
        f"WEAVER_VERSION = {spec.version!r}",
        f"WEAVER_TITLE = {spec.title!r}",
        "",
        "# Source/license/citation for automatic references — mirrors weaver.spec.toml.",
        "PROVENANCE = Provenance(",
        f"    source_url={spec.source_url!r},",
        f"    license={spec.license!r},",
        f"    citation={spec.citation!r},",
        f"    attribution={spec.attribution!r},",
        *([f"    bibtex={spec.bibtex!r},"] if spec.bibtex else []),
        ")",
        "",
        "# What each consumed/produced type means — from the spec's [types] table, else",
        "# weaverkit's key registry. Lets users find fields by meaning.",
        "TYPE_DESCRIPTIONS = {",
        *(f"    {type_id!r}: {text!r}," for type_id, text in type_descriptions(spec).items()),
        "}",
        "",
        "# Each type's identifier standard (CURIE prefix, Biolink class) — from weaverkit's",
        "# key table or the spec's [keys]. Lets results be written as CURIEs.",
        "TYPE_STANDARDS = {",
        *(f"    {type_id!r}: {standard!r}," for type_id, standard in type_standards(spec).items()),
        "}",
        *(
            [
                "",
                "# How each API backend's provider wants to be asked — from [backend.<name>]",
                "# in the spec; PacedHTTPClient enforces it (rate, in-flight, retries).",
                "REQUEST_POLICIES = {",
                *(f"    {name!r}: {policy!r}," for name, policy in spec.request_policies().items()),
                "}",
            ]
            if spec.backend_policies
            else [
                "",
                "# How each API backend's provider wants to be asked: add [backend.<name>]",
                "# to the spec (rate, max_in_flight, chunk_size, policy_url) and regenerate.",
                "REQUEST_POLICIES: dict = {}",
            ]
        ),
        "",
        "# Ids per request for a capability whose endpoint differs from its backend's",
        "# policy ([[capability]] chunk_size); ApiBackend uses it for that capability.",
        "CHUNK_SIZES = {"
        + ", ".join(f"{c.id!r}: {c.chunk_size}" for c in spec.capabilities if c.chunk_size)
        + "}",
        *(
            [
                "",
                "# What of this source shut down for good, from [[retired]] in the spec.",
                "RETIRED = (",
                *(
                    f"    Retirement(since={r.since!r}, reason={r.reason!r}, "
                    f"backends={r.backends!r}, replacement={r.replacement!r}),"
                    for r in spec.retired
                ),
                ")",
            ]
            if spec.retired
            else []
        ),
        "",
        "",
        "def build_manifest(*, backends: tuple[str, ...]) -> WeaverManifest:",
        '    """Declare every capability for the wired-in backends."""',
        "    return WeaverManifest(",
        "        weaver_id=WEAVER_ID,",
        "        version=WEAVER_VERSION,",
        "        title=WEAVER_TITLE,",
        "        provenance=PROVENANCE,",
        "        type_descriptions=dict(TYPE_DESCRIPTIONS),",
        "        type_standards=dict(TYPE_STANDARDS),",
        *(["        retired=RETIRED,"] if spec.retired else []),
        "        capabilities=(",
    ]
    for cap in spec.capabilities:
        # Capability.backends is a tuple. If the spec pins per-capability backends,
        # keep only the declared backends actually wired by this builder.
        if cap.backends:
            declared = "(" + ", ".join(repr(b) for b in cap.backends) + ",)"
            cap_backends = f"tuple(b for b in {declared} if b in backends)"
        else:
            cap_backends = "backends"
        lines += [
            "            Capability(",
            f"                id={cap.id!r},",
            f"                consumes={_frozenset_literal(cap.consumes)},",
            f"                produces={_frozenset_literal(cap.produces)},",
            "                output_groups=(",
        ]
        for g in cap.groups:
            lines.append(
                f"                    OutputGroup(id={g.id!r}, outputs={_frozenset_literal(g.outputs)}),"
            )
        lines += [
            "                ),",
            f"                backends={cap_backends},",
        ]
        if cap.max_batch_size is not None:
            lines.append(f"                max_batch_size={cap.max_batch_size},")
        if cap.cost != 1.0:
            lines.append(f"                cost={cap.cost},")
        # Groups always computed internally — the shared mapper unions these into
        # WeaveResult.computed_groups so the cache key isn't under-reported.
        if cap.always_computed_groups:
            lines.append(
                f"                always_computed_groups="
                f"{_frozenset_literal(cap.always_computed_groups)},"
            )
        # One→many join keys the executor may fan out (cardinality fan-out).
        if cap.set_outputs:
            lines.append(f"                set_outputs={_frozenset_literal(cap.set_outputs)},")
        # Alternative inputs: consumes is a set of alternatives (any one suffices).
        if cap.consumes_any:
            lines.append("                consumes_any=True,")
        # Capped lists and the produced count that holds their true size.
        if cap.totals:
            lines.append(f"                totals={dict(sorted(cap.totals.items()))!r},")
        # Produced outputs that are lists (read back as a Listing that knows its size).
        if cap.lists:
            lines.append(f"                lists={_frozenset_literal(cap.lists)},")
        # Per-query knobs (filters/sort/thresholds) the caller may pass at run time.
        if cap.parameters:
            lines.append("                parameters=(")
            for p in cap.parameters:
                enum_lit = "(" + "".join(f"{e!r}, " for e in p.enum) + ")" if p.enum else "()"
                lines.append(
                    f"                    Parameter(name={p.name!r}, type={p.type!r}, "
                    f"enum={enum_lit}, default={p.default!r}, description={p.description!r}),"
                )
            lines.append("                ),")
        lines.append("            ),")
    lines += [
        "        ),",
        "    )",
        "",
    ]
    return "\n".join(lines)


def _contract_test_source(spec: WeaverSpec) -> str:
    """Generate ``tests/test_contract.py`` — order/length + cache-key contracts.

    Wires core's ``WeaverOrderContractTests`` (one per backend) and
    ``CacheFingerprintTests`` (one per capability with >=2 output groups) from the
    spec. The order tests *execute* the weaver, so they skip until a backend is
    configured (keeping a fresh scaffold green); the cache-key tests are pure and
    run immediately. Sample inputs are seeded from the spec's golden examples and
    padded with synthesized ones — replace them with real inputs.
    """
    pkg = spec.package
    backends_repr = repr(tuple(spec.backends))
    first_cap = spec.capabilities[0]
    minimal_output = min(first_cap.produces)

    golden_by_cap: dict[str, list[dict]] = {}
    for g in spec.golden:
        golden_by_cap.setdefault(g.capability, []).append(dict(g.input))

    # Order-contract sample inputs: real golden inputs first, padded to >=5.
    samples: list[dict] = list(golden_by_cap.get(first_cap.id, []))
    n = 0
    while len(samples) < 5:
        samples.append({k: f"sample-{n}" for k in _sample_consumes(first_cap)})
        n += 1

    lines: list[str] = [
        f'"""Contract tests for {pkg} — execute_batch order/length + cache-key rules.',
        "",
        "Generated by weaverkit. The order tests execute the weaver and SKIP until a",
        "backend is configured; the cache-key tests are pure and run immediately. Do not",
        "weaken these — they are the framework contract. Replace the synthesized sample",
        "inputs below with real, distinct inputs from the source.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import ClassVar",
        "",
        "import pytest",
        "",
        "from braidworks.core import Strand, StrandSet",
        "from braidworks.testing.contract import CacheFingerprintTests, WeaverOrderContractTests",
        "",
        f"from {pkg} import factory, vocab",
        "",
        f"_MANIFEST = vocab.build_manifest(backends={backends_repr})",
        "",
        "",
        "def _build_weaver():",
        "    # Prefer the offline fixture builder once you add it, so these run",
        "    # deterministically; until then fall back to the introspection builder",
        "    # (the order test then skips while the backend is unconfigured).",
        f"    builder = getattr(factory, 'build_{pkg}_fixture', None) or factory.build_{pkg}",
        "    return builder()",
        "",
    ]

    # One order contract per backend (exercising the first capability).
    for b in spec.backends:
        lines += [
            "",
            f"class Test{_camel(b)}Order(WeaverOrderContractTests):",
            f"    capability_id = {first_cap.id!r}",
            f"    minimal_outputs = frozenset({{{minimal_output!r}}})",
            f"    backend = {b!r}",
            "",
            "    def make_weaver(self):",
            "        weaver = _build_weaver()",
            "        strat = weaver._backends.get(self.backend)",
            "        if strat is None or not strat.is_configured():",
            "            pytest.skip(f'backend {self.backend!r} not configured')",
            "        return weaver",
            "",
            "    def sample_strand_sets(self):",
            "        # TODO: replace with >=5 real, distinct inputs from the source.",
            f"        samples = {samples!r}",
            "        return [",
            "            StrandSet.from_strands(",
            "                f'e{i}', [Strand(t, v) for t, v in values.items()]",
            "            )",
            "            for i, values in enumerate(samples)",
            "        ]",
        ]

    # One cache-fingerprint contract per capability that has >=2 output groups
    # (the subset/superset cache semantics require two distinct groups).
    for cap in spec.capabilities:
        if len(cap.groups) < 2:
            lines += [
                "",
                "",
                f"# NOTE: capability {cap.id!r} has <2 output groups, so CacheFingerprintTests",
                "# (which exercise group subset/superset cache lookups) are not generated for it.",
            ]
            continue
        values_a = {k: f"sample-a-{k}" for k in _sample_consumes(cap)}
        for golden_input in golden_by_cap.get(cap.id, [])[:1]:
            values_a.update(golden_input)
        values_b = {k: f"sample-b-{k}" for k in _sample_consumes(cap)}
        lines += [
            "",
            "",
            f"class Test{_id_camel(cap.id)}CacheFingerprint(CacheFingerprintTests):",
            f"    capability = _MANIFEST.capability({cap.id!r})",
            f"    consumed_values_a: ClassVar[dict[str, object]] = {values_a!r}",
            f"    consumed_values_b: ClassVar[dict[str, object]] = {values_b!r}",
            f"    group_subset = {cap.groups[0].id!r}",
            f"    group_superset = {cap.groups[1].id!r}",
        ]

    return "\n".join(lines) + "\n"


def _implementation_md_source(spec: WeaverSpec) -> str:
    """Generate IMPLEMENTATION.md — the ordered worklist for finishing the weaver.

    The SDD ``tasks.md`` analog: it enumerates exactly which ``# TODO``s to fill,
    in which files, with the command that verifies each, ending at the
    ``verify --strict`` definition-of-done — so the agent doesn't re-derive the
    plan from the scattered code markers.
    """
    pkg = spec.package
    bulk = spec.bulk
    lines: list[str] = [
        f"# Implementing {pkg}",
        "",
        "Generated worklist — do these in order. Each step maps to `# TODO` markers in",
        "the code. **Definition of done:**",
        "",
        "```bash",
        "make test",
        f"weaverkit verify --spec weaver.spec.toml --package {pkg} --strict",
        "```",
        "",
        "Per-function contracts: [../../weaverkit/docs/implementing-backends.md](../../weaverkit/docs/implementing-backends.md).  ",
        "Common mistakes: [../../weaverkit/docs/PITFALLS.md](../../weaverkit/docs/PITFALLS.md).  ",
        "Worked example to copy: `../example_weaver/src/example_weaver/backends/local.py`.",
        "",
        "## 1. Implement the backend(s)",
        "",
    ]
    local = {b for d in spec.local_data_specs() for b in d.backends}
    for b in spec.backends:
        is_bulk = bulk is not None and b == bulk.backend
        suffix = " (reads the bulk DB — see step 2 first)" if is_bulk else ""
        if _is_api_backend(spec, b, local):
            lines.append(
                f"- [ ] `src/{pkg}/backends/{b}.py` — fill `fingerprint` and, in each "
                "`@handles` method, `request` (ask for a chunk of ids) and `build` (read one "
                "answer); `ApiBackend` owns `fetch` "
                "([#fingerprint](../../weaverkit/docs/implementing-backends.md#fingerprint), "
                "[ApiBackend](../../weaverkit/docs/implementing-backends.md#extend-apibackend-write-handlers-not-fetch))"
            )
            continue
        lines.append(
            f"- [ ] `src/{pkg}/backends/{b}.py` — fill `is_configured`, `fingerprint`, "
            f"and `fetch`{suffix} "
            "([#fingerprint](../../weaverkit/docs/implementing-backends.md#fingerprint), "
            "[#fetch](../../weaverkit/docs/implementing-backends.md#fetch))"
        )
    lines.append("")

    if spec.local_data_specs():
        lines += [
            "## 2. Build the local data",
            "",
            (
                f"- [ ] `src/{pkg}/local_data.py` — implement `build` (turn the fetched inputs "
                "into the database) and, for a crawl input, `fetch`. Downloads, consent, "
                "locking, atomic publish, the metadata and the content id come from "
                "`braidworks.core.localdata`."
            ),
            f"- [ ] build it locally: `braidworks setup {spec.resolved_weaver_id}` (or `make setup`)",
            (
                f"- [ ] add `build_{pkg}_fixture()` in `factory.py` returning a weaver on a "
                "*tiny deterministic* dataset, stamped with `braidworks.core.localdata.stamp`, "
                "so `--strict` can run golden without the full download"
            ),
            "",
        ]

    next_n = 3 if spec.local_data_specs() else 2
    if not spec.golden:
        lines += [
            f"## {next_n}. Add golden examples",
            "",
            (
                "- [ ] add at least one real `[[golden]]` (input -> expected) to "
                "`weaver.spec.toml`; `--strict` requires them"
            ),
            "",
        ]
        next_n += 1

    lines += [
        f"## {next_n}. List the provider's calls",
        "",
        (
            "- [ ] list every call the provider offers in `upstream.toml`, each `used`, "
            "`add`, `skip` (with a reason) or `later`: `weaverkit upstream --source "
            f"{spec.db_name}` writes it from an API definition; `--strict` requires it"
        ),
        "",
    ]
    next_n += 1

    keyless_api = "api" in spec.backends and spec.api_key == "none"
    if keyless_api:
        lines += [
            f"## {next_n}. Keep the api tests offline (the fixture)",
            "",
            (
                f"- [ ] fill `src/{pkg}/fixture.py` `_handler` with canned responses your "
                "`fetch` parses (an `httpx.MockTransport`, no network)."
            ),
            (
                "- [ ] a keyless API is *always configured*, so once your `fetch` works the "
                "generated golden/order tests stop skipping and would hit the live service. "
                f"Point `tests/test_conformance.py`'s `build_weaver` and "
                f"`tests/test_contract.py`'s `make_weaver` at `build_{pkg}_fixture()` so they "
                "run offline (the manifest/fingerprint are identical to the live build)."
            ),
            (
                "- [ ] fill `tests/test_e2e_live.py` with a known-truth example; run it with "
                "`make test-live` (`BRAIDWORKS_RUN_LIVE=1`) after api-touching changes."
            ),
            "",
        ]
        next_n += 1

    lines += [
        f"## {next_n}. List it in the catalogue",
        "",
        (
            "- [ ] add the package to `braidworks-meta/pyproject.toml`: `dependencies` if it "
            "works right after install, `[all]` if it needs a large download or has a "
            "restricted licence; then `make index` writes its entry in the source catalogue, "
            f"so `braidworks sources add {spec.db_name}` finds it (#488)"
        ),
        "",
    ]
    next_n += 1

    lines += [
        f"## {next_n}. Verify (definition of done)",
        "",
        "- [ ] `make test` — conformance + contract + golden all green",
        (
            f"- [ ] `weaverkit verify --spec weaver.spec.toml --package {pkg} --strict` "
            "— no placeholders left, golden runs"
        ),
        (
            "- [ ] confirm entry-point discovery or register a built instance in `BraidRegistry` "
            "for application execution (see README)"
        ),
        (
            f"- [ ] bump the package version before merging; CI creates `{pkg}-v{spec.version}` "
            "automatically after merge to main (do not create tags by hand)"
        ),
        "",
    ]
    return "\n".join(lines)


def _contributing_md_source(spec: WeaverSpec) -> str:
    """Generate CONTRIBUTING.md — how to *extend/maintain* this weaver over time.

    Distinct from IMPLEMENTATION.md (the one-time "finish the stubs" worklist): this
    is the ongoing "how to add a trait / capability / backend" guide, spec-aware so
    it names this weaver's actual capabilities and the spec-driven loop. Authors fill
    the "Expansion notes" section with weaver-specific TODOs.
    """
    pkg = spec.package
    produced = sorted({o for c in spec.capabilities for o in c.produces})
    cap_list = ", ".join(f"`{c.id}`" for c in spec.capabilities)
    lines = [
        f"# Contributing to {pkg}",
        "",
        (
            f"{spec.title}. Source: {spec.source_url} ({spec.license}). "
            f"Kind: `{spec.kind}`. Capabilities: {cap_list}."
        ),
        "",
        "This weaver is **spec-driven**: `weaver.spec.toml` is the source of truth and",
        "`vocab.py` is generated from it — never hand-edit `vocab.py`. The repo-wide loop",
        "and boundaries are in [../../AGENTS.md](../../AGENTS.md); the spec field reference",
        "is in [../../weaverkit/README.md](../../weaverkit/README.md); per-backend contracts",
        "are in [../../weaverkit/docs/implementing-backends.md](../../weaverkit/docs/implementing-backends.md).",
        "",
        "After any change, re-verify:",
        "",
        "```bash",
        f"weaverkit verify --spec weaver.spec.toml --package {pkg} --strict",
        "```",
        "",
        "## Add an output to an existing capability",
        "",
        "1. Add the `type_id` to the relevant `[[capability.group]].outputs` in `weaver.spec.toml`",
        "   (or add a new group).",
        "2. If it's a new *leaf* output, catalog it in `weaverkit.keys.OUTPUT_KEYS`; if it's a",
        "   genuine *join key* others will consume, add it to `SHARED_KEYS` instead.",
        "3. Follow the scratch-generation workflow below; selectively copy the generated vocab.",
        "4. Map it in each backend: an API backend's `@handles` method's `build`, a local",
        "   backend's `fetch` (`record.values[<type_id>] = ...`).",
        "5. Add/adjust a `[[golden]]` example so the new output is verified.",
        "",
        "## Add a capability or a backend",
        "",
        "- **Capability:** add a `[[capability]]` block (consume a registered shared key),",
        "  generate in scratch, review the diff, and handle it: a new `@handles` method in an",
        "  API backend, or a branch on `capability_id` in a local backend's `fetch`.",
        "- **Backend:** add its name to `[weaver].backends`, generate in scratch, and selectively add the",
        "  new `src/" + pkg + "/backends/<name>.py` (`is_configured` / `fingerprint` / `fetch`).",
        "",
        "## Safe regeneration of an implemented package",
        "",
        "Run from this package directory after editing the spec:",
        "",
        "```bash",
        "scratch_dir=$(mktemp -d)",
        'weaverkit new --spec weaver.spec.toml --dest "$scratch_dir/package"',
        'diff -ru --exclude=.git --exclude=__pycache__ --exclude=.pytest_cache . "$scratch_dir/package"',
        "# diff exits 1 when differences exist; review them before the next command.",
        f'cp "$scratch_dir/package/src/{pkg}/vocab.py" src/{pkg}/vocab.py',
        "```",
        "",
        "Copy only the reviewed generated vocab. Merge capability/backend additions",
        "selectively into the existing implementation, factories, tests and metadata;",
        "do not copy placeholder backends over working code. Preserve your configuration",
        "builders, source-specific policies and contributor notes. Inspect `git diff`,",
        "run package tests and strict verification, then remove the scratch directory.",
        "",
        "`weaverkit new --force` overwrites generated paths, including implemented",
        "backends, factories and tests. It does not merge or preserve your edits.",
        "Never run it against an implemented package. The handwritten NCBI reference",
        "is exempt: edit its custom vocab manually instead of copying scaffold vocab.",
        "",
        "## Keep the fixture & golden honest",
        "",
        f"- Golden inputs must resolve in whatever `--strict` runs against (a `build_{pkg}_fixture()`",
        "  or a configured backend). When the source data changes, bump the backend `fingerprint`",
        "  and refresh the fixture/golden.",
        "",
        "## Current outputs",
        "",
        "This weaver currently produces: "
        + (", ".join(f"`{o}`" for o in produced) or "(none yet)")
        + ".",
        "",
        "## Expansion notes",
        "",
        "<!-- Weaver-specific notes: what's intentionally left out, what's easy to add next,",
        "     data quirks, columns not yet mapped, etc. Fill this in as you build. -->",
        "- TODO: record this weaver's specific expansion ideas and known limitations here.",
        "",
    ]
    return "\n".join(lines)


# --- string templates (rendered with {{TOKEN}} replacement) ------------------

_PYPROJECT = """\
[project]
name = "{{DISTRIBUTION}}"
version = {{VERSION_TOML}}
description = {{DESCRIPTION_TOML}}
readme = "README.md"
requires-python = ">=3.12"
dependencies = [{{DEPS}}]

[project.optional-dependencies]
test = ["pytest>=8.2", "pytest-asyncio>=0.24", "weaverkit"]

# Registers this weaver for entry-point discovery (weaverkit view / references,
# arq workers, any registry-from-entry-points loader).
[project.entry-points."braidworks.weavers"]
{{WEAVER_ID}} = "{{DBWEAVER}}.factory:build_{{DBWEAVER}}"
{{SCRIPTS_BLOCK}}
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/{{DBWEAVER}}"]

[tool.uv.sources]
braidworks-core = { workspace = true }
weaverkit = { workspace = true }

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
pythonpath = ["."]
testpaths = ["tests"]
"""

_README = """\
# {{DBWEAVER}}

{{TITLE}} weaver for Braidworks.

- **Source:** {{SOURCE_URL}}
- **License:** {{LICENSE}}
- **Cite:** {{CITATION}}

## Capabilities

{{CAPABILITY_INVENTORY}}

See [`weaver.spec.toml`](weaver.spec.toml) for exact fields and parameter defaults.
Regenerate this table with `weaverkit capability-docs --root .` after spec edits.

The contract lives in [`weaver.spec.toml`](weaver.spec.toml). The package structure
was generated by `weaverkit new`; the only places to implement are marked `# TODO`
in `src/{{DBWEAVER}}/backends/` (an API backend's `@handles` methods, a local backend's
`fetch`, each backend's `fingerprint`, and the `is_configured` flag). Each TODO links to the relevant section of
`weaverkit/docs/implementing-backends.md`, which has the full contract and an example.

Also add real **golden examples** to `weaver.spec.toml` (known input → expected
output); the conformance suite runs them once a backend is configured.

```bash
make verify   # check the weaver still matches its spec
make test     # run conformance + contract + golden tests
```

## Registering this weaver

The CLI discovers an installed weaver through its entry point. Python applications
can register a built instance directly in `BraidRegistry`. `WeaverFactory` registration
is optional construction support; it makes a builder available by ID, not a route.
For applications using that factory:

```python
from braidworks.core import WeaverFactory
import {{DBWEAVER}}

factory = WeaverFactory()
{{DBWEAVER}}.register(factory)        # makes "{{WEAVER_ID}}" buildable
```
"""

_MAKEFILE = """\
.PHONY: help test verify lint fmt
help:
\t@echo "test    - run conformance + golden tests"
\t@echo "verify  - check the weaver conforms to weaver.spec.toml"
\t@echo "lint    - ruff check"
\t@echo "fmt     - ruff format"

test:
\tuv run --extra test python -m pytest -q
{{LIVE_TARGET}}
verify:
\tuv run --extra test weaverkit verify --spec weaver.spec.toml --package {{DBWEAVER}}
{{ENSURE_TARGET}}
lint:
\tuvx ruff==0.16.10 check .

fmt:
\tuvx ruff==0.16.10 format .
"""

_INIT = """\
{{INIT_DOC}}

from {{DBWEAVER}}.factory import build_{{DBWEAVER}}
from {{DBWEAVER}}.provider import {{CLASS}}WeaverProvider, register
from {{DBWEAVER}}.weaver import {{CLASS}}Weaver

__all__ = [
    "build_{{DBWEAVER}}",
    "register",
    "{{CLASS}}Weaver",
    "{{CLASS}}WeaverProvider",
]
"""


# Per-kind body of the backend stub's fetch TODO (spliced in as {{FETCH_HINT}}).
_FETCH_HINT_LOOKUP = """\
        #   - on a hit:   record.found=True, record.values={produced_type_id: value, ...}
        #                 (only keys this capability produces; the mapper filters
        #                  to the requested subset);
        #   - on a miss:  record.found=False (a normal data outcome, not an error);
        #   - on failure: record.error="..." (per-entity; do not raise for data
        #                 problems — failures are values)."""

_FETCH_HINT_RESOLVER = """\
        #   - resolved:   record.status=MatchStatus.RESOLVED, record.values={...};
        #   - fuzzy:      MatchStatus.FUZZY_UNIQUE + record.score (one low-confidence
        #                 guess; the mapper flags requires_review);
        #   - ambiguous:  MatchStatus.AMBIGUOUS + record.candidates=[Candidate(values=...,
        #                 score=...), ...] (no single answer);
        #   - miss:       MatchStatus.NO_MATCH;
        #   - failure:    MatchStatus.ERROR + record.error (per-entity; don't raise)."""

_BACKENDS_INIT = '''\
"""Backends — one per data source. Each normalizes into a {{RECORD_CLASS}}."""
'''


_BACKEND_STUB = '''\
"""The {{BACKEND}} backend for {{DBWEAVER}} — IMPLEMENT ME.

This is the novel part the scaffold cannot write for you: the lookup against the
{{BACKEND}} source, normalized into ``{{RECORD_CLASS}}``s. ``LocalBackend``
(braidworks-core) owns ``fetch`` and runs your ``@handles`` methods off the event loop.
Implement the ``# TODO`` spots below; each links to the guide.

Guide: weaverkit/docs/implementing-backends.md
Worked example (copy this shape): weavers/example_weaver/src/example_weaver/backends/local.py
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from braidworks.core import Batch, LocalBackend, handles
{{RECORD_IMPORT}}


class {{BACKEND_CLASS}}(LocalBackend):
    """{{BACKEND}} backend. Not configured until you wire its data source."""

    name = "{{BACKEND}}"
    kind = "{{KIND}}"
    source = "{{WEAVER_ID}}"
    # TODO(fingerprint): the name of this data in its fingerprint. With data that
    # ``braidworks setup`` builds, the fingerprint is its content id; data shipped in
    # the package sets ``bundled_release`` (a release tag) instead.
    # See: weaverkit/docs/implementing-backends.md#fingerprint
    fingerprint_key = "{{DBWEAVER}}-{{BACKEND}}"

    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__(Path(db_path) if db_path else None)

    def data_is_valid(self, path: Path | None) -> bool:
        # TODO(configured): True once the data is present and readable at ``path``.
        # While False, the dispatch raises BackendUnavailable and golden tests skip.
        # See: weaverkit/docs/implementing-backends.md#is_configured
        return False
{{HANDLERS}}
'''

_LOCAL_DATA = '''\
"""{{DBWEAVER}}'s local data, declared for Braidworks' one local-data path.

Generated from ``[[local_data]]`` in ``weaver.spec.toml``. ``braidworks setup {{WEAVER_ID}}``
(or ``bw.setup("{{WEAVER_ID}}")``) downloads the inputs, consents, locks, builds,
stamps and publishes; you implement only the domain step below{{FETCH_NOTE}}.

Guide: weaverkit/docs/implementing-backends.md#local-data
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from braidworks.core.localdata import BuildInfo, LocalDataset, is_current

DATASETS: tuple[LocalDataset, ...] = tuple(
    LocalDataset.from_json(data)
    for data in {{DATASETS_JSON}}
)


def db_is_valid(path: Path) -> bool:
    """Whether ``path`` was built by ``braidworks setup`` (it carries its ids)."""
    return is_current(path)


class {{CLASS}}LocalData:
    """The ``braidworks.local_data`` provider for {{DBWEAVER}}."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return DATASETS
{{FETCH_STUB}}
    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: Any,
    ) -> BuildInfo:
        # TODO(build): turn the fetched inputs (``inputs[name]`` is a local file) into
        # the database at ``out`` and return BuildInfo(release=<the upstream release>).
        # Core stamps it, publishes it atomically and computes its content id.
        # See: weaverkit/docs/implementing-backends.md#local-data
        raise NotImplementedError("TODO: implement build for {{DBWEAVER}}")


def local_data() -> {{CLASS}}LocalData:
    """Entry point (``braidworks.local_data``)."""
    return {{CLASS}}LocalData()
'''

_LOCAL_DATA_FETCH_STUB = """
    def fetch(
        self, dataset: LocalDataset, data_input: Any, params: dict[str, Any], dest: Path, report: Any
    ) -> None:
        # TODO(fetch): query the source's API for crawl input ``data_input.name`` and
        # write what it returns to ``dest`` as one canonical file, e.g.
        #   from braidworks.core.localdata import canonical_json
        #   dest.write_bytes(canonical_json(records))
        # Core hashes and keeps it next to the data.
        raise NotImplementedError("TODO: implement the crawl for {{DBWEAVER}}")
"""

_BACKEND_STUB_LOCAL_DATA = '''\
"""The {{BACKEND}} backend for {{DBWEAVER}}: reads the local data ``braidworks setup`` built.

``LocalBackend`` (braidworks-core) owns ``fetch``, readiness, the fingerprint (the
content id ``braidworks setup`` records) and the read-only session. You write one
``@handles`` method per capability: a plain (sync) method that reads one batch from the
session it is given. Implement the ``# TODO`` spots below.

Guide: weaverkit/docs/implementing-backends.md#local-data
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from braidworks.core import Batch, LocalBackend, handles
{{RECORD_IMPORT}}
from {{DBWEAVER}}.local_data import DATASETS, db_is_valid

DATASET = DATASETS[0]


def project(rows: list[Any], groups: frozenset[str]) -> dict[str, Any]:
    """Turn this source's rows into Braidworks fields; shared by every backend that
    reads the same rows."""
    # TODO(fetch): map the rows to the output types of the requested groups.
    raise NotImplementedError("TODO: implement the projection for {{DBWEAVER}}")


class {{BACKEND_CLASS}}(LocalBackend):
    """{{BACKEND}} backend over the local data built by ``braidworks setup {{WEAVER_ID}}``."""

    name = "{{BACKEND}}"
    kind = "{{KIND}}"
    source = "{{WEAVER_ID}}"
    fingerprint_key = DATASET.name

    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__(Path(db_path) if db_path else DATASET.default_path())

    def data_is_valid(self, path: Path | None) -> bool:
        return path is not None and db_is_valid(path)
{{HANDLERS}}
'''

_BACKEND_STUB_BULK = '''\
"""The {{BACKEND}} backend for {{DBWEAVER}}: reads the local data ``braidworks setup`` built.

``LocalBackend`` (braidworks-core) owns ``fetch``, readiness, the fingerprint (the
content id ``braidworks setup`` records) and the read-only session. You write one
``@handles`` method per capability: a plain (sync) method that reads one batch from the
session it is given. Implement the ``# TODO`` spots below.

Guide: weaverkit/docs/implementing-backends.md#local-data
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from braidworks.core import Batch, LocalBackend, handles
{{RECORD_IMPORT}}
from {{DBWEAVER}}.local_data import DATASETS, db_is_valid

DATASET = DATASETS[0]


def project(rows: list[Any], groups: frozenset[str]) -> dict[str, Any]:
    """Turn this source's rows into Braidworks fields; shared by every backend that
    reads the same rows."""
    # TODO(fetch): map the rows to the output types of the requested groups.
    raise NotImplementedError("TODO: implement the projection for {{DBWEAVER}}")


class {{BACKEND_CLASS}}(LocalBackend):
    """{{BACKEND}} backend over the local data built by ``braidworks setup {{WEAVER_ID}}``."""

    name = "{{BACKEND}}"
    kind = "{{KIND}}"
    source = "{{WEAVER_ID}}"
    fingerprint_key = DATASET.name

    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__(Path(db_path) if db_path else DATASET.default_path())

    def data_is_valid(self, path: Path | None) -> bool:
        return path is not None and db_is_valid(path)
{{HANDLERS}}
'''

_BACKEND_STUB_API = """\
\"\"\"The {{BACKEND}} backend for {{DBWEAVER}} — calls a remote API. IMPLEMENT ME.

This backend talks to a remote API that {{API_KEY_PHRASE}}. The key is read from
the ``{{API_KEY_ENV}}`` environment variable (or passed to ``__init__``). ApiBackend
(braidworks-core) owns fetch, the HTTP client, batching, limits and retries; you write
one ``@handles`` method per capability: how to ask for a chunk of ids and read the
answer. Implement the ``# TODO`` spots below.

Guide: weaverkit/docs/implementing-backends.md
\"\"\"

from __future__ import annotations

import os
from typing import Any

import httpx

from braidworks.core import ApiBackend, Batch, RequestPolicy, handles
{{RECORD_IMPORT}}
from {{DBWEAVER}}.vocab import CHUNK_SIZES, REQUEST_POLICIES

# Environment variable holding the API key for the {{BACKEND}} backend.
API_KEY_ENV = "{{API_KEY_ENV}}"
# Base URL of the {{BACKEND}} service.
BASE_URL = {{SOURCE_URL_PY}}


class {{BACKEND_CLASS}}(ApiBackend):
    \"\"\"{{BACKEND}} backend — calls the remote API ({{API_KEY_PHRASE}}).\"\"\"

    name = "{{BACKEND}}"
    kind = "{{KIND}}"
    source = "{{WEAVER_ID}}"
    default_base_url = BASE_URL
    # Rate, requests at once, ids per request and retries: from [backend.{{BACKEND}}]
    # in the spec (declare it; verify warns while it is missing).
    request_policy = REQUEST_POLICIES.get("{{BACKEND}}") or RequestPolicy()
    chunk_sizes = CHUNK_SIZES  # a capability's own ids per request, from the spec

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(base_url=base_url, client=client)
        # Key precedence: explicit arg > environment. Keep this cheap and
        # side-effect-free — it may be called just to decide routing.
        self._api_key = api_key or os.environ.get(API_KEY_ENV)

    def is_configured(self) -> bool:
        # {{API_KEY_CONFIGURED_COMMENT}}
        # See: weaverkit/docs/implementing-backends.md#is_configured
        return {{API_KEY_CONFIGURED_EXPR}}

    def has_key(self) -> bool:
        return self._api_key is not None

    def fingerprint(self) -> str:
        # TODO(fingerprint): return a STABLE, version-specific string for this API's
        # data/contract. A live API with no version surface: name the contract, not
        # "live"-of-now, e.g. "{{DBWEAVER}}-{{BACKEND}}-v1". NEVER "" or "unknown".
        # Spec's declared source of truth for the version: {{FINGERPRINT_COMMENT}}.
        # See: weaverkit/docs/implementing-backends.md#fingerprint
        return "{{DBWEAVER}}-{{BACKEND}}-TODO"
{{HANDLERS}}"""

_BACKEND_STUB_API_KEYLESS = """\
\"\"\"The {{BACKEND}} backend for {{DBWEAVER}} — a keyless remote HTTP API. IMPLEMENT ME.

The API needs no key (api_key = "none"), so the backend is usable as-is. The HTTP
client is **injectable** (``client=``) so tests drive it with an ``httpx.MockTransport``
offline — see ``fixture.py`` / ``build_{{DBWEAVER}}_fixture``. ApiBackend
(braidworks-core) owns fetch, the HTTP client, batching, limits and retries; you write
one ``@handles`` method per capability: how to ask for a chunk of ids and read the
answer. Implement the ``# TODO`` spots below.

> A keyless API is *always configured*, so once you flip ``_configured`` to True the
> generated golden/order tests stop skipping and would hit the live network. Point
> them at ``build_{{DBWEAVER}}_fixture()`` (see IMPLEMENTATION.md) to keep them offline.

Guide: weaverkit/docs/implementing-backends.md
\"\"\"

from __future__ import annotations

from typing import Any

import httpx

from braidworks.core import ApiBackend, Batch, RequestPolicy, handles
{{RECORD_IMPORT}}
from {{DBWEAVER}}.vocab import CHUNK_SIZES, REQUEST_POLICIES

# Base URL of the {{BACKEND}} service.
BASE_URL = {{SOURCE_URL_PY}}


class {{BACKEND_CLASS}}(ApiBackend):
    \"\"\"{{BACKEND}} backend — calls a keyless remote HTTP API.\"\"\"

    name = "{{BACKEND}}"
    kind = "{{KIND}}"
    source = "{{WEAVER_ID}}"
    default_base_url = BASE_URL
    # Rate, requests at once, ids per request and retries: from [backend.{{BACKEND}}]
    # in the spec (declare it; verify warns while it is missing).
    request_policy = REQUEST_POLICIES.get("{{BACKEND}}") or RequestPolicy()
    chunk_sizes = CHUNK_SIZES  # a capability's own ids per request, from the spec

    def __init__(
        self, *, base_url: str | None = None, client: httpx.AsyncClient | None = None
    ) -> None:
        super().__init__(base_url=base_url, client=client)
        # TODO(configured): a keyless API is usable as-is — return True for the real
        # backend. Left False so a fresh scaffold's golden/order tests SKIP until you
        # implement the handlers; an injected client (the fixture) already counts.
        self._configured = False

    def is_configured(self) -> bool:
        return self._configured or self._client is not None

    def fingerprint(self) -> str:
        # TODO(fingerprint): a STABLE id for this API's contract/version, e.g.
        # "{{DBWEAVER}}-{{BACKEND}}-v1". NEVER "" or "unknown" (conformance rejects it).
        # Spec's declared source of truth for the version: {{FINGERPRINT_COMMENT}}.
        # See: weaverkit/docs/implementing-backends.md#fingerprint
        return "{{DBWEAVER}}-{{BACKEND}}-TODO"
{{HANDLERS}}"""

_API_HANDLER = """
    @handles("{{CAPABILITY}}")
    async def {{CAPABILITY}}(self, batch: Batch) -> list[{{RECORD_CLASS}}]:
        # self.lookup sends the distinct ids in chunks together, within the source's
        # limit and with retries; a 400/404 is a miss, a failed chunk an error for its
        # own ids only. batch.records gives one record per query, in input order.

        async def request(ids: list[str]) -> dict[str, Any]:
            # TODO(fetch): ask the API for these ids in ONE request; return
            # {id: payload} for the ids it found, e.g.
            #   resp = await self.http.get("/items", params={"ids": ",".join(ids)})
            #   resp.raise_for_status()
            #   body = resp.json()
            #   if not isinstance(body, dict):  # braidworks.core.InvalidResponse
            #       raise InvalidResponse("items response must be an object")
            #   return {item["id"]: item for item in body["items"]}
            # See: weaverkit/docs/implementing-backends.md#fetch
            raise NotImplementedError("TODO: implement {{CAPABILITY}} for {{DBWEAVER}}")

        def build(query: dict[str, Any], payload: Any) -> {{RECORD_CLASS}}:
            # TODO(fetch): map one found payload to this capability's outputs:
{{FETCH_HINT}}
            raise NotImplementedError("TODO: map {{CAPABILITY}} payloads for {{DBWEAVER}}")

        ids = batch.keys("{{INPUT}}")
        found = await self.lookup(ids, request)
        return batch.records(ids, found, build)
"""


_LOCAL_HANDLER = """
    @handles("{{CAPABILITY}}")
    def {{CAPABILITY}}(self, batch: Batch, con: sqlite3.Connection) -> list[{{RECORD_CLASS}}]:
        # One lookup per distinct input, in order; ``lookup`` returns the input's output
        # values, or None for a miss. Raise braidworks.core.InvalidResponse for bad data:
        # an error for that input only.

        def lookup(key: Any) -> dict[str, Any] | None:
            # TODO(fetch): select this input's rows from the session, e.g.
            #   rows = con.execute("SELECT ... WHERE id = ?", (key,)).fetchall()
{{FETCH_HINT}}
            # See: weaverkit/docs/implementing-backends.md#fetch
            raise NotImplementedError("TODO: implement {{CAPABILITY}} for {{DBWEAVER}}")

        return self.each(batch, "{{INPUT}}", lookup)
"""


def _local_handlers(spec: WeaverSpec, backend: str, tokens: dict[str, str]) -> str:
    """One ``@handles`` method per capability this local backend answers."""
    out = []
    for cap in spec.capabilities:
        if cap.backends and backend not in cap.backends:
            continue
        out.append(
            _render(
                _LOCAL_HANDLER,
                {
                    **tokens,
                    "CAPABILITY": cap.id.replace(".", "_"),
                    "INPUT": min(cap.consumes),
                    "FETCH_HINT": tokens["FETCH_HINT"].replace("        #", "            #"),
                },
                artifact="_LOCAL_HANDLER",
            )
        )
    return "".join(out)


def _api_handlers(spec: WeaverSpec, backend: str, tokens: dict[str, str]) -> str:
    """One ``@handles`` method per capability this backend answers."""
    out = []
    for cap in spec.capabilities:
        if cap.backends and backend not in cap.backends:
            continue
        out.append(
            _render(
                _API_HANDLER,
                {
                    **tokens,
                    "CAPABILITY": cap.id,
                    "INPUT": min(cap.consumes),
                    "FETCH_HINT": tokens["FETCH_HINT"].replace("        #", "            #"),
                },
                artifact="_API_HANDLER",
            )
        )
    return "".join(out)


_FIXTURE_API = '''\
"""A tiny, deterministic stand-in for the api backend — for offline tests.

A keyless API backend is *always configured*, so golden/order tests would hit the
live service. This module serves canned responses via ``httpx.MockTransport`` so
``build_{{DBWEAVER}}_fixture()`` (in factory.py) yields a weaver you can run offline
and reproducibly (the substrate for ``weaverkit verify --strict`` golden).

Fill ``_handler`` with the real request → canned-response shapes your fetch expects.
"""

from __future__ import annotations

import json

import httpx


def _handler(request: httpx.Request) -> httpx.Response:
    # TODO: match request.url.path and return canned JSON your fetch parses, e.g.
    #   if request.url.path.endswith("/lookup/ABC"):
    #       return httpx.Response(200, content=json.dumps({"...": "..."}))
    return httpx.Response(404, content=json.dumps({"detail": "not found"}))


def mock_client() -> httpx.AsyncClient:
    """An ``httpx.AsyncClient`` serving the canned responses (no network)."""
    return httpx.AsyncClient(
        base_url="https://{{DB}}.test", transport=httpx.MockTransport(_handler)
    )
'''

_TEST_E2E_API = '''\
"""Live end-to-end test for {{DBWEAVER}} against the real {{FIRST_BACKEND}} API.

Opt-in: set ``BRAIDWORKS_RUN_LIVE=1`` to enable (makes real network calls). Run it
after changes that touch the api backend's request/parse code, to confirm the live
schema still matches what the offline tests assume. Replace the TODO input/asserts
with a known-truth example from the real source.
"""

from __future__ import annotations

import os

import pytest

from braidworks.core import Strand, StrandSet, WeaveStatus

from {{DBWEAVER}} import build_{{DBWEAVER}}

RUN_LIVE = os.environ.get("BRAIDWORKS_RUN_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
pytestmark = pytest.mark.skipif(
    not RUN_LIVE, reason="live E2E disabled; set BRAIDWORKS_RUN_LIVE=1 (real network calls)"
)


async def test_live_known_example():
    weaver = build_{{DBWEAVER}}()
    # TODO: a real consumed input that resolves against the live API.
    ss = StrandSet.from_strands("e1", [Strand({{CONSUMED_REPR}}, "TODO-real-input")])
    result = (
        await weaver.execute_batch(
            {{FIRST_CAP_REPR}},
            [ss],
            requested_outputs=frozenset({{{MINIMAL_OUTPUT_REPR}}}),
            backend={{FIRST_BACKEND_REPR}},
        )
    )[0]
    # TODO: assert known-truth outputs (or NO_MATCH for a deliberately-absent input).
    assert result.status in (WeaveStatus.OK, WeaveStatus.NO_MATCH)
'''


_WEAVER = '''\
{{WEAVER_DOC}}

from __future__ import annotations

from dataclasses import replace

from braidworks.core import BackendBase, BackendDispatchWeaver, WeaverManifest, {{MAPPER}}

from {{DBWEAVER}} import vocab


class {{CLASS}}Weaver(BackendDispatchWeaver):
    """Resolves inputs via the wired-in backends. The manifest declares only those."""

    MAPPER = staticmethod({{MAPPER}})

    def __init__(self, backends: dict[str, BackendBase]) -> None:
        super().__init__(backends)  # raises if empty
        self.MANIFEST: WeaverManifest = vocab.build_manifest(
            backends=tuple(sorted(backends))
        )
        self.MANIFEST = replace(
            self.MANIFEST,
            capabilities=tuple(cap for cap in self.MANIFEST.capabilities if cap.backends),
        )

    def declared_manifest(self) -> WeaverManifest:
        """Full source declaration, independent of enabled backends."""
        return vocab.build_manifest(backends={{ALL_BACKENDS}})

'''

_FACTORY = '''\
"""Builders for {{DBWEAVER}} — how the weaver is assembled from its backends.

Two-builder convention (see weaverkit/docs/decisions.md C/D):

- ``build_{{DBWEAVER}}()`` — the ZERO-CONFIG *introspection* builder that
  ``weaverkit verify`` calls. It wires every declared backend present (possibly
  unconfigured), so the manifest is complete and fingerprint/golden checks can run.
  It never raises for missing data.
- a CONFIGURED builder (you write it, usually domain-named) — takes real config
  (db paths, API keys, injected clients) and may raise if nothing is usable. See
  ``ncbi_weaver``'s ``build_ncbi_weaver`` for a worked example; a commented
  skeleton is at the bottom of this file.
"""

from __future__ import annotations

from typing import Any

from braidworks.core import BaseWeaver
from braidworks.core.lifecycle import reject_unknown_options

{{BACKEND_IMPORTS}}
from {{DBWEAVER}}.weaver import {{CLASS}}Weaver


def build_{{DBWEAVER}}(**_config: Any) -> BaseWeaver:
    """Zero-config introspection builder (``weaverkit verify``'s entry point).

    Wires every declared backend present-but-possibly-unconfigured. For real use,
    add a configured builder (see the module docstring / the commented skeletons).
    """
    reject_unknown_options(_config)
    backends = {
{{BACKEND_WIRING}}
    }
    return {{CLASS}}Weaver(backends)

{{FIXTURE_BUILDER}}
# --- Optional builders (uncomment + fill in for real use) -----------------------
#
# A CONFIGURED builder — takes real config and raises if nothing is usable:
#
# from braidworks.core import BackendConfigurationError
#
# def build_{{DBWEAVER}}_configured(**config: Any) -> BaseWeaver:
#     backends = {}
#     # ... wire backends from real config (paths / keys / clients) ...
#     if not backends:
#         raise BackendConfigurationError("configure at least one backend")
#     return {{CLASS}}Weaver(backends)
{{FIXTURE_SKELETON}}'''

_PROVIDER = '''\
"""{{CLASS}}WeaverProvider — the Layer 1 conformance wrapper, plus registration.

``register(factory)`` makes this provider available to an application using
``WeaverFactory``. Routing uses built weavers registered in ``BraidRegistry``;
CLI entry-point discovery does not require this optional factory registration.
"""

from __future__ import annotations

from typing import Any, Mapping

from braidworks.core import BaseWeaver, WeaverFactory

from {{DBWEAVER}} import vocab
from {{DBWEAVER}}.factory import build_{{DBWEAVER}}


class {{CLASS}}WeaverProvider:
    """WeaverProvider (Layer 1); delegates to build_{{DBWEAVER}}."""

    weaver_id = vocab.WEAVER_ID

    def build(self, config: Mapping[str, Any]) -> BaseWeaver:
        return build_{{DBWEAVER}}(**dict(config))


def register(factory: WeaverFactory) -> None:
    """Register this weaver's provider so the braider can build "{{WEAVER_ID}}"."""
    factory.register({{CLASS}}WeaverProvider())
'''

_TEST_CONFORMANCE = '''\
"""Conformance tests for {{DBWEAVER}} — the weaver must match its spec.

This wires up weaverkit's WeaverConformanceTests, which checks the manifest,
reachability, and fingerprints, and runs the spec's golden examples (skipping when
the backend is not configured). Do not weaken these — they are the contract.
"""

from __future__ import annotations

from pathlib import Path

from weaverkit import WeaverConformanceTests

from {{DBWEAVER}} import factory

SPEC = str(Path(__file__).resolve().parent.parent / "weaver.spec.toml")


class TestConformance(WeaverConformanceTests):
    spec_path = SPEC
    golden_backend = "{{FIRST_BACKEND}}"

    def build_weaver(self):
        # Prefer the offline fixture builder so golden examples run in CI; fall
        # back to the zero-config introspection builder when no fixture exists.
        builder = getattr(factory, "build_{{DBWEAVER}}_fixture", None) or factory.build_{{DBWEAVER}}
        return builder()
'''


def _render(template: str, tokens: dict[str, str], *, artifact: str = "template") -> str:
    """Bind original placeholders once; inserted text is never interpreted."""

    def bind(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in tokens:
            raise ScaffoldError(f"{artifact}: missing binding {key}")
        return tokens[key]

    return re.sub(r"\{\{([A-Z][A-Z0-9_]*)\}\}", bind, template)


def _ruff_format(paths: list[Path]) -> None:
    """Best-effort ``ruff format`` of generated files; silently skip if absent.

    The generator emits readable-but-not-perfectly-wrapped code; letting ruff do
    the final wrapping/quoting means a fresh scaffold is already format-clean,
    without the templates having to predict ruff's line breaks.
    """
    argvs = [[sys.executable, "-m", "ruff", "format", "-q"]]
    ruff = shutil.which("ruff")
    if ruff:
        argvs.append([ruff, "format", "-q"])
    for argv in argvs:
        try:
            subprocess.run(
                [*argv, *(str(p) for p in paths)],
                check=True,
                capture_output=True,
            )
            return
        except (OSError, subprocess.CalledProcessError):
            continue


def generate_files(spec: WeaverSpec, *, spec_toml: str) -> dict[Path, str]:
    """Return deterministic relative artifacts without filesystem access."""
    problems = validate_spec(spec)
    if problems:
        raise ScaffoldError("Invalid scaffold spec:\n" + "\n".join(problems))
    dest = Path()
    pkg = spec.package
    cls = _camel(spec.db_name)
    first_backend = spec.backends[0]

    tokens = {
        "DBWEAVER": pkg,
        "DISTRIBUTION": spec.distribution,
        "CAPABILITY_INVENTORY": START + "\n" + render_capabilities(spec) + "\n" + END,
        "CLASS": cls,
        "WEAVER_ID": spec.resolved_weaver_id,
        "TITLE": spec.title,
        "WEAVER_DOC": repr(
            f"{cls}Weaver — the concrete Braidworks weaver for {spec.title}.\n\n"
            "The routing/batching/mapping runtime is shared: this subclasses core's\n"
            "BackendDispatchWeaver and declares its MANIFEST and shared mapper."
        ),
        "INIT_DOC": repr(f"{pkg} — {spec.title} weaver for Braidworks."),
        "VERSION_TOML": json.dumps(spec.version, ensure_ascii=False),
        "DESCRIPTION_TOML": json.dumps(spec.title + " — a Braidworks weaver.", ensure_ascii=False),
        "SOURCE_URL_PY": repr(spec.source_url),
        "FINGERPRINT_COMMENT": spec.fingerprint_source.replace("\n", "\n        # ").replace(
            "\r", ""
        ),
        "VERSION": spec.version,
        "LICENSE": spec.license,
        "CITATION": spec.citation or "(none — see source)",
        "SOURCE_URL": spec.source_url,
        "FINGERPRINT_SOURCE": spec.fingerprint_source,
        "FIRST_BACKEND": first_backend,
        "ALL_BACKENDS": repr(tuple(spec.backends)),
        "DB": spec.db_name,
    }

    # The records/mapper/dispatch/backend-ABC runtime is shared from braidworks-core;
    # only the per-kind names + imports are stamped into the thin generated glue.
    is_resolver = spec.kind == "resolver"
    fetch_hint = _FETCH_HINT_RESOLVER if is_resolver else _FETCH_HINT_LOOKUP
    tokens["MAPPER"] = "map_resolver" if is_resolver else "map_lookup"
    tokens["RECORD_CLASS"] = "ResolverRecord" if is_resolver else "LookupRecord"
    tokens["KIND"] = "resolver" if is_resolver else "lookup"
    tokens["RECORD_IMPORT"] = (
        "from braidworks.core import Candidate, MatchStatus, ResolverRecord"
        if is_resolver
        else "from braidworks.core import LookupRecord"
    )

    # Dependencies: always braidworks-core; an api backend's fetch will make HTTP
    # calls, so declare httpx up front (the workspace already uses it) rather than
    # making every api-weaver author add it by hand.
    has_api = "api" in spec.backends
    # New scaffolds target the runtime verified with this toolkit release.
    deps = ['"braidworks-core>=0.60.0"']
    if has_api:
        deps.append('"httpx>=0.27"')
    tokens["DEPS"] = ", ".join(deps)

    # A keyless HTTP API backend (named "api", api_key="none") is always configured,
    # so it gets an http-aware injectable stub + an offline fixture so tests don't hit
    # the live service. Keyed APIs (optional/required) skip in CI when unconfigured.
    bulk_is_api = spec.bulk is not None and spec.bulk.backend == "api"
    keyless_api = has_api and not _backend_needs_key(spec, "api") and not bulk_is_api

    # Bulk-source tokens: a local DB built from a download (setup.py + ensure CLI).
    local_data = spec.local_data_specs()
    local_backends = {b for d in local_data for b in d.backends}
    if local_data:
        import pprint

        weaver_id = spec.resolved_weaver_id
        tokens["SCRIPTS_BLOCK"] = (
            '\n[project.entry-points."braidworks.local_data"]\n'
            f'{weaver_id} = "{pkg}.local_data:local_data"\n'
        )
        tokens["ENSURE_TARGET"] = f"\nsetup:\n\tuv run braidworks setup {weaver_id}\n"
        tokens["DATASETS_JSON"] = pprint.pformat(
            [d.to_json() for d in spec.local_datasets()], width=88, sort_dicts=False
        )
        crawl = any(i.kind == "crawl" for d in local_data for i in d.inputs)
        tokens["FETCH_STUB"] = _LOCAL_DATA_FETCH_STUB.replace("{{DBWEAVER}}", pkg) if crawl else ""
        tokens["FETCH_NOTE"] = " (and the crawl, in ``fetch``)" if crawl else ""
    else:
        tokens["SCRIPTS_BLOCK"] = ""
        tokens["ENSURE_TARGET"] = ""

    # Live-E2E Makefile target — only when there's an api backend to test live.
    tokens["LIVE_TARGET"] = (
        "\ntest-live:  ## Live E2E; local data goes to .live-data/, never your real data\n"
        '\tBRAIDWORKS_DATA_DIR="$${BRAIDWORKS_DATA_DIR:-$(abspath ../../.live-data)}" '
        "BRAIDWORKS_RUN_LIVE=1 uv run --extra test python -m pytest tests/test_e2e_live.py -v\n"
        if has_api
        else ""
    )
    # Tokens for the generated live-E2E stub (first capability's shapes).
    _e2e_cap = spec.capabilities[0]
    tokens["CONSUMED_REPR"] = repr(min(_e2e_cap.consumes))
    tokens["FIRST_CAP_REPR"] = repr(_e2e_cap.id)
    tokens["MINIMAL_OUTPUT_REPR"] = repr(min(_e2e_cap.produces))
    tokens["FIRST_BACKEND_REPR"] = repr(first_backend)

    backend_imports = "\n".join(
        f"from {pkg}.backends.{b} import {cls}{_camel(b)}Backend" for b in spec.backends
    )
    backend_wiring = "\n".join(f'        "{b}": {cls}{_camel(b)}Backend(),' for b in spec.backends)
    # For a keyless api weaver, emit a real (uncommented) fixture builder wired to the
    # MockTransport client from fixture.py — the offline substrate for --strict golden.
    # Otherwise leave a commented skeleton so the author can add one (e.g. a bulk DB).
    if keyless_api:
        fixture_builder = (
            f"def build_{pkg}_fixture() -> BaseWeaver:\n"
            f'    """Fixture-backed weaver for ``verify --strict`` — canned API, no network.\n\n'
            f"    The keyless api backend is always configured, so without this golden would\n"
            f"    hit the live service. Wires the api backend to an ``httpx.MockTransport``\n"
            f"    (see ``fixture.py`` — fill in its canned responses).\n"
            f'    """\n'
            f"    from {pkg}.fixture import mock_client\n\n"
            f'    return {cls}Weaver({{"api": {cls}ApiBackend(client=mock_client())}})\n'
        )
        fixture_skeleton = ""
    else:
        fixture_builder = ""
        fixture_skeleton = (
            "#\n"
            "# A FIXTURE builder — only if no backend reads bundled/committed data; lets\n"
            "# `weaverkit verify --strict` run golden against a tiny deterministic dataset\n"
            f"# (see decisions.md E and ncbi_weaver's build_{pkg}_fixture):\n"
            "#\n"
            f"# def build_{pkg}_fixture() -> BaseWeaver:\n"
            "#     ...  # return a weaver wired against a small synthesized/committed dataset\n"
        )
    factory_tokens = {
        **tokens,
        "BACKEND_IMPORTS": backend_imports,
        "BACKEND_WIRING": backend_wiring,
        "FIXTURE_BUILDER": fixture_builder,
        "FIXTURE_SKELETON": fixture_skeleton,
    }

    src = dest / "src" / pkg
    files: dict[Path, str] = {
        dest / "pyproject.toml": _render(_PYPROJECT, tokens, artifact="_PYPROJECT"),
        dest / "README.md": _render(_README, tokens, artifact="_README"),
        dest / "IMPLEMENTATION.md": _implementation_md_source(spec),
        dest / "CONTRIBUTING.md": _contributing_md_source(spec),
        dest / "Makefile": _render(_MAKEFILE, tokens, artifact="_MAKEFILE"),
        dest / "weaver.spec.toml": spec_toml,
        src / "__init__.py": _render(_INIT, tokens, artifact="_INIT"),
        src / "vocab.py": _vocab_source(spec),
        src / "weaver.py": _render(_WEAVER, tokens, artifact="_WEAVER"),
        src / "factory.py": _render(_FACTORY, factory_tokens, artifact="_FACTORY"),
        src / "provider.py": _render(_PROVIDER, tokens, artifact="_PROVIDER"),
        src / "backends" / "__init__.py": _render(
            _BACKENDS_INIT, tokens, artifact="_BACKENDS_INIT"
        ),
        dest / "tests" / "test_conformance.py": _render(
            _TEST_CONFORMANCE, tokens, artifact="_TEST_CONFORMANCE"
        ),
        dest / "tests" / "test_contract.py": _contract_test_source(spec),
    }

    # api weavers get a gated live-E2E stub; keyless api weavers also get an offline
    # MockTransport fixture (build_<pkg>_fixture wires it in factory.py).
    if has_api:
        files[dest / "tests" / "test_e2e_live.py"] = _render(
            _TEST_E2E_API, tokens, artifact="_TEST_E2E_API"
        )
    if keyless_api:
        files[src / "fixture.py"] = _render(_FIXTURE_API, tokens, artifact="_FIXTURE_API")

    if local_data:
        files[src / "local_data.py"] = _render(_LOCAL_DATA, tokens, artifact="_LOCAL_DATA")

    api_key_env = f"{spec.db_name.upper()}_API_KEY"
    for b in spec.backends:
        bt = {
            **tokens,
            "BACKEND": b,
            "BACKEND_CLASS": f"{cls}{_camel(b)}Backend",
            "FETCH_HINT": fetch_hint,
        }
        if b in local_backends and spec.kind == "lookup":
            stub = _BACKEND_STUB_LOCAL_DATA
            bt["HANDLERS"] = _local_handlers(spec, b, bt)
        elif b in local_backends:
            stub = _BACKEND_STUB_BULK
            bt["HANDLERS"] = _local_handlers(spec, b, bt)
        elif _backend_needs_key(spec, b):
            stub = _BACKEND_STUB_API
            bt.update(_api_key_tokens(spec.api_key, api_key_env))
            bt["HANDLERS"] = _api_handlers(spec, b, bt)
        elif b == "api":
            # Keyless HTTP API ("api" backend, api_key="none"): an http-aware,
            # injectable stub (so the offline fixture can drive it).
            stub = _BACKEND_STUB_API_KEYLESS
            bt["HANDLERS"] = _api_handlers(spec, b, bt)
        else:
            stub = _BACKEND_STUB
            bt["HANDLERS"] = _local_handlers(spec, b, bt)
        files[src / "backends" / f"{b}.py"] = _render(
            stub, bt, artifact=f"src/{pkg}/backends/{b}.py"
        )

    return {
        path: content
        if path == Path("weaver.spec.toml") or content.endswith("\n")
        else content + "\n"
        for path, content in files.items()
    }


def validate_files(files: dict[Path, str]) -> None:
    """Validate the complete artifact map without importing generated code."""
    paths: set[Path] = set()
    for raw, content in files.items():
        path = Path(raw)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ScaffoldError(f"Unsafe artifact path: {raw}")
        if path in paths:
            raise ScaffoldError(f"Duplicate artifact path: {raw}")
        paths.add(path)
        try:
            if path.suffix == ".py":
                compile(content, str(path), "exec")
            elif path.suffix == ".toml":
                tomllib.loads(content)
        except (SyntaxError, ValueError) as exc:
            raise ScaffoldError(f"Invalid artifact {path}: {exc}") from exc
    for path in paths:
        if any(parent in paths for parent in path.parents):
            raise ScaffoldError(f"Artifact parent is also a file: {path}")


def _preflight(files: dict[Path, str], dest: Path, *, force: bool) -> None:
    for target in [dest, *(dest / path for path in files)]:
        for component in reversed((target, *target.parents)):
            if component.is_symlink():
                raise ScaffoldError(f"Refusing symlink: {component}")
            if component.exists():
                is_file_target = target != dest and component == target
                if is_file_target:
                    if not component.is_file():
                        raise ScaffoldError(f"Artifact target is not a regular file: {component}")
                elif not component.is_dir():
                    raise ScaffoldError(f"Destination parent is not a directory: {component}")
    if dest.exists() and any(dest.iterdir()) and not force:
        raise ScaffoldError(f"{dest} already exists and is not empty (use force=True)")


def write_files(
    files: dict[Path, str], dest: Path | str, *, force: bool = False, format_output: bool = True
) -> list[Path]:
    """Validate/preflight, then write UTF-8 artifacts. Writes are not transactional."""
    validate_files(files)
    dest = Path(dest)
    _preflight(files, dest, force=force)
    written = []
    for relative, content in files.items():
        path = dest / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(path)
    if format_output:
        py_files = [path for path in written if path.suffix == ".py"]
        if py_files:
            _ruff_format(py_files)
    return sorted(written)


def scaffold(
    spec: WeaverSpec,
    dest: Path | str,
    *,
    spec_toml: str,
    force: bool = False,
    format_output: bool = True,
) -> list[Path]:
    """Generate and write a package; force replaces generated backend files too."""
    return write_files(
        generate_files(spec, spec_toml=spec_toml),
        dest,
        force=force,
        format_output=format_output,
    )
