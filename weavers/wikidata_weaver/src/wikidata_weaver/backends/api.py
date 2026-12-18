"""The api backend for wikidata_weaver — the Wikidata Query Service (SPARQL).

Resolves a taxon scientific name (P225) to its Wikidata item (QID), its English
Wikipedia article title (enwiki sitelink), and its English vernacular names (P1843).
The whole input batch is resolved in ONE SPARQL query (VALUES ?sname …) and mapped
back to inputs by the echoed name — never one request per name.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``).

Guide: weaverkit/docs/implementing-backends.md
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

import httpx
from braidworks.core import (
    ApiBackend,
    Batch,
    Candidate,
    InvalidResponse,
    LookupRecord,
    MatchStatus,
    ResolverRecord,
    handles,
)
from braidworks.core.source_identity import remote_fingerprint

from wikidata_weaver.entities import InvalidEntityResponse, entity_records
from wikidata_weaver.vocab import REQUEST_POLICIES

# The Wikidata Query Service SPARQL endpoint (distinct from the www. content host).
BASE_URL = "https://query.wikidata.org"
_USER_AGENT = "Braidworks (https://github.com/rafaelmdc/braidworks)"

# Resolve P225 (taxon name) -> item, optional enwiki sitelink, and every English
# name we can use for the alias index, UNIONed into ?vn (no label×alias cross-product):
#   rdfs:label, skos:altLabel, P1843 taxon common names, and the label of any separate
#   "common name of a group of organisms" item that points here via P13176 ("taxon
#   known by this common name") — the latter is how "seal"/"monkey"/"kangaroo" resolve,
#   since they live on a vernacular item, not the family.
# wikibase:sitelinks is the item's total sitelink count — a language-reach proxy used
# as the FALLBACK "fame" signal for taxa with no enwiki article (so no pageviews).
# ?rank (P105 taxon rank, English label) is pulled so a caller can disambiguate a
# cross-code homonym — the same scientific name on several items (e.g. "Pholidota" is
# both an orchid genus and the pangolin order) — by the expected rank. It's a direct
# property (cheap), unlike a P171* kingdom-closure (which times out at batch scale).
# ?sname is echoed so we can align rows back to the input batch.
_SPARQL = """
SELECT ?sname ?item ?article ?sitelinks ?vn ?rankLabel WHERE {{
  VALUES ?sname {{ {values} }}
  ?item wdt:P225 ?sname .
  OPTIONAL {{ ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }}
  OPTIONAL {{ ?item wikibase:sitelinks ?sitelinks . }}
  OPTIONAL {{ ?item wdt:P105 ?rank . ?rank rdfs:label ?rankLabel . FILTER(LANG(?rankLabel) = "en") }}
  OPTIONAL {{
    {{ ?item rdfs:label ?vn . }} UNION {{ ?item skos:altLabel ?vn . }}
    UNION {{ ?item wdt:P1843 ?vn . }}
    UNION {{ ?cn wdt:P13176 ?item . ?cn rdfs:label ?vn . }}
    FILTER(LANG(?vn) = "en")
  }}
}}
"""


def _qid(item_uri: str) -> str:
    return item_uri.rsplit("/", 1)[-1]


def _title(article_uri: str) -> str:
    # https://en.wikipedia.org/wiki/Brown_bear -> "Brown_bear" (pageviews-ready form)
    return unquote(article_uri.rsplit("/wiki/", 1)[-1])


def _sparql_literal(value: str) -> str:
    # JSON string escapes are also valid SPARQL short-string escapes, including
    # newline/tab/control characters which must never appear literally in VALUES.
    return json.dumps(value, ensure_ascii=True)


# Names per SPARQL request. The batch is POSTed (no URL-length limit) and split into
# chunks so a single query stays well within the query service's time/size budget.
_CHUNK = 200

# WDQS is flaky under batch load: it times out, answers 429/503, or (the nasty one)
# returns HTTP 200 with a truncated body that is not valid JSON. Core retries a chunk on all
# three (retry_invalid for the last) within the policy's attempts and 90 s budget, so a
# transient hiccup neither crashes a run nor drops a chunk's names.


def _validated_payload(body: Any) -> dict[str, Any]:
    if (
        not isinstance(body, dict)
        or not isinstance(body.get("results"), dict)
        or not isinstance(body["results"].get("bindings"), list)
    ):
        raise InvalidResponse("SPARQL response must contain results.bindings")
    for binding in body["results"]["bindings"]:
        if not isinstance(binding, dict):
            raise InvalidResponse("SPARQL binding must be an object")
        for key in ("sname", "item"):
            if key not in binding:
                raise InvalidResponse(f"SPARQL binding must contain {key}")
        for key in ("sname", "item", "article", "sitelinks", "vn", "rankLabel"):
            if key in binding and (
                not isinstance(binding[key], dict) or not isinstance(binding[key].get("value"), str)
            ):
                raise InvalidResponse(f"SPARQL {key} binding must contain a string value")
        if not re.fullmatch(
            r"https?://www\.wikidata\.org/entity/Q[1-9][0-9]*", binding["item"]["value"]
        ):
            raise InvalidResponse("SPARQL item must be a Wikidata entity URI")
        if "article" in binding and not binding["article"]["value"].startswith(
            "https://en.wikipedia.org/wiki/"
        ):
            raise InvalidResponse("SPARQL article must be an English Wikipedia URI")
        if "sitelinks" in binding and not binding["sitelinks"]["value"].isdigit():
            raise InvalidResponse("SPARQL sitelinks must be a non-negative integer")
    return body


class WikidataApiBackend(ApiBackend):
    """api backend — calls the keyless Wikidata Query Service."""

    source = "wikidata"
    kind = "resolver"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = BASE_URL
    timeout = 60.0

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        client: httpx.AsyncClient | None = None,
        entity_api_url: str = "https://www.wikidata.org/w/api.php",
    ) -> None:
        super().__init__(base_url=base_url, client=client)
        self._entity_api_url = entity_api_url

    def fingerprint(self) -> str:
        # Wikidata is continuously edited; bucket the cache by query month so results
        # refresh monthly (matches the spec's "query-month" source of truth).
        return remote_fingerprint(
            "wikidata_weaver-api",
            self._base_url,
            entity_api=self._entity_api_url,
            contract="wikidata-api-" + datetime.now(UTC).strftime("%Y-%m"),
        )

    @handles("describe_taxon")
    async def describe_taxon(self, batch: Batch) -> list[LookupRecord]:
        """QIDs -> labels, descriptions, sitelinks and claims, 50 per wbgetentities call."""
        language = batch.params.get("language", "en")
        if not isinstance(language, str) or not re.fullmatch(
            r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", language
        ):
            return [
                LookupRecord(query=q, error="Wikidata language must be a lowercase language code")
                for q in batch.queries
            ]

        async def request(chunk: list[str]) -> dict[str, LookupRecord]:
            response = await self.http.get(
                self._entity_api_url,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(chunk),
                    "props": "labels|descriptions|sitelinks|claims",
                    "languages": "|".join(dict.fromkeys([language, "en"])),
                    "redirects": "yes",
                    "format": "json",
                },
                headers={"User-Agent": _USER_AGENT},
            )
            response.raise_for_status()
            return entity_records(response.json(), chunk, language)

        def key(value: Any) -> str:
            qid = str(value or "").strip()
            return qid if re.fullmatch(r"Q[1-9][0-9]*", qid) else ""

        qids = batch.keys("wikidata.qid", normalize=key)
        found = await self.lookup(
            qids,
            request,
            source="Wikibase entity query",
            expected=(InvalidEntityResponse,),
            not_found_is_miss=False,
        )
        return batch.records(
            qids,
            found,
            lambda query, record: replace(record, query=query, values=deepcopy(record.values)),
            on_miss=lambda query: LookupRecord(
                query=query, error="Wikidata QID must be Q followed by positive digits"
            ),
            on_error=lambda query, message: LookupRecord(query=query, error=message),
        )

    @handles("resolve_taxon")
    async def resolve_taxon(self, batch: Batch) -> list[ResolverRecord]:
        return await self._resolve(batch, "organism.scientific_name")

    @handles("map_from_taxid")
    async def map_from_taxid(self, batch: Batch) -> list[ResolverRecord]:
        return await self._resolve(batch, "ncbi.taxon.id")

    async def _resolve(self, batch: Batch, consumed: str) -> list[ResolverRecord]:
        """Names (or NCBI taxids) -> Wikidata items via one SPARQL VALUES query per chunk.
        A query-service 400/404 is a failed query, never absence."""
        template = (
            _SPARQL.replace("wdt:P225 ?sname", "wdt:P685 ?sname")
            if consumed == "ncbi.taxon.id"
            else _SPARQL
        )

        async def request(chunk: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
            query = template.format(values=" ".join(_sparql_literal(n) for n in chunk))
            # POST (not GET) so a large VALUES batch isn't capped by URL length.
            resp = await self.http.post(
                "/sparql",
                data={"query": query, "format": "json"},
                headers={
                    "Accept": "application/sparql-results+json",
                    "User-Agent": _USER_AGENT,
                },
            )
            resp.raise_for_status()
            payload = _validated_payload(resp.json())
            if any(b["sname"]["value"] not in chunk for b in payload["results"]["bindings"]):
                raise InvalidResponse("SPARQL response contains an unrequested name")
            rows: dict[str, dict[str, dict[str, Any]]] = {n: {} for n in chunk}
            _accumulate(payload, rows)
            return {name: items for name, items in rows.items() if items}

        def key(value: Any) -> str:
            name = str(value if value is not None else "").strip()
            if consumed == "ncbi.taxon.id":
                return str(int(name)) if name.isdigit() and int(name) > 0 else ""
            return name

        names = batch.keys(consumed, normalize=key)
        found = await self.lookup(
            names,
            request,
            chunk_size=_CHUNK,
            source="Wikidata query",
            not_found_is_miss=False,
            retry_invalid=True,
        )
        # Optional disambiguator: when a name resolves to several items, prefer the one
        # whose taxon rank (P105) matches this. Omitted (default) → historical behaviour.
        expected_rank = str(batch.params.get("expected_rank") or "").strip().lower()
        return batch.records(
            names, found, lambda query, items: _resolution(query, items, expected_rank)
        )


def _resolution(
    query: dict[str, Any], items: dict[str, dict[str, Any]], expected_rank: str
) -> ResolverRecord:
    conflicts = {
        qid: fields["conflicts"] for qid, fields in sorted(items.items()) if fields.get("conflicts")
    }
    if conflicts:
        return ResolverRecord(
            query=query,
            status=MatchStatus.ERROR,
            values={},
            candidates=[],
            error="Conflicting Wikidata bindings: " + json.dumps(conflicts, sort_keys=True),
        )
    # Homonym across nomenclature codes ("Pholidota" = orchid genus + pangolin order): if
    # the caller gave the expected rank and exactly one candidate has it, collapse to that
    # one — a single RESOLVED instead of AMBIGUOUS.
    if len(items) > 1 and expected_rank:
        ranked = {
            qid: fields
            for qid, fields in items.items()
            if (fields.get("rank") or "").lower() == expected_rank
        }
        if len(ranked) == 1:
            items = ranked
    if len(items) == 1:
        ((qid, fields),) = items.items()
        return ResolverRecord(
            query=query, status=MatchStatus.RESOLVED, values=_values(qid, fields), candidates=[]
        )
    # Same scientific name on several items (homonym across nomenclature codes, or
    # duplicate items) — return all for review, deterministically.
    candidates = [Candidate(values=_values(qid, fields)) for qid, fields in sorted(items.items())]
    return ResolverRecord(
        query=query, status=MatchStatus.AMBIGUOUS, values={}, candidates=candidates
    )


def _accumulate(
    payload: dict[str, Any], rows_by_name: dict[str, dict[str, dict[str, Any]]]
) -> None:
    """Collect all observed values before projecting a scalar; never choose first."""
    for binding in payload.get("results", {}).get("bindings", []):
        sname = binding["sname"]["value"]
        qid = _qid(binding["item"]["value"])
        fields = rows_by_name[sname].setdefault(
            qid,
            {
                "title": None,
                "sitelinks": None,
                "vernaculars": [],
                "rank": None,
                "observed": {},
                "conflicts": {},
            },
        )
        for source, target, transform in (
            ("article", "title", _title),
            ("sitelinks", "sitelinks", int),
            ("rankLabel", "rank", str),
        ):
            if source in binding:
                observed = fields["observed"].setdefault(target, set())
                observed.add(transform(binding[source]["value"]))
                ordered = sorted(observed)
                fields[target] = ordered[0] if len(ordered) == 1 else None
                if len(ordered) > 1:
                    fields["conflicts"][target] = ordered
        if "vn" in binding:
            fields["vernaculars"] = sorted(set(fields["vernaculars"]) | {binding["vn"]["value"]})


def _values(qid: str, fields: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {"wikidata.qid": qid}
    if fields.get("title"):
        values["wikipedia.title"] = fields["title"]
    if fields.get("sitelinks") is not None:
        values["wikidata.sitelinks"] = fields["sitelinks"]
    if fields.get("vernaculars"):
        values["organism.vernacular_names"] = list(fields["vernaculars"])
    return values
