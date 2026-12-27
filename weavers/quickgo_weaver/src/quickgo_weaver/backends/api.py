"""The api backend for quickgo_weaver — the keyless EBI QuickGO REST API.

Strategy: a UniProt ``protein.uniprot.accession`` is sent to
``GET /annotation/search?geneProductId=...``. QuickGO returns one row *per annotation
evidence*, so a single protein yields hundreds of rows across many pages. The backend:
  * paginates (``page``/``limit``) up to a page cap, requesting ``includeFields=goName``;
  * **dedups to distinct GO terms** ``(goId -> name, aspect)``;
  * groups them by GO aspect into ``go.molecular_function`` / ``biological_process`` /
    ``cellular_component`` (term-name lists), plus ``go.count`` and ``go.records``.

**Determinism:** distinct terms are sorted by GO id, so the same accession always yields
the same lists. Completeness is bounded by ``max_pages`` (a protein with more annotation
pages than the cap is truncated — reported in coverage metadata and warnings; every
term list is then a ``Listing`` of unknown size and ``go.count`` is omitted).

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``). The JSON shape was validated
against the live API (annotation/search for P04637).
"""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from typing import Any, ClassVar

import httpx
from braidworks.core import (
    ApiBackend,
    Batch,
    Found,
    InvalidResponse,
    Listing,
    LookupRecord,
    Page,
    format_exc,
    handles,
)
from braidworks.core.source_identity import remote_fingerprint

from quickgo_weaver.vocab import CHUNK_SIZES, REQUEST_POLICIES

logger = logging.getLogger("quickgo_weaver.api")

DEFAULT_BASE_URL = "https://www.ebi.ac.uk/QuickGO/services"
_TERM_CHUNK = 100  # GO ids per multi-id /ontology/go/terms request (keeps the URL bounded)
_PAGE_SIZE = 200  # QuickGO's max results per page
_MAX_PAGES = 10  # cap fan-out: 10 pages * 200 = 2000 annotations (covers nearly all proteins)
# GO aspect (QuickGO value) -> produced type_id for that aspect's term-name list.
_ASPECTS = {
    "molecular_function": "go.molecular_function",
    "biological_process": "go.biological_process",
    "cellular_component": "go.cellular_component",
}


def _validated_results(body: Any, *, annotation: bool) -> list[dict[str, Any]]:
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        raise InvalidResponse("QuickGO response must contain a results list")
    for row in body["results"]:
        key = "goId" if annotation else "id"
        if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key]:
            raise InvalidResponse(f"QuickGO row must contain {key}")
        for field in (
            ("goName", "goAspect", "geneProductId", "id") if annotation else ("name", "aspect")
        ):
            if row.get(field) is not None and not isinstance(row[field], str):
                raise InvalidResponse(f"QuickGO {field} must be a string or null")
        if not annotation:
            definition = row.get("definition")
            if definition is not None and (
                not isinstance(definition, dict)
                or (definition.get("text") is not None and not isinstance(definition["text"], str))
            ):
                raise InvalidResponse("QuickGO definition must be an object with string text")
    if annotation:
        for row in body["results"]:
            qualifier = row.get("qualifier")
            if qualifier is not None and not (
                isinstance(qualifier, str)
                or isinstance(qualifier, list)
                and all(isinstance(value, str) for value in qualifier)
            ):
                raise InvalidResponse("QuickGO qualifier must be a string or string list")
        info = body.get("pageInfo")
        if info is not None:
            if not isinstance(info, dict):
                raise InvalidResponse("QuickGO pageInfo must be an object")
            for key in ("total", "current"):
                value = info.get(key)
                if value is not None and (
                    isinstance(value, bool) or not isinstance(value, int) or value < 0
                ):
                    raise InvalidResponse(f"QuickGO pageInfo.{key} must be a non-negative integer")
        hits = body.get("numberOfHits")
        if hits is not None and (isinstance(hits, bool) or not isinstance(hits, int) or hits < 0):
            raise InvalidResponse("QuickGO numberOfHits must be a non-negative integer")
    return body["results"]


def _describe(term: dict[str, Any]) -> dict[str, Any]:
    """One GO term object (/ontology/go/terms/{id}) -> describe_go_term outputs."""
    definition = (term.get("definition") or {}).get("text")
    return {
        "go.term.name": term.get("name"),
        "go.term.aspect": term.get("aspect"),
        "go.term.definition": definition,
        "go.term.detail": {
            "id": term.get("id"),
            "name": term.get("name"),
            "aspect": term.get("aspect"),
            "definition": definition,
            "is_obsolete": term.get("isObsolete"),
        },
    }


def _negative(row: dict[str, Any]) -> bool:
    qualifier = row.get("qualifier") or ""
    tokens = qualifier.split("|") if isinstance(qualifier, str) else qualifier
    return "NOT" in tokens


def _relations(term: dict[str, Any]) -> dict[str, Any]:
    children = term.get("children")
    return {
        "id": term["id"],
        "children": sorted(
            [
                {"id": key[0], "relation": key[1]}
                for key in {(child["id"], child["relation"]) for child in children or []}
            ],
            key=lambda child: (child["id"], child["relation"]),
        )
        if children is not None
        else None,
        "is_obsolete": term.get("isObsolete"),
        "parents": None,
        "replacement_ids": None,
        "scope": "observed term children and obsoletion; parents and replacements not acquired",
        "source": deepcopy(term),
    }


# Lists built from the annotation download; partial when the download is.
_TERM_LISTS = frozenset({"go.term", "go.records", "go.annotation.records", *_ASPECTS.values()})


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Dedup annotation rows to distinct GO terms and group by aspect (deterministically)."""
    terms: dict[str, dict[str, Any]] = {}
    for row in rows:
        go_id = row.get("goId")
        if _negative(row):
            continue
        if not go_id or go_id in terms:
            continue
        terms[go_id] = {
            "go_id": go_id,
            "name": row.get("goName"),
            "aspect": row.get("goAspect"),
        }
    records = sorted(terms.values(), key=lambda t: t["go_id"])  # stable order by GO id
    values: dict[str, Any] = {
        # The fan dimension (set_outputs): every distinct GO id, so a caller can fan out
        # one child per term. The per-aspect lists below are descriptive term *names*.
        "go.term": [t["go_id"] for t in records],
        "go.count": len(records),
        "go.records": records,
    }
    for aspect, type_id in _ASPECTS.items():
        names = [t["name"] for t in records if t["aspect"] == aspect and t["name"]]
        if names:
            values[type_id] = names
    return values


_DEFAULT_SLIM = "goslim_generic"


def _slim_terms(body: Any) -> dict[str, list[str]]:
    """QuickGO's predefined GO slim sets -> each slim's name and its GO ids."""
    sets = body.get("goSlimSets") if isinstance(body, dict) else None
    if not isinstance(sets, list):
        raise InvalidResponse("QuickGO presets must hold goSlimSets")
    out: dict[str, list[str]] = {}
    for entry in sets:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            ids = [a.get("id") for a in entry.get("associations") or [] if isinstance(a, dict)]
            out[entry["name"]] = sorted({i for i in ids if isinstance(i, str)})
    return out


class QuickgoApiBackend(ApiBackend):
    """QuickGO REST backend. Always configured — the API is free, no key."""

    source = "quickgo"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    chunk_sizes = CHUNK_SIZES  # a capability's own ids per request ([[capability]] chunk_size)
    default_base_url = DEFAULT_BASE_URL
    client_headers: ClassVar[dict[str, str]] = {"Accept": "application/json"}

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
        max_pages: int = _MAX_PAGES,
    ) -> None:
        super().__init__(base_url=base_url, client=client)
        if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        self._max_pages = max_pages

    def fingerprint(self) -> str:
        """Identify the effective endpoint and result-affecting policy, not live contents."""
        endpoint = (
            str(self._client.base_url)
            if self._client is not None and str(self._client.base_url)
            else self._base_url
        )
        return remote_fingerprint("quickgo-api", endpoint, max_pages=self._max_pages)

    # --- annotation filters shared by both list capabilities --------------------------

    @staticmethod
    def _filters(options: dict[str, Any]) -> dict[str, str] | str:
        """QuickGO query filters from the parameters, or the error message for all rows."""
        evidence = options.get("evidence_code")
        usage = options.get("evidence_usage", "exact")
        if (
            evidence is not None
            and (not isinstance(evidence, str) or not re.fullmatch(r"ECO:[0-9]{7}", evidence))
        ) or usage not in {"exact", "descendants"}:
            return "QuickGO evidence_code must be an ECO ID with exact/descendants usage"
        filters = {}
        for name, target in [
            ("evidence_code", "evidenceCode"),
            ("qualifier", "qualifier"),
            ("aspect", "aspect"),
        ]:
            if name in options:
                if not isinstance(options[name], str) or not options[name]:
                    return "QuickGO filters must be nonempty strings"
                filters[target] = options[name]
        if evidence is not None:
            filters["evidenceCodeUsage"] = usage
        return filters

    @handles("list_go_terms")
    async def list_go_terms(self, batch: Batch) -> list[LookupRecord]:
        """A protein's annotations. Accessions share bounded multi-accession queries
        (the spec's chunk_size of 10), grouped back by the echoed ``geneProductId``."""
        filters = self._filters(batch.params)
        if isinstance(filters, str):
            return [batch.error(q, filters) for q in batch.queries]

        async def request(chunk: list[str]) -> dict[str, tuple[list, dict]]:
            if len(chunk) == 1:
                rows, coverage = await self._all_annotations(chunk[0], filters=filters)
                return {chunk[0]: (rows, coverage)}
            return await self._annotations_by_accession(chunk, filters)

        ids = batch.keys("protein.uniprot.accession", normalize=lambda v: _plain(v).upper())
        found = await self.lookup(ids, request, source="QuickGO API")
        return batch.records(
            ids, found, lambda query, got: self._annotation_record(query, got[0], got[1])
        )

    async def _annotations_by_accession(
        self, accessions: list[str], filters: dict[str, str]
    ) -> dict[str, tuple[list, dict]]:
        rows, source_coverage = await self._all_annotations(
            ",".join(accessions), max_pages=self._max_pages * len(accessions), filters=filters
        )
        grouped: dict[str, list[dict[str, Any]]] = {a: [] for a in accessions}
        for row in rows:
            echoed = str(row.get("geneProductId") or "").rsplit(":", 1)[-1].upper()
            if echoed not in grouped:
                raise InvalidResponse(
                    "QuickGO bulk response cannot be correlated: missing or unexpected geneProductId"
                )
            grouped[echoed].append(row)
        out = {}
        for accession, annotation_rows in grouped.items():
            cap = self._max_pages * _PAGE_SIZE
            selected = annotation_rows[:cap]
            coverage = dict(source_coverage)
            coverage["query_scope"] = accessions
            coverage["source_total_annotations"] = source_coverage["total_annotations"]
            coverage["total_annotations"] = (
                len(annotation_rows) if source_coverage["complete"] is True else None
            )
            coverage["observed_annotations"] = len(selected)
            if len(annotation_rows) > cap:
                coverage["complete"] = False
                coverage["reason"] = "per_accession_cap"
            out[accession] = (selected, coverage)
        return out

    @handles("list_gene_products")
    async def list_gene_products(self, batch: Batch) -> list[LookupRecord]:
        """The proteins annotated to a GO term (reverse annotation search), terms sharing
        bounded multi-term queries."""
        filters = self._filters(batch.params)
        if isinstance(filters, str):
            return [batch.error(q, filters) for q in batch.queries]
        taxon = batch.params.get("taxon_id")
        if taxon is not None:
            if isinstance(taxon, bool) or not isinstance(taxon, int) or taxon < 1:
                return [
                    batch.error(q, "taxon_id must be a positive integer") for q in batch.queries
                ]
            filters["taxonId"] = str(taxon)
        filters.update({"goUsage": "exact", "geneProductType": "protein"})

        async def request(chunk: list[str]) -> dict[str, Any]:
            rows, coverage = await self._all_annotations(
                ",".join(chunk), filters=filters, reverse=True
            )
            out: dict[str, Any] = {}
            for term_id in chunk:
                selected = [row for row in rows if row["goId"] == term_id]
                if not selected:
                    if coverage["complete"] is not True:
                        out[term_id] = InvalidResponse(
                            "QuickGO reverse coverage incomplete before any annotations for "
                            "this term were retrieved"
                        )
                    continue  # complete and empty: a miss
                products = sorted(
                    {
                        row["geneProductId"].split(":", 1)[1]
                        for row in selected
                        if not _negative(row) and row["geneProductId"].startswith("UniProtKB:")
                    }
                )
                annotations = deepcopy(selected)
                if coverage["complete"] is not True:  # what the capped pages held
                    products = Listing(products, total=None, complete=False)
                    annotations = Listing(annotations, total=None, complete=False)
                values = {
                    "protein.uniprot.accession": products,
                    "go.reverse.annotations": annotations,
                    "go.reverse.coverage": {**coverage, "query_scope": chunk},
                }
                warnings = (
                    ()
                    if coverage["complete"] is True
                    else ("QuickGO reverse annotation coverage incomplete or unknown",)
                )
                out[term_id] = (values, warnings)
            return out

        ids = batch.keys("go.term")
        found = await self.lookup(ids, request, source="QuickGO API")
        return batch.records(
            ids,
            found,
            lambda query, got: LookupRecord(query, True, deepcopy(got[0]), warnings=got[1]),
        )

    # --- describe_go_term -------------------------------------------------------------

    @handles("map_to_go_slim")
    async def map_to_go_slim(self, batch: Batch) -> list[LookupRecord]:
        """GO terms -> the terms of a standard GO slim they fall under (``slim``, default
        ``goslim_generic``), via chunked ``/ontology/go/slim`` requests. The slim's terms
        come from QuickGO's predefined slim sets (``/internal/presets``)."""
        slim = str(batch.params.get("slim") or _DEFAULT_SLIM)
        resp = await self.http.get("/internal/presets", params={"fields": "goSlimSets"})
        resp.raise_for_status()
        slim_ids = _slim_terms(resp.json()).get(slim)
        ids = batch.keys("go.term")
        if not slim_ids:
            message = f"QuickGO has no GO slim named {slim!r}"
            return [LookupRecord(query=q, error=message) for q in batch.queries]

        async def request(chunk: list[str]) -> dict[str, list[str]]:
            resp = await self.http.get(
                "/ontology/go/slim",
                params={"slimsFromIds": ",".join(chunk), "slimsToIds": ",".join(slim_ids)},
            )
            resp.raise_for_status()
            body = resp.json()
            if not isinstance(body, dict) or not isinstance(body.get("results", []), list):
                raise InvalidResponse("QuickGO slim response must hold a results list")
            out: dict[str, list[str]] = {}
            for row in body.get("results") or []:
                term, targets = row.get("slimsFromId"), row.get("slimsToIds")
                if term in chunk and isinstance(targets, list) and targets:
                    out[term] = sorted(set(targets))
            return out

        found = await self.lookup(ids, request, source="QuickGO API")
        return batch.records(
            ids, found, lambda q, slims: LookupRecord(q, True, {"go.slim.ids": slims})
        )

    @handles("describe_go_term")
    async def describe_go_term(self, batch: Batch) -> list[LookupRecord]:
        """GO ids -> their details via the multi-id ``/ontology/go/terms/{ids}`` endpoint,
        chunked; an older (secondary) id is described as its current term."""
        relations = "relations" in batch.groups
        older: dict[str, str] = {}  # an older (secondary) GO id asked -> its current id

        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            resp = await self.http.get(f"/ontology/go/terms/{','.join(chunk)}")
            resp.raise_for_status()
            rows = _validated_results(resp.json(), annotation=False)
            rows = await self._map_older_ids(chunk, rows, older)
            if relations:
                for row in rows.values():
                    children = row.get("children")
                    if children is not None and (
                        not isinstance(children, list)
                        or any(
                            not isinstance(child, dict)
                            or not isinstance(child.get("id"), str)
                            or not isinstance(child.get("relation"), str)
                            for child in children
                        )
                    ):
                        raise InvalidResponse("QuickGO children must be typed relation objects")
            return rows

        ids = batch.keys("go.term")
        found = await self.lookup(ids, request, source="QuickGO API")
        hierarchy = Found()
        if "hierarchy" in batch.groups:
            hierarchy = await self._hierarchy(sorted(found.payloads))
            found = found | Found(failed=hierarchy.failed)

        def build(query: dict[str, Any], term: dict[str, Any]) -> LookupRecord:
            term_id = _plain(query.get("go.term"))
            values = _describe(term)
            if relations:
                values["go.term.relations"] = _relations(term)
            if "hierarchy" in batch.groups:
                values["go.term.hierarchy"] = deepcopy(hierarchy.get(term_id))
            notes = (
                (f"{term_id} is an older id of {older[term_id]}; described as that term",)
                if term_id in older
                else ()
            )
            return LookupRecord(query=query, found=True, values=values, warnings=notes)

        return batch.records(ids, found, build)

    async def _hierarchy(self, ids: list[str]) -> Found:
        """Each term's parents, ancestors and replacement history from the complete,
        ancestors and paths endpoints, in chunks of ``_TERM_CHUNK``."""

        async def request(chunk: list[str]) -> dict[str, Any]:
            complete, ancestors, grouped_paths = {}, {}, {key: [] for key in chunk}
            for suffix, target in [("complete", complete), ("ancestors", ancestors)]:
                response = await self.http.get(f"/ontology/go/terms/{','.join(chunk)}/{suffix}")
                response.raise_for_status()
                for row in _validated_results(response.json(), annotation=False):
                    if row["id"] not in chunk or (row["id"] in target and target[row["id"]] != row):
                        raise InvalidResponse("QuickGO hierarchy identity mismatch")
                    target[row["id"]] = row
                if set(target) != set(chunk):
                    raise InvalidResponse("QuickGO hierarchy omitted a requested identity")
            response = await self.http.get(
                f"/ontology/go/terms/{','.join(chunk)}/paths/GO:0008150,GO:0003674,GO:0005575",
                params={"relations": "is_a,part_of"},
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict):
                raise InvalidResponse("QuickGO paths response must be an object")
            paths = body.get("results")
            if not isinstance(paths, list) or any(not isinstance(path, list) for path in paths):
                raise InvalidResponse("QuickGO paths must be lists")
            for path in paths:
                if not path:
                    continue
                if not isinstance(path[0], dict) or path[0].get("child") not in grouped_paths:
                    raise InvalidResponse("QuickGO path origin cannot be correlated")
                grouped_paths[path[0]["child"]].append(path)
            out: dict[str, Any] = {}
            for term_id in chunk:
                try:
                    out[term_id] = _hierarchy_value(
                        term_id, complete, ancestors, grouped_paths[term_id]
                    )
                except (ValueError, KeyError, TypeError) as exc:  # this term's record only
                    out[term_id] = InvalidResponse(format_exc(exc))
            return out

        return await self.lookup(
            ids,
            request,
            chunk_size=_TERM_CHUNK,
            source="QuickGO hierarchy",
            expected=(KeyError, TypeError, ValueError),
        )

    async def _map_older_ids(
        self, chunk: list[str], rows: list[dict[str, Any]], older: dict[str, str]
    ) -> dict[str, dict[str, Any]]:
        """Rows keyed by the id asked for. QuickGO answers an older (secondary) GO id under
        its current id without saying which one it replaces, and only ``/complete`` lists
        ``secondaryIds``: so ask it for just the ids that came back missing. A row that
        answers nothing asked is still an invalid response."""
        by_id = {row["id"]: row for row in rows if row["id"] in chunk}
        unasked = {row["id"]: row for row in rows if row["id"] not in chunk}
        missing = [term_id for term_id in chunk if term_id not in by_id]
        # Ask whenever an id is missing: its current term may be among the rows asked
        # for too, so it need not show up as unasked (the answer for one id must not
        # depend on the other ids in its batch).
        if missing:
            resp = await self.get_if_found(f"/ontology/go/terms/{','.join(missing)}/complete")
            if resp is None:
                # nothing to map: the missing ids stay misses, rows we cannot place
                # are dropped rather than failing the terms that did come back
                return by_id
            returned = {**unasked, **by_id}
            for row in _validated_results(resp.json(), annotation=False):
                secondary = row.get("secondaryIds") or []
                if not isinstance(secondary, list):
                    raise InvalidResponse("QuickGO secondaryIds must be a list")
                for term_id in missing:
                    if term_id in secondary and row["id"] in returned:
                        by_id[term_id] = returned[row["id"]]
                        older[term_id] = row["id"]
        explained = {older.get(term_id) for term_id in chunk}
        if any(term_id not in explained for term_id in unasked):
            raise InvalidResponse("QuickGO term response contains an unrequested identifier")
        return by_id

    @staticmethod
    def _annotation_record(
        query: dict[str, Any],
        rows: list[dict[str, Any]],
        coverage: dict[str, Any],
    ) -> LookupRecord:
        if not rows:
            if coverage["complete"] is not True:
                return LookupRecord(
                    query=query,
                    error=(
                        "QuickGO annotation coverage incomplete or unknown before any rows "
                        "for this accession were retrieved"
                    ),
                )
            return LookupRecord(query=query, found=False)
        values = _aggregate(rows)
        values["go.annotation.records"] = sorted(
            [dict(row) for row in rows],
            key=lambda row: (
                row.get("goId") or "",
                row.get("id") or "",
                json.dumps(row, sort_keys=True),
            ),
        )
        coverage = dict(coverage)
        coverage["negative_annotations"] = sum(_negative(row) for row in rows)
        coverage["positive_annotations"] = len(rows) - coverage["negative_annotations"]
        values["go.annotation.coverage"] = coverage
        warnings = ()
        if coverage["complete"] is not True:
            state = "incomplete" if coverage["complete"] is False else "unknown"
            # A partial download: every term list holds what was retrieved, and its true
            # size is unknown. go.count would understate the total, so it is withheld.
            values.pop("go.count", None)
            for list_type, items in list(values.items()):
                if list_type in _TERM_LISTS:
                    values[list_type] = Listing(items, total=None, complete=False)
            warnings = (
                (
                    f"QuickGO annotation coverage {state}: {coverage['reason']}; the term "
                    "lists show what was retrieved and go.count is omitted"
                ),
            )
        return LookupRecord(query=query, found=True, values=values, warnings=warnings)

    async def _all_annotations(
        self,
        accession: str,
        *,
        max_pages: int | None = None,
        filters: dict[str, str] | None = None,
        reverse: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Collect bounded pages, retaining the source's pagination/accounting claims."""
        rows: list[dict[str, Any]] = []
        state: dict[str, Any] = {
            "complete": None,
            "reason": None,
            "total_pages": None,
            "total_annotations": None,
        }
        page_cap = max_pages if max_pages is not None else self._max_pages
        params = {
            ("goId" if reverse else "geneProductId"): accession,
            "limit": str(_PAGE_SIZE),
            "page": "1",
            "includeFields": "goName",
            **(filters or {}),
        }
        expected = set(accession.upper().split(","))

        def next_page(page: Page) -> tuple[str, dict[str, Any]] | None:
            body, number = page.body, page.number
            info = body.get("pageInfo") or {}
            # Live QuickGO uses current=total=0 for a genuine empty result.
            empty_page = (
                not body.get("results") and body.get("numberOfHits") == 0 and info.get("total") == 0
            )
            if info.get("current") is not None and info["current"] != number and not empty_page:
                raise InvalidResponse("QuickGO response echoes a different page")
            reported_pages = info.get("total")
            reported_hits = body.get("numberOfHits")
            if isinstance(reported_hits, int) and not isinstance(reported_hits, bool):
                state["total_annotations"] = reported_hits
            if not isinstance(reported_pages, int) or isinstance(reported_pages, bool):
                state["reason"] = "missing_page_info"
                return None
            state["total_pages"] = reported_pages
            if number >= reported_pages:
                state["complete"] = True
                if (
                    state["total_annotations"] is not None
                    and len(rows) != state["total_annotations"]
                ):
                    state["complete"] = False
                    state["reason"] = "row_count_mismatch"
                return None
            return "/annotation/search", {**params, "page": str(number + 1)}

        pages = self.paginate(
            "/annotation/search",
            params=params,
            next_page=next_page,
            max_pages=page_cap,
            label="QuickGO annotations",
            at_limit="stop",  # a capped download is reported as incomplete, not an error
        )
        async for body in pages:
            page_rows = _validated_results(body, annotation=True)
            for row in page_rows:
                scope = filters or {}
                if "aspect" in scope and row.get("goAspect") != scope["aspect"]:
                    raise InvalidResponse("QuickGO response violates requested aspect")
                if (
                    scope.get("evidenceCodeUsage") == "exact"
                    and row.get("evidenceCode") != scope["evidenceCode"]
                ):
                    raise InvalidResponse("QuickGO response violates exact ECO evidence filter")
                echo = row.get("geneProductId")
                if not echo or (
                    row["goId"] not in expected
                    if reverse
                    else echo.rsplit(":", 1)[-1].upper() not in expected
                ):
                    raise InvalidResponse(
                        "QuickGO response cannot be correlated to requested accession"
                    )
            rows.extend(page_rows)
        if pages.truncated:
            state["complete"] = False
            state["reason"] = "page_cap"
            logger.info("QuickGO annotations for %s truncated at %d pages", accession, page_cap)
        complete, reason = state["complete"], state["reason"]
        total_pages, total_annotations = state["total_pages"], state["total_annotations"]
        pages_retrieved = pages.count
        return rows, {
            "complete": complete,
            "filters": dict(filters or {}),
            "summary_scope": "positive annotations only; NOT records retained in raw evidence",
            "reason": reason,
            "pages_retrieved": pages_retrieved,
            "total_pages": total_pages,
            "total_annotations": total_annotations,
            "observed_annotations": len(rows),
        }


def _plain(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _hierarchy_value(term_id, complete, ancestors, paths) -> dict[str, Any]:
    """One term's ``go.term.hierarchy`` value."""
    term = complete[term_id]
    ancestor_ids = ancestors[term_id].get("ancestors")
    if ancestor_ids is not None and (
        not isinstance(ancestor_ids, list) or any(not isinstance(x, str) for x in ancestor_ids)
    ):
        raise InvalidResponse("QuickGO ancestors must be identifiers")
    parents = set()
    for path in paths:
        for edge in path:
            if not isinstance(edge, dict) or any(
                not isinstance(edge.get(key), str) for key in ("child", "parent", "relationship")
            ):
                raise InvalidResponse("QuickGO paths need typed edges")
            if edge["child"] == term_id:
                parents.add((edge["parent"], edge["relationship"]))
    for field in ("replacements", "replaces"):
        value = term.get(field)
        if value is not None and (
            not isinstance(value, list)
            or any(
                not isinstance(row, dict)
                or not isinstance(row.get("id"), str)
                or not isinstance(row.get("type"), str)
                for row in value
            )
        ):
            raise InvalidResponse("QuickGO replacement history needs typed records")
    return {
        "id": term_id,
        "parents": [
            {"id": identifier, "relation": relation} for identifier, relation in sorted(parents)
        ],
        "parent_scope": "observed is_a/part_of paths to the three GO aspect roots",
        "ancestors": sorted(set(ancestor_ids)) if ancestor_ids is not None else None,
        "ancestor_scope": "provider ancestor endpoint default relations, including self",
        "replacements": term.get("replacements"),
        "replaces": term.get("replaces"),
        "history": term.get("history"),
        "is_obsolete": term.get("isObsolete"),
        "paths": paths,
        "source": "QuickGO complete, ancestors and paths endpoints",
    }
