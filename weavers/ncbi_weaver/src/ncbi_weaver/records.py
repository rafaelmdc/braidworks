"""NCBI's taxon results as core records, and the one routing both backends share.

Both backends resolve names and taxids into the taxon-specific ``TaxonMatch``
(``intermediate.py``), which keeps their outputs identical. At the edge, ``taxon_record``
turns a match into core's ``ResolverRecord``, so the weaver runs on core's shared
dispatch and mappers like every other source (#552).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from braidworks.core import Candidate, MatchStatus, ResolverRecord, UnsupportedCapability

from . import vocab
from .intermediate import CandidateMatch, LineageEntry, TaxonMatch, TaxonMatchStatus

_STATUS = {
    TaxonMatchStatus.RESOLVED: MatchStatus.RESOLVED,
    TaxonMatchStatus.FUZZY_UNIQUE: MatchStatus.FUZZY_UNIQUE,
    TaxonMatchStatus.AMBIGUOUS: MatchStatus.AMBIGUOUS,
    TaxonMatchStatus.NO_MATCH: MatchStatus.NO_MATCH,
    TaxonMatchStatus.ERROR: MatchStatus.ERROR,
}


def _lineage_value(lineage: list[LineageEntry]) -> list[dict]:
    return [{"taxid": e.taxid, "rank": e.rank, "name": e.name} for e in lineage]


def _species_id(lineage: list[LineageEntry]) -> int | None:
    """The species-rank ancestor's taxid (the taxon itself when it *is* a species, which
    appears as the last species entry in its own lineage). ``None`` above the species
    rank (e.g. a genus), so a species-keyed consumer simply doesn't route from there."""
    return next((e.taxid for e in lineage if e.rank == "species"), None)


def _candidate(candidate: CandidateMatch) -> Candidate:
    return Candidate(
        values={
            vocab.TAXON_ID: candidate.taxid,
            vocab.SCIENTIFIC_NAME: candidate.name,
            vocab.TAXON_RANK: candidate.rank,
        },
        score=candidate.score,
    )


def taxon_record(match: TaxonMatch, query: dict[str, Any]) -> ResolverRecord:
    """One ``TaxonMatch`` as a core ``ResolverRecord`` for ``query``."""
    values = {
        vocab.TAXON_ID: match.taxid,
        vocab.SCIENTIFIC_NAME: match.scientific_name,
        vocab.TAXON_RANK: match.rank,
        vocab.PARENT_ID: match.parent_taxid,
        vocab.MATCH_TYPE: match.match_type,
        vocab.REVIEW_REQUIRED: match.requires_review,
        vocab.LINEAGE: _lineage_value(match.lineage),
        vocab.SPECIES_ID: _species_id(match.lineage),
    }
    candidates = [_candidate(c) for c in match.candidates]
    flagged = match.status is TaxonMatchStatus.FUZZY_UNIQUE or match.requires_review
    if flagged and not candidates and match.taxid is not None:
        # What accepting a flagged answer means: the match itself, by id, name and rank.
        candidates = [
            _candidate(
                CandidateMatch(
                    taxid=match.taxid,
                    name=match.scientific_name or "",
                    rank=match.rank or "",
                    match_type=match.match_type,
                    score=match.score,
                )
            )
        ]
    return ResolverRecord(
        query=query,
        status=_STATUS[match.status],
        values={k: v for k, v in values.items() if v is not None},
        score=match.score,
        requires_review=match.requires_review,
        candidates=candidates,
        error=match.error,
        warnings=tuple(match.warnings),
    )


def _number_as_name(match: TaxonMatch, value: Any) -> TaxonMatch:
    """A number given as an organism name is read by NCBI as a taxid: a stray strain
    number in a name column would resolve to an unrelated organism. Found or not, such
    a match is offered for review with a note, never resolved silently (#530)."""
    if not str(value or "").strip().isdigit() or match.taxid is None:
        return match
    note = (
        f"{str(value).strip()!r} is a number, read as NCBI taxid {match.taxid}; check it is meant"
    )
    status = (
        TaxonMatchStatus.FUZZY_UNIQUE if match.status is TaxonMatchStatus.RESOLVED else match.status
    )
    return replace(match, status=status, requires_review=True,
                   warnings=[*match.warnings, note])  # fmt: skip


async def answer(
    backend: Any,
    capability_id: str,
    queries: list[dict[str, Any]],
    *,
    groups: frozenset[str],
    params: dict[str, Any] | None,
) -> list[Any]:
    """Run one NCBI capability on a backend's taxon operations; one record per query."""
    options = params or {}
    if capability_id in (vocab.RESOLVE_NAME, vocab.DESCRIBE_TAXON):
        input_type = vocab.ORGANISM_NAME if capability_id == vocab.RESOLVE_NAME else vocab.TAXON_ID
        values = [query.get(input_type) for query in queries]
        matches = await backend.resolve(capability_id, values, need_lineage="lineage" in groups)
        if capability_id == vocab.RESOLVE_NAME:
            matches = [_number_as_name(m, v) for m, v in zip(matches, values, strict=True)]
        return [taxon_record(m, q) for m, q in zip(matches, queries, strict=True)]
    operation = _OPERATIONS.get(capability_id)
    method = getattr(backend, operation, None) if operation else None
    if not callable(method):
        raise UnsupportedCapability(f"{type(backend).__name__} does not support {capability_id}")
    if capability_id == vocab.LIST_CHILDREN:
        return await method(queries, rank=options.get("rank"))
    if capability_id == vocab.LIST_GENOMES:
        return await method(
            queries,
            reference_only=bool(options.get("reference_only", False)),
            annotated_only=bool(options.get("annotated_only", False)),
            assembly_level=options.get("assembly_level"),
        )
    if capability_id == vocab.LIST_ORTHOLOGS:
        return await method(queries, taxon_filter=options.get("taxon_filter"))
    if capability_id == vocab.RESOLVE_GENE:
        return await method(queries, taxon=options.get("taxon", "9606"))
    if capability_id in (vocab.DESCRIBE_GENE, vocab.DESCRIBE_GENOME):
        return await method(queries, groups=groups)
    return await method(queries)  # describe_taxon_history, map_to_gene, describe_taxon_names


_OPERATIONS = {
    vocab.DESCRIBE_TAXON_HISTORY: "describe_taxon_history",
    vocab.LIST_CHILDREN: "list_children",
    vocab.LIST_GENOMES: "list_genomes",
    vocab.DESCRIBE_GENOME: "describe_genome",
    vocab.RESOLVE_GENE: "resolve_gene",
    vocab.DESCRIBE_GENE: "describe_gene",
    vocab.LIST_ORTHOLOGS: "list_orthologs",
    vocab.MAP_TO_GENE: "map_to_gene",
    vocab.DESCRIBE_TAXON_NAMES: "describe_taxon_names",
    vocab.DESCRIBE_PROTEIN: "describe_protein",
}
