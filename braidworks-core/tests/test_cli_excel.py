"""`braidworks get` takes CSV, TSV and Excel files by column and saves chosen parts (#439)."""

from __future__ import annotations

import io

import braidworks as bw
import pytest
from braidworks.core import cli
from openpyxl import Workbook, load_workbook
from tests.test_api import _registry

WANT = "protein.name,structure.pdb.ids"


@pytest.fixture(autouse=True)
def _patch_discovery(monkeypatch):
    monkeypatch.setattr(cli, "build_registry_from_entry_points", lambda only=None: _registry())


def _get(*argv: str) -> int:
    return cli.main(["get", *argv])


def _expected():
    with bw.Session(registry=_registry()) as session:
        return session.get(["P1", "MISS"], have="protein.query", want=WANT.split(","))


def _values(data: bytes) -> dict[str, list[list]]:
    wb = load_workbook(io.BytesIO(data))
    return {ws.title: [[c.value for c in row] for row in ws.iter_rows()] for ws in wb}


def test_out_csv_writes_the_three_parts(tmp_path, capsys):
    out = tmp_path / "r.csv"
    assert _get("P1", "MISS", "--have", "protein.query", "--want", WANT, "--out", str(out)) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["r.bib", "r.csv", "r.sources.csv"]
    assert out.read_text() == _expected().to_csv()
    assert "r.sources.csv" in capsys.readouterr().err


def test_include_narrows_the_parts(tmp_path):
    out = tmp_path / "r.csv"
    argv = ["P1", "--have", "protein.query", "--want", WANT, "--out", str(out)]
    assert _get(*argv, "--include", "results") == 0
    assert [p.name for p in tmp_path.iterdir()] == ["r.csv"]


def test_out_xlsx_matches_python(tmp_path):
    out = tmp_path / "r.xlsx"
    assert _get("P1", "MISS", "--have", "protein.query", "--want", WANT, "--out", str(out)) == 0
    got = _values(out.read_bytes())
    expected = _values(_expected().to_excel())
    assert got["Results"] == expected["Results"]
    assert [r[0] for r in got["Sources"]] == [r[0] for r in expected["Sources"]]


def test_stdout_is_still_the_table_only(capsys):
    assert _get("P1", "--have", "protein.query", "--want", WANT, "--format", "csv") == 0
    out = capsys.readouterr().out
    assert out == _expected_one_csv()


def _expected_one_csv() -> str:
    with bw.Session(registry=_registry()) as session:
        return session.get(["P1"], have="protein.query", want=WANT.split(",")).to_csv()


def test_xlsx_needs_out(capsys):
    assert _get("P1", "--have", "protein.query", "--want", WANT, "--format", "xlsx") == 2
    assert "--format xlsx needs --out PATH" in capsys.readouterr().err


def test_include_needs_out(capsys):
    assert _get("P1", "--have", "protein.query", "--want", WANT, "--include", "results") == 2
    assert "--include needs --out PATH" in capsys.readouterr().err


def test_column_picks_from_a_csv_with_a_plain_header(tmp_path, capsys):
    source = tmp_path / "in.csv"
    source.write_text("Query,Notes\nP1,x\nMISS,y\n")
    code = _get(
        "--in-file",
        str(source),
        "--column",
        "Query=protein.query",
        "--want",
        WANT,
        "--format",
        "csv",
    )
    assert code == 0
    assert capsys.readouterr().out == _expected().to_csv()


def test_bare_column_takes_in_type_and_sheet_picks_a_sheet(tmp_path, capsys):
    wb = Workbook()
    wb.active.title = "Notes"
    wb.active.append(["nothing here"])
    ws = wb.create_sheet("Data")
    for row in (["Query"], ["P1"], ["MISS"]):
        ws.append(row)
    path = tmp_path / "in.xlsx"
    wb.save(path)
    code = _get(
        "--in-file",
        str(path),
        "--sheet",
        "Data",
        "--column",
        "Query",
        "--in-type",
        "protein.query",
        "--want",
        WANT,
        "--format",
        "csv",
    )
    assert code == 0
    assert capsys.readouterr().out == _expected().to_csv()


def test_formula_warning_goes_to_stderr(tmp_path, capsys):
    wb = Workbook()
    ws = wb.active
    for row in (["Query"], ["P1"], ['=UPPER("miss")']):
        ws.append(row)
    path = tmp_path / "f.xlsx"
    wb.save(path)
    code = _get(
        "--in-file",
        str(path),
        "--column",
        "Query=protein.query",
        "--want",
        WANT,
        "--format",
        "csv",
    )
    assert code == 0
    assert "formula cells in Sheet have no saved value (A3)" in capsys.readouterr().err
