"""Each source's BibTeX entry: parsed from the spec, written to vocab, checked (#439)."""

from __future__ import annotations

import importlib.util
from dataclasses import replace

from braidworks.core import Provenance, WeaverManifest
from tests.test_spec import _valid_dict
from weaverkit.cli import _provenance_warnings
from weaverkit.conformance import check_manifest
from weaverkit.scaffold import scaffold
from weaverkit.spec import WeaverSpec, validate_spec

ENTRY = """@article{madin,
  title = {A synthesis of bacterial and archaeal phenotypic trait data},
  journal = {Scientific Data},
  year = {2020},
  doi = {10.1038/s41597-020-0497-4},
}"""


def _spec(**weaver) -> WeaverSpec:
    data = _valid_dict()
    data["weaver"].update(
        {"citation": "https://doi.org/10.1038/s41597-020-0497-4", "bibtex": ENTRY, **weaver}
    )
    return WeaverSpec.from_dict(data)


def test_a_valid_entry_is_parsed_and_passes():
    spec = _spec()
    assert spec.bibtex == ENTRY
    assert validate_spec(spec) == []
    assert not any("BibTeX" in w for w in _provenance_warnings(spec))


def test_scaffold_writes_the_entry_into_vocab(tmp_path):
    dest = tmp_path / "madin_weaver"
    scaffold(_spec(), dest, spec_toml="")
    vocab = dest / "src" / "madin_weaver" / "vocab.py"
    module_spec = importlib.util.spec_from_file_location("madin_vocab", vocab)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    assert module.PROVENANCE.bibtex == ENTRY


def test_the_key_must_be_the_weaver_id():
    problems = validate_spec(_spec(bibtex=ENTRY.replace("@article{madin,", "@article{Madin2020,")))
    assert any("key 'Madin2020'" in p and "'madin'" in p for p in problems)


def test_the_doi_must_match_the_citation():
    problems = validate_spec(_spec(citation="https://doi.org/10.1/other"))
    assert any("10.1038/s41597-020-0497-4" in p and "10.1/other" in p for p in problems)


def test_an_entry_that_does_not_parse_is_an_error():
    problems = validate_spec(_spec(bibtex="@article{madin, title = {unclosed"))
    assert any("[weaver].bibtex" in p and "one BibTeX entry" in p for p in problems)
    problems = validate_spec(_spec(bibtex=ENTRY + "\n" + ENTRY))
    assert any("one BibTeX entry" in p for p in problems)


def test_an_empty_entry_is_a_warning_not_an_error():
    spec = _spec(bibtex="")
    assert validate_spec(spec) == []
    assert "add a BibTeX entry ([weaver].bibtex)" in " ".join(_provenance_warnings(spec))


def test_vocab_must_carry_the_spec_entry():
    spec = _spec()
    manifest = WeaverManifest(
        weaver_id="madin", version=spec.version, capabilities=(), provenance=Provenance()
    )
    assert any("bibtex" in p for p in check_manifest(manifest, spec))
    synced = replace(manifest, provenance=Provenance(bibtex=ENTRY))
    assert not any("bibtex" in p for p in check_manifest(synced, spec))
