"""GtdbWeaver — the concrete Braidworks weaver for GTDB genome-based taxonomy (NCBI taxid / name -> GTDB species + lineage).

The routing/batching/mapping runtime is shared: this subclasses core's
``BackendDispatchWeaver`` and only declares its MANIFEST (from the generated vocab)
and its mapper: ``map_lookup``, or ``map_resolver`` for the records that send an NCBI id
to review because its genomes fall in several GTDB species (``taxonomy.MAJORITY_SHARE``).
The novel work is in the backends.
"""

from __future__ import annotations

from typing import Any

from braidworks.core import (
    BackendBase,
    BackendDispatchWeaver,
    ResolverRecord,
    WeaveResult,
    WeaverManifest,
    map_lookup,
    map_resolver,
)

from gtdb_weaver import vocab


def map_record(record: Any, **kwargs: Any) -> WeaveResult:
    """Map a lookup record, or a review record listing GTDB species, to a result."""
    if isinstance(record, ResolverRecord):
        return map_resolver(record, **kwargs)
    return map_lookup(record, **kwargs)


class GtdbWeaver(BackendDispatchWeaver):
    """Resolves inputs via the wired-in backends. The manifest declares only those."""

    MAPPER = staticmethod(map_record)

    def __init__(self, backends: dict[str, BackendBase]) -> None:
        super().__init__(backends)  # raises if empty
        self.MANIFEST: WeaverManifest = vocab.build_manifest(backends=tuple(sorted(backends)))
