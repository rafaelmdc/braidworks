"""Kept for compatibility: a ``TaxonMatch`` maps through core's shared resolver mapper.

NCBI's own mapper turned a ``TaxonMatch`` straight into a ``WeaveResult``. Both backends
now return core ``ResolverRecord``s (``records.taxon_record``), and core's ``map_resolver``
maps them like any other source's (#552). ``map_taxon_match`` keeps its signature.
"""

from __future__ import annotations

from braidworks.core import Capability, WeaveResult, map_resolver

from . import vocab
from .intermediate import TaxonMatch
from .records import taxon_record


def confidence_from_score(score: float | None) -> float:
    """Normalize a resolver score to a [0, 1] confidence (exact 1.0; 0..100 scaled)."""
    if score is None:
        return 1.0
    if score <= 1.0:
        return float(score)
    return min(score / 100.0, 1.0)


def map_taxon_match(
    match: TaxonMatch,
    *,
    capability: Capability,
    requested_outputs: frozenset[str],
    backend: str,
    weaver_version: str,
) -> WeaveResult:
    """Map a neutral ``TaxonMatch`` to a ``WeaveResult`` for the requested outputs."""
    return map_resolver(
        taxon_record(match, {}),
        capability=capability,
        requested_outputs=requested_outputs,
        backend=backend,
        weaver_version=weaver_version,
        weaver_id=vocab.WEAVER_ID,
    )
