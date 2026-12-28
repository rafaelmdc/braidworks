"""Scaffold generator tests — the round-trip is the headline.

Generate a package from the valid fixture spec, import it, and assert the static
conformance checks pass *by construction*: a freshly-scaffolded weaver's manifest
must already match its spec. This is what lets an agent start from green.
"""

from __future__ import annotations

import asyncio
import importlib
import runpy
import sys
import tomllib
from pathlib import Path

import pytest
from weaverkit.conformance import check_fingerprints, check_manifest
from weaverkit.scaffold import ScaffoldError, scaffold
from weaverkit.spec import load_spec

FIXTURE = Path(__file__).parent / "fixtures" / "valid.weaver.spec.toml"


def _generate(tmp_path: Path):
    spec = load_spec(FIXTURE)
    dest = tmp_path / "out"
    written = scaffold(spec, dest, spec_toml=FIXTURE.read_text())
    return spec, dest, written


def test_scaffold_writes_expected_files(tmp_path):
    _spec, dest, written = _generate(tmp_path)
    names = {p.relative_to(dest).as_posix() for p in written}
    assert "pyproject.toml" in names
    assert "weaver.spec.toml" in names
    assert "src/madin_weaver/vocab.py" in names
    assert "src/madin_weaver/weaver.py" in names
    assert "src/madin_weaver/backends/local.py" in names
    assert "tests/test_conformance.py" in names


def test_scaffold_refuses_nonempty_dest(tmp_path):
    spec = load_spec(FIXTURE)
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "stuff.txt").write_text("x")
    with pytest.raises(ScaffoldError):
        scaffold(spec, dest, spec_toml=FIXTURE.read_text())


def test_scaffold_force_overwrites(tmp_path):
    spec = load_spec(FIXTURE)
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "stuff.txt").write_text("x")
    written = scaffold(spec, dest, spec_toml=FIXTURE.read_text(), force=True)
    assert written


def test_copied_spec_is_verbatim(tmp_path):
    _spec, dest, _ = _generate(tmp_path)
    assert (dest / "weaver.spec.toml").read_text() == FIXTURE.read_text()


def _import_generated(dest: Path, pkg: str):
    """Import a generated package from its src/ dir, isolating sys.path/modules."""
    src = str(dest / "src")
    sys.path.insert(0, src)
    # Drop any cached submodules from a previous generation in the same process.
    for name in list(sys.modules):
        if name == pkg or name.startswith(pkg + "."):
            del sys.modules[name]
    try:
        return importlib.import_module(pkg)
    finally:
        sys.path.remove(src)


def test_generated_package_imports(tmp_path):
    spec, dest, _ = _generate(tmp_path)
    mod = _import_generated(dest, spec.package)
    assert hasattr(mod, "build_madin_weaver")


def test_generated_manifest_matches_spec(tmp_path):
    """The round-trip: scaffold → build → conformance passes with zero edits."""
    spec, dest, _ = _generate(tmp_path)
    mod = _import_generated(dest, spec.package)
    weaver = mod.build_madin_weaver()
    assert check_manifest(weaver.MANIFEST, spec) == []


def test_generated_pyproject_has_entry_point(tmp_path):
    """Scaffolded pyproject registers the weaver for entry-point discovery."""
    spec, dest, _ = _generate(tmp_path)
    text = (dest / "pyproject.toml").read_text()
    assert '[project.entry-points."braidworks.weavers"]' in text
    assert f'{spec.resolved_weaver_id} = "{spec.package}.factory:build_{spec.package}"' in text


def test_generated_pyproject_is_named_for_braidworks(tmp_path):
    """The distribution is ``braidworks-<db>`` on PyPI; the import name stays ``<db>_weaver``."""
    spec, dest, _ = _generate(tmp_path)
    project = tomllib.loads((dest / "pyproject.toml").read_text())["project"]
    assert spec.distribution == "braidworks-madin"
    assert project["name"] == "braidworks-madin"
    assert (dest / "src" / spec.package).is_dir()


def test_distribution_name_uses_hyphens(tmp_path):
    from dataclasses import replace

    spec, _, _ = _generate(tmp_path)
    assert replace(spec, db_name="gut_atlas").distribution == "braidworks-gut-atlas"


def test_generated_manifest_carries_provenance(tmp_path):
    """Scaffolded vocab mirrors the spec's source/license into manifest.provenance."""
    spec, dest, _ = _generate(tmp_path)
    mod = _import_generated(dest, spec.package)
    weaver = mod.build_madin_weaver()
    prov = weaver.MANIFEST.provenance
    assert prov is not None
    assert prov.license == spec.license
    assert prov.source_url == spec.source_url
    assert weaver.MANIFEST.title == spec.title


def test_generated_fingerprints_are_not_unknown(tmp_path):
    spec, dest, _ = _generate(tmp_path)
    mod = _import_generated(dest, spec.package)
    weaver = mod.build_madin_weaver()
    # Placeholder fingerprints are TODO but must already be valid (not '' / 'unknown').
    assert check_fingerprints(weaver, list(spec.backends)) == []


_SET_OUTPUT_SPEC = '''
[weaver]
db_name = "fanoutdemo"
weaver_id = "fanoutdemo"
title = "Fan-out demo"
version = "0.1.0"
license = "CC0-1.0"
source_url = "https://example.org/demo"
fingerprint_source = "release-tag"
backends = ["local"]
source_sample = """
accession,pathways
P12345,R-1;R-2
"""

[[capability]]
id = "demo.pathways"
consumes = ["protein.uniprot.accession"]
backends = ["local"]
set_outputs = ["pathway.reactome.id"]

  [[capability.group]]
  id = "core"
  outputs = ["pathway.reactome.id", "pathway.reactome.names"]
'''


def test_scaffold_round_trips_set_outputs(tmp_path):
    """A set_outputs declaration survives scaffold → manifest, and conformance agrees."""
    spec_path = tmp_path / "fanout.weaver.spec.toml"
    spec_path.write_text(_SET_OUTPUT_SPEC)
    spec = load_spec(spec_path)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=_SET_OUTPUT_SPEC)
    mod = _import_generated(dest, spec.package)
    weaver = mod.build_fanoutdemo_weaver()
    cap = weaver.MANIFEST.capabilities[0]
    assert cap.set_outputs == frozenset({"pathway.reactome.id"})
    assert check_manifest(weaver.MANIFEST, spec) == []


_CONSUMES_ANY_SPEC = '''
[weaver]
db_name = "mapdemo"
weaver_id = "mapdemo"
title = "Alternative-input demo"
version = "0.1.0"
license = "CC0-1.0"
source_url = "https://example.org/demo"
fingerprint_source = "release-tag"
backends = ["local"]
source_sample = """
from,to
7157,P04637
"""

[[capability]]
id = "map.to_acc"
consumes = ["gene.ncbi.id", "pdb.id"]
consumes_any = true
backends = ["local"]
set_outputs = ["protein.uniprot.accession"]

  [[capability.group]]
  id = "core"
  outputs = ["protein.uniprot.accession"]
'''


def test_scaffold_round_trips_consumes_any(tmp_path):
    """A consumes_any declaration survives scaffold → manifest, and conformance agrees."""
    spec_path = tmp_path / "map.weaver.spec.toml"
    spec_path.write_text(_CONSUMES_ANY_SPEC)
    spec = load_spec(spec_path)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=_CONSUMES_ANY_SPEC)
    mod = _import_generated(dest, spec.package)
    weaver = mod.build_mapdemo_weaver()
    cap = weaver.MANIFEST.capabilities[0]
    assert cap.consumes_any is True
    assert cap.consumes == frozenset({"gene.ncbi.id", "pdb.id"})
    assert check_manifest(weaver.MANIFEST, spec) == []


def test_generated_register_wires_into_factory(tmp_path):
    from braidworks.core import WeaverFactory

    spec, dest, _ = _generate(tmp_path)
    mod = _import_generated(dest, spec.package)
    factory = WeaverFactory()
    mod.register(factory)
    assert spec.resolved_weaver_id in factory.providers()


RESOLVER_FIXTURE = Path(__file__).parent / "fixtures" / "resolver.weaver.spec.toml"
BULK_FIXTURE = Path(__file__).parent / "fixtures" / "bulk.weaver.spec.toml"


def test_implementation_worklist_generated(tmp_path):
    spec, dest, written = _generate(tmp_path)
    names = {p.relative_to(dest).as_posix() for p in written}
    assert "IMPLEMENTATION.md" in names
    text = (dest / "IMPLEMENTATION.md").read_text()
    # mentions each backend file and ends at the strict definition-of-done
    for b in spec.backends:
        assert f"src/{spec.package}/backends/{b}.py" in text
    assert "--strict" in text
    assert "make test" in text
    # a published source joins the core set or [all], and so the catalogue (#488)
    assert "braidworks-meta/pyproject.toml" in text and "make index" in text


def test_contributing_doc_generated(tmp_path):
    spec, dest, written = _generate(tmp_path)
    names = {p.relative_to(dest).as_posix() for p in written}
    assert "CONTRIBUTING.md" in names
    text = (dest / "CONTRIBUTING.md").read_text()
    assert f"# Contributing to {spec.package}" in text
    assert "Add an output to an existing capability" in text
    assert "OUTPUT_KEYS" in text  # how to register a new leaf output
    assert "Expansion notes" in text  # the author-filled section
    # spec-aware: lists this weaver's actual produced outputs
    assert "microbe.trait.gram_stain" in text


def test_implementation_worklist_adapts_to_bulk(tmp_path):
    spec = load_spec(BULK_FIXTURE)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=BULK_FIXTURE.read_text())
    text = (dest / "IMPLEMENTATION.md").read_text()
    assert "Build the local data" in text
    assert "local_data.py" in text and "setup.py" not in text
    assert "braidworks setup bulkdemo" in text


def test_lookup_scaffold_has_no_setup(tmp_path):
    spec, dest, written = _generate(tmp_path)
    names = {p.relative_to(dest).as_posix() for p in written}
    assert f"src/{spec.package}/setup.py" not in names
    assert f"src/{spec.package}/ensure.py" not in names
    assert '"platformdirs' not in (dest / "pyproject.toml").read_text()


def _generate_bulk(tmp_path):
    spec = load_spec(BULK_FIXTURE)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=BULK_FIXTURE.read_text())
    return spec, dest


def test_bulk_scaffold_emits_the_local_data_declaration(tmp_path):
    spec, dest = _generate_bulk(tmp_path)
    pkg = dest / "src" / spec.package
    assert (pkg / "local_data.py").exists()
    assert not (pkg / "setup.py").exists() and not (pkg / "ensure.py").exists()
    source = (pkg / "local_data.py").read_text()
    assert "class BulkdemoLocalData" in source and "def local_data()" in source


def test_bulk_pyproject_registers_local_data_and_make_setup(tmp_path):
    _spec, dest = _generate_bulk(tmp_path)
    pyproject = (dest / "pyproject.toml").read_text()
    assert '[project.entry-points."braidworks.local_data"]' in pyproject
    assert 'bulkdemo = "bulkdemo_weaver.local_data:local_data"' in pyproject
    assert "uv run braidworks setup bulkdemo" in (dest / "Makefile").read_text()


def test_bulk_local_data_builds_on_core_localdata(tmp_path):
    spec, dest = _generate_bulk(tmp_path)
    source = (dest / "src" / spec.package / "local_data.py").read_text()
    assert "from braidworks.core.localdata import" in source
    assert "TODO(build)" in source


def test_bulk_backend_uses_the_declared_dataset(tmp_path):
    spec, dest = _generate_bulk(tmp_path)
    local = (dest / "src" / spec.package / "backends" / "local.py").read_text()
    assert "DATASET.default_path()" in local
    assert "db_is_valid" in local and "fingerprint_key = DATASET.name" in local


def test_bulk_manifest_conformant_and_compiles(tmp_path):
    spec, dest = _generate_bulk(tmp_path)
    for name in ("local_data.py", "backends/local.py"):
        compile((dest / "src" / spec.package / name).read_text(), name, "exec")
    mod = _import_generated(dest, spec.package)
    weaver = getattr(mod, f"build_{spec.package}")()
    assert check_manifest(weaver.MANIFEST, spec) == []
    assert check_fingerprints(weaver, list(spec.backends)) == []


def test_lookup_weaver_is_thin_and_uses_core(tmp_path):
    """Thin model: records/mapper/dispatch/base are NOT generated — imported from core."""
    spec, dest, _ = _generate(tmp_path)
    pkg_dir = dest / "src" / spec.package
    for gone in ("intermediate.py", "mapper.py", "dispatch.py"):
        assert not (pkg_dir / gone).exists(), f"{gone} should no longer be generated"
    assert not (pkg_dir / "backends" / "base.py").exists()
    assert (
        "from braidworks.core import LookupRecord"
        in (pkg_dir / "backends" / "local.py").read_text()
    )
    assert "map_lookup" in (pkg_dir / "weaver.py").read_text()


def test_resolver_weaver_uses_core_resolver_runtime(tmp_path):
    spec = load_spec(RESOLVER_FIXTURE)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=RESOLVER_FIXTURE.read_text())
    backend = (dest / "src" / spec.package / "backends" / "local.py").read_text()
    assert "from braidworks.core import Candidate, MatchStatus, ResolverRecord" in backend
    assert "map_resolver" in (dest / "src" / spec.package / "weaver.py").read_text()


def test_resolver_manifest_matches_spec(tmp_path):
    """Resolver scaffold is conformant by construction, same as lookup."""
    spec = load_spec(RESOLVER_FIXTURE)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=RESOLVER_FIXTURE.read_text())
    mod = _import_generated(dest, spec.package)
    weaver = getattr(mod, f"build_{spec.package}")()
    assert check_manifest(weaver.MANIFEST, spec) == []
    assert check_fingerprints(weaver, list(spec.backends)) == []


def test_generated_vocab_is_valid_python(tmp_path):
    spec, dest, _ = _generate(tmp_path)
    source = (dest / "src" / spec.package / "vocab.py").read_text()
    compile(source, "vocab.py", "exec")  # must parse


def test_generated_manifest_uses_only_wired_backends(tmp_path):
    _, dest, _ = _generate(tmp_path)
    module = runpy.run_path(str(dest / "src/madin_weaver/vocab.py"))
    build_manifest = module["build_manifest"]
    assert build_manifest(backends=("local",)).capabilities[0].backends == ("local",)
    assert build_manifest(backends=()).capabilities[0].backends == ()
    assert build_manifest(backends=("api",)).capabilities[0].backends == ()


# Anchors the generated backend TODOs deep-link into implementing-backends.md.
# If a heading is renamed, the links rot silently — this test catches that.
_DOC = Path(__file__).resolve().parents[1] / "docs" / "implementing-backends.md"
_TODO_ANCHORS = ("is_configured", "fingerprint", "fetch")


def test_backend_doc_exists_with_referenced_anchors():
    text = _DOC.read_text()
    headings = {
        line[3:].strip().lower().replace(" ", "-")
        for line in text.splitlines()
        if line.startswith("## ")
    }
    for anchor in _TODO_ANCHORS:
        assert anchor in headings, f"implementing-backends.md is missing #{anchor}"


def test_generated_backend_links_to_doc_anchors(tmp_path):
    spec, dest, _ = _generate(tmp_path)
    stub = (dest / "src" / spec.package / "backends" / "local.py").read_text()
    assert "implementing-backends.md" in stub
    for anchor in _TODO_ANCHORS:
        assert f"implementing-backends.md#{anchor}" in stub


def _load_module_from(path: Path, name: str):
    import importlib.util

    loader = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


def test_generated_contract_tests_pass_on_fresh_scaffold(tmp_path):
    """The pure contract tests must be green by construction; execute-tests skip.

    Loads the generated test_contract.py and runs the cache-fingerprint tests
    (which need no data) plus the sample-distinctness check — proving a fresh
    scaffold ships a passing contract suite, not a red one.
    """
    from braidworks.testing.contract import CacheFingerprintTests, WeaverOrderContractTests

    spec, dest, _ = _generate(tmp_path)
    src = str(dest / "src")
    sys.path.insert(0, src)
    for mod_name in list(sys.modules):
        if mod_name == spec.package or mod_name.startswith(spec.package + "."):
            del sys.modules[mod_name]
    try:
        importlib.invalidate_caches()
        mod = _load_module_from(dest / "tests" / "test_contract.py", "gen_test_contract")
        classes = [c for c in vars(mod).values() if isinstance(c, type)]

        cache_classes = [
            c
            for c in classes
            if issubclass(c, CacheFingerprintTests) and c is not CacheFingerprintTests
        ]
        assert cache_classes, "expected a generated CacheFingerprintTests subclass"
        ran = 0
        for cls in cache_classes:
            inst = cls()
            for name in dir(inst):
                if name.startswith("test_"):
                    getattr(inst, name)()  # raises on failure
                    ran += 1
        assert ran >= 5

        order_classes = [
            c
            for c in classes
            if issubclass(c, WeaverOrderContractTests) and c is not WeaverOrderContractTests
        ]
        assert order_classes, "expected a generated WeaverOrderContractTests subclass"
        for cls in order_classes:
            cls().test_at_least_five_distinct_samples()  # seeded inputs are >=5 distinct
    finally:
        sys.path.remove(src)
        sys.modules.pop("gen_test_contract", None)
        for mod_name in list(sys.modules):
            if mod_name == spec.package or mod_name.startswith(spec.package + "."):
                del sys.modules[mod_name]


_API_SPEC = """\
[weaver]
db_name = "apidemo"
weaver_id = "apidemo"
kind = "lookup"
title = "API demo weaver"
version = "0.1.0"
license = "CC-BY-4.0"
source_url = "https://example.org/api"
fingerprint_source = "API contract version"
api_key = "{api_key}"
backends = ["local", "api"]
source_sample = "accession,go\\nP12345,GO:1\\n"

[[capability]]
id = "resolve"
consumes = ["protein.uniprot.accession"]

  [[capability.group]]
  id = "g"
  outputs = ["go.term"]
"""


def _generate_api(tmp_path: Path, api_key: str):
    toml = tmp_path / "api.weaver.spec.toml"
    toml.write_text(_API_SPEC.format(api_key=api_key))
    spec = load_spec(toml)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=toml.read_text())
    return dest / "src" / spec.package / "backends"


def test_api_required_backend_reads_env_and_gates_on_key(tmp_path):
    backends = _generate_api(tmp_path, "required")
    api = (backends / "api.py").read_text()
    # Reads the key from a db-named env var, and is_configured gates on it.
    assert 'API_KEY_ENV = "APIDEMO_API_KEY"' in api
    assert "os.environ.get(API_KEY_ENV)" in api
    assert "return self._api_key is not None" in api
    # The local backend stays the plain (no-key) stub.
    assert "return False" in (backends / "local.py").read_text()  # unconfigured until wired


def test_api_optional_backend_is_configured_without_key(tmp_path):
    backends = _generate_api(tmp_path, "optional")
    api = (backends / "api.py").read_text()
    assert "os.environ.get(API_KEY_ENV)" in api
    assert "return True" in api  # optional: works without the key


def test_api_key_none_uses_keyless_http_stub(tmp_path):
    backends = _generate_api(tmp_path, "none")
    api = (backends / "api.py").read_text()
    # No api_key need -> the api backend gets the keyless HTTP stub: no env read, but
    # an injectable httpx client, an ApiBackend subclass, and configured once a client
    # is set.
    assert "API_KEY_ENV" not in api
    assert "import httpx" in api
    assert "client: httpx.AsyncClient | None" in api
    assert "(ApiBackend):" in api
    assert "self._configured or self._client is not None" in api


def test_api_backends_extend_api_backend_with_one_handler_per_capability(tmp_path):
    for api_key in ("none", "required"):
        (tmp_path / api_key).mkdir()
        backends = _generate_api(tmp_path / api_key, api_key)
        api = (backends / "api.py").read_text()
        assert "(ApiBackend):" in api
        assert "async def fetch(" not in api  # ApiBackend owns fetch
        assert "@handles(" in api
        assert "self.lookup(ids, request" in api
        assert "batch.records(ids, found, build)" in api


def test_api_backend_declares_httpx_dependency(tmp_path):
    # An api backend's fetch makes HTTP calls, so httpx is added automatically.
    backends = _generate_api(tmp_path, "none")
    dest = backends.parents[2]  # .../out/src/<pkg>/backends -> .../out
    pyproject = (dest / "pyproject.toml").read_text()
    assert "httpx" in pyproject


def test_non_api_weaver_omits_httpx(tmp_path):
    # A local-only (bulk) weaver makes no HTTP calls, so httpx is not pulled in.
    _spec, dest = _generate_bulk(tmp_path)
    assert "httpx" not in (dest / "pyproject.toml").read_text()


def test_keyless_api_generates_fixture_and_builder(tmp_path):
    backends = _generate_api(tmp_path, "none")
    dest = backends.parents[2]
    pkg = backends.parent.name  # ./src/<pkg>/backends -> <pkg>
    # An offline MockTransport fixture + a real (uncommented) fixture builder.
    assert (backends.parent / "fixture.py").exists()
    factory = (backends.parent / "factory.py").read_text()
    assert f"def build_{pkg}_fixture() -> BaseWeaver:" in factory
    assert "mock_client" in factory
    # The commented fixture skeleton is gone (the real one replaced it).
    assert f"# def build_{pkg}_fixture()" not in factory
    # A gated live-E2E + a test-live make target.
    assert (dest / "tests" / "test_e2e_live.py").exists()
    assert "test-live:" in (dest / "Makefile").read_text()


def test_keyed_api_keeps_commented_fixture_skeleton(tmp_path):
    # A keyed (required) api is unconfigured in CI, so it gets no auto fixture — just
    # the commented skeleton — but still gets the live-E2E stub + target.
    backends = _generate_api(tmp_path, "required")
    dest = backends.parents[2]
    pkg = backends.parent.name  # ./src/<pkg>/backends -> <pkg>
    assert not (backends.parent / "fixture.py").exists()
    assert f"# def build_{pkg}_fixture()" in (backends.parent / "factory.py").read_text()
    assert (dest / "tests" / "test_e2e_live.py").exists()


def test_non_api_weaver_has_no_live_e2e(tmp_path):
    _spec, dest = _generate_bulk(tmp_path)
    assert not (dest / "tests" / "test_e2e_live.py").exists()
    assert "test-live:" not in (dest / "Makefile").read_text()


_ALWAYS_SPEC = """\
[weaver]
db_name = "acgdemo"
weaver_id = "acgdemo"
kind = "resolver"
title = "always-computed demo"
version = "0.1.0"
license = "CC-BY-4.0"
source_url = "https://example.org/acg"
fingerprint_source = "release-tag"
backends = ["local"]
source_sample = "name,id\\nEscherichia coli,562\\n"

[[capability]]
id = "resolve_name"
consumes = ["organism.name"]
always_computed_groups = ["core"]

  [[capability.group]]
  id = "core"
  outputs = ["ncbi.taxon.id", "organism.scientific_name"]

  [[capability.group]]
  id = "rank"
  outputs = ["ncbi.taxon.rank"]
"""


def test_vocab_puts_always_computed_groups_on_capability(tmp_path):
    """Finding A (thin model): vocab sets always_computed_groups on the core Capability.

    The mapper that unions it into computed_groups now lives in core (covered by
    braidworks-core's test_runtime); here we check the scaffold's half — that the
    spec field reaches the generated manifest.
    """
    toml = tmp_path / "acg.weaver.spec.toml"
    toml.write_text(_ALWAYS_SPEC)
    spec = load_spec(toml)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=toml.read_text())
    mod = _import_generated(dest, spec.package)
    cap = getattr(mod, f"build_{spec.package}")().MANIFEST.capability("resolve_name")
    assert cap.always_computed_groups == frozenset({"core"})


def test_generated_weaver_wires_core_dispatch(tmp_path):
    """Finding B (thin model): the generated weaver routes through core's dispatch,
    which hands the backend the resolved triggered-group set."""
    from braidworks.core import ResolverRecord, Strand, StrandSet

    spec = load_spec(RESOLVER_FIXTURE)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=RESOLVER_FIXTURE.read_text())

    src = str(dest / "src")
    sys.path.insert(0, src)
    try:
        importlib.invalidate_caches()
        weaver_mod = importlib.import_module("resolverdemo_weaver.weaver")

        captured: dict[str, frozenset[str]] = {}

        class _CapturingBackend:
            name = "local"

            def is_configured(self):
                return True

            def fingerprint(self):
                return "capture-v1"

            async def fetch(
                self, capability_id, queries, *, requested_outputs, groups_to_compute, params=None
            ):
                captured["groups"] = groups_to_compute
                return [ResolverRecord(query=q) for q in queries]

        weaver = weaver_mod.ResolverdemoWeaver({"local": _CapturingBackend()})
        ss = StrandSet.from_strands("g", [Strand(type_id="organism.name", value="x")])
        # Request only the 'rank' group's output -> triggered groups == {"rank"}.
        asyncio.run(
            weaver.execute(
                "resolve_name",
                ss,
                requested_outputs=frozenset({"ncbi.taxon.rank"}),
                backend="local",
            )
        )
        assert captured["groups"] == frozenset({"rank"})
    finally:
        sys.path.remove(src)
        for name in list(sys.modules):
            if name == "resolverdemo_weaver" or name.startswith("resolverdemo_weaver."):
                del sys.modules[name]


@pytest.mark.parametrize("raw", ["../escape.py", "/absolute.py", "."])
def test_write_rejects_unsafe_paths_before_creation(tmp_path, raw):
    from weaverkit.scaffold import write_files

    dest = tmp_path / "out"
    with pytest.raises(ScaffoldError):
        write_files({Path(raw): "pass\n"}, dest)
    assert not dest.exists()


def test_generation_is_pure_and_preserves_raw_spec(tmp_path, monkeypatch):
    from weaverkit.scaffold import generate_files

    def forbidden(*args, **kwargs):
        raise AssertionError("generation performed I/O")

    spec = load_spec(FIXTURE)
    raw = FIXTURE.read_text().rstrip("\n")
    monkeypatch.setattr(Path, "write_text", forbidden)
    monkeypatch.setattr(Path, "mkdir", forbidden)
    monkeypatch.setattr("subprocess.run", forbidden)
    files = generate_files(spec, spec_toml=raw)
    assert files == generate_files(spec, spec_toml=raw)
    assert all(not path.is_absolute() for path in files)
    assert files[Path("weaver.spec.toml")] == raw


def test_invalid_direct_spec_has_actionable_error():
    from dataclasses import replace

    from weaverkit.scaffold import generate_files

    spec = replace(load_spec(FIXTURE), backends=[], capabilities=[])
    with pytest.raises(ScaffoldError, match="Invalid scaffold spec"):
        generate_files(spec, spec_toml="")


def test_metadata_delimiters_round_trip():
    import ast
    import tomllib
    from dataclasses import replace

    from weaverkit.scaffold import _render, generate_files, validate_files

    text = 'literal {{VERSION}} """ \\ café\nnext line'
    spec = replace(
        load_spec(FIXTURE), title=text, source_url=text, citation=text, fingerprint_source=text
    )
    files = generate_files(spec, spec_toml=FIXTURE.read_text())
    validate_files(files)
    project = tomllib.loads(files[Path("pyproject.toml")])
    assert project["project"]["description"] == text + " — a Braidworks weaver."
    vocab = ast.parse(files[Path("src/madin_weaver/vocab.py")])
    title = next(
        node
        for node in vocab.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "WEAVER_TITLE"
    )
    assert ast.literal_eval(title.value) == text
    assert text in files[Path("README.md")]
    assert _render("{{TITLE}}", {"TITLE": "{{VERSION}}", "VERSION": "changed"}) == "{{VERSION}}"
    with pytest.raises(ScaffoldError, match="artifact.py.*MISSING"):
        _render("{{MISSING}}", {}, artifact="artifact.py")


@pytest.mark.parametrize("bad", ["broken.py", "broken.toml", "parent", "symlink"])
def test_preflight_failures_preserve_existing_bytes(tmp_path, bad):
    from weaverkit.scaffold import write_files

    dest = tmp_path / "out"
    dest.mkdir()
    original = dest / "first.py"
    original.write_text("original")
    files = {Path("first.py"): "pass\n"}
    if bad == "broken.py":
        files[Path(bad)] = "def ("
    elif bad == "broken.toml":
        files[Path(bad)] = "[broken"
    elif bad == "parent":
        (dest / "late").write_text("parent sentinel")
        files[Path("late/child.py")] = "pass\n"
    else:
        outside = tmp_path / "outside"
        outside.mkdir()
        (dest / "late").symlink_to(outside, target_is_directory=True)
        files[Path("late/child.py")] = "pass\n"
    with pytest.raises(ScaffoldError):
        write_files(files, dest, force=True, format_output=False)
    assert original.read_text() == "original"


def test_conflicting_artifact_parents_and_aliases(tmp_path):
    from weaverkit.scaffold import write_files

    for files in [{Path("a"): "x", Path("a/b"): "y"}, {"a": "x", Path("a"): "y"}]:
        with pytest.raises(ScaffoldError):
            write_files(files, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_write_failure_propagates_and_format_is_last(tmp_path, monkeypatch):
    from weaverkit.scaffold import write_files

    def fail(*args, **kwargs):
        raise OSError("disk failure")

    monkeypatch.setattr(Path, "write_text", fail)
    monkeypatch.setattr(
        importlib.import_module("weaverkit.scaffold"),
        "_ruff_format",
        lambda _: pytest.fail("formatted early"),
    )
    with pytest.raises(OSError, match="disk failure"):
        write_files({Path("ok.py"): "pass\n"}, tmp_path / "out")


@pytest.mark.parametrize("key", ["none", "optional", "required"])
def test_api_metadata_and_bulk_literals_are_encoded(tmp_path, key):
    import ast
    from dataclasses import replace

    from weaverkit.scaffold import generate_files, validate_files

    raw = _API_SPEC.format(api_key=key)
    spec_path = tmp_path / "api.toml"
    spec_path.write_text(raw)
    text = 'https://example.test/"{{VERSION}}"\\path\nnext'
    spec = replace(load_spec(spec_path), source_url=text)
    files = generate_files(spec, spec_toml=raw)
    validate_files(files)
    if key == "none":
        tree = ast.parse(files[Path("src/apidemo_weaver/backends/api.py")])
        url = next(
            node
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "BASE_URL"
        )
        assert ast.literal_eval(url.value) == text
    bulk = load_spec(BULK_FIXTURE)
    bulk = replace(bulk, bulk=replace(bulk.bulk, archive_url=text, filename='data"\\file.sqlite'))
    files = generate_files(bulk, spec_toml=BULK_FIXTURE.read_text())
    validate_files(files)
    tree = ast.parse(files[Path("src/bulkdemo_weaver/local_data.py")])
    datasets = next(
        node.value
        for node in tree.body
        if isinstance(node, ast.AnnAssign) and node.target.id == "DATASETS"
    )
    [declared] = ast.literal_eval(datasets.args[0].generators[0].iter)
    assert declared["filename"] == 'data"\\file.sqlite'
    assert declared["inputs"][0]["url"] == text


def test_destination_file_and_symlink_are_refused(tmp_path):
    from weaverkit.scaffold import write_files

    regular = tmp_path / "regular"
    regular.write_text("sentinel")
    link = tmp_path / "link"
    link.symlink_to(regular)
    for dest in (regular, link):
        with pytest.raises(ScaffoldError):
            write_files({Path("ok.py"): "pass\n"}, dest, force=True)
    assert regular.read_text() == "sentinel"


def test_invalid_last_artifact_does_not_create_destination(tmp_path):
    from weaverkit.scaffold import write_files

    with pytest.raises(ScaffoldError):
        write_files({Path("ok.py"): "pass\n", Path("last.py"): "def ("}, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_force_replaces_backend_and_keeps_unrelated_files(tmp_path):
    spec, dest, _ = _generate(tmp_path)
    backend = dest / "src/madin_weaver/backends/local.py"
    backend.write_text("implemented backend")
    sentinel = dest / "notes.txt"
    sentinel.write_text("keep me")
    scaffold(spec, dest, spec_toml=FIXTURE.read_text(), force=True, format_output=False)
    assert "NotImplementedError" in backend.read_text()
    assert sentinel.read_text() == "keep me"


def test_formatter_unavailable_is_best_effort(tmp_path, monkeypatch):
    from weaverkit.scaffold import write_files

    def absent(*args, **kwargs):
        raise FileNotFoundError("no formatter")

    monkeypatch.setattr("subprocess.run", absent)
    monkeypatch.setattr("shutil.which", lambda _: None)
    written = write_files({Path("ok.py"): "pass\n"}, tmp_path / "out")
    assert written[0].read_text() == "pass\n"


def test_generated_subset_keeps_full_declaration(tmp_path):
    from dataclasses import replace

    from braidworks.core.registry import BraidRegistry

    spec = load_spec(FIXTURE)
    spec = replace(spec, backends=("local", "api"))
    spec = replace(spec, capabilities=(replace(spec.capabilities[0], backends=("api",)),))
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=FIXTURE.read_text())
    mod = _import_generated(dest, spec.package)
    full = mod.build_madin_weaver()
    weaver = type(full)({"local": full._backends["local"]})
    reg = BraidRegistry()
    reg.register(weaver)
    assert weaver.MANIFEST.capabilities == ()
    assert weaver.declared_manifest().capabilities[0].backends == ("api",)
    assert not reg.build_graph().edges
    assert reg.build_graph(declared=True).edges


def test_implementation_worklist_points_api_backends_at_handlers(tmp_path):
    backends = _generate_api(tmp_path, "none")
    worklist = (backends.parents[2] / "IMPLEMENTATION.md").read_text()
    api_line = next(
        line for line in worklist.splitlines() if "- [ ]" in line and "backends/api.py" in line
    )
    assert "@handles" in api_line and "ApiBackend" in api_line
    local_line = next(
        line for line in worklist.splitlines() if "- [ ]" in line and "backends/local.py" in line
    )
    assert "`fetch`" in local_line


def test_vocab_carries_capability_chunk_sizes_and_the_backend_uses_them(tmp_path):
    raw = _API_SPEC.format(api_key="none")
    spec_path = tmp_path / "api.toml"
    spec_path.write_text(raw)
    from dataclasses import replace

    from weaverkit.scaffold import generate_files

    spec = load_spec(spec_path)
    first = replace(spec.capabilities[0], chunk_size=7)
    spec = replace(spec, capabilities=(first, *spec.capabilities[1:]))
    files = generate_files(spec, spec_toml=raw)
    vocab = files[Path(f"src/{spec.package}/vocab.py")]
    assert f"CHUNK_SIZES = {{{first.id!r}: 7}}" in vocab
    api = files[Path(f"src/{spec.package}/backends/api.py")]
    assert "chunk_sizes = CHUNK_SIZES" in api and "chunk_size=7" not in api


def test_local_backends_extend_local_backend_with_one_handler_per_capability(tmp_path):
    # the bulk fixture (local data), a keyed api spec's plain local backend, and the
    # resolver fixture's local backend
    _spec, dest = _generate_bulk(tmp_path / "bulk")
    paths = list((dest / "src").glob("*/backends/local.py"))
    (tmp_path / "api").mkdir()
    paths += [_generate_api(tmp_path / "api", "required") / "local.py"]
    for path in paths:
        source = path.read_text()
        assert "(LocalBackend):" in source, path
        assert "async def fetch(" not in source  # LocalBackend owns fetch
        assert "@handles(" in source and "self.each(batch" in source
