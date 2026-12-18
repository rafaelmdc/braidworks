"""LocalBackend: the one way to write a backend that reads a local copy of a source.

The local counterpart of :class:`~braidworks.core.ApiBackend`. A source writes one
``@handles`` method per capability: a plain (sync) method that reads one batch from an
open, read-only session on its data. The base class owns the rest and does not let a
subclass replace it: ``fetch`` (routing, running the handler off the event loop, one
record per query), whether the data is there (``is_configured``), its identity
(``fingerprint``, from the content id ``braidworks setup`` records), the session (with the
generation guard), and ``each`` (one lookup per distinct key, failures for that key
only, duplicates detached)::

    class DisbiomeLocalBackend(LocalBackend):
        source = "disbiome"
        fingerprint_key = "disbiome"

        def data_is_valid(self, path):
            return db_is_valid(path)

        @handles("disbiome.list_diseases")
        def list_diseases(self, batch, con):
            def lookup(taxid):
                rows = con.execute("SELECT ... WHERE taxid = ?", (taxid,)).fetchall()
                return {"microbe.disease.names": [...]} if rows else None
            return self.each(batch, "ncbi.taxon.id", lookup)

Design: docs/superpowers/specs/2026-12-18-api-backend-design.md (local backends).
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable, Hashable, Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from typing import Any, ClassVar, final

from braidworks.core.api_backend import Batch, Found, collect_handlers
from braidworks.core.backend import BackendBase
from braidworks.core.backend_support import InvalidResponse
from braidworks.core.errors import format_exc
from braidworks.core.exceptions import BackendConfigurationError, UnsupportedCapability
from braidworks.core.source_identity import SourceBinding

_OWNED = ("fetch", "is_configured", "fingerprint", "session", "each")


class LocalBackend(BackendBase):
    """Base class every local backend extends. See the module docstring."""

    name: ClassVar[str] = "local"
    kind: ClassVar[str] = "lookup"  # or "resolver", as the spec's kind
    source: ClassVar[str] = ""  # the weaver id: `braidworks setup <source>` rebuilds the data
    fingerprint_key: ClassVar[str] = ""  # the dataset's name in its fingerprint
    identity_table: ClassVar[str] = "meta"  # the table whose rows identify a generation
    _handlers: ClassVar[dict[str, str]] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        collect_handlers(
            cls,
            owned=_OWNED,
            base="LocalBackend",
            run_async=False,
            hint="Write @handles methods that read from the session they are given.",
        )

    def __init__(self, db_path: str | Path, *, components: tuple[Path, ...] = ()) -> None:
        cls = type(self)
        for attr in ("source", "fingerprint_key"):
            if not isinstance(getattr(cls, attr), str) or not getattr(cls, attr):
                raise BackendConfigurationError(f"{cls.__name__} must set {attr}")
        if not cls._handlers:
            raise BackendConfigurationError(
                f"{cls.__name__} has no @handles methods; it answers no capability"
            )
        self._db_path = Path(db_path)
        table = cls.identity_table
        self._source = SourceBinding(
            self._db_path,
            lambda con: dict(con.execute(f"SELECT key, value FROM {table}")),
            components=components,
        )
        self._configured = bool(self.data_is_valid(self._db_path))
        self._local_ready = True

    def data_is_valid(self, path: Path) -> bool:
        """Whether a built, readable copy of the data is at ``path`` (checked once, at
        construction). Override with the source's own check (schema, version)."""
        from braidworks.core.localdata import is_current

        return is_current(path)

    def fingerprint_extras(self) -> Mapping[str, str]:
        """More parts of the data's identity, beyond its content id (a GTDB tree's bytes)."""
        return {}

    @final
    def is_configured(self) -> bool:
        return self._configured

    @final
    def fingerprint(self) -> str:
        """The data's content id (and any extras), read inside a bound session."""
        if not self._configured:
            return f"unconfigured:{self.name}"
        from braidworks.core.localdata import local_fingerprint, read_metadata_from

        with self.session() as con:
            meta = read_metadata_from(con) or {}
        if not meta.get("content_id"):
            raise BackendConfigurationError(
                "local data has no content id; rebuild it with: "
                f"braidworks setup {self.source} --refresh"
            )
        return local_fingerprint(
            {self.fingerprint_key: meta["content_id"], **self.fingerprint_extras()}
        )

    @final
    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        """A read-only connection to the data, with the generation guard (the data must
        not change while a batch reads it)."""
        with self._source.session() as con:
            yield con

    @final
    def each(
        self,
        batch: Batch,
        field: str | Callable[[dict[str, Any]], Hashable],
        lookup: Callable[[Any], Mapping[str, Any] | None],
        *,
        normalize: Callable[[Any], Hashable] | None = None,
        build: Callable[[dict[str, Any], Any], Any] | None = None,
    ) -> list[Any]:
        """One record per query, in order; ``lookup`` runs once per distinct key (``field``
        names the input, or is a function of the query). It
        returns the record's values, or ``None`` when the source holds nothing (a miss).
        ``InvalidResponse`` (bad data for that key) is an error for that key only."""
        if callable(field):  # a key built from several fields (alternative inputs)
            keys = [field(query) for query in batch.queries]
        else:
            keys = batch.keys(field) if normalize is None else batch.keys(field, normalize)
        payloads: dict[Any, Any] = {}
        failed: dict[Any, str] = {}
        for key in dict.fromkeys(k for k in keys if k not in (None, "")):
            try:
                found = lookup(key)
            except InvalidResponse as exc:
                failed[key] = format_exc(exc)
                continue
            if found is not None:
                payloads[key] = found
        make = build or (lambda query, values: _found(batch, query, values))
        return batch.records(keys, Found(payloads, failed), make)

    @final
    async def fetch(
        self,
        capability_id: str,
        queries: list[dict[str, Any]],
        *,
        requested_outputs: frozenset[str],
        groups_to_compute: frozenset[str],
        params: dict[str, Any] | None = None,
    ) -> list[Any]:
        if not getattr(self, "_local_ready", False):
            raise BackendConfigurationError(
                f"{type(self).__name__}.__init__ must call LocalBackend.__init__"
            )
        attr = self._handlers.get(capability_id)
        if attr is None:
            raise UnsupportedCapability(f"{type(self).__name__} does not handle {capability_id!r}")
        batch = Batch(
            capability_id,
            list(queries),
            frozenset(requested_outputs),
            frozenset(groups_to_compute),
            dict(params or {}),
            resolver=self.kind == "resolver",
        )

        def run() -> list[Any]:
            with self.session() as con:
                return list(getattr(self, attr)(batch, con))

        records = await asyncio.to_thread(run)
        if len(records) != len(queries):
            raise RuntimeError(
                f"{type(self).__name__}.{attr} must return one record per query "
                f"({len(records)} for {len(queries)})"
            )
        return records


def _found(batch: Batch, query: dict[str, Any], values: Mapping[str, Any]) -> Any:
    from braidworks.core.records import LookupRecord

    return LookupRecord(query=query, found=True, values=deepcopy(dict(values)))
