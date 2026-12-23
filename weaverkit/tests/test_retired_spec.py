"""A retirement is declared in the spec and reaches the manifest unchanged (#461)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from braidworks.core import Retirement
from weaverkit.conformance import check_manifest
from weaverkit.scaffold import _vocab_source
from weaverkit.spec import RetiredSpec, load_spec, validate_spec

VALID = Path(__file__).parent / "fixtures" / "valid.weaver.spec.toml"


def _with(text: str, tmp_path: Path):
    path = tmp_path / "weaver.spec.toml"
    path.write_text(VALID.read_text(encoding="utf-8") + "\n" + text, encoding="utf-8")
    return load_spec(path)


def _manifest(spec):
    namespace: dict = {}
    exec(_vocab_source(spec), namespace)  # noqa: S102 - generated code under test
    return namespace["build_manifest"](backends=tuple(spec.backends))


def test_a_retirement_in_the_spec_reaches_the_generated_manifest(tmp_path):
    spec = _with(
        '[[retired]]\nsince = "2027-01-31"\nreason = "the provider closed"\n'
        'backends = ["local"]\nreplacement = "other"\n',
        tmp_path,
    )
    assert spec.retired == (RetiredSpec("2027-01-31", "the provider closed", ("local",), "other"),)
    assert validate_spec(spec) == []
    manifest = _manifest(spec)
    assert manifest.retired == (
        Retirement("2027-01-31", "the provider closed", ("local",), "other"),
    )
    assert check_manifest(manifest, spec) == []


def test_a_manifest_that_forgot_the_retirement_is_caught(tmp_path):
    spec = _with('[[retired]]\nsince = "2027-01-31"\nreason = "closed"\n', tmp_path)
    stale = dataclasses.replace(_manifest(spec), retired=())
    assert any("retired" in p for p in check_manifest(stale, spec))


def test_a_working_source_generates_no_retirement(tmp_path):
    spec = load_spec(VALID)
    assert spec.retired == ()
    assert "RETIRED" not in _vocab_source(spec)


def test_a_retirement_needs_a_date_a_reason_and_known_backends(tmp_path):
    spec = _with('[[retired]]\nsince = "soon"\nreason = ""\nbackends = ["ftp"]\n', tmp_path)
    problems = " ".join(validate_spec(spec))
    assert "YYYY-MM-DD" in problems and "reason" in problems and "'ftp'" in problems


def test_end_to_end_a_retired_source_has_no_route_and_doctor_knows(tmp_path):
    from braidworks.core import BackendDispatchWeaver, BraidRegistry

    spec = _with('[[retired]]\nsince = "2027-01-31"\nreason = "the provider closed"\n', tmp_path)
    manifest = _manifest(spec)

    class Retired(BackendDispatchWeaver):
        MANIFEST = manifest

    registry = BraidRegistry()
    registry.register(Retired({b: object() for b in spec.backends}))
    assert registry.get_manifest(manifest.weaver_id).capabilities == ()
    assert registry.build_graph().number_of_edges() == 0
    assert registry.get_declared_manifest(manifest.weaver_id).retired[0].reason == (
        "the provider closed"
    )
