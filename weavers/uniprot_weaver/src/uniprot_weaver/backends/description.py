"""Exact primary-accession description: pure projections and bounded bulk acquisition."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from re import Pattern
from typing import Any

import httpx
from braidworks.core import ApiBackend, Batch, LookupRecord, format_exc

from uniprot_weaver.backends.jobs import _next_link
from uniprot_weaver.backends.validation import InvalidResponse, _object, _rows

SEQUENCE = "protein.sequence"
ANNOTATIONS = "protein.annotation.records"
_CHUNK = 25
_MAX_PAGES = 10


def _validate_evidence(value: Any) -> None:
    """Retain arbitrary source fields but validate evidence envelopes recursively."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "evidences":
                for evidence in _rows(child, "evidences"):
                    code = evidence.get("evidenceCode")
                    if not isinstance(code, str) or not code:
                        raise InvalidResponse("UniProt evidence must contain evidenceCode")
                    for field in ("source", "id"):
                        if evidence.get(field) is not None and not isinstance(evidence[field], str):
                            raise InvalidResponse(f"UniProt evidence {field} must be a string")
            _validate_evidence(child)
    elif isinstance(value, list):
        for child in value:
            _validate_evidence(child)


def annotation_records(entry: dict[str, Any], release: dict[str, str]) -> dict[str, Any]:
    """Preserve source evidence and coordinates without flattening or inventing them."""
    records: dict[str, Any] = {}
    for field in ("comments", "features", "references"):
        records[field] = deepcopy(_rows(entry.get(field, []), field))
    for feature in records["features"]:
        if not isinstance(feature.get("type"), str) or not feature["type"]:
            raise InvalidResponse("UniProt feature must contain type")
        if feature.get("location") is not None:
            _object(feature["location"], "feature location")
    for reference in records["references"]:
        if reference.get("citation") is not None:
            _object(reference["citation"], "reference citation")
    if entry.get("entryAudit") is not None:
        records["entryAudit"] = deepcopy(_object(entry["entryAudit"], "entryAudit"))
    if entry.get("proteinExistence") is not None:
        if not isinstance(entry["proteinExistence"], str):
            raise InvalidResponse("UniProt proteinExistence must be a string")
        records["proteinExistence"] = entry["proteinExistence"]
    records["release"] = dict(release)
    _validate_evidence(records)
    # Reject non-JSON numerical tokens, including NaN accepted by Python's decoder.
    try:
        json.dumps(records, allow_nan=False)
    except ValueError as exc:
        raise InvalidResponse("UniProt annotation contains a non-finite value") from exc
    return records


def describe_values(
    entry: dict[str, Any],
    groups: frozenset[str],
    release: dict[str, str],
    *,
    identity: dict[str, Any],
) -> dict[str, Any]:
    """Pure group projection; identity is normalized by the existing source mapper."""
    values = dict(identity)
    if "sequence" in groups:
        sequence = _object(entry.get("sequence"), "sequence")
        value = sequence.get("value")
        if not isinstance(value, str) or not value or not value.isascii() or not value.isalpha():
            raise InvalidResponse("UniProt canonical sequence must be a nonempty amino-acid string")
        if sequence.get("length") != len(value):
            raise InvalidResponse("UniProt canonical sequence length disagrees with sequence")
        values[SEQUENCE] = value
    if "annotations" in groups:
        values[ANNOTATIONS] = annotation_records(entry, release)
    return values


async def describe_batch(
    backend: ApiBackend,
    batch: Batch,
    *,
    groups: frozenset[str],
    fields: str,
    accession_pattern: Pattern[str],
    validate_entry: Callable[[dict[str, Any]], None],
    extract_identity: Callable[[dict[str, Any]], dict[str, Any]],
) -> list[LookupRecord]:
    """Exact accessions in bulk searches of ``_CHUNK``; a source failure discards only its
    whole chunk, an invalid entry only that accession."""

    async def request(chunk: list[str]) -> dict[str, Any]:
        url: str | None = "/uniprotkb/search"
        params: dict[str, Any] | None = {
            "query": " OR ".join(f"accession:{acc}" for acc in chunk),
            "format": "json",
            "size": "500",
        }
        if "annotations" not in groups:
            params["fields"] = fields + (",sequence" if "sequence" in groups else "")
        visited: set[str] = set()
        out: dict[str, Any] = {}
        while url:
            if url in visited or len(visited) >= _MAX_PAGES:
                raise InvalidResponse("UniProt description pagination repeats or exceeds budget")
            visited.add(url)
            response = await backend.get_if_found(url, params=params)
            if response is None:  # a 400/404
                if len(visited) > 1:
                    raise InvalidResponse("UniProt description continuation is unavailable")
                break
            body = _object(response.json(), "description response")
            release = {
                k: response.headers[h]
                for k, h in (
                    ("version", "x-uniprot-release"),
                    ("date", "x-uniprot-release-date"),
                )
                if h in response.headers
            }
            for entry in _rows(body.get("results"), "description results"):
                acc = entry.get("primaryAccession")
                if not isinstance(acc, str) or not acc:
                    raise InvalidResponse("UniProt description has no primaryAccession")
                # Secondary accession search hits must not substitute a different identity.
                if acc not in chunk:
                    continue
                if acc in out:
                    raise InvalidResponse("UniProt description repeats a primary accession")
                try:
                    validate_entry(entry)
                    out[acc] = describe_values(
                        entry, groups, release, identity=extract_identity(entry)
                    )
                except InvalidResponse as exc:  # this accession alone
                    out[acc] = InvalidResponse(format_exc(exc))
            url = _next_link(response)
            if url is not None:
                try:
                    next_url = response.url.join(url)
                except httpx.InvalidURL as exc:
                    raise InvalidResponse(
                        "UniProt description continuation URL is invalid"
                    ) from exc
                if next_url.scheme not in {"http", "https"} or not next_url.host:
                    raise InvalidResponse("UniProt description continuation must use HTTP(S)")
                url = str(next_url)
            params = None
        return out

    def key(value: Any) -> str:
        acc = str(value or "").strip().upper()
        return acc if accession_pattern.fullmatch(acc) else ""

    ids = batch.keys("protein.uniprot.accession", normalize=key)
    found = await backend.lookup(ids, request, chunk_size=_CHUNK, source="UniProt description")
    return batch.records(
        ids, found, lambda query, values: LookupRecord(query, True, deepcopy(values))
    )
