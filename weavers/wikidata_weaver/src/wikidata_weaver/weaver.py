"""WikidataWeaver — the concrete Braidworks weaver for Wikidata taxon names (scientific name -> QID, vernacular names, enwiki title).

The routing/batching/mapping runtime is shared: this subclasses core's
``BackendDispatchWeaver`` and only declares its MANIFEST (from the generated vocab).
Core maps each record with the mapper for its kind (resolve_taxon and map_from_taxid
are resolvers, describe_taxon a lookup). The novel work is in the backends.
"""

from __future__ import annotations

from braidworks.core import BackendBase, BackendDispatchWeaver, WeaverManifest

from wikidata_weaver import vocab


class WikidataWeaver(BackendDispatchWeaver):
    """Resolves inputs via the wired-in backends. The manifest declares only those."""

    def __init__(self, backends: dict[str, BackendBase]) -> None:
        super().__init__(backends)  # raises if empty
        self.MANIFEST: WeaverManifest = vocab.build_manifest(backends=tuple(sorted(backends)))
