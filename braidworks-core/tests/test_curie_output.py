"""Results can be written with identifiers as CURIEs, in Python and the CLI (#442)."""

from __future__ import annotations

import io
from dataclasses import replace

import braidworks as bw
import pytest
from braidworks.core import TypeStandard, cli
from braidworks.core.registry import BraidRegistry
from openpyxl import load_workbook
from tests.test_api import DOWN_CAP, UP_CAP, ClosingWeaver, _down, _up

WANT = ["protein.name", "structure.pdb.ids"]
STANDARDS = {
    "structure.pdb.ids": TypeStandard(prefix="pdb"),
    "protein.name": TypeStandard(text=True),
    "protein.query": TypeStandard(text=True),
    "protein.uniprot.accession": TypeStandard(reason="Test key with no registered prefix."),
}


def _registry() -> BraidRegistry:
    reg = BraidRegistry()
    reg.register(ClosingWeaver(_up, capability=UP_CAP, weaver_id="uniprot"))
    down = ClosingWeaver(_down, capability=DOWN_CAP, weaver_id="pdbe")
    down._manifest = replace(down.MANIFEST, type_standards=STANDARDS)
    reg.register(down)
    return reg


@pytest.fixture
def result():
    with bw.Session(registry=_registry()) as s:
        yield s.get(["P1"], have="protein.query", want=WANT)


def test_csv_writes_curies_only_when_asked(result):
    assert "pdb:ACC_P1-1" in result.to_csv(curies=True)
    assert "pdb:" not in result.to_csv()
    assert result.to_csv(curies=True).splitlines()[1].startswith("P1,")  # input stays


def test_rows_stay_raw(result):
    result.to_csv(curies=True)
    assert result.rows[0]["structure.pdb.ids"] == ["ACC_P1-1", "ACC_P1-2"]


def test_json_pandas_and_excel_follow_the_option(result):
    assert result.to_json(curies=True)["rows"][0]["structure.pdb.ids"][0] == "pdb:ACC_P1-1"
    assert result.to_json()["rows"][0]["structure.pdb.ids"][0] == "ACC_P1-1"
    sheet = load_workbook(io.BytesIO(result.to_excel(curies=True)))["Results"]
    assert any("pdb:ACC_P1-1" in str(c.value) for row in sheet.iter_rows() for c in row)


def test_save_passes_the_option(result, tmp_path):
    result.save(tmp_path / "r.csv", include=["results"], curies=True)
    assert "pdb:ACC_P1-1" in (tmp_path / "r.csv").read_text()


def test_sources_list_each_columns_standard(result, tmp_path):
    result.save(tmp_path / "r.csv", include=["sources"])
    text = (tmp_path / "r.sources.csv").read_text()
    assert "structure.pdb.ids,pdb," in text
    assert "protein.name,,text" in text


@pytest.fixture
def _cli_registry(monkeypatch):
    monkeypatch.setattr(cli, "build_registry_from_entry_points", lambda only=None: _registry())


def test_cli_get_curies(_cli_registry, capsys):
    argv = ["get", "P1", "--have", "protein.query", "--want", ",".join(WANT), "--format", "csv"]
    assert cli.main([*argv, "--curies"]) == 0
    assert "pdb:ACC_P1-1" in capsys.readouterr().out
    assert cli.main(argv) == 0
    assert "pdb:" not in capsys.readouterr().out


def test_cli_keys_shows_prefix(_cli_registry, capsys):
    assert cli.main(["keys"]) == 0
    out = capsys.readouterr().out
    assert "structure.pdb.ids" in out and "prefix: pdb" in out


def test_cli_keys_says_why_a_key_has_no_prefix(_cli_registry, capsys):
    assert cli.main(["keys"]) == 0
    out = capsys.readouterr().out
    assert "prefix: none registered (Test key with no registered prefix.)" in out
