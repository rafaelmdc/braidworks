"""``Session`` and the module-level ``get`` / ``path`` / ``sources`` functions.

A session discovers and builds the installed sources once, runs every query on its own
private event loop, and closes the sources' network clients when it closes. Running on a
private loop is what lets the synchronous :meth:`Session.get` work inside Jupyter (whose
loop is already running) and keeps each source's HTTP client on the loop that created it.

The module-level functions use one shared default session, created on first use and
closed at interpreter exit — the ``requests.get`` / ``requests.Session`` pattern.
"""

from __future__ import annotations

import asyncio
import atexit
import math
import threading
import unicodedata
import warnings
from collections.abc import Callable, Coroutine, Iterable, Mapping
from dataclasses import replace
from os import PathLike
from pathlib import Path
from typing import Any, Self, TypeVar

from braidworks._result import Result
from braidworks.core.braid import BackendPolicy, Braid
from braidworks.core.catalog import FieldMatches, field_catalog, rank_fields
from braidworks.core.diagnose import explain_no_route, installed_types, source_status
from braidworks.core.discovery import build_registry_from_entry_points
from braidworks.core.exceptions import NoPathError
from braidworks.core.executor import ReviewPolicy
from braidworks.core.inputs import read_input_rows, row_label
from braidworks.core.persistence_options import QueryPersistence
from braidworks.core.persistent_query import continue_run, start_run
from braidworks.core.planner import Braider
from braidworks.core.query import (
    PreparedQuery,
    QueryOptions,
    QueryRequest,
    normalize_expansion,
    prepare_query,
)
from braidworks.core.query_state import continue_query, start_query
from braidworks.core.registry import BraidRegistry
from braidworks.core.review import ReviewDecision, apply_review_decisions
from braidworks.core.run_store import RunCheckpoint, SQLiteRunStore, run_status
from braidworks.core.strand import Strand, StrandSet
from braidworks.core.table_input import read_table_rows

T = TypeVar("T")


# --------------------------------------------------------------------------- #
# inputs
# --------------------------------------------------------------------------- #
def _is_blank(value: Any) -> bool:
    return (
        value is None
        or type(value).__name__ in ("NAType", "NaTType")  # pandas' missing values
        or (isinstance(value, float) and math.isnan(value))
        or (isinstance(value, str) and not value.strip())
    )


def _text(value: Any) -> str:
    """An input as text: invisible format characters (zero-width spaces and joiners, a
    byte-order mark) removed and odd spaces (non-breaking, tabs) made ordinary, so a value
    pasted from a web page or a spreadsheet matches what it shows (#530)."""
    text = "".join(
        " " if unicodedata.category(c) in ("Zs", "Cc") else c
        for c in str(value)
        if unicodedata.category(c) != "Cf"
    )
    return " ".join(text.split())


def _kept(row: Mapping[str, Any]) -> dict[str, str]:
    """A table row, cleaned; a fully blank row keeps its place as an empty value of its
    first column, which comes back unresolved instead of vanishing (#530)."""
    cells = _clean(row)
    if cells or not row:
        return cells
    return {_text(next(iter(row))): ""}


def _clean(row: Mapping[str, Any]) -> dict[str, str]:
    """A row's non-blank cells, cleaned; a cell of only invisible text is blank too."""
    cells = {_text(k): _text(v) for k, v in row.items() if not _is_blank(v)}
    return {k: v for k, v in cells.items() if v}


def _input_rows(
    ids: Any,
    have: str | None,
    *,
    sheet: str | None = None,
    column: str | None = None,
    columns: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, str]], bool]:
    """Normalize ``ids`` to typed rows; returns ``(rows, typed)``.

    ``typed`` is True when the rows named their own types (mapping, DataFrame, file
    with a header) and False when they are plain values typed by ``have``. A file is
    a ``.csv``, ``.tsv`` or ``.xlsx``: ``column=`` picks the column ``have`` types,
    ``columns={header: type}`` picks several, and ``sheet=`` an Excel sheet.
    """
    if isinstance(ids, PathLike):
        if column is not None:
            if have is None:
                raise ValueError("column= needs have= to say what the column holds")
            columns = {column: have}
        suffix = Path(ids).suffix.lower()
        if columns or sheet is not None or suffix == ".xlsx":
            table = read_table_rows(ids, sheet=sheet, columns=columns, input_type=have)
            for warning in table.warnings:
                warnings.warn(warning, stacklevel=4)
            return [_clean(r) for r in table.rows], bool(columns) or have is None
        with open(ids, encoding="utf-8", newline="") as handle:
            return [_clean(r) for r in read_input_rows(handle, input_type=have)], have is None
    if sheet is not None or column is not None or columns is not None:
        raise TypeError("sheet=, column= and columns= only apply to a file (a pathlib.Path)")
    if isinstance(ids, (str, int)):
        ids = [ids]
    if hasattr(ids, "to_dict") and hasattr(ids, "columns"):  # a pandas DataFrame
        return [_kept(row) for row in ids.to_dict(orient="records")], True
    if isinstance(ids, Mapping):
        values = list(ids.values())
        if all(isinstance(v, (str, int, float)) or v is None for v in values):
            return [_clean(ids)], True
        columns = {key: list(column) for key, column in ids.items()}
        lengths = {len(column) for column in columns.values()}
        if len(lengths) > 1:
            raise ValueError("every column in ids={type: [values]} needs the same length")
        count = lengths.pop() if lengths else 0
        return [_kept({k: c[i] for k, c in columns.items()}) for i in range(count)], True
    items = list(ids)
    if items and all(isinstance(item, Mapping) for item in items):
        return [_kept(item) for item in items], True
    if have is None:
        return [], False
    # Every item keeps its place as a row: a blank becomes an empty input, which sources
    # answer as a miss, so it comes back unresolved instead of disappearing (#530).
    return [{have: "" if _is_blank(item) else _text(item)} for item in items], False


def _strand_sets(rows: list[dict[str, str]]) -> list[StrandSet]:
    sets = []
    for index, row in enumerate(rows, start=1):
        if not row:
            continue
        ss = StrandSet.from_strands(row_label(row), [Strand(t, v) for t, v in row.items()])
        ss.source_row = index
        sets.append(ss)
    return sets


def _parameter_items(
    params: Mapping[str, Any] | None, parameters: Mapping[str, Any]
) -> tuple[tuple[str | None, str, Any], ...]:
    items: list[tuple[str | None, str, Any]] = []
    for name, value in (params or {}).items():
        if isinstance(value, Mapping):
            items.extend((name, key, inner) for key, inner in value.items())
        else:
            items.append((None, name, value))
    items.extend((None, name, value) for name, value in parameters.items())
    return tuple(items)


def _as_list(value: str | Iterable[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.replace(" ", ",").split(",") if part.strip()]
    return [str(part) for part in value]


# --------------------------------------------------------------------------- #
# session
# --------------------------------------------------------------------------- #
class _LoopThread:
    """A private event loop on a daemon thread; all session I/O runs here."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self.loop.run_forever, name="braidworks-session", daemon=True
        )
        self._thread.start()

    def run(self, coro: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    async def arun(self, coro: Coroutine[Any, Any, T]) -> T:
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, self.loop))

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join()
        self.loop.close()


class Session:
    """Installed sources plus settings, reused across queries.

    Args:
        sources: Restrict to these source ids (list or ``"uniprot,pdbe"``); default all.
        backend: ``"local_first"`` (default), ``"api_first"``, ``"local_only"`` or
            ``"api_only"``.
        cache: Path of an opt-in SQLite lookup cache, reused across sessions.
        runs: Path of an opt-in SQLite run store. Every query then becomes a saved,
            resumable run (name it with ``get(..., run_id=...)``); paused rows and review
            decisions persist, and :meth:`resume` reopens a run from any later session.
        registry: A prebuilt registry (advanced; skips discovery). The session closes it.
        max_in_flight: At most this many requests at once to any one source, below the
            limit each source declares (for a shared or slow network). Default: the
            sources' own limits.
    """

    def __init__(
        self,
        sources: str | Iterable[str] | None = None,
        *,
        backend: str = "local_first",
        cache: str | PathLike | None = None,
        runs: str | PathLike | None = None,
        registry: BraidRegistry | None = None,
        max_in_flight: int | None = None,
    ) -> None:
        if max_in_flight is not None and (
            isinstance(max_in_flight, bool)
            or not isinstance(max_in_flight, int)
            or max_in_flight < 1
        ):
            raise ValueError("max_in_flight must be a positive integer")
        self._max_in_flight = max_in_flight
        self._only = frozenset(_as_list(sources)) or None
        self._backend = BackendPolicy(backend)
        self._persistence = QueryPersistence(
            cache_db=str(Path(cache).expanduser()) if cache is not None else None,
            run_db=str(Path(runs).expanduser()) if runs is not None else None,
        )
        self._registry = registry
        self._loop: _LoopThread | None = None
        self._closed = False

    # --- lifecycle -----------------------------------------------------------------
    @property
    def registry(self) -> BraidRegistry:
        """The installed sources this session routes through (advanced)."""
        if self._closed:
            raise RuntimeError("this braidworks Session is closed")
        if self._registry is None:
            self._registry = build_registry_from_entry_points(only=self._only)
        return self._registry

    async def _limited(self, coro: Coroutine[Any, Any, T]) -> T:
        """Run ``coro`` under this session's in-flight cap, on the session's loop."""
        from braidworks.core.request_policy import request_limits

        with request_limits(max_in_flight=self._max_in_flight):
            return await coro

    def _runner(self) -> _LoopThread:
        if self._closed:
            raise RuntimeError("this braidworks Session is closed")
        if self._loop is None:
            self._loop = _LoopThread()
        return self._loop

    async def _close_sources(self) -> None:
        if self._registry is None:
            return
        for manifest in self._registry.manifests():
            await self._registry.get_weaver(manifest.weaver_id).aclose()

    def close(self) -> None:
        """Close every source's network client; the session cannot be used afterwards."""
        if self._closed:
            return
        if self._registry is not None:
            self._runner().run(self._close_sources())
        if self._loop is not None:
            self._loop.stop()
        self._closed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if not self._closed:
            if self._registry is not None:
                await self._runner().arun(self._close_sources())
            if self._loop is not None:
                self._loop.stop()
            self._closed = True

    # --- queries -------------------------------------------------------------------
    def _prepare(
        self,
        ids: Any,
        *,
        have: str | None,
        sheet: str | None = None,
        column: str | None = None,
        columns: Mapping[str, str] | None = None,
        want: str | Iterable[str] | None,
        expand: str | None,
        for_each: str | Iterable[str] | None,
        review: str,
        min_confidence: float,
        max_expansion: int,
        params: Mapping[str, Any] | None,
        parameters: Mapping[str, Any],
    ):
        want_types = _as_list(want)
        traversals = _as_list(for_each)
        if not want_types and not traversals:
            raise ValueError(
                "get() needs want= naming the type(s) to retrieve (see braidworks keys)"
            )
        rows, typed = _input_rows(ids, have, sheet=sheet, column=column, columns=columns)
        if typed and have is not None and not isinstance(ids, PathLike):
            raise ValueError(
                "have= types a plain list of IDs; these rows already name their types "
                "(drop have=, or pass a list of values)"
            )
        if not typed and have is None:
            consumed, produced = installed_types(self.registry)
            # Types nothing produces are where queries start (names, free-text queries).
            starts = sorted(consumed - produced) + sorted(consumed & produced)
            examples = ", ".join(f'"{t}"' for t in starts[:8])
            example = f', e.g. have="{starts[0]}"' if starts else ""
            raise ValueError(
                f"get() needs have= to say what these IDs are{example}. "
                f"Inputs the installed sources accept include: {examples}. "
                "Run `braidworks keys` for the full list."
            )
        sets = _strand_sets(rows)
        if not sets:
            raise ValueError("no input values to look up")
        try:
            prepared = self._prepare_sets(
                sets,
                want_types,
                traversals,
                expand=expand,
                review=review,
                min_confidence=min_confidence,
                max_expansion=max_expansion,
                parameter_items=_parameter_items(params, parameters),
            )
        except NoPathError as exc:
            have_types = sorted({t for ss in sets for t in ss.available_types()})
            lines = explain_no_route(self.registry, have_types, want_types)
            raise NoPathError("\n".join(lines)) from exc
        return prepared, want_types or self._fanned_types(prepared)

    def _fanned_types(self, prepared: PreparedQuery) -> list[str]:
        """What a traversal fans over (``pdb.id`` for structures): the columns shown when
        ``for_each`` is given without ``want``, so each child row says which entity it is."""
        if not prepared.traversals:
            return []
        weaver_id, capability_id = prepared.traversals[-1]
        return sorted(self.registry.get_capability(weaver_id, capability_id).set_outputs)

    def _prepare_sets(
        self,
        sets: list[StrandSet],
        want_types: list[str],
        traversals: list[str],
        *,
        expand: str | None,
        review: str,
        min_confidence: float,
        max_expansion: int,
        parameter_items: tuple[tuple[str | None, str, Any], ...],
    ) -> PreparedQuery:
        """Plan typed input rows into a query; the step every interface shares."""
        return self._prepare_request(
            QueryRequest(
                tuple(sets),
                frozenset(want_types),
                traversals=tuple(traversals),
                options=QueryOptions(
                    self._backend,
                    normalize_expansion(expand, traversal=bool(traversals)),
                    ReviewPolicy(review),
                    min_confidence,
                    max_expansion,
                ),
                parameter_items=parameter_items,
            )
        )

    def _prepare_request(self, request: QueryRequest) -> PreparedQuery:
        """Plan an already-built request (the browser builds its own) on this session."""
        return prepare_query(self.registry, request)

    async def _execute(
        self,
        prepared: PreparedQuery,
        want_types: list[str],
        *,
        persistence: QueryPersistence | None = None,
        on_saved: Callable[[RunCheckpoint], None] | None = None,
        on_event: Callable[[dict], None] | None = None,
    ) -> Result:
        """Run a prepared query; with a run store in ``persistence`` it is a saved run.

        ``on_event`` receives progress events (``{"event": "progress", …}``) as row groups
        finish; ``on_saved`` receives each saved-run checkpoint.
        """
        persistence = persistence if persistence is not None else self._persistence
        if persistence.run_db is None:
            if on_event:
                on_event(
                    {
                        "event": "progress",
                        "input_count": len(prepared.request.inputs),
                        "completed_inputs": 0,
                    }
                )
            # Keep the engine state on the Result so paused rows can be resumed later.
            state = start_query(prepared)
            raw = await continue_query(
                self.registry, state, cache=persistence.cache(), on_event=on_event
            )
        else:
            checkpoint = await start_run(
                self.registry,
                prepared,
                persistence.store(),
                run_id=persistence.run_id,
                cache=persistence.cache(),
                on_event=on_event,
                on_saved=on_saved,
                lease_seconds=persistence.lease_seconds,
            )
            state = checkpoint.state
            return Result(
                state.result,
                prepared,
                want_types,
                session=self,
                state=state,
                run_id=checkpoint.run_id,
            )
        return Result(raw, prepared, want_types, session=self, state=state)

    async def _resume_run(
        self,
        run_id: str,
        persistence: QueryPersistence,
        *,
        decisions: tuple[ReviewDecision, ...] = (),
        on_saved: Callable[[RunCheckpoint], None] | None = None,
        on_event: Callable[[dict], None] | None = None,
        want: list[str] | None = None,
    ) -> tuple[RunCheckpoint, Result]:
        """Continue a saved run (applying any review ``decisions``) from its store."""
        checkpoint = await continue_run(
            self.registry,
            persistence.store(create=False),
            run_id,
            cache=persistence.cache(),
            decisions=decisions,
            lease_seconds=persistence.lease_seconds,
            on_saved=on_saved,
            on_event=on_event,
        )
        prepared = checkpoint.definition.prepared
        state = checkpoint.state
        want = want if want is not None else sorted(prepared.request.targets)
        return checkpoint, Result(
            state.result, prepared, want, session=self, state=state, run_id=checkpoint.run_id
        )

    async def _continue(self, result: Result) -> Result:
        state = apply_review_decisions(
            self.registry, result._state, tuple(result._decisions.values())
        )
        raw = await continue_query(self.registry, state, cache=self._persistence.cache())
        return Result(
            raw,
            result._prepared,
            result.want,
            session=self,
            state=state,
        )

    def get(
        self,
        ids: Any,
        *,
        have: str | None = None,
        sheet: str | None = None,
        column: str | None = None,
        columns: Mapping[str, str] | None = None,
        want: str | Iterable[str] | None = None,
        expand: str | None = None,
        for_each: str | Iterable[str] | None = None,
        review: str = "halt",
        min_confidence: float = 0.0,
        max_expansion: int = 10_000,
        params: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        **parameters: Any,
    ) -> Result:
        """Look up ``want`` for each of ``ids``; see :func:`braidworks.get`.

        With a run store (``Session(runs=...)``) the query is saved as a resumable run;
        ``run_id`` names it (a new name; existing runs are never overwritten), otherwise
        one is generated. ``result.run_id`` reports it.
        """
        prepared, want_types = self._prepare(
            ids,
            have=have,
            sheet=sheet,
            column=column,
            columns=columns,
            want=want,
            expand=expand,
            for_each=for_each,
            review=review,
            min_confidence=min_confidence,
            max_expansion=max_expansion,
            params=params,
            parameters=parameters,
        )
        return self._runner().run(
            self._limited(
                self._execute(prepared, want_types, persistence=self._run_persistence(run_id))
            )
        )

    async def async_get(
        self,
        ids: Any,
        *,
        have: str | None = None,
        sheet: str | None = None,
        column: str | None = None,
        columns: Mapping[str, str] | None = None,
        want: str | Iterable[str] | None = None,
        expand: str | None = None,
        for_each: str | Iterable[str] | None = None,
        review: str = "halt",
        min_confidence: float = 0.0,
        max_expansion: int = 10_000,
        params: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        **parameters: Any,
    ) -> Result:
        """Awaitable :meth:`get`, for code already running in an event loop."""
        prepared, want_types = self._prepare(
            ids,
            have=have,
            sheet=sheet,
            column=column,
            columns=columns,
            want=want,
            expand=expand,
            for_each=for_each,
            review=review,
            min_confidence=min_confidence,
            max_expansion=max_expansion,
            params=params,
            parameters=parameters,
        )
        return await self._runner().arun(
            self._limited(
                self._execute(prepared, want_types, persistence=self._run_persistence(run_id))
            )
        )

    def _run_persistence(self, run_id: str | None) -> QueryPersistence:
        if run_id is None:
            return self._persistence
        if self._persistence.run_db is None:
            raise ValueError("run_id needs a run store: Session(runs='runs.sqlite')")
        return replace(self._persistence, run_id=run_id)

    def _require_runs(self) -> QueryPersistence:
        if self._persistence.run_db is None:
            raise ValueError("this session has no run store: Session(runs='runs.sqlite')")
        return self._persistence

    def resume(self, run_id: str) -> Result:
        """Reopen saved run ``run_id`` and continue any unfinished work.

        A finished run returns its saved result without calling any source. Record
        decisions on ``result.review`` and call ``result.resume()`` to continue paused
        rows; the decisions are saved with the run.
        """
        persistence = self._require_runs()
        _, result = self._runner().run(self._limited(self._resume_run(run_id, persistence)))
        return result

    def runs(self) -> list[dict[str, Any]]:
        """The saved runs in this session's run store, oldest first.

        Each is ``{"run_id", "status", "inputs", "reviews", "created_at",
        "updated_at"}``: ``reviews`` counts rows waiting for a decision.
        """
        store = SQLiteRunStore(self._require_runs().run_db, create=False)
        out = []
        for checkpoint in store.list():
            status = run_status(checkpoint)
            out.append(
                {
                    "run_id": status["run_id"],
                    "status": status["status"],
                    "inputs": status["inputs"],
                    "reviews": len(status["reviews"]),
                    "created_at": status["created_at"],
                    "updated_at": status["updated_at"],
                }
            )
        return out

    def path(self, have: str | Iterable[str], want: str | Iterable[str]) -> Braid:
        """The route from ``have`` to ``want``, without fetching anything."""
        have_types, want_types = _as_list(have), _as_list(want)
        try:
            return Braider(self.registry).plan(
                available_types=frozenset(have_types),
                target_types=frozenset(want_types),
                backend_policy=self._backend,
            )
        except NoPathError as exc:
            lines = explain_no_route(self.registry, have_types, want_types)
            raise NoPathError("\n".join(lines)) from exc

    def sources(self) -> list[dict[str, Any]]:
        """Each installed source with its version and readiness (as `braidworks doctor`)."""
        return source_status(self.registry)

    def find(self, text: str, *, limit: int = 10) -> FieldMatches:
        """Fields whose name or description matches ``text``, best first.

        ``s.find("pdb structures")`` lists ``structure.pdb.ids`` with its meaning, the
        source that provides it and what it starts from. Use the type id as ``want=``
        (or ``have=`` when the field is an input).
        """
        return FieldMatches(rank_fields(text, field_catalog(self.registry), limit=limit))


# --------------------------------------------------------------------------- #
# module-level functions over a shared default session
# --------------------------------------------------------------------------- #
_default: Session | None = None
_default_lock = threading.Lock()


def _default_session() -> Session:
    global _default
    with _default_lock:
        if _default is None or _default._closed:
            _default = Session()
            atexit.register(_default.close)
        return _default


def get(
    ids: Any,
    *,
    have: str | None = None,
    sheet: str | None = None,
    column: str | None = None,
    columns: Mapping[str, str] | None = None,
    want: str | Iterable[str] | None = None,
    sources: str | Iterable[str] | None = None,
    expand: str | None = None,
    for_each: str | Iterable[str] | None = None,
    review: str = "halt",
    min_confidence: float = 0.0,
    max_expansion: int = 10_000,
    params: Mapping[str, Any] | None = None,
    **parameters: Any,
) -> Result:
    """Look up ``want`` for each of ``ids`` across the installed sources.

    Example::

        import braidworks as bw

        result = bw.get(["P04637", "TP53"], have="protein.query",
                        want=["protein.name", "structure.pdb.ids"], organism="9606")
        result.to_pandas()

    Args:
        ids: One value, a list of values (typed by ``have``), a list of
            ``{type: value}`` rows, a ``{type: [values]}`` mapping, a DataFrame with
            type-named columns, or a ``pathlib.Path`` to a ``.csv``, ``.tsv`` or
            ``.xlsx`` (or, with ``have``, a text file of one value per line).
        have: What plain values are, e.g. ``"protein.query"``. Required for plain values.
        sheet: The Excel sheet to read (default: the first).
        column: The file's column holding the IDs; ``have`` says what they are.
        columns: Several columns at once, ``{"Gene": "gene.symbol", ...}``. Without
            ``column``/``columns`` the file's header must name types.
        want: The type(s) to retrieve, as a list or ``"a,b"``.
        sources: Restrict to these source ids. Uses a one-off session when set.
        expand: ``"none"`` (default), ``"all"`` or ``"top:5"`` to follow set outputs.
            With ``"none"`` a requested list (e.g. ``want="go.term"``) comes back whole
            in one row; ``"all"`` gives one row per member.
        for_each: Follow a relationship (e.g. ``"orthologs"``) before resolving ``want``.
        review: ``"halt"`` (default) pauses ambiguous matches for review;
            ``"allow_continue"`` keeps the source's pick and flags it; ``"raise"``.
        min_confidence: Minimum match confidence (0–1); lower results pause.
        max_expansion: Run-wide limit on expanded rows.
        params: Scoped parameters, ``{capability: {name: value}}``, or names that clash
            with this function's own arguments.
        **parameters: Capability parameters by name, e.g. ``organism="9606"``.

    Returns:
        A :class:`Result`. Unknown types or parameters raise before any source call.
    """
    options = dict(
        have=have,
        sheet=sheet,
        column=column,
        columns=columns,
        want=want,
        expand=expand,
        for_each=for_each,
        review=review,
        min_confidence=min_confidence,
        max_expansion=max_expansion,
        params=params,
        **parameters,
    )
    if sources is not None:
        with Session(sources) as session:
            return session.get(ids, **options)
    return _default_session().get(ids, **options)


async def async_get(
    ids: Any,
    *,
    have: str | None = None,
    sheet: str | None = None,
    column: str | None = None,
    columns: Mapping[str, str] | None = None,
    want: str | Iterable[str] | None = None,
    sources: str | Iterable[str] | None = None,
    expand: str | None = None,
    for_each: str | Iterable[str] | None = None,
    review: str = "halt",
    min_confidence: float = 0.0,
    max_expansion: int = 10_000,
    params: Mapping[str, Any] | None = None,
    **parameters: Any,
) -> Result:
    """Awaitable :func:`get`."""
    options = dict(
        have=have,
        sheet=sheet,
        column=column,
        columns=columns,
        want=want,
        expand=expand,
        for_each=for_each,
        review=review,
        min_confidence=min_confidence,
        max_expansion=max_expansion,
        params=params,
        **parameters,
    )
    if sources is not None:
        async with Session(sources) as session:
            return await session.async_get(ids, **options)
    return await _default_session().async_get(ids, **options)


def path(have: str | Iterable[str], want: str | Iterable[str]) -> Braid:
    """The route from ``have`` to ``want`` across the installed sources, without fetching."""
    return _default_session().path(have, want)


class _Sources:
    """``bw.sources()`` lists each installed source with its version and readiness;
    ``bw.sources.available()``, ``.add(name)`` and ``.remove(name)`` manage them (#488)."""

    def __call__(self) -> list[dict[str, Any]]:
        return _default_session().sources()

    def catalogue(self) -> list[Any]:
        """Every published source Braidworks knows about."""
        from braidworks.core import sources as manage

        return manage.catalogue()

    def installed(self) -> list[Any]:
        """Published sources installed here."""
        from braidworks.core import sources as manage

        return manage.installed()

    def available(self) -> list[Any]:
        """Published sources not installed yet."""
        from braidworks.core import sources as manage

        return manage.available()

    def add(self, name: str, *, accept_licence: bool = False) -> Any:
        """Install a published source; usable straight away. A restricted licence
        (e.g. CC BY-NC) needs ``accept_licence=True``."""
        from braidworks.core import sources as manage

        return manage.add(name, accept_licence=accept_licence)

    def remove(self, name: str) -> Any:
        """Uninstall an installed source."""
        from braidworks.core import sources as manage

        return manage.remove(name)

    def __repr__(self) -> str:
        return (
            "braidworks.sources: call it to list installed sources; .available(), .add(), .remove()"
        )


sources = _Sources()


def _forget_default_session() -> None:
    """After sources change, the next call builds a session over the new set."""
    global _default
    with _default_lock:
        if _default is not None and not _default._closed:
            _default.close()
        _default = None


def _register_reload() -> None:
    from braidworks.core import sources as manage

    manage.on_reload(_forget_default_session)


_register_reload()


def demo(name: str = "proteins") -> Result:
    """Run one canned example offline, on samples bundled with the sources.

    Nothing is fetched from the network, so it works without a connection; the values
    are small fixed samples, not current database records. Demos: ``"proteins"``
    (TP53 across six sources, plus a deliberate miss), ``"microbe"`` and ``"taxon"``.
    Needs the toolkit and sources: a checkout's ``uv sync --all-extras`` installs
    them, as will ``pip install braidworks`` once the packages are on PyPI.

    Example::

        bw.demo("proteins").to_pandas()
    """
    try:
        from weaverkit import demo as demos
    except ImportError as exc:
        raise ImportError(
            "braidworks.demo needs the toolkit and sources: pip install braidworks"
        ) from exc
    [(_, result)] = demos.run(name)
    return result


def find(text: str, *, limit: int = 10) -> FieldMatches:
    """Fields whose name or description matches ``text``, best first.

    Example::

        bw.find("pdb structures")   # -> structure.pdb.ids, with its meaning and source
    """
    return _default_session().find(text, limit=limit)
