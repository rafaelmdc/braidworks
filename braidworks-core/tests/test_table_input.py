"""CSV, TSV and Excel input, read the same way by choosing columns (#439)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from braidworks.core.table_input import read_table_rows, table_layout, table_sheets
from openpyxl import Workbook

GENE = {"Gene": "gene.symbol"}


def _xlsx(path: Path, sheets: dict[str, list[list]], formats: dict | None = None) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    for (sheet, cell), fmt in (formats or {}).items():
        wb[sheet][cell].number_format = fmt
    wb.save(path)
    return path


def test_date_cells_come_back_as_excel_shows_them(tmp_path):
    path = _xlsx(
        tmp_path / "genes.xlsx",
        {"Sheet1": [["Gene"], [date(2026, 9, 2)], [date(2026, 3, 1)], ["TP53"]]},
        {("Sheet1", "A2"): "d-mmm", ("Sheet1", "A3"): "d-mmm"},
    )
    rows = read_table_rows(path, columns=GENE).rows
    assert [r["gene.symbol"] for r in rows] == ["2-Sep", "1-Mar", "TP53"]


def test_dates_in_other_formats_follow_their_format(tmp_path):
    path = _xlsx(
        tmp_path / "d.xlsx",
        {"S": [["Gene"], [date(2026, 9, 2)], [date(2026, 12, 1)]]},
        {("S", "A2"): "mmm-yy", ("S", "A3"): "yyyy-mm-dd"},
    )
    assert [r["gene.symbol"] for r in read_table_rows(path, columns=GENE).rows] == [
        "Sep-26",
        "2026-12-01",
    ]


def test_whole_numbers_lose_the_point_and_decimals_stay(tmp_path):
    path = _xlsx(tmp_path / "n.xlsx", {"S": [["Taxon"], [9606.0], [0.25], [562]]})
    rows = read_table_rows(path, columns={"Taxon": "ncbi.taxon.id"}).rows
    assert [r["ncbi.taxon.id"] for r in rows] == ["9606", "0.25", "562"]


def test_whitespace_and_nbsp_are_stripped_and_blank_cells_skipped(tmp_path):
    path = _xlsx(
        tmp_path / "w.xlsx",
        {"S": [["Accession"], [" P04637 "], ["  "], [None], ["P69905"]]},
    )
    rows = read_table_rows(path, columns={"Accession": "protein.uniprot.accession"}).rows
    assert rows == [
        {"protein.uniprot.accession": "P04637"},
        {"protein.uniprot.accession": "P69905"},
    ]


def test_uncalculated_formulas_are_blank_and_warned(tmp_path):
    path = _xlsx(
        tmp_path / "f.xlsx",
        {
            "Sheet1": [
                ["Id", "Gene"],
                ["1", "TP53"],
                ["2", '=A3&"x"'],
                ["3", "BRCA1"],
                ["4", "MDM2"],
                ["5", "EGFR"],
                ["6", "=UPPER(A7)"],
            ]
        },
    )
    table = read_table_rows(path, columns=GENE)
    assert [r["gene.symbol"] for r in table.rows] == ["TP53", "BRCA1", "MDM2", "EGFR"]
    assert table.warnings == [
        "2 formula cells in Sheet1 have no saved value (B3, B7); they were read as blank"
    ]


def test_missing_sheet_or_column_names_what_exists(tmp_path):
    path = _xlsx(tmp_path / "m.xlsx", {"Data": [["Gene", "Taxon"], ["TP53", 9606]], "Notes": [[]]})
    with pytest.raises(ValueError, match="sheets: Data, Notes"):
        read_table_rows(path, sheet="Results", columns=GENE)
    with pytest.raises(ValueError, match="columns: Gene, Taxon"):
        read_table_rows(path, columns={"Symbol": "gene.symbol"})


def test_header_of_type_ids_works_without_columns(tmp_path):
    path = _xlsx(tmp_path / "t.xlsx", {"S": [["gene.symbol"], ["TP53"]]})
    assert read_table_rows(path).rows == [{"gene.symbol": "TP53"}]
    csv = tmp_path / "t.csv"
    csv.write_text("gene.symbol\nTP53\n")
    assert read_table_rows(csv).rows == [{"gene.symbol": "TP53"}]


def test_csv_and_tsv_take_the_same_column_choice(tmp_path):
    (tmp_path / "a.csv").write_text("Gene,Notes\nTP53,x\n")
    (tmp_path / "a.tsv").write_text("Gene\tNotes\nTP53\tx\n")
    xlsx = _xlsx(tmp_path / "a.xlsx", {"S": [["Gene"], ["TP53"]]})
    for path in (tmp_path / "a.csv", tmp_path / "a.tsv", xlsx):
        assert read_table_rows(path, columns=GENE).rows == [{"gene.symbol": "TP53"}]


def test_bytes_need_a_format_and_layout_lists_sheets(tmp_path):
    path = _xlsx(tmp_path / "l.xlsx", {"Data": [["Gene", "Taxon"]], "Notes": [["x"]]})
    data = path.read_bytes()
    assert table_layout(data, fmt="xlsx") == [("Data", ["Gene", "Taxon"]), ("Notes", ["x"])]
    assert read_table_rows(b"Gene\nTP53\n", fmt="csv", columns=GENE).rows == [
        {"gene.symbol": "TP53"}
    ]
    assert table_layout(b"Gene,Taxon\nTP53,9606\n", fmt="csv") == [("", ["Gene", "Taxon"])]
    with pytest.raises(ValueError, match="csv, tsv or xlsx"):
        read_table_rows(b"x", columns=GENE)


def test_get_reads_a_table_path_by_column(tmp_path):
    from braidworks import _session

    path = _xlsx(tmp_path / "ids.xlsx", {"S": [["Name", "Other"], ["Escherichia coli", "x"]]})
    rows, typed = _session._input_rows(path, "organism.scientific_name", sheet="S", column="Name")
    assert rows == [{"organism.scientific_name": "Escherichia coli"}] and typed
    rows, _ = _session._input_rows(path, None, columns={"Name": "organism.scientific_name"})
    assert rows == [{"organism.scientific_name": "Escherichia coli"}]
    csv = tmp_path / "ids.csv"
    csv.write_text("Name,Other\nEscherichia coli,x\n")
    rows, _ = _session._input_rows(csv, "organism.scientific_name", column="Name")
    assert rows == [{"organism.scientific_name": "Escherichia coli"}]


def test_sheet_and_column_only_apply_to_a_file():
    from braidworks import _session

    with pytest.raises(TypeError, match="only apply to a file"):
        _session._input_rows(["a"], "x", sheet="S")


def test_a_file_that_is_not_a_workbook_is_a_plain_error(tmp_path):
    fake = tmp_path / "export.xlsx"
    fake.write_text("<html>not a workbook</html>")
    with pytest.raises(ValueError, match="not an .xlsx workbook"):
        read_table_rows(fake, columns=GENE)
    with pytest.raises(ValueError, match="not an .xlsx workbook"):
        table_layout(b"not a zip", fmt="xlsx")


def test_workbooks_are_closed_after_reading(tmp_path, monkeypatch):
    import openpyxl

    path = _xlsx(tmp_path / "g.xlsx", {"S": [["Gene"], ["TP53"]]})
    opened = []
    real = openpyxl.load_workbook

    def spy(*args, **kwargs):
        wb = real(*args, **kwargs)
        opened.append(wb)
        closes = []
        original = wb.close
        wb.close = lambda: (closes.append(1), original())[1]
        wb._test_closes = closes
        return wb

    monkeypatch.setattr(openpyxl, "load_workbook", spy)
    read_table_rows(path, columns=GENE)
    table_layout(path)
    table_sheets(path)
    assert opened and all(wb._test_closes for wb in opened)


def test_sheets_count_rows_and_list_unsaved_formulas_per_column(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    for row in [["Gene", "Taxon"], ["TP53", "=1+1"], ["", ""], ["BRCA1", "9606"]]:
        ws.append(row)
    wb.save(tmp_path / "f.xlsx")
    (sheet,) = table_sheets(tmp_path / "f.xlsx")
    assert (sheet.name, sheet.header, sheet.rows) == ("S", ["Gene", "Taxon"], 2)
    assert sheet.unsaved == {"Taxon": ["B2"]}
    (csv_sheet,) = table_sheets(b"Gene\nTP53\n\nBRCA1\n", fmt="csv")
    assert (csv_sheet.name, csv_sheet.rows, csv_sheet.unsaved) == ("", 2, {})
