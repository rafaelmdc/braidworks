"""The api backend for alphafold_weaver — the keyless EBI AlphaFold DB REST API.

Strategy: a UniProt ``protein.uniprot.accession`` is sent to
``GET /api/prediction/{accession}``. The endpoint returns a list of models — the
**preferred F1** one (``AF-{accession}-F1``) plus, for some proteins, alternative-isoform
models. The backend picks the representative F1 model (falling back to the lexicographically
smallest entry id) and emits its model file URL, mean pLDDT confidence, PAE plot, and
version, plus a full ``records`` metadata blob (incl. the pLDDT confidence breakdown).

**Determinism:** the F1-first pick is stable within one observed source response.
F1 can be a partial fragment, not a complete protein model. An accession with no
AlphaFold model (404) is a clean ``NO_MATCH``.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``). The JSON shape was validated
against the live API (prediction for P04637 -> AF-P04637-F1).
"""

from __future__ import annotations

import math
import re
from typing import Any

import httpx
from braidworks.core import ApiBackend, Batch, InvalidResponse, LookupRecord, handles
from braidworks.core.source_identity import remote_fingerprint

from alphafold_weaver.vocab import REQUEST_POLICIES

DEFAULT_BASE_URL = "https://alphafold.ebi.ac.uk"


def _validated_entries(body: Any) -> list[dict[str, Any]]:
    if not isinstance(body, list):
        raise InvalidResponse("AlphaFold response must be a list")
    for entry in body:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("entryId"), str)
            or not entry["entryId"]
        ):
            raise InvalidResponse("AlphaFold entry must contain an entryId")
        for field in ("uniprotStart", "uniprotEnd"):
            value = entry.get(field)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 1
            ):
                raise InvalidResponse(f"AlphaFold {field} must be a positive integer or null")
        for field in ("uniprotSequence", "sequence"):
            if entry.get(field) is not None and not isinstance(entry[field], str):
                raise InvalidResponse(f"AlphaFold {field} must be a string or null")
        start, end = entry.get("uniprotStart"), entry.get("uniprotEnd")
        sequence = entry.get("uniprotSequence")
        if (
            start is not None
            and end is not None
            and (start > end or (sequence and end > len(sequence)))
        ):
            raise InvalidResponse("AlphaFold residue range is inconsistent with sequence")
        for field in ("pdbUrl", "cifUrl", "paeImageUrl", "paeDocUrl", "plddtDocUrl"):
            if entry.get(field) is not None and not isinstance(entry[field], str):
                raise InvalidResponse(f"AlphaFold {field} must be a string or null")
        for field in (
            "globalMetricValue",
            "latestVersion",
            "fractionPlddtVeryHigh",
            "fractionPlddtConfident",
            "fractionPlddtLow",
            "fractionPlddtVeryLow",
        ):
            value = entry.get(field)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise InvalidResponse(f"AlphaFold {field} must be a finite number or null")
    return body


def _pick(entries: list[dict[str, Any]], accession: str) -> dict[str, Any]:
    """Prefer ``AF-{accession}-F1``; F1 may be a partial overlapping fragment."""
    canonical_id = f"AF-{accession}-F1"
    canonical = next((e for e in entries if e.get("entryId") == canonical_id), None)
    return canonical or min(entries, key=lambda e: e.get("entryId") or "")


def _coverage(entry: dict[str, Any]) -> dict[str, Any]:
    start, end = entry.get("uniprotStart"), entry.get("uniprotEnd")
    sequence = entry.get("uniprotSequence")
    length = len(sequence) if sequence else None
    status = "unknown"
    if start is not None and end is not None:
        if start > 1 or (length is not None and end < length):
            status = "partial"
        elif length is not None and start == 1 and end == length:
            status = "full_sequence"
    fragment = re.search(r"-F(\d+)$", entry["entryId"])
    return {
        "uniprot_start": start,
        "uniprot_end": end,
        "sequence_length": length,
        "model_length": end - start + 1 if start is not None and end is not None else None,
        "fragment_number": int(fragment[1]) if fragment else None,
        "status": status,
    }


def _extract(entry: dict[str, Any]) -> dict[str, Any]:
    """Map one AlphaFold prediction entry to produced type_ids (omitting absent fields)."""
    records = {
        "entry_id": entry.get("entryId"),
        "coverage": _coverage(entry),
        "mean_plddt": entry.get("globalMetricValue"),
        "version": entry.get("latestVersion"),
        "model_url": entry.get("pdbUrl"),
        "cif_url": entry.get("cifUrl"),
        "pae_image_url": entry.get("paeImageUrl"),
        "plddt": {
            "very_high": entry.get("fractionPlddtVeryHigh"),
            "confident": entry.get("fractionPlddtConfident"),
            "low": entry.get("fractionPlddtLow"),
            "very_low": entry.get("fractionPlddtVeryLow"),
        },
    }
    candidates: dict[str, Any] = {
        "structure.alphafold.entry_id": entry.get("entryId"),
        "structure.alphafold.mean_plddt": entry.get("globalMetricValue"),
        "structure.alphafold.model_url": entry.get("pdbUrl"),
        "structure.alphafold.pae_image_url": entry.get("paeImageUrl"),
        "structure.alphafold.version": entry.get("latestVersion"),
        "structure.alphafold.records": records,
    }
    return {k: v for k, v in candidates.items() if v is not None}


def _models(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """One explicit identity per observed model/version; conflicts cannot pick a winner."""
    distinct = {}
    for entry in entries:
        version = entry.get("latestVersion")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise InvalidResponse("AlphaFold model enumeration requires a positive version")
        identity = f"{entry['entryId']}@v{version}"
        if identity in distinct and distinct[identity] != entry:
            raise InvalidResponse(f"Conflicting AlphaFold model identity {identity}")
        distinct[identity] = entry
    identities = sorted(distinct)
    records = []
    for identity in identities:
        entry = distinct[identity]
        record = _extract(entry)["structure.alphafold.records"]
        record.update(
            model_id=identity,
            provider_id=entry.get("providerId"),
            uniprot_accession=entry.get("uniprotAccession"),
        )
        records.append(record)
    return {
        "structure.alphafold.model_id": identities,
        "structure.alphafold.models": records,
        "structure.alphafold.model_coverage": {
            "scope": "API-returned entries; archive-only fragments excluded",
        },
    }


class AlphafoldApiBackend(ApiBackend):
    """AlphaFold DB REST backend. Always configured — the API is free, no key."""

    source = "alphafold"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = DEFAULT_BASE_URL

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        super().__init__(base_url=base_url, client=client, max_in_flight=max_concurrency)

    def fingerprint(self) -> str:
        """A live service; the fingerprint pins the REST API contract."""
        return remote_fingerprint(
            "alphafold_weaver-api", self._base_url, contract="alphafold-api-v1"
        )

    async def _predictions(self, ids: list[str]):
        """Each accession's prediction entries. AlphaFold answers 400 for a malformed or
        unmappable accession and 404 for none: both are misses, as is an empty list."""

        async def request(accessions: list[str]) -> dict[str, list[dict[str, Any]]]:
            (accession,) = accessions  # the endpoint takes one accession
            resp = await self.http.get(f"/api/prediction/{accession}")
            resp.raise_for_status()
            entries = _validated_entries(resp.json())
            return {accession: entries} if entries else {}

        return await self.lookup(ids, request, source="AlphaFold API")

    @handles("describe_model")
    async def describe_model(self, batch: Batch) -> list[LookupRecord]:
        ids = batch.keys("protein.uniprot.accession")
        found = await self._predictions(ids)
        confidence = "confidence" in batch.groups
        return batch.records(
            ids,
            found,
            lambda query, entries: _record(
                query, _pick(entries, str(query["protein.uniprot.accession"]).strip()), confidence
            ),
        )

    @handles("describe_missense")
    async def describe_missense(self, batch: Batch) -> list[LookupRecord]:
        """AlphaMissense: the mean predicted pathogenicity of substitutions at each residue,
        from ``GET /api/annotations/{accession}.json?type=MUTAGEN`` (one accession per call;
        404 when AlphaFold DB has no scores)."""

        async def request(accessions: list[str]) -> dict[str, dict[str, Any]]:
            (accession,) = accessions
            resp = await self.http.get(
                f"/api/annotations/{accession}.json", params={"type": "MUTAGEN"}
            )
            resp.raise_for_status()
            values = _missense(resp.json())
            return {accession: values} if values else {}

        ids = batch.keys("protein.uniprot.accession")
        found = await self.lookup(ids, request, chunk_size=1, source="AlphaFold annotations")
        return batch.records(ids, found, lambda q, values: LookupRecord(q, True, dict(values)))

    @handles("list_models")
    async def list_models(self, batch: Batch) -> list[LookupRecord]:
        ids = batch.keys("protein.uniprot.accession")
        found = await self._predictions(ids)

        def build(query: dict[str, Any], entries: list[dict[str, Any]]) -> LookupRecord:
            try:
                return LookupRecord(query=query, values=_models(entries), found=True)
            except InvalidResponse as exc:
                return LookupRecord(query=query, error=str(exc))

        return batch.records(ids, found, build)

    @handles("describe_prediction")
    async def describe_prediction(self, batch: Batch) -> list[LookupRecord]:
        """A versioned model id (``AF-P04637-F1@v4``): that exact entry and version, never
        a different one."""
        ids = batch.keys("structure.alphafold.model_id", normalize=_model_entry)
        found = await self._predictions(ids)
        confidence = "confidence" in batch.groups

        def build(query: dict[str, Any], entries: list[dict[str, Any]]) -> LookupRecord:
            entry_id, version = _model_identity(query)
            candidates = [
                entry
                for entry in entries
                if entry["entryId"] == entry_id and entry.get("latestVersion") == version
            ]
            if not candidates:
                return LookupRecord(
                    query=query,
                    error="Requested AlphaFold model version is unavailable; refusing a different identity",
                )
            if any(entry != candidates[0] for entry in candidates):
                return LookupRecord(query=query, error="Conflicting AlphaFold model identity")
            return _record(query, candidates[0], confidence)

        return batch.records(ids, found, build)


def _missense(body: Any) -> dict[str, Any] | None:
    """The AlphaMissense annotation -> one row per residue (position, amino acid, mean
    score), or ``None`` when the answer carries none."""
    if not isinstance(body, dict):
        raise InvalidResponse("AlphaFold annotations response must be an object")
    sequence = body.get("sequence") or ""
    annotation = next(
        (
            a
            for a in body.get("annotation") or []
            if isinstance(a, dict) and a.get("type") == "MUTAGEN"
        ),
        None,
    )
    if annotation is None:
        return None
    residues = []
    for region in annotation.get("regions") or []:
        start, end = region.get("start"), region.get("end")
        if not isinstance(start, int) or start != end:
            raise InvalidResponse("AlphaMissense region must be a single residue")
        try:
            score = float(region["annotation_value"])
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidResponse("AlphaMissense score must be a number") from exc
        residue = sequence[start - 1] if 0 < start <= len(sequence) else None
        residues.append({"position": start, "residue": residue, "mean_score": score})
    residues.sort(key=lambda r: r["position"])
    detail = {
        "model": body.get("id"),
        "substitutions_url": annotation.get("source_url"),
        "evidence": annotation.get("evidence"),
        "scale": [0, 1],
        "interpretation": "mean AlphaMissense pathogenicity over the 19 substitutions at a residue",
    }
    return {"protein.alphamissense.residues": residues, "protein.alphamissense.detail": detail}


_MODEL_ID = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)@v([1-9][0-9]*)")


def _model_identity(query: dict[str, Any]) -> tuple[str, int]:
    matched = _MODEL_ID.fullmatch(str(query.get("structure.alphafold.model_id") or ""))
    return (matched[1], int(matched[2])) if matched else ("", 0)


def _model_entry(value: Any) -> str:
    """The entry id to ask for, or "" (a miss) for a malformed model id."""
    matched = _MODEL_ID.fullmatch(str(value or ""))
    return matched[1] if matched else ""


def _record(query: dict[str, Any], selected: dict[str, Any], confidence: bool) -> LookupRecord:
    values = _extract(selected)
    coverage = values["structure.alphafold.records"]["coverage"]
    if confidence:
        values["structure.alphafold.confidence"] = {
            "entry_id": selected["entryId"],
            "version": selected.get("latestVersion"),
            "coverage": dict(coverage),
            "pae_json_url": selected.get("paeDocUrl"),
            "plddt_json_url": selected.get("plddtDocUrl"),
            "plddt_scale": [0, 100],
            "pae_unit": "angstrom",
            "interpretation": "predicted confidence; pLDDT is local, PAE is relative placement",
        }
    warnings = []
    if coverage["status"] == "partial":
        warnings.append(
            "Selected AlphaFold model covers a partial sequence fragment; F1 does not imply full protein coverage"
        )
    return LookupRecord(query=query, found=True, values=values, warnings=tuple(warnings))
