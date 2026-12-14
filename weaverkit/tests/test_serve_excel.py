"""The browser takes CSV, TSV and Excel by column and downloads chosen parts (#439)."""

import base64
import io
import zipfile

from openpyxl import Workbook, load_workbook
from test_serve_parameters import QUERY, SYMBOL, client_for

pytest_plugins = ["test_serve_parameters"]


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _workbook(sheets: dict[str, list[list]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _run(client, batch):
    body = {"batch": batch, "want": [SYMBOL], "params": {"resolve": {"organism": "9606"}}}
    return client.post("/api/run", json=body).json()


def _symbols(payload):
    return [row.get(SYMBOL) for row in payload["rows"]]


def test_layout_lists_sheets_and_headers(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    data = _workbook({"Data": [["Gene", "Notes"], ["TP53", "x"]], "Other": [["a"]]})
    got = client.post("/api/table/layout", json={"data": _b64(data), "fmt": "xlsx"}).json()
    assert got == {
        "ok": True,
        "sheets": [
            {"name": "Data", "header": ["Gene", "Notes"], "rows": 1, "unsaved": {}},
            {"name": "Other", "header": ["a"], "rows": 0, "unsaved": {}},
        ],
    }
    csv_layout = client.post(
        "/api/table/layout", json={"data": _b64(b"Gene,Notes\nTP53,x\n"), "fmt": "csv"}
    ).json()
    assert csv_layout["sheets"] == [
        {"name": "", "header": ["Gene", "Notes"], "rows": 1, "unsaved": {}}
    ]


def test_layout_names_formula_cells_with_no_saved_value(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    data = _workbook({"Data": [["Gene", "Calc"], ["TP53", "=1+1"], ["BRCA1", "=2+2"]]})
    got = client.post("/api/table/layout", json={"data": _b64(data), "fmt": "xlsx"}).json()
    assert got["sheets"][0]["unsaved"] == {"Calc": ["B2", "B3"]}
    assert got["sheets"][0]["rows"] == 2


def test_xlsx_and_csv_batches_match_pasted_ids(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    pasted = _run(client, {"text": "TP53\nBRCA1", "format": "lines", "input_type": QUERY})
    data = _workbook({"Notes": [["x"]], "Data": [["Gene", "Notes"], ["TP53", "a"], ["BRCA1", "b"]]})
    xlsx = _run(
        client,
        {
            "format": "xlsx",
            "data": _b64(data),
            "sheet": "Data",
            "columns": {"Gene": QUERY},
            "name": "genes.xlsx",
        },
    )
    csv = _run(
        client,
        {
            "format": "csv",
            "text": "Gene,Notes\nTP53,a\nBRCA1,b\n",
            "columns": {"Gene": QUERY},
            "name": "genes.csv",
        },
    )
    assert pasted["ok"] and xlsx["ok"] and csv["ok"]
    assert _symbols(xlsx) == _symbols(pasted) == _symbols(csv)
    body = {
        "batch": {
            "format": "xlsx",
            "data": _b64(data),
            "sheet": "Data",
            "columns": {"Gene": QUERY},
            "name": "genes.xlsx",
        },
        "want": [SYMBOL],
    }
    command = client.post("/api/code", json=body).json()["artifacts"]["cli_weave"]
    assert "--in-file genes.xlsx" in command and "--sheet Data" in command
    assert f"--column Gene={QUERY}" in command
    python = client.post("/api/code", json=body).json()["artifacts"]["python"]
    assert "Path('genes.xlsx')" in python and "sheet='Data'" in python
    assert f"columns={{'Gene': '{QUERY}'}}" in python
    assert "'TP53'" not in python  # read from the file, not written out


def test_xlsx_with_typed_header_and_null_columns_gives_code(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    data = _workbook({"Data": [[QUERY], ["TP53"]]})
    batch = {"format": "xlsx", "data": _b64(data), "columns": None, "name": "g.xlsx"}
    got = client.post("/api/code", json={"batch": batch, "want": [SYMBOL]}).json()
    assert got["ok"], got
    assert "--column" not in got["artifacts"]["cli_weave"]
    assert "--in-file g.xlsx" in got["artifacts"]["cli_weave"]
    assert "Path('g.xlsx')" in got["artifacts"]["python"]


def test_export_gives_one_file_or_a_zip(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    payload = _run(client, {"text": "TP53", "format": "lines", "input_type": QUERY})
    token = payload["export_token"]
    one = client.post("/api/export", json={"token": token, "fmt": "csv", "include": ["results"]})
    assert one.status_code == 200
    assert one.headers["content-disposition"].endswith('filename="results.csv"')
    assert one.text == payload["exports"]["csv"]
    bundle = client.post(
        "/api/export", json={"token": token, "fmt": "csv", "include": ["results", "sources", "bib"]}
    )
    assert bundle.headers["content-disposition"].endswith('filename="results.zip"')
    names = sorted(zipfile.ZipFile(io.BytesIO(bundle.content)).namelist())
    assert names == ["results.bib", "results.csv", "results.sources.csv"]
    workbook = client.post(
        "/api/export", json={"token": token, "fmt": "xlsx", "include": ["results", "sources"]}
    )
    assert load_workbook(io.BytesIO(workbook.content)).sheetnames == ["Results", "Sources"]


def test_export_rejects_an_unknown_token_or_part(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    gone = client.post("/api/export", json={"token": "nope", "fmt": "csv", "include": ["results"]})
    assert gone.status_code == 404
    payload = _run(client, {"text": "TP53", "format": "lines", "input_type": QUERY})
    bad = client.post(
        "/api/export", json={"token": payload["export_token"], "fmt": "csv", "include": ["x"]}
    )
    assert bad.status_code == 400 and "results, sources, bib" in bad.json()["error"]


def test_a_file_that_is_not_a_workbook_gets_a_plain_message(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    layout = client.post("/api/table/layout", json={"data": _b64(b"<html></html>"), "fmt": "xlsx"})
    assert layout.status_code == 400
    assert "not an .xlsx workbook" in layout.json()["error"]
    run = _run(
        client, {"format": "xlsx", "data": _b64(b"<html></html>"), "columns": {"Gene": QUERY}}
    )
    assert not run["ok"] and "not an .xlsx workbook" in run["error"]


def test_export_and_payload_carry_curies(monkeypatch, recording_registry):
    from braidworks.core import TypeStandard, catalog

    monkeypatch.setattr(catalog, "type_standards", lambda reg: {SYMBOL: TypeStandard("SYM")})
    client = client_for(monkeypatch, recording_registry[0])
    payload = _run(client, {"text": "TP53", "format": "lines", "input_type": QUERY})
    assert payload["prefixes"] == {SYMBOL: "SYM"}
    body = {"token": payload["export_token"], "fmt": "csv", "include": ["results"]}
    assert "SYM:" not in client.post("/api/export", json=body).text
    assert "SYM:" in client.post("/api/export", json={**body, "curies": True}).text
    as_json = client.post("/api/export", json={**body, "fmt": "json", "curies": True})
    assert as_json.headers["content-disposition"].endswith('filename="results.json"')
    assert as_json.json()["rows"][0][SYMBOL].startswith("SYM:")


def test_export_can_be_an_ro_crate(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    payload = _run(client, {"text": "TP53", "format": "lines", "input_type": QUERY})
    body = {"token": payload["export_token"], "fmt": "csv", "include": ["results"], "crate": True}
    crate = client.post("/api/export", json=body)
    assert crate.headers["content-disposition"].endswith('filename="results.crate.zip"')
    names = sorted(zipfile.ZipFile(io.BytesIO(crate.content)).namelist())
    assert names == ["results.csv", "ro-crate-metadata.json"]


def test_report_downloads_as_html(monkeypatch, recording_registry):
    client = client_for(monkeypatch, recording_registry[0])
    payload = _run(client, {"text": "TP53", "format": "lines", "input_type": QUERY})
    got = client.post("/api/report", json={"token": payload["export_token"]})
    assert got.status_code == 200
    assert got.headers["content-disposition"].endswith('filename="report.html"')
    assert "2. Run results" in got.text
    gone = client.post("/api/report", json={"token": "nope"})
    assert gone.status_code == 404
