"""Exact primary-accession description: pure projections and bounded bulk acquisition."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from re import Pattern
from typing import Any

import httpx
from braidworks.core import ApiBackend, Batch, LookupRecord, Page, format_exc

from uniprot_weaver.backends.jobs import _next_link
from uniprot_weaver.backends.validation import InvalidResponse, _object, _rows

SEQUENCE = "protein.sequence"
ANNOTATIONS = "protein.annotation.records"
STATUS = "protein.uniprot.status"
REPLACED_BY = "protein.uniprot.replaced_by"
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


def inactive_values(entry: dict[str, Any]) -> tuple[dict[str, Any], tuple[str, ...]]:
    """An inactive entry (merged, demerged, deleted): its status and replacements, and
    a warning saying so. It has no name, organism or sequence to describe."""
    acc = entry["primaryAccession"]
    reason = _object(entry.get("inactiveReason") or {}, "inactiveReason")
    status = str(reason.get("inactiveReasonType") or "inactive").lower()
    targets = [t for t in reason.get("mergeDemergeTo") or [] if isinstance(t, str)]
    into = {"merged": " into ", "demerged": " into "}.get(status, " to ")
    note = status + (into + ", ".join(targets) if targets else "")
    values = {"protein.uniprot.accession": acc, STATUS: status, REPLACED_BY: targets}
    return values, (f"UniProt: {acc} is no longer an entry: {note}",)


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
        params: dict[str, Any] = {
            "query": " OR ".join(f"accession:{acc}" for acc in chunk),
            "format": "json",
            "size": "500",
        }
        if "annotations" not in groups:
            params["fields"] = fields + (",sequence" if "sequence" in groups else "")
        out: dict[str, Any] = {}
        pages = backend.paginate(
            "/uniprotkb/search",
            params=params,
            next_page=_next_description_page,
            max_pages=_MAX_PAGES,
            label="UniProt description",
        )
        async for body in pages:
            response_headers = pages.last_response.headers
            body = _object(body, "description response")
            release = {
                k: response_headers[h]
                for k, h in (
                    ("version", "x-uniprot-release"),
                    ("date", "x-uniprot-release-date"),
                )
                if h in response_headers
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
                    if entry.get("entryType") == "Inactive":
                        out[acc] = inactive_values(entry)
                        continue
                    validate_entry(entry)
                    values = describe_values(
                        entry, groups, release, identity=extract_identity(entry)
                    )
                    out[acc] = ({**values, STATUS: "active"}, ())
                except InvalidResponse as exc:  # this accession alone
                    out[acc] = InvalidResponse(format_exc(exc))
        return out

    def key(value: Any) -> str:
        acc = str(value or "").strip().upper()
        return acc if accession_pattern.fullmatch(acc) else ""

    ids = batch.keys("protein.uniprot.accession", normalize=key)
    found = await backend.lookup(ids, request, chunk_size=_CHUNK, source="UniProt description")
    return batch.records(
        ids,
        found,
        lambda query, answer: LookupRecord(query, True, deepcopy(answer[0]), warnings=answer[1]),
    )


def _next_description_page(page: Page) -> tuple[str, None] | None:
    """The next page from the ``Link`` header: an HTTP(S) URL, relative ones joined."""
    url = _next_link(page.response)
    if url is None:
        return None
    try:
        next_url = page.response.url.join(url)
    except httpx.InvalidURL as exc:
        raise InvalidResponse("UniProt description continuation URL is invalid") from exc
    if next_url.scheme not in {"http", "https"} or not next_url.host:
        raise InvalidResponse("UniProt description continuation must use HTTP(S)")
    return str(next_url), None
