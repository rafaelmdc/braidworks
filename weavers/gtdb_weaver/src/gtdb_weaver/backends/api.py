"""The api backend for gtdb_weaver — the live GTDB search API (keyless).

Resolves a GTDB *species name* via ``GET /search/gtdb?search=<name>`` on
``gtdb-api.ecogenomic.org`` — the online fallback when the local crosswalk isn't
built. It is name-based only: a query carrying just an NCBI taxid (no name) is a
miss here (the local backend serves observed genome classifications for taxids). The HTTP client is
**injectable** (``client=``) so tests drive it offline with an ``httpx.MockTransport``
(see ``fixture.py`` / ``build_gtdb_weaver_fixture``).

Guide: weaverkit/docs/implementing-backends.md
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any
from urllib.parse import quote

import httpx
from braidworks.core import ApiBackend, Batch, InvalidResponse, LookupRecord, handles
from braidworks.core.source_identity import remote_fingerprint

from gtdb_weaver import taxonomy
from gtdb_weaver.genome_detail import normalize_accession, project_card, project_history
from gtdb_weaver.vocab import REQUEST_POLICIES

# Base URL of the GTDB API (the api.gtdb.ecogenomic.org host has a broken cert).
BASE_URL = "https://gtdb-api.ecogenomic.org"
_TAXONOMY = ("describe_gtdb_taxonomy",)


def _previous_releases(body: Any) -> list[dict[str, Any]]:
    """GTDB's previous-releases rows -> {taxon, first_seen, last_seen}, by first release."""
    if not isinstance(body, list):
        raise InvalidResponse("GTDB previous releases must be a list")
    rows = []
    for row in body:
        if not isinstance(row, dict) or not isinstance(row.get("taxon"), str):
            raise InvalidResponse("GTDB previous release must name its taxon")
        rows.append(
            {
                "taxon": row["taxon"],
                "first_seen": row.get("firstSeen"),
                "last_seen": row.get("lastSeen"),
            }
        )
    return sorted(rows, key=lambda r: (_release_key(r["first_seen"]), r["taxon"]))


def _release_key(release: Any) -> tuple[float, str]:
    """``R86.2`` -> (86.2, ...), so releases sort by number, not as text."""
    text = str(release or "")
    try:
        return (float(text.lstrip("R")), text)
    except ValueError:
        return (float("inf"), text)


class GtdbApiBackend(ApiBackend):
    """api backend — the keyless GTDB name-search API."""

    source = "gtdb"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = BASE_URL

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        client: httpx.AsyncClient | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        super().__init__(base_url=base_url, client=client, max_in_flight=max_concurrency)

    def fingerprint(self) -> str:
        return remote_fingerprint("gtdb_weaver-api", self._base_url, contract="gtdb_weaver-api-v1")

    @handles(*_TAXONOMY)
    async def describe_taxonomy(self, batch: Batch) -> list[LookupRecord]:
        """The API search is per name: one name per request, sent together. A query with
        only an NCBI taxid is a miss here (the local backend serves taxids)."""
        representative = "representative" in batch.groups

        async def request(names: list[str]) -> dict[str, dict[str, Any]]:
            (name,) = names
            values = await self._search(name, representative=representative)
            return {} if values is None else {name: values}

        names = batch.keys("organism.scientific_name")
        found = await self.lookup(
            names, request, source="GTDB API", expected=(taxonomy.AmbiguousClassification,)
        )
        return batch.records(
            names, found, lambda query, values: LookupRecord(query, True, deepcopy(values))
        )

    @handles("describe_gtdb_name_history")
    async def describe_gtdb_name_history(self, batch: Batch) -> list[LookupRecord]:
        """GTDB names like this taxon that earlier releases used and the current one does
        not (``GET /taxon/{taxon}/previous-releases``, one taxon per call). None is a miss:
        GTDB answers the same empty list for a taxon it does not know."""

        async def request(taxa: list[str]) -> dict[str, list[dict[str, Any]]]:
            (taxon,) = taxa
            response = await self.http.get(f"/taxon/{quote(taxon, safe='')}/previous-releases")
            response.raise_for_status()
            rows = _previous_releases(response.json())
            return {taxon: rows} if rows else {}

        ids = batch.keys("gtdb.taxon.id")
        found = await self.lookup(ids, request, source="GTDB taxon history")
        return batch.records(
            ids, found, lambda q, rows: LookupRecord(q, True, {"gtdb.taxon.releases": rows})
        )

    @handles("describe_genome")
    async def describe_genome(self, batch: Batch) -> list[LookupRecord]:
        history = "history" in batch.groups

        async def request(accessions: list[str]) -> dict[str, dict[str, Any]]:
            (accession,) = accessions
            response = await self.http.get(f"/genome/{accession}/card")
            response.raise_for_status()
            values = project_card(response.json(), accession)
            if history:
                path = f"/genome/{accession}/taxon-history"
                found = await self.get_if_found(path)
                values["gtdb.genome.history"] = (
                    project_history(found.json(), accession)
                    if found is not None
                    else {
                        "requested_accession": accession,
                        "available": False,
                        "records": None,
                        "source": path,
                    }
                )
            return {accession: values}

        ids = batch.keys("genome.accession", normalize=lambda v: normalize_accession(v) or "")
        found = await self.lookup(ids, request, source="GTDB genome")
        return batch.records(
            ids, found, lambda query, values: LookupRecord(query, True, deepcopy(values))
        )

    async def _species_rep_rows(self, name: str) -> list[dict[str, Any]]:
        """Search rows for a species' representative genome, found by exact taxon name.

        The free-text search returns one page of genomes matching any word, so for a large
        genus (Alistipes: thousands of genomes) the species asked for may not be on it
        (#406). ``/taxon/s__<name>/genomes`` is exact; its representative is then looked up.
        """
        if len(name.split()) < 2:
            return []
        resp = await self.get_if_found(f"/taxon/s__{name}/genomes", params={"sp_reps_only": "true"})
        if resp is None:
            return []
        accessions = sorted(str(a) for a in resp.json() or [] if a)
        if not accessions:
            return []
        resp = await self.http.get(
            "/search/gtdb",
            params={"search": accessions[0], "page": 1, "itemsPerPage": 100, "searchField": "all"},
        )
        resp.raise_for_status()
        return resp.json().get("rows") or []

    async def _search(self, name: str, *, representative: bool = False) -> dict[str, Any] | None:
        """One GTDB species name -> its output values, or None for no exact match. A 400/404
        from the search is a miss (``lookup``); conflicting classifications raise
        ``AmbiguousClassification`` (an error for this name)."""
        resp = await self.http.get(
            "/search/gtdb",
            params={"search": name, "page": 1, "itemsPerPage": 100, "searchField": "all"},
        )
        resp.raise_for_status()
        rows = resp.json().get("rows") or []
        row = _best_row(rows, name)
        if row is None:
            row = _best_row(await self._species_rep_rows(name), name)
        if row is None:
            return None
        gtdb_taxonomy = row.get("gtdbTaxonomy") or ""
        taxon_id, lineage = taxonomy.parse_gtdb_taxonomy(gtdb_taxonomy)
        if taxon_id is None:
            return None
        values = {"gtdb.taxon.id": taxon_id, "gtdb.lineage": lineage}
        if representative:
            accession = (
                (row.get("accession") or row.get("gid"))
                if row.get("isGtdbSpeciesRep") is True
                else None
            )
            values["gtdb.genome.representative"] = {
                "gtdb_taxon_id": taxon_id,
                "source_accession": accession,
                "release": None,
                "relation": "representative of the resolved GTDB species, not necessarily the input strain",
                "source": "observed search response; release not supplied",
                "available": accession is not None,
            }
        return values


def _best_row(rows: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """Accept exact species matches only; reject competing classifications."""
    if not rows:
        return None
    target = name.strip().lower()

    def species_of(row: dict[str, Any]) -> str | None:
        tid, _ = taxonomy.parse_gtdb_taxonomy(row.get("gtdbTaxonomy") or "")
        if tid and tid.startswith("s__"):
            return tid[3:].strip().lower()
        return None

    exact = [r for r in rows if species_of(r) == target]
    if not exact:
        return None
    taxonomies = sorted({r.get("gtdbTaxonomy") or "" for r in exact})
    if len(taxonomies) > 1:
        raise taxonomy.AmbiguousClassification(
            "Conflicting GTDB API classifications require review: " + json.dumps(taxonomies)
        )
    return min(
        exact,
        key=lambda row: (
            not bool(row.get("isGtdbSpeciesRep")),
            str(row.get("accession") or row.get("gid") or ""),
            json.dumps(row, sort_keys=True),
        ),
    )
