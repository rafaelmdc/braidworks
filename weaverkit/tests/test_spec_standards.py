"""Specs carry each type's identifier standard into vocab.py and the manifest (#442)."""

from __future__ import annotations

import sys

from braidworks.core import TypeStandard
from test_spec_keys import DESCRIPTION, NEW_KEY, _spec, _spec_text
from weaverkit.conformance import check_manifest
from weaverkit.scaffold import scaffold
from weaverkit.spec import load_spec, type_standards, validate_spec

ID_KEY = "drug.chembl.id"


def test_registered_types_take_the_key_table(tmp_path):
    spec = _spec(tmp_path, consumes="ncbi.taxon.id")
    standards = type_standards(spec)
    assert standards["ncbi.taxon.id"] == TypeStandard("NCBITaxon", "biolink:OrganismTaxon")


def test_a_declared_key_can_name_its_standard(tmp_path):
    table = f'"{NEW_KEY}" = {{ description = "{DESCRIPTION}", text = true }}'
    spec = _spec(tmp_path, keys_table=table)
    assert validate_spec(spec) == []
    assert type_standards(spec)[NEW_KEY] == TypeStandard(text=True)


def test_a_plain_string_declaration_still_works(tmp_path):
    spec = _spec(tmp_path, keys_table=f'"{NEW_KEY}" = "{DESCRIPTION}"')
    assert validate_spec(spec) == []
    assert NEW_KEY not in type_standards(spec)


def test_a_new_identifier_key_needs_a_prefix_or_a_reason(tmp_path):
    bare = _spec(tmp_path, consumes=ID_KEY, keys_table=f'"{ID_KEY}" = "A ChEMBL id."')
    assert any(ID_KEY in p and "prefix" in p for p in validate_spec(bare))
    for extra in ('prefix = "CHEMBL.COMPOUND"', 'reason = "Not registered anywhere."'):
        table = f'"{ID_KEY}" = {{ description = "A ChEMBL id.", {extra} }}'
        assert validate_spec(_spec(tmp_path, consumes=ID_KEY, keys_table=table)) == []


def test_prefix_and_reason_together_is_a_problem(tmp_path):
    table = f'"{ID_KEY}" = {{ description = "x", prefix = "CHEMBL.COMPOUND", reason = "y" }}'
    problems = validate_spec(_spec(tmp_path, consumes=ID_KEY, keys_table=table))
    assert any(ID_KEY in p and "reason" in p for p in problems)


def test_scaffolded_vocab_carries_standards_and_conforms(tmp_path):
    text = _spec_text(keys_table=f'"{NEW_KEY}" = {{ description = "{DESCRIPTION}", text = true }}')
    spec_path = tmp_path / "weaver.spec.toml"
    spec_path.write_text(text)
    spec = load_spec(spec_path)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=text)
    assert "TYPE_STANDARDS" in (dest / "src" / spec.package / "vocab.py").read_text()
    sys.path.insert(0, str(dest / "src"))
    for name in [m for m in sys.modules if m == spec.package or m.startswith(spec.package + ".")]:
        del sys.modules[name]
    try:
        weaver = __import__(spec.package).build_madin_weaver()
    finally:
        sys.path.remove(str(dest / "src"))
    assert weaver.MANIFEST.type_standards == type_standards(spec)
    assert check_manifest(weaver.MANIFEST, spec) == []
    changed = type(weaver.MANIFEST)(
        **{**weaver.MANIFEST.__dict__, "type_standards": {NEW_KEY: TypeStandard(prefix="x")}}
    )
    assert any("standards" in p for p in check_manifest(changed, spec))


def test_a_no_prefix_reason_reaches_the_manifest(tmp_path):
    table = f'"{ID_KEY}" = {{ description = "x", reason = "Not registered anywhere." }}'
    spec = _spec(tmp_path, consumes=ID_KEY, keys_table=table)
    assert type_standards(spec)[ID_KEY].reason == "Not registered anywhere."


def test_a_partial_declaration_is_a_problem_not_dropped(tmp_path):
    for extra in ('category = "biolink:Drug"', 'text = true, prefix = "CHEMBL.COMPOUND"'):
        table = f'"{ID_KEY}" = {{ description = "A ChEMBL id.", {extra} }}'
        problems = validate_spec(_spec(tmp_path, consumes=ID_KEY, keys_table=table))
        assert any(ID_KEY in p for p in problems), extra
