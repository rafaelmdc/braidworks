"""The api backend for string_weaver — the keyless STRING REST API.

Strategy: a UniProt ``protein.uniprot.accession`` is sent to
``GET /json/interaction_partners`` (STRING resolves the accession to its protein +
species itself, so no species input is needed). The returned edges are normalized
into interaction leaves:
  * ``protein.interaction.partners`` — every partner, most confident first,
  * ``protein.interaction.count`` — how many partners STRING has in total,
  * ``protein.interaction.records`` — full edges for those partners (partner,
    combined score, per-channel subscores).

**Completeness:** we ask STRING for every partner (``limit`` = ``FETCH_ALL``), so a
response shorter than the request is the whole network at the chosen score threshold.
A caller-set ``max_partners`` that cuts the download makes the total unknown: every
list is then a ``Listing`` of unknown size and ``count`` is omitted.

**Determinism:** STRING returns partners ranked by confidence, but ties are not
ordered stably, so we impose a fixed total order — combined score descending, then
partner name ascending.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``). The JSON shape was validated
against the live API (interaction_partners for P04637 -> TP53's partners).
"""

from __future__ import annotations

import json
import math
from typing import Any

import httpx
from braidworks.core import (
    ApiBackend,
    Batch,
    Found,
    InvalidResponse,
    Listing,
    LookupRecord,
    handles,
)
from braidworks.core.source_identity import remote_fingerprint

from string_weaver.vocab import CHUNK_SIZES, REQUEST_POLICIES

DEFAULT_BASE_URL = "https://version-12-5.string-db.org/api"
FETCH_ALL = 100_000  # requested per protein: above any real network (UBC: ~1.6k partners)
_ID_CHUNK = 100  # identifiers per get_string_ids request (keeps the URL bounded)
# STRING evidence channels: JSON subscore key -> readable name.
_CHANNELS = {
    "nscore": "neighborhood",
    "fscore": "fusion",
    "pscore": "cooccurrence",
    "ascore": "coexpression",
    "escore": "experimental",
    "dscore": "database",
    "tscore": "textmining",
}


def _validate_rows(body: Any, path: str, identifiers: list[str]) -> list[dict[str, Any]]:
    if not isinstance(body, list):
        raise InvalidResponse("STRING response must be a list")
    for row in body:
        if not isinstance(row, dict):
            raise InvalidResponse("STRING row must be an object")
        if path.endswith("get_string_ids"):
            if (
                row.get("queryItem") not in identifiers
                or not isinstance(row.get("stringId"), str)
                or not row["stringId"]
            ):
                raise InvalidResponse("STRING mapping cannot be correlated to requested identifier")
        else:
            if row.get("stringId_A") not in identifiers:
                raise InvalidResponse("STRING edge cannot be correlated to requested identifier")
            for field in ("stringId_B", "preferredName_B"):
                if not isinstance(row.get(field), str) or not row[field]:
                    raise InvalidResponse(f"STRING edge must contain {field}")
            for field in ("score", *_CHANNELS):
                value = row.get(field)
                if value is not None and (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                ):
                    raise InvalidResponse(f"STRING {field} must be a finite number or null")
        id_fields = (
            ("stringId",) if path.endswith("get_string_ids") else ("stringId_A", "stringId_B")
        )
        taxa = []
        for field in id_fields:
            taxon, separator, protein = row[field].partition(".")
            if not separator or not taxon.isdigit() or int(taxon) < 1 or not protein:
                raise InvalidResponse("STRING identifier must preserve taxon and protein identity")
            taxa.append(int(taxon))
        if len(set(taxa)) != 1 or (
            row.get("ncbiTaxonId") is not None and str(row["ncbiTaxonId"]) != str(taxa[0])
        ):
            raise InvalidResponse("STRING identity conflicts with reported taxon")
    return body


_SIGNS = {"pos": "positive", "neg": "negative"}
_REGULATORY_CHANNELS = {
    "experimental_score": "escore",
    "database_score": "dscore",
    "textmining_score": "tscore",
}


def _from_regulatory(body: Any, identifiers: list[str]) -> Any:
    """STRING's regulatory edges (directed: source -> target, with a sign) -> rows in the
    shape of the other networks, one per side the queried protein is on, keeping the
    direction ("regulates" / "regulated by") and the sign."""
    if not isinstance(body, list):
        return body  # _validate_rows reports it
    rows = []
    for raw in body:
        if not isinstance(raw, dict):
            raise InvalidResponse("STRING regulatory edge must be an object")
        sides = (
            ("source", "target", "regulates"),
            ("target", "source", "regulated by"),
        )
        if raw.get("source_string_id") == raw.get("target_string_id"):
            continue  # a protein regulating itself has no partner
        for this, other, direction in sides:
            if raw.get(f"{this}_string_id") not in identifiers:
                continue
            row = {
                "stringId_A": raw[f"{this}_string_id"],
                "stringId_B": raw.get(f"{other}_string_id"),
                "preferredName_A": raw.get(f"{this}_preferred_name"),
                "preferredName_B": raw.get(f"{other}_preferred_name"),
                "ncbiTaxonId": raw.get("ncbiTaxonId"),
                "score": raw.get("combined_score"),
                "direction": direction,
                "sign": _SIGNS.get(str(raw.get("sign"))),
            }
            for source_field, channel in _REGULATORY_CHANNELS.items():
                if raw.get(source_field) is not None:
                    row[channel] = raw[source_field]
            rows.append(row)
    return rows


def _edge(raw: dict[str, Any]) -> dict[str, Any]:
    regulatory = {k: raw[k] for k in ("direction", "sign") if "direction" in raw}
    return {
        **regulatory,
        "partner": raw["preferredName_B"],
        "string_id": raw["stringId_B"],
        "source_id": raw["stringId_A"],
        "taxon_id": int(raw["stringId_B"].split(".", 1)[0]),
        "score": raw.get("score"),
        "channels": {label: raw[key] for key, label in _CHANNELS.items() if raw.get(key)},
    }


# Lists built from one partner download; partial when max_partners cuts it.
_PARTNER_LISTS = ("string.id", "protein.interaction.partners", "protein.interaction.records")


def _extract(payload: list[dict[str, Any]]) -> dict[str, Any]:
    # Collapse logical source/target edges; keep all distinct observed evidence.
    by_edge: dict[tuple[str, str, str | None], dict[str, dict[str, Any]]] = {}
    for raw in payload:
        by_edge.setdefault((raw["stringId_A"], raw["stringId_B"], raw.get("direction")), {})[
            json.dumps(raw, sort_keys=True)
        ] = raw
    records = []
    for evidence in by_edge.values():
        observed = sorted(
            evidence.values(),
            key=lambda row: (
                -(row.get("score") or 0.0),
                json.dumps(row, sort_keys=True),
            ),
        )
        record = _edge(observed[0])
        record["evidence"] = observed
        records.append(record)
    records.sort(key=lambda row: (-(row["score"] or 0.0), row["string_id"], row["source_id"]))
    return {
        # The fan dimension: every partner (max_expansion bounds fan-out).
        "string.id": list(dict.fromkeys(row["string_id"] for row in records)),
        # One name per partner: a regulatory partner on both sides has two records.
        "protein.interaction.partners": list(
            {row["string_id"]: row["partner"] for row in records}.values()
        ),
        "protein.interaction.count": len({row["string_id"] for row in records}),
        "protein.interaction.records": records,
    }


class StringApiBackend(ApiBackend):
    """STRING REST backend. Always configured — the API is free, no key."""

    source = "string"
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
        return remote_fingerprint(
            "string-api",
            endpoint,
            acquisition="full-network",
            release="12.5" if endpoint.rstrip("/") == DEFAULT_BASE_URL else "custom-or-unversioned",
        )

    @handles("list_interactions")
    async def list_interactions(self, batch: Batch) -> list[LookupRecord]:
        """Two bulk steps: get_string_ids (accessions -> STRING ids, echoed back by
        ``queryItem``), then interaction_partners over the resolved ids, grouped back to
        each protein by ``stringId_A``. STRING resolves each identifier's species on its
        own, so a mixed-species batch is safe."""
        options = batch.params
        score = options.get("required_score")
        species = options.get("species")
        network_type = options.get("network_type", "functional")
        max_partners = options.get("max_partners")
        if max_partners is not None and (
            isinstance(max_partners, bool) or not isinstance(max_partners, int) or max_partners < 1
        ):
            return [
                batch.error(q, "max_partners must be a positive integer") for q in batch.queries
            ]
        fetch_limit = max_partners if max_partners is not None else FETCH_ALL
        if (
            score is not None
            and (isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 1000)
            or species is not None
            and (isinstance(species, bool) or not isinstance(species, int) or species < 1)
            or network_type not in {"functional", "physical", "regulatory"}
        ):
            return [
                batch.error(q, "Invalid STRING score/network/species scope") for q in batch.queries
            ]
        mapping_options = {"species": str(species)} if species is not None else {}
        partner_options = {**mapping_options, "network_type": network_type}
        if score is not None:
            partner_options["required_score"] = str(score)

        async def string_ids(chunk: list[str]) -> dict[str, Any]:
            rows = await self._get(
                "/json/get_string_ids", "\r".join(chunk), echo_query="1", **mapping_options
            )
            if "species" in mapping_options and any(
                row["stringId"].split(".", 1)[0] != mapping_options["species"] for row in rows
            ):
                raise InvalidResponse("STRING mapping violates requested species")
            matches: dict[str, set[str]] = {}
            for row in rows:
                matches.setdefault(row["queryItem"], set()).add(row["stringId"])
            return {
                query: next(iter(identities))
                if len(identities) == 1
                else InvalidResponse("Ambiguous STRING identity: " + json.dumps(sorted(identities)))
                for query, identities in matches.items()
            }

        async def partners(chunk: list[str]) -> dict[str, list[dict[str, Any]]]:
            rows = await self._get(
                "/json/interaction_partners",
                "\r".join(chunk),
                limit=str(fetch_limit),
                **partner_options,
            )
            if "species" in partner_options and any(
                row["stringId_A"].split(".", 1)[0] != partner_options["species"] for row in rows
            ):
                raise InvalidResponse("STRING partners violate requested species")
            grouped: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                grouped.setdefault(row["stringId_A"], []).append(row)
            return grouped

        accs = batch.keys("protein.uniprot.accession")
        ids = await self.lookup(
            accs,
            string_ids,
            chunk_size=_ID_CHUNK,  # its own endpoint size
            source="STRING API",
        )
        edges = await self.lookup(
            sorted(set(ids.payloads.values())),
            partners,
            source="STRING API",
        )
        # Per accession: its STRING id and that protein's edges (possibly none).
        combined = Found(
            {
                acc: edges.get(sid) or []
                for acc, sid in ids.payloads.items()
                if sid not in edges.failed
            },
            {
                **ids.failed,
                **{
                    acc: edges.failed[sid]
                    for acc, sid in ids.payloads.items()
                    if sid in edges.failed
                },
            },
        )

        def build(query: dict[str, Any], rows: list[dict[str, Any]]) -> LookupRecord:
            if not rows:
                return LookupRecord(
                    query=query,
                    found=False,
                    warnings=(
                        (
                            "STRING reports no interaction partners for this protein "
                            "at the requested score threshold."
                        ),
                    ),
                )
            values = _extract(rows)
            # STRING applies the request limit per protein: fewer edges than asked for
            # means we hold the whole network at this threshold.
            complete = len(rows) < fetch_limit
            values["protein.interaction.coverage"] = {
                "scope": "interaction_partners",
                "network_type": network_type,
                "required_score": score,
                "species": species,
                "score_scale": [0, 1],
                "required_score_scale": [0, 1000],
                "request_limit": fetch_limit,
            }
            warnings: tuple[str, ...] = ()
            if not complete:
                # The lists hold what was retrieved; the true size is unknown, so no count
                # is published as if it were the total.
                del values["protein.interaction.count"]
                for list_type in _PARTNER_LISTS:
                    values[list_type] = Listing(values[list_type], total=None, complete=False)
                warnings = (
                    (
                        f"STRING download stopped at max_partners={fetch_limit}; the true "
                        "number of partners is unknown, so no count is reported."
                    ),
                )
            return LookupRecord(query=query, found=True, values=values, warnings=warnings)

        return batch.records(accs, combined, build)

    async def _get(self, path: str, identifiers: str, **extra: str) -> list[dict[str, Any]]:
        """A STRING GET returning the validated JSON list. A 400/404 (nothing STRING can
        map) is a miss for the chunk's ids, decided by ``lookup``."""
        params = {"identifiers": identifiers, "caller_identity": "braidworks", **extra}
        resp = await self.http.get(path, params=params)
        resp.raise_for_status()
        body = resp.json()
        if path.endswith("interaction_partners") and extra.get("network_type") == "regulatory":
            body = _from_regulatory(body, identifiers.split("\r"))
        return _validate_rows(body, path, identifiers.split("\r"))
