"""Read input rows from a CSV, TSV or Excel file, the same way for all three (#439).

The caller says which column holds which type (``columns={"Gene": "gene.symbol"}``),
or the header row names types itself, as ``read_input_rows`` has always required.
Excel cells are read as the text a person sees in Excel: a gene symbol that Excel
turned into a date comes back as ``2-Sep``, so name resolution can still recognise it.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time
from os import PathLike
from pathlib import Path
from typing import Any, Literal

from braidworks.core.inputs import read_input_rows

Format = Literal["csv", "tsv", "xlsx"]
_FORMATS = ("csv", "tsv", "xlsx")


@dataclass
class TableRows:
    """The rows read, as ``{type: value}``, and anything the reader had to warn about."""

    rows: list[dict[str, str]]
    warnings: list[str] = field(default_factory=list)


def _format_of(source: str | PathLike | bytes, fmt: str | None) -> str:
    if fmt is None and not isinstance(source, bytes):
        suffix = Path(source).suffix.lower().lstrip(".")
        fmt = {"txt": "tsv"}.get(suffix, suffix)
    if fmt not in _FORMATS:
        raise ValueError(
            f"cannot tell the file's format; give fmt= as csv, tsv or xlsx (got {fmt!r})"
        )
    return fmt


def _text(source: str | PathLike | bytes) -> str:
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    return data.decode("utf-8-sig")


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _pick(
    header: list[str], records: Iterable[list[str]], columns: Mapping[str, str]
) -> list[dict[str, str]]:
    missing = [name for name in columns if name not in header]
    if missing:
        raise ValueError(
            f"no column {', '.join(repr(m) for m in missing)}; columns: {', '.join(header)}"
        )
    where = {name: header.index(name) for name in columns}
    rows = []
    for record in records:
        row = {
            columns[name]: value
            for name, index in where.items()
            if index < len(record) and (value := record[index])
        }
        if row:
            rows.append(row)
    return rows


# --- CSV / TSV -----------------------------------------------------------------


def _delimited(
    source: str | PathLike | bytes,
    delimiter: str,
    columns: Mapping[str, str] | None,
    input_type: str | None,
) -> TableRows:
    text = _text(source)
    if not columns:
        return TableRows(
            read_input_rows(io.StringIO(text), input_type=input_type, delimiter=delimiter)
        )
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    lines = ([_clean(cell) for cell in line] for line in reader)
    header = next((line for line in lines if any(line)), [])
    return TableRows(_pick(header, lines, columns))


# --- Excel ---------------------------------------------------------------------

_DATE_TOKEN = re.compile(r"yyyy|yy|mmmm|mmm|mm|m|dd|d", re.IGNORECASE)


def _date_text(value: date, number_format: str) -> str:
    """A date as Excel shows it under ``number_format`` (day/month/year formats)."""
    fmt = re.sub(r"\[[^\]]*\]", "", number_format.split(";")[0]).strip()
    if isinstance(value, datetime) and value.time() != time(0) or re.search(r"[hHsS]", fmt):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    day = value.date() if isinstance(value, datetime) else value
    if not _DATE_TOKEN.search(fmt) or fmt.lower() == "general":
        return day.isoformat()
    parts = {
        "yyyy": f"{day.year:04d}",
        "yy": f"{day.year % 100:02d}",
        "mmmm": day.strftime("%B"),
        "mmm": day.strftime("%b"),
        "mm": f"{day.month:02d}",
        "m": str(day.month),
        "dd": f"{day.day:02d}",
        "d": str(day.day),
    }
    return _DATE_TOKEN.sub(
        lambda m: parts[m.group(0).lower()], fmt.replace("\\", "").replace('"', "")
    )


def _cell_text(value: Any, number_format: str) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (date, datetime)):
        return _date_text(value, number_format or "General")
    return _clean(value)


def _load(source: str | PathLike | bytes, *, data_only: bool):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ImportError(
            "reading .xlsx needs openpyxl: pip install 'braidworks-core[excel]'"
        ) from exc
    from zipfile import BadZipFile

    from openpyxl.utils.exceptions import InvalidFileException

    handle = io.BytesIO(source) if isinstance(source, bytes) else source
    try:
        return load_workbook(handle, read_only=True, data_only=data_only)
    except (BadZipFile, InvalidFileException, KeyError) as exc:
        raise ValueError(
            "this file is not an .xlsx workbook (is it encrypted, an old .xls, or another "
            "format saved with an .xlsx name?)"
        ) from exc


@contextmanager
def _open_both(source: str | PathLike | bytes):
    """The workbook's saved values and its formulas, closed afterwards.

    Read-only workbooks keep their file open until closed, which locks it on Windows.
    """
    values = _load(source, data_only=True)
    try:
        formulas = _load(source, data_only=False)
        try:
            yield values, formulas
        finally:
            formulas.close()
    finally:
        values.close()


def _scan(ws, raw) -> tuple[list[str], list[list[str]], list[tuple[int, str]]]:
    """Header, data rows, and (column index, cell) of formulas never calculated."""
    header: list[str] | None = None
    records: list[list[str]] = []
    unsaved: list[tuple[int, str]] = []
    for value_row, formula_row in zip(ws.iter_rows(), raw.iter_rows()):
        texts = [_cell_text(c.value, getattr(c, "number_format", "General")) for c in value_row]
        for index, (cell, source_cell) in enumerate(zip(value_row, formula_row)):
            if (
                cell.value is None
                and isinstance(source_cell.value, str)
                and source_cell.value.startswith("=")
            ):
                unsaved.append((index, source_cell.coordinate))
        if header is None:
            if any(texts):
                header = texts
                unsaved.clear()  # a formula above or in the header is not data
            continue
        records.append(texts)
    return header or [], records, unsaved


def _sheet(workbook, name: str | None):
    if name is None:
        return workbook.worksheets[0]
    if name not in workbook.sheetnames:
        raise ValueError(f"no sheet {name!r}; sheets: {', '.join(workbook.sheetnames)}")
    return workbook[name]


def _workbook(
    source: str | PathLike | bytes,
    sheet: str | None,
    columns: Mapping[str, str] | None,
    input_type: str | None,
) -> TableRows:
    with _open_both(source) as (values, formulas):
        ws = _sheet(values, sheet)
        title = ws.title
        header, records, unsaved = _scan(ws, _sheet(formulas, sheet))
    if not columns:
        if input_type:
            raise ValueError(
                f"say which column holds the {input_type} values (column=); "
                f"columns: {', '.join(header)}"
            )
        names = [name for name in header if name]
        if len(set(names)) != len(names):
            raise ValueError("input header contains duplicate type-ids")
        columns = {name: name for name in names}
    rows = _pick(header, records, columns)
    chosen = {header.index(name) for name in columns}
    blanks = [coordinate for index, coordinate in unsaved if index in chosen]
    warnings = []
    if blanks:
        warnings.append(
            f"{len(blanks)} formula cells in {title} have no saved value "
            f"({', '.join(blanks)}); they were read as blank"
        )
    return TableRows(rows, warnings)


# --- entry points --------------------------------------------------------------


def read_table_rows(
    source: str | PathLike | bytes,
    *,
    fmt: Format | None = None,
    sheet: str | None = None,
    columns: Mapping[str, str] | None = None,
    input_type: str | None = None,
) -> TableRows:
    """Rows of ``{type: value}`` from a CSV, TSV or Excel file (path or bytes).

    ``columns`` maps header names to types; without it the header must name types.
    ``input_type`` without ``columns`` reads a CSV/TSV as one value per line.
    ``sheet`` picks an Excel sheet (default: the first).
    """
    kind = _format_of(source, fmt)
    if kind == "xlsx":
        return _workbook(source, sheet, columns, input_type)
    if sheet is not None:
        raise ValueError("sheet= only applies to .xlsx files")
    return _delimited(source, "," if kind == "csv" else "\t", columns, input_type)


@dataclass(frozen=True)
class SheetLayout:
    """One sheet (``name`` is ``""`` for CSV/TSV): its header, how many data rows it has,
    and per header the formula cells Excel never calculated (read as blank)."""

    name: str
    header: list[str]
    rows: int
    unsaved: dict[str, list[str]] = field(default_factory=dict)


def table_sheets(source: str | PathLike | bytes, fmt: Format | None = None) -> list[SheetLayout]:
    """Each sheet's header, row count and unsaved formula cells, for choosing columns."""
    kind = _format_of(source, fmt)
    if kind != "xlsx":
        reader = csv.reader(io.StringIO(_text(source)), delimiter="," if kind == "csv" else "\t")
        lines = [[_clean(c) for c in line] for line in reader if any(c.strip() for c in line)]
        return [SheetLayout("", lines[0] if lines else [], max(0, len(lines) - 1))]
    sheets = []
    with _open_both(source) as (values, formulas):
        for ws in values.worksheets:
            header, records, unsaved = _scan(ws, formulas[ws.title])
            blanks: dict[str, list[str]] = {}
            for index, coordinate in unsaved:
                if index < len(header) and header[index]:
                    blanks.setdefault(header[index], []).append(coordinate)
            rows = sum(1 for record in records if any(record))
            sheets.append(SheetLayout(ws.title, header, rows, blanks))
    return sheets


def table_layout(
    source: str | PathLike | bytes, fmt: Format | None = None
) -> list[tuple[str, list[str]]]:
    """Each sheet's name (``""`` for CSV/TSV) and header row, for choosing columns."""
    return [(sheet.name, sheet.header) for sheet in table_sheets(source, fmt)]
