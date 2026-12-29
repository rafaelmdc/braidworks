"""``Result``: what :func:`braidworks.get` returns — a table with honest outcomes.

One row per input (or per expanded child), labelled by the value the caller supplied.
The same row schema backs ``rows``, ``to_csv`` and ``to_pandas``, so every export of
one result agrees. The engine's full :class:`ExecutionResult` stays on ``raw``.
"""

from __future__ import annotations

import csv
import html
import io
import json
from collections.abc import Iterable, Iterator
from os import PathLike
from pathlib import Path
from typing import Any

from braidworks.core.braid import Braid
from braidworks.core.executor import ExecutionError, ExecutionResult, ReviewQueueItem
from braidworks.core.listing import Listing, describe_size
from braidworks.core.outcomes import (
    execution_records,
    missing_reasons,
    route_identity,
    route_inputs,
    route_producers,
)
from braidworks.core.query import PreparedQuery
from braidworks.core.references import Reference, format_references
from braidworks.core.result import WeaveStatus
from braidworks.core.review import ReviewDecision
from braidworks.core.strand import entity_key

STATUSES = ("resolved", "unresolved", "review", "error")


def _cell(value: Any) -> str:
    """Flatten one value for a text table: lists join with ``; ``, mappings as JSON."""
    if isinstance(value, (list, tuple)):
        return "; ".join(_cell(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return "" if value is None else str(value)


def _shown(row: dict[str, Any], type_id: str, width: int | None = None) -> str:
    """A cell for people: the value, plus "(25 of 321)" / "(25+)" for a partial list."""
    value = row.get(type_id)
    text = _cell(value)
    if width is not None and len(text) > width:
        text = text[: width - 1] + "…"
    if isinstance(value, Listing) and not value.complete:
        text += f" ({describe_size(value)})"
    return text


# --------------------------------------------------------------------------- #
# the row schema, shared by Result and the command line
# --------------------------------------------------------------------------- #
def sources_text(completion: list[dict[str, Any]]) -> str:
    """Which backend of each source answered a row, and why it fell back (#447):
    ``"ncbi: local; bacdive: api (local: no match)"``."""
    seen: dict[tuple[str, str, str], None] = {}
    for step in completion:
        if step.get("status") == "skipped" or not step.get("backend"):
            continue
        weaver = step.get("weaver_id") or step["capability_id"].split(".")[0]
        seen.setdefault((weaver, step["backend"], step.get("fallback", "")), None)
    return "; ".join(
        f"{weaver}: {backend}" + (f" ({why})" if why else "") for weaver, backend, why in seen
    )


def record_row(
    record: dict[str, Any],
    want: list[str],
    producers: dict[str, list[tuple[str, str]]] | None = None,
    inputs: dict[str, frozenset[str]] | None = None,
) -> dict[str, Any]:
    """One engine record as a row: input, row, parent?, status, wanted types, missing.

    With the route's ``producers``, a resolved or error row that lacks a field also
    gets ``why_missing`` (``{field: reason}``).
    """
    row: dict[str, Any] = {"input": record["entity"], "row": record["source_row"]}
    if "parent" in record:
        row["parent"] = record["parent"]
    row["status"] = record["status"]
    if record.get("matched"):
        row["matched"] = dict(record["matched"])
    for type_id in want:
        row[type_id] = record["values"].get(type_id)
    row["missing"] = list(record["missing"])
    reasons = missing_reasons(record, producers or {}, inputs)
    if reasons:
        row["why_missing"] = reasons
    sources = sources_text(record.get("completion", []))
    if sources:
        row["sources"] = sources
    return row


def row_columns(rows: list[dict[str, Any]], want: list[str]) -> list[str]:
    """Row keys in display order: input, row, parent (if expanded), status, wanted, missing."""
    has_parent = any("parent" in row for row in rows)
    has_reasons = any("why_missing" in row for row in rows)
    has_matched = any("matched" in row for row in rows)
    has_sources = any("sources" in row for row in rows)
    return [
        "input",
        "row",
        *(["parent"] if has_parent else []),
        "status",
        *(["matched"] if has_matched else []),
        *want,
        "missing",
        *(["why_missing"] if has_reasons else []),
        *(["sources"] if has_sources else []),
    ]


def _export_columns(rows: list[dict[str, Any]], want: list[str]) -> list[str]:
    """``row_columns`` plus ``<type>.total`` after each sized list, for flat exports."""
    sized = {t for t in want for row in rows if isinstance(row.get(t), Listing)}
    out: list[str] = []
    for column in row_columns(rows, want):
        out.append(column)
        if column in sized:
            out.append(f"{column}.total")
    return out


def matched_text(matched: dict[str, Any] | None) -> str:
    """``matched`` as one cell: ``field=value`` pairs, ``; ``-separated."""
    return "; ".join(f"{field}={_cell(value)}" for field, value in (matched or {}).items())


def reasons_text(reasons: dict[str, str] | None) -> str:
    """``why_missing`` as one cell: fields sharing a reason are grouped, ``; ``-separated."""
    grouped: dict[str, list[str]] = {}
    for field, reason in (reasons or {}).items():
        grouped.setdefault(reason, []).append(field)
    return "; ".join(f"{', '.join(fields)}: {reason}" for reason, fields in grouped.items())


def _export_row(row: dict[str, Any], columns: list[str]) -> dict[str, Any]:
    flat = dict(row)
    if "why_missing" in columns:
        flat["why_missing"] = reasons_text(row.get("why_missing")) or None
    if "matched" in columns:
        flat["matched"] = matched_text(row.get("matched")) or None
    for column in columns:
        if column.endswith(".total") and column not in row:
            value = row.get(column[: -len(".total")])
            flat[column] = value.total if isinstance(value, Listing) else None
    return flat


def rows_csv(rows: list[dict[str, Any]], want: list[str], *, sep: str = ",") -> str:
    """The rows as CSV (or TSV with ``sep="\\t"``), with a ``.total`` per sized list."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=sep, lineterminator="\n")
    columns = _export_columns(rows, want)
    writer.writerow(columns)
    for row in rows:
        flat = _export_row(row, columns)
        writer.writerow([_cell(flat.get(column)) for column in columns])
    return buffer.getvalue()


def rows_summary(rows: list[dict[str, Any]], inputs: int) -> str:
    """One line of counts: inputs, resolved, unresolved, need review, errors."""
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return (
        f"{inputs} input{'s' if inputs != 1 else ''} · {counts['resolved']} resolved · "
        f"{counts['unresolved']} unresolved · {counts['review']} need review · "
        f"{counts['error']} error{'s' if counts['error'] != 1 else ''}"
    )


class ReviewItem:
    """One row paused for a human decision; record it, then call ``result.resume()``.

    ``ambiguous`` rows need :meth:`choose` (pick a numbered candidate) or
    :meth:`reject`; rows a source flagged for confirmation take :meth:`accept` or
    :meth:`reject`. Recording a decision does not run anything until ``resume()``.
    """

    def __init__(self, result: Result, item: ReviewQueueItem) -> None:
        self._result = result
        triggering = item.triggering_result
        self.input: str = item.strand_set.entity_id
        self.row: int | None = item.strand_set.source_row
        self.step: str = triggering.capability_id
        self.ambiguous: bool = triggering.status is WeaveStatus.AMBIGUOUS
        self.candidates: list[dict[str, Any]] = [
            {
                "index": index,
                "confidence": candidate.confidence,
                "values": {strand.type_id: strand.value for strand in candidate.strands},
            }
            for index, candidate in enumerate(triggering.candidates)
        ]
        self.warnings: list[str] = list(triggering.warnings)
        self._key = str(entity_key(item.strand_set))

    @property
    def decision(self) -> str | None:
        """The recorded decision (``"select 1"``, ``"accept"``, ``"reject"``), if any."""
        recorded = self._result._decisions.get(self._key)
        if recorded is None:
            return None
        if recorded.action == "select":
            return f"select {recorded.candidate_index}"
        return recorded.action

    def choose(self, index: int) -> None:
        """Pick candidate ``index`` for an ambiguous match."""
        if not self.candidates:
            raise ValueError(f"{self.input!r} has no candidates to choose from; use accept()")
        if type(index) is not int or not 0 <= index < len(self.candidates):
            raise ValueError(
                f"{self.input!r}: candidate index must be 0..{len(self.candidates) - 1}"
            )
        self._record(ReviewDecision(self._key, "select", index))

    def accept(self) -> None:
        """Confirm a result the source flagged for review."""
        if self.ambiguous:
            raise ValueError(f"{self.input!r} is ambiguous: choose(index) a candidate instead")
        self._record(ReviewDecision(self._key, "accept"))

    def reject(self) -> None:
        """Record no match for this input."""
        self._record(ReviewDecision(self._key, "reject"))

    def _record(self, decision: ReviewDecision) -> None:
        self._result._decisions[self._key] = decision

    def __repr__(self) -> str:
        where = f"row {self.row}" if self.row is not None else "row ?"
        kind = "ambiguous, choose one" if self.ambiguous else "flagged, accept or reject"
        lines = [f"{self.input} ({where}) at {self.step}: {kind}"]
        for candidate in self.candidates:
            values = ", ".join(f"{t}={_cell(v)[:40]!r}" for t, v in candidate["values"].items())
            lines.append(f"  [{candidate['index']}] {candidate['confidence']:.2f}  {values}")
        if self.decision:
            lines.append(f"  decision: {self.decision}")
        return "\n".join(lines)


class Result:
    """Rows, coverage and provenance for one query.

    Row keys: ``input`` (the supplied value), ``row`` (1-based input position, so
    duplicates stay distinct), ``parent`` (only for expanded children), ``status``
    (``resolved`` / ``unresolved`` / ``review`` / ``error``), one key per requested
    type (``None`` when absent) and ``missing`` (requested types this row lacks). A
    resolved or error row that lacks a field also has ``why_missing``, ``{field:
    reason}``: the source failed (for example, is not set up), found no match, was
    not reached, or returned no value. ``matched`` (``{field: value}``) shows what a
    resolved or error row's input was matched to, when its source declares identifying
    fields it always returns (UniProt: accession, gene, organism).
    A list value is a :class:`Listing`: ``len()`` is what came back, ``.total`` the
    true size and ``.complete`` whether it is all of it.
    """

    def __init__(
        self,
        raw: ExecutionResult,
        prepared: PreparedQuery,
        want: list[str],
        *,
        session: Any = None,
        state: Any = None,
        run_id: str | None = None,
    ) -> None:
        self.raw = raw
        self._run_id = run_id
        self.want = list(want)
        self._prepared = prepared
        self._session = session  # the Session that ran this, for resume()
        self._state = state  # the engine state that resume() continues from
        self._decisions: dict[str, ReviewDecision] = {}
        registry = getattr(session, "_registry", None)
        identity = route_identity(prepared, registry) if registry is not None else ()
        self._records = execution_records(raw, self.want, identity)
        # Input order; stable, so expanded children keep the engine's order within a row.
        self._records.sort(key=lambda record: record["source_row"] or 0)
        producers = route_producers(braid for braid, _ in prepared.plans)
        inputs = route_inputs(braid for braid, _ in prepared.plans)
        self.rows: list[dict[str, Any]] = [
            record_row(r, self.want, producers, inputs) for r in self._records
        ]

    # --- reading -------------------------------------------------------------------
    @property
    def columns(self) -> list[str]:
        """Row keys in display order: input, row, parent (if expanded), status, wanted types, missing."""
        return row_columns(self.rows, self.want)

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.rows)

    def __getitem__(self, input_value: str) -> list[dict[str, Any]]:
        """Every row for one input value (several when duplicated or expanded)."""
        return [row for row in self.rows if row["input"] == input_value]

    def column(self, type_id: str) -> dict[str, Any]:
        """``{input: value}`` for one requested type, skipping rows without it."""
        return {row["input"]: row[type_id] for row in self.rows if row.get(type_id) is not None}

    @property
    def missing(self) -> list[dict[str, Any]]:
        """Rows lacking at least one requested type, whatever their status."""
        return [row for row in self.rows if row["missing"] or row["status"] != "resolved"]

    @property
    def review(self) -> list[ReviewItem]:
        """Rows paused for a human decision, in input order (see :class:`ReviewItem`)."""
        if not hasattr(self, "_review_items"):
            items = sorted(self.raw.review_queue, key=lambda i: i.strand_set.source_row or 0)
            self._review_items = [ReviewItem(self, item) for item in items]
        return self._review_items

    @property
    def run_id(self) -> str | None:
        """The saved run this result belongs to (``Session(runs=...)``), else ``None``."""
        return self._run_id

    def resume(self) -> Result:
        """Continue the run with the decisions recorded on :attr:`review` items.

        Returns a new :class:`Result`; rows that were already finished are kept as
        they were, and this result is left unchanged. Undecided rows stay paused. For a
        saved run the decisions and the continued state are saved with the run.
        """
        session = self._resume_session()
        return session._runner().run(self._continuation(session))

    async def async_resume(self) -> Result:
        """Awaitable :meth:`resume`."""
        session = self._resume_session()
        return await session._runner().arun(self._continuation(session))

    async def _continuation(self, session: Any) -> Result:
        if self._run_id is None:
            return await session._continue(self)
        _, result = await session._resume_run(
            self._run_id,
            session._require_runs(),
            decisions=tuple(self._decisions.values()),
            want=self.want,
        )
        return result

    def _resume_session(self):
        if not self._decisions:
            raise ValueError(
                "no review decisions recorded: call choose(), accept() or reject() on the "
                "items in result.review first"
            )
        if self._session is None or self._state is None:
            raise ValueError("this result was not produced by braidworks.get; cannot resume")
        return self._session

    @property
    def errors(self) -> list[ExecutionError]:
        """Source failures, one per failed lookup (a row may still hold other data)."""
        return list(self.raw.errors)

    @property
    def references(self) -> list[Reference]:
        """The sources this result drew on, with their citations."""
        return list(self.raw.references)

    @property
    def route(self) -> list[Braid]:
        """The plan(s) that ran: one per group of inputs sharing the same input types."""
        return [braid for braid, _ in self._prepared.plans]

    @property
    def parameters(self) -> dict[str, dict[str, Any]]:
        """Effective parameters per capability (defaults plus what the caller set)."""
        return {cid: dict(values) for cid, values in self._prepared.effective_params.items()}

    def cite(self) -> str:
        """The sources this result drew on, as a plain-text reference list."""
        return format_references(self.raw.references)

    @property
    def backends(self) -> dict[str, dict[str, int]]:
        """Rows each source answered with a value, per backend:
        ``{"ncbi": {"local": 812, "api": 4}}``.

        Only steps that returned a value count (not "no match" or errors); ``local`` and
        ``api`` side by side mean the run mixed a local copy with live data (#447).
        """
        counts: dict[str, dict[str, int]] = {}
        for record in self._records:
            seen = set()
            for step in record.get("completion", []):
                if step.get("status") != "ok" or not step.get("backend"):
                    continue
                weaver = step.get("weaver_id") or step["capability_id"].split(".")[0]
                if (weaver, step["backend"]) in seen:
                    continue
                seen.add((weaver, step["backend"]))
                by = counts.setdefault(weaver, {})
                by[step["backend"]] = by.get(step["backend"], 0) + 1
        return counts

    def summary(self) -> str:
        """One line of counts: inputs, resolved, unresolved, need review, errors."""
        return rows_summary(self.rows, len(self._prepared.request.inputs))

    # --- exporting -----------------------------------------------------------------
    @property
    def standards(self) -> dict[str, Any]:
        """Each type's identifier standard (prefix, category), from the sources' manifests."""
        registry = getattr(self._session, "_registry", None)
        if registry is None:
            return {}
        from braidworks.core.catalog import type_standards

        return type_standards(registry)

    def export_rows(self, *, curies: bool = False) -> list[dict[str, Any]]:
        """The rows, with identifiers written as CURIEs (``NCBITaxon:9606``) if asked."""
        if not curies:
            return self.rows
        from braidworks.core.curie import curie_row

        standards = self.standards
        return [curie_row(row, standards) for row in self.rows]

    def to_csv(
        self, path: str | PathLike | None = None, *, sep: str = ",", curies: bool = False
    ) -> str | None:
        """The rows as CSV (or TSV with ``sep="\\t"``); ``curies`` writes ids as CURIEs.

        Returns the text, or with ``path`` writes it there and returns ``None`` (as
        pandas does, so a notebook cell that saves a file prints nothing).
        """
        text = rows_csv(self.export_rows(curies=curies), self.want, sep=sep)
        if path is None:
            return text
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        return None

    def save(
        self,
        path: str | PathLike,
        *,
        include: Iterable[str] = ("results", "sources", "bib"),
        fmt: str | None = None,
        curies: bool = False,
        crate: bool = False,
    ) -> list[Path]:
        """Save the result as files; returns the paths written.

        The format comes from ``path``'s extension (``.csv``, ``.tsv``, ``.xlsx``) or
        ``fmt``. ``include`` picks the parts: ``results`` (the table), ``sources``
        (when it ran, the route, each source's version, the references) and ``bib``
        (BibTeX citations). ``out.csv`` writes ``out.csv``, ``out.sources.csv`` and
        ``out.bib``; ``out.xlsx`` keeps the table and the sources as two sheets.

        ``crate=True`` writes the chosen parts as one RO-Crate ``.zip`` at ``path``
        instead (see :meth:`to_crate`); ``fmt`` then sets the table's format inside it.
        """
        from braidworks.core.excel_output import export_files, write_files

        if crate:
            target = Path(path)
            if target.suffix.lower() != ".zip":
                raise ValueError(f"an RO-Crate is saved as a .zip, not {target.name!r}")
            target.write_bytes(self.to_crate(include=include, fmt=fmt or "csv"))
            return [target]
        files = export_files(self, path, include=list(include), fmt=fmt, curies=curies)
        return write_files(Path(path).parent, files)

    def to_excel(self, path: str | PathLike | None = None, *, curies: bool = False) -> bytes | None:
        """The result as an ``.xlsx`` (Results and Sources sheets).

        Returns the bytes, or with ``path`` writes them there and returns ``None``.
        """
        from braidworks.core.excel_output import workbook_bytes

        data = workbook_bytes(self, curies=curies)
        if path is None:
            return data
        Path(path).write_bytes(data)
        return None

    def to_crate(
        self,
        path: str | PathLike | None = None,
        *,
        include: Iterable[str] = ("results", "sources", "bib"),
        fmt: str = "csv",
    ) -> bytes | None:
        """The run as an RO-Crate ``.zip`` (RO-Crate 1.3, Process Run Crate 0.6).

        It holds the chosen parts, with identifiers as CURIEs, and
        ``ro-crate-metadata.json``: the query, when it ran, Braidworks and each source
        package, and each source's version, licence and citation. ``fmt`` (``csv``,
        ``tsv`` or ``xlsx``) is the table's format. Returns the bytes, or writes ``path``.
        """
        from braidworks.core.ro_crate import crate_zip

        data = crate_zip(self, include=list(include), fmt=fmt)
        if path is None:
            return data
        Path(path).write_bytes(data)
        return None

    def to_report(self, path: str | PathLike | None = None, *, fmt: str = "html") -> str | None:
        """The run as a report for people: one self-contained HTML page, or Markdown.

        It gives the query, the outcome per input and per step, how complete each field
        is, a summary of the values, limitations, the sources with their versions,
        licences and citations, a methods paragraph, and the results per input. The HTML
        works offline and embeds the CSV, BibTeX and RO-Crate. Returns the text, or
        writes ``path``.
        """
        from braidworks.core.report import render_html, render_markdown

        if fmt not in ("html", "md"):
            raise ValueError(f"cannot write a report as {fmt!r}; formats: html, md")
        text = render_html(self) if fmt == "html" else render_markdown(self)
        if path is None:
            return text
        Path(path).write_text(text, encoding="utf-8")
        return None

    def to_bibtex(self, path: str | PathLike | None = None) -> str | None:
        """Citations for the sources that answered, plus Braidworks, as BibTeX."""
        from braidworks.core.excel_output import bibtex_text

        text = bibtex_text(self)
        if path is None:
            return text
        Path(path).write_text(text, encoding="utf-8")
        return None

    def to_pandas(self, *, explode: str | None = None, curies: bool = False):
        """A pandas DataFrame of the rows; ``explode`` gives one row per list member."""
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError(
                "to_pandas() needs pandas: pip install 'braidworks-core[pandas]' "
                "(or use result.rows / result.to_csv())"
            ) from exc
        rows = self.export_rows(curies=curies)
        columns = _export_columns(rows, self.want)
        frame = pd.DataFrame([_export_row(row, columns) for row in rows], columns=columns)
        return frame.explode(explode, ignore_index=True) if explode else frame

    def to_json(self, *, curies: bool = False) -> dict[str, Any]:
        """Summary, rows, references and the full engine result, as JSON-ready data."""
        lists = self._list_fields()
        return {
            "summary": self.summary(),
            "want": list(self.want),
            "rows": self.export_rows(curies=curies),
            # Which wanted fields are lists (even when every row came back empty), and each
            # row's true total for them ("2 of 5"): JSON alone cannot say either (#441).
            "list_fields": lists,
            "list_totals": [
                {t: (row[t].total if isinstance(row.get(t), Listing) else None) for t in lists}
                for row in self.rows
            ],
            "references": [reference.to_json() for reference in self.raw.references],
            "result": self.raw.to_json(),
        }

    def _list_fields(self) -> list[str]:
        """Wanted fields that are lists: a list came back, or a source declares one."""
        declared: set[str] = set()
        registry = getattr(self._session, "_registry", None)
        if registry is not None:
            for manifest in registry.declared_manifests():
                for capability in manifest.capabilities:
                    declared |= capability.list_outputs
        seen = {t for t in self.want for row in self.rows if isinstance(row.get(t), Listing)}
        return [t for t in self.want if t in declared or t in seen]

    # --- display -------------------------------------------------------------------
    def __repr__(self) -> str:
        lines = [f"<braidworks.Result {self.summary()}>"]
        for row in self.rows[:10]:
            values = ", ".join(f"{t}={_shown(row, t, 40)!r}" for t in self.want)
            lines.append(f"  {row['input']} [{row['status']}] {values}")
        if len(self.rows) > 10:
            lines.append(f"  … {len(self.rows) - 10} more rows")
        return "\n".join(lines)

    def _repr_html_(self) -> str:
        columns = self.columns
        head = "".join(f"<th>{html.escape(c)}</th>" for c in columns)
        body = "".join(
            "<tr>"
            + "".join(
                "<td>"
                + html.escape(_shown(row, c, 200) if c in self.want else _cell(row.get(c))[:200])
                + "</td>"
                for c in columns
            )
            + "</tr>"
            for row in self.rows[:50]
        )
        more = f"<p>… {len(self.rows) - 50} more rows</p>" if len(self.rows) > 50 else ""
        return (
            f"<p><strong>{html.escape(self.summary())}</strong></p>"
            f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{more}"
        )
