"""A spec declares its local data; the scaffold generates the standard shape (#449)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from weaverkit.scaffold import scaffold
from weaverkit.spec import load_spec, validate_spec

FIXTURE = Path(__file__).parent / "fixtures" / "bulk.weaver.spec.toml"

LOCAL_DATA = """
[[local_data]]
name = "traits"
description = "Microbe traits, built from the provider's dump."
filename = "traits-{release}.sqlite"
size_bytes = 1000000
download_bytes = 200000
content_exclude = ["meta"]

  [[local_data.input]]
  name = "dump"
  url = "https://example.org/bulkdemo/dump.tar.gz"

  [[local_data.input]]
  name = "api"
  kind = "crawl"

  [[local_data.parameter]]
  name = "release"
  type = "string"
  default = "2026"
"""


def _text(extra: str = LOCAL_DATA, *, bulk: bool = False) -> str:
    text = FIXTURE.read_text()
    if not bulk:
        start = text.index("\n[bulk]\n") + 1
        end = text.index("[[capability]]")
        text = text[:start] + text[end:]
    return text + extra


def _spec(tmp_path, text):
    path = tmp_path / "weaver.spec.toml"
    path.write_text(text)
    return load_spec(path)


def test_local_data_parses_into_core_declarations(tmp_path):
    spec = _spec(tmp_path, _text())
    assert validate_spec(spec) == []
    [dataset] = spec.local_datasets()
    assert dataset.source == "bulkdemo" and dataset.name == "traits"
    assert dataset.licence == "CC-BY-4.0"  # the spec's licence by default
    assert dataset.namespace == "bulkdemo"
    assert [(i.name, i.kind) for i in dataset.inputs] == [("dump", "file"), ("api", "crawl")]
    assert dataset.params[0].name == "release" and dataset.content_exclude == ("meta",)


def test_bulk_is_shorthand_for_one_downloaded_dataset(tmp_path):
    spec = _spec(tmp_path, _text("", bulk=True))
    [dataset] = spec.local_datasets()
    assert dataset.name == "bulkdemo" and dataset.filename == "bulkdemo.sqlite"
    assert dataset.inputs[0].url == "https://example.org/bulkdemo/dump.tar.gz"


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ('kind = "ftp"', "kind"),
        ('url = "https://x"\n  kind = "crawl"', "crawl"),
    ],
)
def test_bad_inputs_are_problems(tmp_path, bad, message):
    text = _text(
        """
[[local_data]]
name = "d"
filename = "d.sqlite"

  [[local_data.input]]
  name = "x"
  """
        + bad
        + "\n"
    )
    problems = validate_spec(_spec(tmp_path, text))
    assert any(message in p for p in problems), problems


def test_a_filename_placeholder_must_be_a_parameter(tmp_path):
    text = _text('\n[[local_data]]\nname = "d"\nfilename = "d-{month}.sqlite"\n')
    assert any("month" in p for p in validate_spec(_spec(tmp_path, text)))


def test_local_data_must_feed_a_declared_backend(tmp_path):
    text = _text('\n[[local_data]]\nname = "d"\nfilename = "d.sqlite"\nbackends = ["archive"]\n')
    assert any("archive" in p for p in validate_spec(_spec(tmp_path, text)))


def _scaffolded(tmp_path, text):
    spec = _spec(tmp_path, text)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=text)
    return spec, dest


def test_the_scaffold_generates_the_declaration_entry_point_and_build_stub(tmp_path):
    spec, dest = _scaffolded(tmp_path, _text())
    pkg = dest / "src" / spec.package
    source = (pkg / "local_data.py").read_text()
    assert "TODO(build)" in source and "TODO(fetch)" in source  # crawl input -> fetch stub
    assert not (pkg / "setup.py").exists()  # the old per-source setup is gone
    pyproject = (dest / "pyproject.toml").read_text()
    assert '[project.entry-points."braidworks.local_data"]' in pyproject
    assert f'bulkdemo = "{spec.package}.local_data:local_data"' in pyproject
    backend = (pkg / "backends" / "local.py").read_text()
    assert "(LocalBackend):" in backend and "TODO(fingerprint)" not in backend
    assert "self.each(batch" in backend

    sys.path.insert(0, str(dest / "src"))
    for name in [m for m in sys.modules if m == spec.package or m.startswith(spec.package + ".")]:
        del sys.modules[name]
    try:
        module = __import__(f"{spec.package}.local_data", fromlist=["local_data"])
        provider = module.local_data()
        weaver = __import__(spec.package).build_bulkdemo_weaver()
    finally:
        sys.path.remove(str(dest / "src"))
    assert [d.to_json() for d in provider.datasets()] == [
        d.to_json() for d in spec.local_datasets()
    ]
    assert weaver.MANIFEST.weaver_id == "bulkdemo"


def _fake_package(monkeypatch, datasets):
    import types

    package = types.ModuleType("fakepkg")
    module = types.ModuleType("fakepkg.local_data")

    class Provider:
        def datasets(self):
            return datasets

    module.local_data = Provider
    monkeypatch.setitem(sys.modules, "fakepkg", package)
    monkeypatch.setitem(sys.modules, "fakepkg.local_data", module)


def test_verify_catches_wrong_source_backend_mismatch_and_registration(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from weaverkit.conformance import check_local_data

    spec = _spec(tmp_path, _text())
    [good] = spec.local_datasets()
    manifest = SimpleNamespace(weaver_id="bulkdemo", capabilities=())
    bad = replace(good, source="someone_else", backends=("archive",))
    _fake_package(monkeypatch, (bad,))
    problems = check_local_data("fakepkg", manifest, spec)
    assert any("source must be the weaver id" in p for p in problems)
    assert any("archive" in p for p in problems)
    assert any("does not match [[local_data]]" in p for p in problems)
    assert any("not registered" in p for p in problems)  # no entry point named bulkdemo
