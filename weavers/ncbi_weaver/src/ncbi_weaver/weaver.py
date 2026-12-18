"""NCBITaxonWeaver — the concrete Braidworks weaver for NCBI taxonomy."""

from __future__ import annotations

from typing import Any

from braidworks.core import BackendDispatchWeaver, WeaverManifest

from . import vocab


class NCBITaxonWeaver(BackendDispatchWeaver):
    """Resolves organism names/taxids via interchangeable ``local`` and ``api`` backends.

    The manifest declares whichever backends are actually wired in, so it never
    advertises a backend it cannot run. Construct via ``build_ncbi_weaver`` for
    the usual configuration-driven path. Runs on core's shared dispatch: each backend's
    ``fetch`` returns resolver records for the name/taxid capabilities and lookup records
    for the rest, and core maps each with its own mapper.
    """

    def __init__(self, backends: dict[str, Any]) -> None:
        if not backends:
            raise ValueError("NCBITaxonWeaver requires at least one backend")
        super().__init__(backends)
        self.MANIFEST: WeaverManifest = vocab.build_manifest(backends=tuple(sorted(backends)))

    def declared_manifest(self) -> WeaverManifest:
        """Describe all supported operations independently of enabled backends."""
        return vocab.build_manifest(backends=("local", "api"))
