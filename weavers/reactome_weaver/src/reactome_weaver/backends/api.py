"""The api backend for reactome_weaver — the keyless Reactome ContentService API.

Strategy: a UniProt ``protein.uniprot.accession`` is sent to
``GET /data/mapping/UniProt/{accession}/pathways``. Reactome resolves the accession to
its protein + species itself and returns the pathways it participates in. The backend
dedups to **distinct pathways** (by Reactome stable id), orders them by stable id, and
emits ``pathway.reactome.id`` (every distinct stId — the one→many fan dimension),
``pathway.reactome.names``, ``pathway.reactome.count`` (how many pathways) and
``pathway.reactome.records`` (``{st_id, name, in_disease}``) — every pathway, no cap.

**Determinism:** fixed ordering applies to the same observed response; live source
updates can change pathways. Conflicting duplicate stable IDs are source errors.
An accession with no pathways (Reactome 404/400, or an empty list) is a clean ``NO_MATCH``.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``). The JSON shape was validated
against the live API (mapping/UniProt/P04637/pathways).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, ClassVar

import httpx
from braidworks.core import ApiBackend, Batch, Found, InvalidResponse, LookupRecord, handles
from braidworks.core.source_identity import remote_fingerprint

from reactome_weaver.vocab import CHUNK_SIZES, REQUEST_POLICIES

DEFAULT_BASE_URL = "https://reactome.org/ContentService"
_ID_CHUNK = 100  # pathway ids per POST /data/query/ids request (keeps the body bounded)


def _validated_rows(body: Any, requested: list[str] | None = None) -> list[dict[str, Any]]:
    """Keep source schema and correlation rules at the Reactome boundary."""
    if not isinstance(body, list):
        raise InvalidResponse("Reactome response must be a list")
    by_id: dict[str, dict[str, Any]] = {}
    for row in body:
        if not isinstance(row, dict) or not isinstance(row.get("stId"), str) or not row["stId"]:
            raise InvalidResponse("Reactome row must contain a stable identifier")
        if requested is not None and row["stId"] not in requested:
            raise InvalidResponse("Reactome response contains an unrequested identifier")
        for field in ("displayName", "speciesName", "releaseDate", "schemaClass"):
            if row.get(field) is not None and not isinstance(row[field], str):
                raise InvalidResponse(f"Reactome {field} must be a string or null")
        for field in ("isInDisease", "isInferred"):
            if row.get(field) is not None and not isinstance(row[field], bool):
                raise InvalidResponse(f"Reactome {field} must be a boolean or null")
        previous = by_id.setdefault(row["stId"], row)
        if previous != row:
            raise InvalidResponse(f"Conflicting Reactome rows for {row['stId']}")
    return body


def _extract(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Dedup pathway rows to distinct pathways (by stId) and order by stId."""
    by_id: dict[str, dict[str, Any]] = {}
    for raw in rows:
        st_id = raw.get("stId")
        if not st_id or st_id in by_id:
            continue
        by_id[st_id] = {
            "st_id": st_id,
            "name": raw.get("displayName"),
            "in_disease": raw.get("isInDisease"),
            "species": raw.get("speciesName"),
            "is_inferred": raw.get("isInferred"),
            "source": deepcopy(raw),
        }
    records = sorted(by_id.values(), key=lambda p: p["st_id"])
    return {
        # The fan dimension (set_outputs): every distinct pathway stId, so a caller can
        # fan out one child per pathway; the executor's max_expansion bounds any runaway.
        "pathway.reactome.id": [r["st_id"] for r in records],
        # One name per pathway (its stable id when unnamed), so count == len(names).
        "pathway.reactome.names": [r["name"] or r["st_id"] for r in records],
        "pathway.reactome.count": len(by_id),
        "pathway.reactome.records": records,
    }


def _reactions(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Reaction rows -> distinct reactions by stable id, in id order."""
    by_id: dict[str, dict[str, Any]] = {}
    for raw in rows:
        by_id.setdefault(
            raw["stId"],
            {
                "st_id": raw["stId"],
                "name": raw.get("displayName"),
                "class": raw.get("schemaClass"),
                "species": raw.get("speciesName"),
                "in_disease": raw.get("isInDisease"),
                "is_inferred": raw.get("isInferred"),
            },
        )
    records = [by_id[k] for k in sorted(by_id)]
    return {
        "reaction.reactome.id": [r["st_id"] for r in records],
        "reaction.reactome.records": records,
    }


def _hierarchy(obj: dict[str, Any]) -> dict[str, Any]:
    events = obj.get("hasEvent")
    if events is not None:
        events = _validated_rows(events)
    return {
        "id": obj["stId"],
        "type": obj.get("schemaClass"),
        "children": sorted(
            [
                {"id": row["stId"], "type": row.get("schemaClass"), "name": row.get("displayName")}
                for row in {row["stId"]: row for row in events or []}.values()
            ],
            key=lambda row: row["id"],
        )
        if events is not None
        else None,
        "scope": "direct hasEvent children only; no recursive expansion or inferred parents",
    }


def _participants(body: Any, pid: str, release: int) -> dict[str, Any]:
    if not isinstance(body, list):
        raise InvalidResponse("Reactome participants must be a list")
    rows = {}
    for row in body:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("schemaClass"), str)
            or isinstance(row.get("peDbId"), bool)
            or not isinstance(row.get("peDbId"), int)
        ):
            raise InvalidResponse("Reactome participant must have a typed provider ID")
        references = row.get("refEntities")
        if references is not None and (
            not isinstance(references, list) or any(not isinstance(ref, dict) for ref in references)
        ):
            raise InvalidResponse("Reactome participant references must be objects")
        key = row["peDbId"]
        if key in rows and rows[key]["source"] != row:
            raise InvalidResponse("Conflicting Reactome participant identity")
        rows[key] = {
            "physical_entity_id": key,
            "observed_release": release,
            "type": row["schemaClass"],
            "name": row.get("displayName"),
            "references": deepcopy(references) if references is not None else None,
            "source": deepcopy(row),
        }
    return {
        "event_id": pid,
        "observed_release": release,
        "records": [rows[key] for key in sorted(rows)],
        "scope": "provider event participants; numeric IDs are scoped to the observed release, entity types retained",
    }


_REACTION_CLASSES = frozenset(
    {"Reaction", "BlackBoxEvent", "FailedReaction", "Polymerisation", "Depolymerisation"}
)


def _contained(body):
    """Resolve Jackson numeric identity references against observed nested objects."""
    if not isinstance(body, list):
        raise InvalidResponse("Reactome contained events must be a list")
    indexed = {}

    def index(value):
        if isinstance(value, dict):
            identifier = value.get("dbId")
            if (
                isinstance(identifier, int)
                and not isinstance(identifier, bool)
                and value.get("stId")
            ):
                previous = indexed.setdefault(identifier, value)
                if any(previous.get(key) != value.get(key) for key in ("stId", "schemaClass")):
                    raise InvalidResponse("Conflicting recursive Reactome identity")
            for child in value.values():
                index(child)
        elif isinstance(value, list):
            for child in value:
                index(child)

    index(body)
    events = {}
    for value in body:
        if isinstance(value, int) and not isinstance(value, bool):
            value = indexed.get(value)
        if not isinstance(value, dict) or not isinstance(value.get("schemaClass"), str):
            raise InvalidResponse("Unresolved Reactome contained event identity")
        _validated_rows([value])
        events.setdefault(value["stId"], value)
    return [events[key] for key in sorted(events)]


def _evidence(obj):
    """Expose source assertions without treating references as confidence scores."""
    return {
        "id": obj["stId"],
        "versioned_id": obj.get("stIdVersion"),
        "name": obj.get("displayName"),
        "type": obj.get("schemaClass"),
        "is_inferred": obj.get("isInferred"),
        "in_disease": obj.get("isInDisease"),
        "literature": deepcopy(obj.get("literatureReference")),
        "summation": deepcopy(obj.get("summation")),
        "review_status": deepcopy(obj.get("reviewStatus")),
        "evidence_type": deepcopy(obj.get("evidenceType")),
        "inferred_from": deepcopy(obj.get("inferredFrom")),
        "input": deepcopy(obj.get("input")),
        "output": deepcopy(obj.get("output")),
        "catalysts": deepcopy(obj.get("catalystActivity")),
        "regulation": deepcopy(obj.get("regulatedBy")),
        "interpretation": "source curation/inference assertions and literature; absent fields unknown; no inferred confidence score",
    }


def _describe(obj: dict[str, Any]) -> dict[str, Any]:
    """One Reactome pathway object (/data/query/{id}) -> describe_pathway outputs."""
    return {
        "pathway.reactome.display_name": obj.get("displayName"),
        "pathway.reactome.species": obj.get("speciesName"),
        "pathway.reactome.in_disease": obj.get("isInDisease"),
        "pathway.reactome.detail": {
            "st_id": obj.get("stId"),
            "display_name": obj.get("displayName"),
            "species": obj.get("speciesName"),
            "in_disease": obj.get("isInDisease"),
            "release_date": obj.get("releaseDate"),
            "schema_class": obj.get("schemaClass"),
        },
    }


class ReactomeApiBackend(ApiBackend):
    """Reactome ContentService backend. Always configured — the API is free, no key."""

    source = "reactome"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    chunk_sizes = CHUNK_SIZES  # a capability's own ids per request ([[capability]] chunk_size)
    default_base_url = DEFAULT_BASE_URL
    client_headers: ClassVar[dict[str, str]] = {"Accept": "application/json"}

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        super().__init__(base_url=base_url, client=client, max_in_flight=max_concurrency)

    def fingerprint(self) -> str:
        """Identify the effective endpoint and result-affecting policy, not live contents."""
        endpoint = (
            str(self._client.base_url)
            if self._client is not None and str(self._client.base_url)
            else self._base_url
        )
        return remote_fingerprint("reactome-api", endpoint, acquisition="all-pathways")

    @handles("list_pathways")
    async def list_pathways(self, batch: Batch) -> list[LookupRecord]:
        """One accession per request: Reactome has no batch endpoint that keeps per-query
        grouping. A 400/404 (an accession it cannot map) or no rows is a miss."""

        async def request(accessions: list[str]) -> dict[str, list[dict[str, Any]]]:
            (accession,) = accessions
            resp = await self.http.get(f"/data/mapping/UniProt/{accession}/pathways")
            resp.raise_for_status()
            rows = _validated_rows(resp.json())
            return {accession: rows} if rows else {}

        ids = batch.keys("protein.uniprot.accession")
        found = await self.lookup(ids, request, source="Reactome API")
        return batch.records(ids, found, lambda q, rows: LookupRecord(q, True, _extract(rows)))

    @handles("list_protein_reactions")
    async def list_protein_reactions(self, batch: Batch) -> list[LookupRecord]:
        """Every reaction a protein takes part in (``/data/mapping/UniProt/{acc}/reactions``),
        one accession per request; each reaction id is drillable via describe_reaction."""

        async def request(accessions: list[str]) -> dict[str, list[dict[str, Any]]]:
            (accession,) = accessions
            resp = await self.http.get(f"/data/mapping/UniProt/{accession}/reactions")
            resp.raise_for_status()
            rows = _validated_rows(resp.json())
            return {accession: rows} if rows else {}

        ids = batch.keys("protein.uniprot.accession")
        found = await self.lookup(ids, request, source="Reactome API")
        return batch.records(ids, found, lambda q, rows: LookupRecord(q, True, _reactions(rows)))

    @handles("describe_pathway")
    async def describe_pathway(self, batch: Batch) -> list[LookupRecord]:
        return await self._describe(batch, "pathway.reactome.id")

    @handles("describe_reaction")
    async def describe_reaction(self, batch: Batch) -> list[LookupRecord]:
        return await self._describe(batch, "reaction.reactome.id")

    async def _describe(self, batch: Batch, consumed_key: str) -> list[LookupRecord]:
        """Event ids -> their details via the bulk ``POST /data/query/ids`` endpoint (a
        comma-separated id list per chunk; the answer is keyed back by ``stId``)."""
        groups = batch.groups

        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            resp = await self.http.post(
                "/data/query/ids", content=",".join(chunk), headers={"Content-Type": "text/plain"}
            )
            resp.raise_for_status()
            return {obj["stId"]: obj for obj in _validated_rows(resp.json(), chunk)}

        pids = batch.keys(consumed_key)
        found = await self.lookup(pids, request, source="Reactome API")
        participants = Found()
        if "participants" in groups and found.payloads:
            participants = await self._participants(sorted(found.payloads))
            found = found | Found(failed=participants.failed)

        def build(query: dict[str, Any], obj: dict[str, Any]) -> LookupRecord:
            pid = str(query.get(consumed_key, "")).strip()
            values = _describe(obj)
            try:
                if consumed_key == "reaction.reactome.id":
                    if obj.get("schemaClass") not in _REACTION_CLASSES:
                        raise InvalidResponse(
                            "Requested Reactome identifier is not a reaction-like event"
                        )
                    values = {"reaction.reactome.detail": _evidence(obj)}
                if "evidence" in groups and consumed_key == "pathway.reactome.id":
                    values["pathway.reactome.evidence"] = _evidence(obj)
                if "hierarchy" in groups:
                    values["pathway.reactome.hierarchy"] = _hierarchy(obj)
                if "participants" in groups:
                    values["pathway.reactome.participants"] = deepcopy(participants.get(pid))
            except InvalidResponse as exc:
                return LookupRecord(query=query, error=str(exc))
            return LookupRecord(query=query, found=True, values=values)

        return batch.records(pids, found, build)

    async def _participants(self, pids: list[str]) -> Found:
        """Each event's participants, stamped with the observed Reactome release. If the
        release cannot be read, every event fails with that message; an event with no
        participants (400/404) is recorded as not available."""

        async def ask_release(_: list[str]) -> dict[str, int]:
            response = await self.http.get(
                "/data/database/version", headers={"Accept": "text/plain"}
            )
            response.raise_for_status()
            try:
                release = int(response.text.strip())
            except ValueError as exc:
                raise InvalidResponse(f"release is not a number: {response.text[:40]!r}") from exc
            if release < 1:
                raise InvalidResponse("nonpositive release")
            return {"release": release}

        version = await self.lookup(["release"], ask_release, source="Reactome release")
        release = version.get("release")
        if release is None:
            message = version.failed.get("release", "Reactome release unavailable: not found")
            return Found(failed=dict.fromkeys(pids, message))

        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            (pid,) = chunk
            response = await self.http.get(f"/data/participants/{pid}")
            response.raise_for_status()
            return {pid: _participants(response.json(), pid, release)}

        found = await self.lookup(pids, request, chunk_size=1, source="Reactome participants")
        missing = {
            pid: {"event_id": pid, "observed_release": release, "records": None, "available": False}
            for pid in pids
            if pid not in found and pid not in found.failed
        }
        return Found({**missing, **found.payloads}, found.failed)

    @handles("list_reactions")
    async def list_reactions(self, batch: Batch) -> list[LookupRecord]:
        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            (pid,) = chunk
            response = await self.http.get(f"/data/pathway/{pid}/containedEvents")
            response.raise_for_status()
            events = _contained(response.json())
            records = [_evidence(row) for row in events if row["schemaClass"] in _REACTION_CLASSES]
            return {
                pid: {
                    "reaction.reactome.id": [row["id"] for row in records],
                    "pathway.reactome.reactions": {
                        "pathway_id": pid,
                        "count": len(records),
                        "records": records,
                        "scope": "all recursive contained reaction-like events; full distinct fan IDs",
                        "source": f"/data/pathway/{pid}/containedEvents",
                    },
                }
            }

        ids = batch.keys("pathway.reactome.id")
        found = await self.lookup(ids, request, source="Reactome API")
        return batch.records(ids, found, lambda q, v: LookupRecord(q, True, deepcopy(v)))
