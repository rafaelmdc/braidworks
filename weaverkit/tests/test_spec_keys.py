"""A weaver can declare the new shared keys it introduces in its spec's ``[keys]`` table.

So a weaver built outside this repository (an add-on, a third-party source) can consume
a key nobody has registered yet without editing ``weaverkit.keys``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from weaverkit.conformance import check_manifest
from weaverkit.index import build_key_rows, declared_keys
from weaverkit.scaffold import scaffold
from weaverkit.spec import WeaverSpec, load_spec, type_descriptions, validate_spec

FIXTURE = Path(__file__).parent / "fixtures" / "valid.weaver.spec.toml"
NEW_KEY = "drug.free_text_name"
DESCRIPTION = "A drug's name as a person writes it: preferred name, brand or synonym."


def _spec_text(keys_table: str | None = None, consumes: str = NEW_KEY) -> str:
    text = FIXTURE.read_text().replace('"ncbi.taxon.id"', f'"{consumes}"')
    if keys_table is not None:
        text += f"\n[keys]\n{keys_table}\n"
    return text


def _spec(tmp_path: Path, **kwargs) -> WeaverSpec:
    path = tmp_path / "weaver.spec.toml"
    path.write_text(_spec_text(**kwargs))
    return load_spec(path)


def _problems(tmp_path: Path, **kwargs) -> list[str]:
    return validate_spec(_spec(tmp_path, **kwargs))


def test_a_declared_key_can_be_consumed(tmp_path):
    assert _problems(tmp_path, keys_table=f'"{NEW_KEY}" = "{DESCRIPTION}"') == []


def test_an_undeclared_unregistered_key_is_still_rejected(tmp_path):
    problems = _problems(tmp_path)
    assert any("not a registered shared key" in p for p in problems)
    assert any("[keys]" in p for p in problems)  # the message says how to fix it


def test_a_key_that_is_already_registered_cannot_be_declared(tmp_path):
    problems = _problems(
        tmp_path, consumes="ncbi.taxon.id", keys_table='"ncbi.taxon.id" = "My own taxon id."'
    )
    assert any("already a registered shared key" in p for p in problems)


def test_a_declared_key_must_be_used(tmp_path):
    table = f'"{NEW_KEY}" = "{DESCRIPTION}"\n"drug.unused" = "Never used."'
    assert any(
        "drug.unused" in p and "no capability" in p for p in _problems(tmp_path, keys_table=table)
    )


def test_a_declared_key_needs_a_description(tmp_path):
    assert any("description" in p for p in _problems(tmp_path, keys_table=f'"{NEW_KEY}" = " "'))


def test_a_declared_key_needs_a_dotted_lowercase_name(tmp_path):
    problems = _problems(tmp_path, consumes="DrugName", keys_table='"DrugName" = "A drug name."')
    assert any("DrugName" in p and "name" in p for p in problems)


def test_the_declared_description_describes_the_key(tmp_path):
    spec = _spec(tmp_path, keys_table=f'"{NEW_KEY}" = "{DESCRIPTION}"')
    assert type_descriptions(spec)[NEW_KEY] == DESCRIPTION


def test_a_scaffolded_weaver_with_a_declared_key_conforms(tmp_path):
    text = _spec_text(keys_table=f'"{NEW_KEY}" = "{DESCRIPTION}"')
    spec_path = tmp_path / "weaver.spec.toml"
    spec_path.write_text(text)
    spec = load_spec(spec_path)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=text)
    sys.path.insert(0, str(dest / "src"))
    for name in [m for m in sys.modules if m == spec.package or m.startswith(spec.package + ".")]:
        del sys.modules[name]
    try:
        module = __import__(spec.package)
        weaver = module.build_madin_weaver()
    finally:
        sys.path.remove(str(dest / "src"))
    assert check_manifest(weaver.MANIFEST, spec) == []


def test_the_key_index_lists_declared_keys_as_shared(tmp_path):
    spec = _spec(tmp_path, keys_table=f'"{NEW_KEY}" = "{DESCRIPTION}"')
    declared = declared_keys([spec])
    assert declared == {NEW_KEY: DESCRIPTION}
    rows = {row.key: row for row in build_key_rows([], declared=declared)}
    assert rows[NEW_KEY].role == "shared"
    assert rows[NEW_KEY].description == DESCRIPTION
