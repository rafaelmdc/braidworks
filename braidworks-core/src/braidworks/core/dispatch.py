"""BackendDispatchWeaver — the shared weaver runtime: route to a backend, then map.

The generic 80% of a multi-backend weaver. A concrete weaver subclasses it, sets a
``MANIFEST`` (from its generated ``vocab``) and a ``MAPPER`` (``map_lookup`` or
``map_resolver``), and is done — the routing, batching, input extraction, and
mapping all live here, shared across every weaver. Backends supply the novel part
(``fetch``); see :class:`braidworks.core.backend.BackendBase`.

A weaver that needs to diverge can ignore this and implement ``BaseWeaver``
directly (decisions.md "thin contract, free implementation").
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from braidworks.core.availability import require_capability
from braidworks.core.backend import BackendBase
from braidworks.core.exceptions import BackendUnavailable
from braidworks.core.http_pacing import validate_request_pacing
from braidworks.core.lifecycle import close_backends
from braidworks.core.mapper import map_record
from braidworks.core.result import WeaveResult, WeaveStatus
from braidworks.core.runner import validate_batch_size
from braidworks.core.weaver import BaseWeaver


class BackendDispatchWeaver(BaseWeaver):
    """Routes each capability call to a named backend, then runs the shared mapper.

    Subclass contract: set ``MANIFEST`` (in ``__init__``, from ``vocab``) and
    ``MAPPER`` (a class attribute: ``staticmethod(map_lookup)`` or
    ``staticmethod(map_resolver)``).
    """

    # Maps each record with the mapper for its kind; a weaver may set its own.
    MAPPER: ClassVar[Callable[..., WeaveResult]] = staticmethod(map_record)

    def __init__(self, backends: dict[str, BackendBase]) -> None:
        if not backends:
            raise ValueError(f"{type(self).__name__} requires at least one backend")
        self._backends = dict(backends)

    async def aclose(self) -> None:
        await close_backends(self._backends.values())

    def _strategy(self, backend: str) -> BackendBase:
        strat = self._backends.get(backend)
        if strat is None or not strat.is_configured():
            raise BackendUnavailable(
                f"backend {backend!r} is not configured for {self.MANIFEST.weaver_id!r}"
            )
        return strat

    def backend_ready(self, backend: str) -> bool:
        strat = self._backends.get(backend)
        return strat is not None and strat.is_configured()

    def supports_request_pacing(self, backend: str) -> bool:
        return bool(getattr(self._backends.get(backend), "supports_request_pacing", False))

    def backend_fingerprint(self, backend: str) -> str:
        strat = self._backends.get(backend)
        # Guard on is_configured(): fingerprint() may read the data source, which an
        # unconfigured backend can't. It never produces a cached result anyway
        # (execute_batch raises BackendUnavailable upstream).
        if strat is None or not strat.is_configured():
            return f"unconfigured:{backend}"
        return strat.fingerprint()

    async def execute(
        self, capability_id, strand_set, *, requested_outputs, backend, params=None
    ) -> WeaveResult:
        results = await self.execute_batch(
            capability_id,
            [strand_set],
            requested_outputs=requested_outputs,
            backend=backend,
            params=params,
        )
        return results[0]

    async def execute_batch(
        self,
        capability_id,
        strand_sets,
        *,
        requested_outputs,
        backend,
        params: dict[str, Any] | None = None,
    ) -> list[WeaveResult]:
        cap = require_capability(self, capability_id, backend)
        validate_request_pacing(self, backend)
        strategy = self._strategy(backend)  # raises BackendUnavailable
        # Resolve params against the declaration (defaults + validation). The executor
        # normally does this, but a direct execute_batch caller (e.g. the CLI's `run`)
        # relies on it here too; resolving twice is idempotent.
        effective_params = cap.resolve_params(params)
        consumed = tuple(sorted(cap.consumes))
        queries = [
            {t: (ss.get(t).value if ss.get(t) is not None else None) for t in consumed}
            for ss in strand_sets
        ]
        # Pre-resolve which output groups are triggered, so the backend keys its
        # fulfillment strategy off a declarative set (decisions.md B).
        groups_to_compute = cap.triggered_groups(requested_outputs)
        # An input with nothing in it (a blank cell, a None in a list) reaches no source:
        # some answer it with an error, one echoed it back as found (#530). A plain miss.
        sent = [i for i, q in enumerate(queries) if not _blank(q)]
        records = (
            await strategy.fetch(
                capability_id,
                [queries[i] for i in sent],
                requested_outputs=requested_outputs,
                groups_to_compute=groups_to_compute,
                params=effective_params,
            )
            if sent
            else []
        )
        validate_batch_size(
            len(sent),
            len(records),
            context=f"{self.MANIFEST.weaver_id}.{capability_id} [{backend}] backend",
        )
        mapper = type(self).MAPPER
        mapped = {
            i: mapper(
                r,
                capability=cap,
                requested_outputs=requested_outputs,
                backend=backend,
                weaver_version=self.MANIFEST.version,
                weaver_id=self.MANIFEST.weaver_id,
            )
            for i, r in zip(sent, records, strict=True)
        }
        return [
            mapped[i] if i in mapped
            else WeaveResult(capability_id=capability_id, weaver_version=self.MANIFEST.version,
                             backend_used=backend, computed_groups=frozenset(),
                             status=WeaveStatus.NO_MATCH)
            for i in range(len(queries))
        ]  # fmt: skip


def _blank(query: dict[str, Any]) -> bool:
    """Every consumed input is missing or empty."""
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in query.values())
