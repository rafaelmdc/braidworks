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

_OWNED = ("fetch", "is_configured", "fingerprint", "content_fingerprint", "session", "each")


class LocalBackend(BackendBase):
    """Base class every local backend extends. See the module docstring."""

    name: ClassVar[str] = "local"
    kind: ClassVar[str] = "lookup"  # or "resolver", as the spec's kind
    source: ClassVar[str] = ""  # the weaver id: `braidworks setup <source>` rebuilds the data
    fingerprint_key: ClassVar[str] = ""  # the dataset's name in its fingerprint
    identity_table: ClassVar[str] = "meta"  # the table whose rows identify a generation
    # Data that ships inside the package: always configured, nothing to open, identity
    # "<source>-local-<release>".
    bundled_release: ClassVar[str] = ""
    # The source answers without its database (what it lacks reads as missing values);
    # handlers then get no session.
    data_optional: ClassVar[bool] = False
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

    def __init__(
        self, db_path: str | Path | None = None, *, components: tuple[Path, ...] = ()
    ) -> None:
        cls = type(self)
        for attr in ("source", "fingerprint_key"):
            if not isinstance(getattr(cls, attr), str) or not getattr(cls, attr):
                raise BackendConfigurationError(f"{cls.__name__} must set {attr}")
        self._db_path = Path(db_path) if db_path is not None else None
        table = cls.identity_table
        self._source = (
            SourceBinding(
                self._db_path,
                lambda con: dict(con.execute(f"SELECT key, value FROM {table}")),
                components=components,
            )
            if self._db_path is not None
            else None
        )
        if cls.bundled_release:
            self._data_ready = self._configured = True
        else:
            self._data_ready = bool(self.data_is_valid(self._db_path))
            self._configured = self._data_ready or cls.data_optional
        self._local_ready = True

    def data_is_valid(self, path: Path | None) -> bool:
        """Whether a built, readable copy of the data is at ``path`` (checked once, at
        construction). Override with the source's own check (schema, version)."""
        from braidworks.core.localdata import is_current

        return path is not None and is_current(path)

    def source_identity(self) -> str | None:
        """The fingerprint, for data whose identity is not one content id (several files,
        an archive's headers, an optional database). ``None``: the content id applies."""
        return None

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
        if type(self).bundled_release:
            return f"{self.source}-local-{type(self).bundled_release}"
        custom = self.source_identity()
        if custom is not None:
            return custom
        return self.content_fingerprint()

    @final
    def content_fingerprint(self) -> str:
        """The database's content id (and any extras) as a fingerprint, read inside a
        bound session; for ``source_identity`` to combine with other parts."""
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
    def session(self) -> Iterator[sqlite3.Connection | None]:
        """A read-only connection to the data, with the generation guard (the data must
        not change while a batch reads it). ``None`` when there is no database to open:
        bundled data, a backend without one, or optional data that is not built."""
        if self._source is None or (type(self).data_optional and not self._data_ready):
            yield None
            return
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
    from braidworks.core.records import LookupRecord, MatchStatus, ResolverRecord

    if batch.resolver:
        return ResolverRecord(
            query=query, status=MatchStatus.RESOLVED, values=deepcopy(dict(values))
        )
    return LookupRecord(query=query, found=True, values=deepcopy(dict(values)))
