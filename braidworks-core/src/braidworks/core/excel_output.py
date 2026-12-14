"""Export a result as files: the table, where it came from, and its citations (#439).

Three parts — ``results`` (the table), ``sources`` (when it ran, the route, each source
that answered and its version, the references) and ``bib`` (BibTeX) — in CSV, TSV or
Excel. Excel keeps the table and the sources as two sheets of one workbook; CSV and TSV
write them as side-by-side files. Every identifier cell in Excel is text, so Excel does
not turn ``SEPTIN2`` or ``MARCH1`` into dates.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Collection
from datetime import UTC, datetime
from importlib import metadata
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING

from braidworks.core.references import references_bibtex, used_sources

if TYPE_CHECKING:
    from braidworks._result import Result

PARTS = ("results", "sources", "bib")
FORMATS = ("csv", "tsv", "xlsx")
SOURCES_HEADER = ["Source", "Backend", "Version", "Licence", "Citation", "Attribution requirement"]
EXCEL_CELL_LIMIT = 32_767  # characters Excel holds in one cell
LONG_VALUES = "Long values"


def braidworks_version() -> str:
    try:
        return metadata.version("braidworks-core")
    except metadata.PackageNotFoundError:
        return "unknown"


def _joined(types: Collection[str]) -> str:
    return ", ".join(sorted(types))


def sources_rows(result: Result) -> list[list[str]]:
    """Where the result came from, as rows: the same for the sheet and the file."""
    raw = result.raw
    have = sorted({t for braid in result.route for t in braid.from_types})
    rows: list[list[str]] = [
        ["Run started", raw.started_at or "not recorded"],
        ["Run finished", raw.finished_at or "not recorded"],
        ["Braidworks version", braidworks_version()],
        ["Asked", f"{_joined(have)} -> {_joined(result.want)}"],
    ]
    if result.parameters:
        rows.append(["Parameters", json.dumps(result.parameters, sort_keys=True)])
    rows += [[], ["Route"]]
    for braid in result.route:
        for step in braid.steps:
            rows.append(
                [
                    (
                        f"{step.weaver_id}.{step.capability_id}: "
                        f"{_joined(step.input_types)} -> {_joined(step.output_types)}"
                    )
                ]
            )
    rows += [[], ["Sources used"], list(SOURCES_HEADER)]
    by_id = {ref.weaver_id: ref for ref in raw.references}
    for used in used_sources(raw, result.route):
        ref = by_id.get(used.weaver_id)
        rows.append(
            [
                used.weaver_id,
                used.backend,
                used.fingerprint or "not recorded",
                ref.license if ref else "",
                ref.citation if ref else "",
                ref.requirement if ref else "",
            ]
        )
    standards = result.standards
    described = [t for t in result.want if t in standards]
    if described:
        rows += [[], ["Columns"], ["Column", "Prefix", "Category"]]
        for type_id in described:
            standard = standards[type_id]
            kind = "text" if standard.text else standard.category
            rows.append([type_id, standard.prefix, kind])
    rows += [[], ["References"]]
    rows += [[ref.render()] for ref in raw.references]
    return rows


def bibtex_text(result: Result) -> str:
    finished = result.raw.finished_at
    accessed = finished[:10] if finished else datetime.now(UTC).date().isoformat()
    return references_bibtex(
        result.references, braidworks_version=braidworks_version(), accessed=accessed
    )


def _delimited(rows: list[list[str]], delimiter: str) -> str:
    buffer = io.StringIO()
    csv.writer(buffer, delimiter=delimiter, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def _pieces(text: str) -> list[str]:
    """``text`` cut into pieces that each fit one Excel cell."""
    return [text[i : i + EXCEL_CELL_LIMIT] for i in range(0, len(text), EXCEL_CELL_LIMIT)] or [""]


def _append(sheet, values: list) -> None:
    """Add a row whose cells are text: control characters Excel rejects are dropped,
    and a value starting with "=" stays text instead of becoming a formula."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    cleaned = [ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in values]
    sheet.append(cleaned)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def workbook_bytes(
    result: Result,
    *,
    include_results: bool = True,
    include_sources: bool = True,
    curies: bool = False,
) -> bytes:
    """An ``.xlsx`` with a "Results" sheet and/or a "Sources" sheet."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError as exc:
        raise ImportError(
            "writing .xlsx needs openpyxl: pip install 'braidworks-core[excel]'"
        ) from exc
    from braidworks._result import _cell, _export_columns, _export_row

    workbook = Workbook()
    workbook.remove(workbook.active)
    if include_results:
        sheet = workbook.create_sheet("Results")
        rows = result.export_rows(curies=curies)
        columns = _export_columns(rows, result.want)
        _append(sheet, columns)
        long_values: list[list[str]] = []
        for row in rows:
            flat = _export_row(row, columns)
            cells: list[str | None] = []
            for column in columns:
                value = flat.get(column)
                text = _cell(value)
                if len(text) > EXCEL_CELL_LIMIT:
                    items = list(value) if isinstance(value, (list, tuple)) else [value]
                    where = [str(row.get("input", "")), str(row.get("row", "")), column]
                    long_values += [
                        [*where, str(number), str(part), piece]
                        for number, item in enumerate(items, start=1)
                        for part, piece in enumerate(_pieces(_cell(item)), start=1)
                    ]
                    noun = "item" if len(items) == 1 else "items"
                    text = f'({len(items)} {noun}, see sheet "{LONG_VALUES}")'
                cells.append(text if text else None)
            _append(sheet, cells)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for line in sheet.iter_rows(min_row=2):
            for cell in line:
                if cell.value is not None:
                    cell.number_format = "@"
        if long_values:
            extra = workbook.create_sheet(LONG_VALUES)
            _append(extra, ["input", "row", "column", "item", "part", "value"])
            for line in long_values:
                _append(extra, line)
            for cell in extra[1]:
                cell.font = Font(bold=True)
    if include_sources:
        sheet = workbook.create_sheet("Sources")
        for line in sources_rows(result):
            _append(sheet, line)
    finished = result.raw.finished_at
    if finished:
        # openpyxl writes naive datetimes as UTC
        stamp = datetime.fromisoformat(finished).replace(tzinfo=None)
        workbook.properties.created = stamp
        workbook.properties.modified = stamp
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_files(
    result: Result,
    path: str | PathLike,
    *,
    include: Collection[str] = PARTS,
    fmt: str | None = None,
    curies: bool = False,
) -> dict[str, bytes]:
    """The files an export writes, by name, without touching the disk."""
    parts = list(include)
    if not parts:
        raise ValueError("include at least one part: results, sources, bib")
    unknown = [p for p in parts if p not in PARTS]
    if unknown:
        raise ValueError(f"unknown part {', '.join(unknown)}; parts: results, sources, bib")
    target = Path(path)
    kind = (fmt or target.suffix.lstrip(".")).lower()
    if kind not in FORMATS:
        raise ValueError(f"cannot export as {kind or 'no format'!r}; formats: csv, tsv, xlsx")
    stem = target.stem
    files: dict[str, bytes] = {}
    if kind == "xlsx":
        if "results" in parts or "sources" in parts:
            files[f"{stem}.xlsx"] = workbook_bytes(
                result,
                include_results="results" in parts,
                include_sources="sources" in parts,
                curies=curies,
            )
    else:
        delimiter = "," if kind == "csv" else "\t"
        if "results" in parts:
            files[f"{stem}.{kind}"] = result.to_csv(sep=delimiter, curies=curies).encode("utf-8")
        if "sources" in parts:
            files[f"{stem}.sources.{kind}"] = _delimited(sources_rows(result), delimiter).encode(
                "utf-8"
            )
    if "bib" in parts:
        files[f"{stem}.bib"] = bibtex_text(result).encode("utf-8")
    return files


def write_files(directory: str | PathLike, files: dict[str, bytes]) -> list[Path]:
    """Write ``export_files`` output into ``directory``; the paths, sorted."""
    folder = Path(directory)
    written = []
    for name, data in files.items():
        out = folder / name
        out.write_bytes(data)
        written.append(out)
    return sorted(written)
