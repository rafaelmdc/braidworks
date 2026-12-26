"""The api backend for pdbe_weaver — the keyless EBI PDBe REST API.

Strategy: a UniProt ``protein.uniprot.accession`` is sent to
``GET /pdbe/api/mappings/best_structures/{accession}``. PDBe returns one row per
(structure, chain) mapping, so a protein yields many rows. The backend:
  * **dedups to distinct PDB structures** (``pdb_id``), keeping the best-covering chain;
  * orders them best-first — coverage descending, then resolution ascending, then pdb_id;
  * emits ``structure.pdb.ids``, ``structure.pdb.count`` (how many distinct structures)
    and ``structure.pdb.records`` (method/resolution/coverage) — every structure, no cap.

**Determinism:** the fixed sort means the same accession always yields the same list.
An accession with no structures (PDBe 404, or an empty mapping) is a clean ``NO_MATCH``.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``). The JSON shape was validated
against the live API (best_structures for P04637).
"""

from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from copy import deepcopy
from dataclasses import replace
from typing import Any

import httpx
from braidworks.core import ApiBackend, Batch, Found, InvalidResponse, LookupRecord, handles
from braidworks.core.source_identity import remote_fingerprint

from pdbe_weaver.structure_detail import (
    SIFTS_COMPRESSED_LIMIT,
    DetailFormatError,
    coordinate_artifacts,
    sifts_residues,
    source_detail,
)
from pdbe_weaver.vocab import CHUNK_SIZES, REQUEST_POLICIES

DEFAULT_BASE_URL = "https://www.ebi.ac.uk/pdbe/api"
_SUMMARY_CHUNK = 200  # pdb ids per POST /pdb/entry/summary request (keeps the body bounded)
_WORST_RESOLUTION = 1e9  # sort sentinel for entries with no resolution (NMR/EM sometimes)


def _validated_mapping(body: Any, requested: list[str], *, summaries: bool = False) -> dict:
    """Validate the keyed PDBe envelope before projecting source rows."""
    if not isinstance(body, dict):
        raise InvalidResponse("PDBe response must be an object keyed by requested identifier")
    expected = {key.upper() for key in requested}
    result = {}
    for key, rows in body.items():
        if key.upper() not in expected:
            raise InvalidResponse("PDBe response contains an unrequested identifier")
        if not isinstance(rows, list):
            raise InvalidResponse("PDBe identifier rows must be a list")
        for row in rows:
            if not isinstance(row, dict):
                raise InvalidResponse("PDBe row must be an object")
            if summaries:
                if not isinstance(row.get("title"), str) or not row["title"]:
                    raise InvalidResponse("PDBe summary must contain a title")
                method = row.get("experimental_method", [])
                if not isinstance(method, list) or any(not isinstance(m, str) for m in method):
                    raise InvalidResponse("PDBe summary methods must be a string list")
            else:
                if not isinstance(row.get("pdb_id"), str) or not row["pdb_id"]:
                    raise InvalidResponse("PDBe mapping must contain a PDB identifier")
                for field in ("coverage", "resolution"):
                    value = row.get(field)
                    if value is not None and (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                    ):
                        raise InvalidResponse(f"PDBe {field} must be a finite number or null")
        result[key.upper()] = rows
    return result


def _record(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "pdb_id": raw.get("pdb_id"),
        "method": raw.get("experimental_method"),
        "resolution": raw.get("resolution"),
        "coverage": raw.get("coverage"),
        "chain_id": raw.get("chain_id"),
        "ranges": {
            "uniprot": {
                "start": raw.get("unp_start"),
                "end": raw.get("unp_end"),
                "namespace": "UniProt residue position",
            },
            "structure": {
                "start": raw.get("start"),
                "end": raw.get("end"),
                "namespace": "PDBe best_structures reported start/end; author numbering not inferred",
            },
            "interpretation": "observed coverage span, not a residue alignment",
        },
        "source": dict(raw),
    }


def _sort_key(rec: dict[str, Any]) -> tuple[float, float, str]:
    """Best-first total order: coverage desc, resolution asc, then pdb_id (stable)."""
    return (
        -(rec.get("coverage") or 0.0),
        rec.get("resolution") or _WORST_RESOLUTION,
        rec.get("pdb_id") or "",
    )


def _ligand_records(rows: Any) -> list[dict[str, Any]]:
    """PDBe's ligand list (one ``{ligand_id: detail}`` object per ligand) -> one record
    per ligand, sorted by id."""
    if not isinstance(rows, list):
        raise InvalidResponse("PDBe ligands must be a list")
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidResponse("PDBe ligand must be an object")
        for ligand_id, detail in row.items():
            if not isinstance(detail, dict):
                raise InvalidResponse("PDBe ligand detail must be an object")
            out[ligand_id] = {
                "id": ligand_id,
                "name": detail.get("name"),
                "pdb_ids": sorted(set(detail.get("pdbs") or [])),
                "acts_as": list(detail.get("acts_as") or []),
                "directly_interacts": detail.get("directly_interacts"),
            }
    return [out[k] for k in sorted(out)]


def _extract(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Dedup PDBe (structure, chain) rows to distinct best structures, ordered."""
    chains: dict[str, dict[str, dict[str, Any]]] = {}
    for raw in rows:
        pid = raw.get("pdb_id")
        if pid:
            serialized = json.dumps(raw, sort_keys=True, separators=(",", ":"))
            chains.setdefault(pid, {})[serialized] = _record(raw)
    by_id: dict[str, dict[str, Any]] = {}
    for pid, evidence in chains.items():
        # Scientific ranking is unchanged; chain ID and complete source evidence
        # break equal-rank ties independently of upstream row order.
        ordered_chains = sorted(
            evidence.values(),
            key=lambda rec: (
                *_sort_key(rec),
                str(rec.get("chain_id") or ""),
                json.dumps(rec["source"], sort_keys=True, separators=(",", ":")),
            ),
        )
        representative = dict(ordered_chains[0])
        representative["chains"] = ordered_chains
        by_id[pid] = representative
    ordered = sorted(by_id.values(), key=_sort_key)
    return {
        # The fan dimension (set_outputs): every distinct PDB id, so a caller can fan out
        # one child per structure; the executor's max_expansion bounds any runaway.
        "pdb.id": [r["pdb_id"] for r in ordered],
        "structure.pdb.ids": [r["pdb_id"] for r in ordered],
        "structure.pdb.count": len(by_id),
        "structure.pdb.records": ordered,
    }


def _describe(pdb_id: str, obj: dict[str, Any]) -> dict[str, Any]:
    """One PDBe entry summary (/pdb/entry/summary/{id}) -> describe_structure outputs."""
    method = obj.get("experimental_method") or []
    return {
        "structure.pdb.title": obj.get("title"),
        "structure.pdb.method": method[0] if method else None,
        "structure.pdb.release_date": obj.get("release_date"),
        "structure.pdb.detail": {
            "pdb_id": pdb_id,
            "title": obj.get("title"),
            "method": method,
            "release_date": obj.get("release_date"),
            "deposition_date": obj.get("deposition_date"),
            "authors": obj.get("entry_authors"),
        },
    }


_POST_FORM = {"Content-Type": "application/x-www-form-urlencoded"}
_DETAIL_ENDPOINTS = {
    "entities": "/pdb/entry/molecules",
    "assemblies": "/pdb/entry/assembly",
    "ligands": "/pdb/entry/ligand_monomers",
    "mappings": "/mappings/uniprot",
}


class PdbeApiBackend(ApiBackend):
    """PDBe REST backend. Always configured — the API is free, no key."""

    source = "pdbe"  # the limiter key, as in BRAIDWORKS_RATE_LIMITS=pdbe:api=...
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    chunk_sizes = CHUNK_SIZES  # a capability's own ids per request ([[capability]] chunk_size)
    default_base_url = DEFAULT_BASE_URL

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(base_url=base_url, client=client)

    def fingerprint(self) -> str:
        """Identify the effective endpoint and result-affecting policy, not live contents."""
        endpoint = (
            str(self._client.base_url)
            if self._client is not None and str(self._client.base_url)
            else self._base_url
        )
        return remote_fingerprint("pdbe-api", endpoint, acquisition="all-structures")

    @handles("list_structures")
    async def list_structures(self, batch: Batch) -> list[LookupRecord]:
        """A protein's structures: distinct accessions share POST chunks of 100 (a single
        accession uses GET); PDBe keys the answer by accession in upper case."""

        async def request(chunk: list[str]) -> dict[str, list[dict[str, Any]]]:
            if len(chunk) == 1:
                response = await self.http.get(f"/mappings/best_structures/{chunk[0]}")
            else:
                response = await self.http.post(
                    "/mappings/best_structures",
                    content=",".join(chunk),
                    headers={"Content-Type": "text/plain"},
                )
            response.raise_for_status()
            mapping = _validated_mapping(response.json(), chunk)
            rows = {accession: mapping.get(accession.upper()) for accession in chunk}
            return {accession: found for accession, found in rows.items() if found}

        ids = batch.keys("protein.uniprot.accession")
        found = await self.lookup(ids, request, source="PDBe API")
        return batch.records(ids, found, lambda q, rows: LookupRecord(q, True, _extract(rows)))

    @handles("list_ligands")
    async def list_ligands(self, batch: Batch) -> list[LookupRecord]:
        """Every small molecule seen bound to a protein in PDB structures. PDBe answers
        one accession per call (``GET /uniprot/ligands/{accession}``; no POST form)."""

        async def request(chunk: list[str]) -> dict[str, list[dict[str, Any]]]:
            (accession,) = chunk
            response = await self.http.get(f"/uniprot/ligands/{accession}")
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise InvalidResponse("PDBe ligands response must be an object")
            rows = next((v for k, v in body.items() if k.upper() == accession.upper()), None)
            ligands = _ligand_records(rows) if rows is not None else []
            return {accession: ligands} if ligands else {}

        ids = batch.keys("protein.uniprot.accession")
        found = await self.lookup(ids, request, chunk_size=1, source="PDBe ligands")
        return batch.records(
            ids,
            found,
            lambda q, rows: LookupRecord(
                q,
                True,
                {
                    "protein.ligand.ids": [r["id"] for r in rows],
                    "protein.ligand.records": rows,
                },
            ),
        )

    @handles("describe_structure")
    async def describe_structure(self, batch: Batch) -> list[LookupRecord]:
        """PDB ids -> their summaries via the bulk ``POST /pdb/entry/summary`` endpoint
        (one comma-separated id list per chunk), then the detail groups asked for."""
        quality = "quality" in batch.groups

        async def summaries(chunk: list[str]) -> dict[str, dict[str, Any]]:
            response = await self.http.post(
                "/pdb/entry/summary", content=",".join(chunk), headers=_POST_FORM
            )
            response.raise_for_status()
            body = _validated_mapping(response.json(), chunk, summaries=True)
            asked = {pid.lower(): pid for pid in chunk}  # PDBe answers in lower case
            return {asked[key.lower()]: rows[0] for key, rows in body.items() if rows}

        async def quality_scores(chunk: list[str]) -> dict[str, dict[str, Any]]:
            response = await self.http.post(
                "/validation/summary_quality_scores/entry",
                content=",".join(chunk),
                headers=_POST_FORM,
            )
            response.raise_for_status()
            return _validated_quality(response.json(), chunk)

        pids = batch.keys("pdb.id")
        found = await self.lookup(pids, summaries, source="PDBe API")
        scores = Found()
        if quality:
            scores = await self.lookup(
                pids, quality_scores, chunk_size=_SUMMARY_CHUNK, source="PDBe quality"
            )
            found = found | Found(failed=scores.failed)

        def build(query: dict[str, Any], obj: dict[str, Any]) -> LookupRecord:
            pid = str(query.get("pdb.id", "")).strip()
            values = _describe(pid, obj)
            if quality:
                row = scores.get(pid.lower())
                values["structure.pdb.quality"] = {
                    "pdb_id": pid.lower(),
                    "method": obj.get("experimental_method", []),
                    "metrics": dict(row) if row is not None else None,
                    "available": row is not None,
                    "source": "PDBe validation/summary_quality_scores/entry",
                    "interpretation": "provider entry-level metrics; missing values remain unknown; not a cross-method ranking",
                }
            return LookupRecord(query=query, found=True, values=values)

        records = batch.records(pids, found, build)
        return await self._supplement(records, batch.groups)

    async def _supplement(self, records: list[LookupRecord], groups: frozenset[str]):
        """Add the detail groups asked for to the found records; a failure for a structure
        makes its record an error, a 404 means that detail is not available."""
        ids = sorted(
            {
                str(record.query.get("pdb.id", "")).strip().lower()
                for record in records
                if record.found and not record.error
            }
        )
        selected = set(groups) & set(_DETAIL_ENDPOINTS)
        if "coordinates" in groups:
            selected.add("assemblies")
        details: dict[str, Found] = {}
        failed: dict[str, str] = {}
        for group in sorted(selected):
            endpoint = _DETAIL_ENDPOINTS[group]
            if group == "mappings":  # per entry: GET /mappings/uniprot/{id}

                async def request(chunk, endpoint=endpoint, group=group):
                    (pid,) = chunk
                    response = await self.http.get(f"{endpoint}/{pid}")
                    response.raise_for_status()
                    return {pid: source_detail(response.json(), {pid}, group).get(pid)}

                size = 1
            else:  # bulk: POST a comma-separated id list

                async def request(chunk, endpoint=endpoint, group=group):
                    response = await self.http.post(
                        endpoint, content=",".join(chunk), headers=_POST_FORM
                    )
                    response.raise_for_status()
                    return source_detail(response.json(), set(chunk), group)

                size = _SUMMARY_CHUNK
            label = "PDBe mapping" if group == "mappings" else f"PDBe {group}"
            details[group] = await self.lookup(ids, request, chunk_size=size, source=label)
            failed.update(details[group].failed)
        residues = Found()
        if "residues" in groups:
            residues = await self.lookup(
                ids,
                self._sifts,
                chunk_size=1,
                source="SIFTS",
                expected=(OSError, EOFError, ET.ParseError),
            )
            failed.update(residues.failed)
        output = []
        for record in records:
            pid = str(record.query.get("pdb.id", "")).strip().lower()
            if pid in failed:
                output.append(LookupRecord(query=record.query, error=failed[pid]))
                continue
            if not record.found or record.error:
                output.append(record)
                continue
            values = deepcopy(record.values)
            for group in selected & set(groups):
                source = details[group].get(pid)
                values[f"structure.pdb.{group}"] = {
                    "pdb_id": pid,
                    "records": deepcopy(source),
                    "available": source is not None,
                    "source": _DETAIL_ENDPOINTS[group],
                    "interpretation": "observed source identities and numbering; range endpoints are not a full residue alignment",
                }
            if "residues" in groups:
                value = residues.get(pid)
                values["structure.pdb.residues"] = (
                    deepcopy(value)
                    if value is not None
                    else {"pdb_id": pid, "available": False, "records": None}
                )
            if "coordinates" in groups:
                values["structure.pdb.coordinates"] = coordinate_artifacts(
                    pid, details["assemblies"].get(pid)
                )
            output.append(replace(record, values=values))
        return output

    async def _sifts(self, chunk: list[str]) -> dict[str, Any]:
        """One entry's SIFTS residue mapping, streamed within a compressed byte limit."""
        (pid,) = chunk
        if not re.fullmatch(r"[0-9][a-z0-9]{3}", pid):
            raise DetailFormatError("SIFTS requires a four-character PDB entry ID")
        url = f"https://ftp.ebi.ac.uk/pub/databases/msd/sifts/xml/{pid}.xml.gz"
        data = bytearray()
        async with self.http.stream("GET", url) as response:
            response.raise_for_status()
            async for part in response.aiter_bytes():
                data.extend(part)
                if len(data) > SIFTS_COMPRESSED_LIMIT:
                    raise DetailFormatError("SIFTS compressed byte limit exceeded")
        return {pid: sifts_residues(bytes(data), pid, url)}


def _validated_quality(body: Any, chunk: list[str]) -> dict[str, dict[str, Any]]:
    """Entry-level quality metrics keyed by lower-case PDB id."""
    asked = {pid.lower() for pid in chunk}
    if not isinstance(body, dict) or any(
        key.lower() not in asked or not isinstance(value, dict) for key, value in body.items()
    ):
        raise InvalidResponse("PDBe quality response must be keyed by requested entry")
    for value in body.values():
        for field in ("geometry_quality", "data_quality", "overall_quality"):
            metric = value.get(field)
            if metric is not None and (
                isinstance(metric, bool)
                or not isinstance(metric, (float, int))
                or not math.isfinite(metric)
            ):
                raise InvalidResponse("PDBe quality metrics must be finite numbers or null")
    return {key.lower(): value for key, value in body.items()}
