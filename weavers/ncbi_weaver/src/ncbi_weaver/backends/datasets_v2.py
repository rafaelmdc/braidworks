"""DatasetsV2Backend — NCBI Datasets v2 REST taxonomy backend.

Strategy:
  * exact: one batched POST to ``taxonomy/dataset_report`` (<=1000 taxons). Each
    ``reports[]`` entry echoes its ``query`` and carries a ``taxonomy`` node
    (tax_id, current_scientific_name.name, rank, parents taxids).
  * fuzzy: queries with no exact node fall back to per-name
    ``taxonomy/taxon_suggest`` (exact_match=false) for suggestions.
  * lineage: Datasets returns ancestry as taxids only; a second batched
    ``dataset_report`` over the deduped union of ancestor taxids resolves their
    names/ranks so the lineage strand matches the local backend's shape.
  * confidence: Datasets gives no numeric score, so matches are re-scored with
    RapidFuzz (query vs. matched name) for parity with the local backend.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport``. Node parsing goes through ``_node_name`` / ``_node_parents``
/ ``_node_rank``, which tolerate both the current schema (``reports`` +
``current_scientific_name`` + ``parents``) and the older one (``taxonomy_nodes`` +
``organism_name`` + ``lineage``). Confirm shapes with the live E2E
(``BRAIDWORKS_RUN_LIVE=1``) after API-touching changes.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections.abc import AsyncIterator, Awaitable, Callable
from copy import deepcopy
from dataclasses import replace
from typing import Any
from urllib.parse import quote

import httpx
from braidworks.core import (
    ApiBackend,
    Batch,
    Candidate,
    InvalidResponse,
    LookupRecord,
    MatchStatus,
    Page,
    ResolverRecord,
    handles,
)
from braidworks.core.exceptions import BackendConfigurationError
from braidworks.core.source_identity import remote_fingerprint
from rapidfuzz import fuzz
from taxonomy_resolver.transforms import binomial_head

from ncbi_weaver.vocab import REQUEST_POLICIES

from .. import vocab
from ..gene_symbols import date_symbol_candidates
from ..intermediate import CandidateMatch, LineageEntry, TaxonMatch, TaxonMatchStatus

logger = logging.getLogger("ncbi_weaver.api")

DEFAULT_BASE_URL = "https://api.ncbi.nlm.nih.gov/datasets/v2"
_PAGE_LIMIT = 1000
# Taxons per taxonomy/dataset_report POST. NCBI's gateway gives up after about 20 s and
# name lookups take about 25 ms each, so 1000 names failed with HTTP 500 (#402).
_TAXON_CHUNK = 250
_GENE_ID_CHUNK = 250  # gene ids per multi-id dataset_report URL (keeps the path bounded)
_ACC_CHUNK = 100  # genome accessions per multi-id dataset_report URL
_SYMBOL_CHUNK = 100  # gene symbols per multi-symbol dataset_report URL


def _lookup_name(name: str) -> str:
    """A name as NCBI should be asked for it: underscores as spaces, single spaces."""
    return " ".join(name.replace("_", " ").split())


def _scientific_match(query: str, nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one node whose scientific name is the query, when only one is.

    NCBI reports every taxon a name belongs to, including as a synonym: "Xanthomonas
    graminis" is one species' scientific name and a pathovar's synonym. The local
    backend prefers the scientific name; so does this (#407). Several taxa sharing the
    scientific name (a homonym such as Lunularia) stay ambiguous.
    """
    wanted = " ".join(query.split()).casefold()
    named = [node for node in nodes if (_node_name(node) or "").casefold() == wanted]
    return named[0] if len(named) == 1 else None


def _ambiguous_exact(query: str, nodes: list[dict[str, Any]]) -> TaxonMatch:
    candidates = [
        CandidateMatch(
            taxid=int(node["tax_id"]),
            name=_node_name(node) or "",
            rank=_node_rank(node) or "",
            match_type="exact",
            score=None,
        )
        for node in nodes
    ]
    return TaxonMatch(
        query=query,
        status=TaxonMatchStatus.AMBIGUOUS,
        match_type="exact",
        requires_review=True,
        candidates=candidates,
    )


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidResponse(f"NCBI {label} must be an object")
    return value


def _objects(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise InvalidResponse(f"NCBI {label} must be an object list")
    return value


def _position(value: Any) -> int | None:
    """A genomic coordinate (NCBI sends them as strings) as an integer, or ``None``."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _identifier(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isdigit():
        raise InvalidResponse("NCBI identifier must be a positive integer")
    try:
        result = int(value)
    except ValueError as exc:
        raise InvalidResponse("NCBI identifier is too large") from exc
    if result < 1:
        raise InvalidResponse("NCBI identifier must be positive")
    return result


def _validate_node(node: Any) -> None:
    node = _object(node, "taxonomy node")
    _identifier(node.get("tax_id"))
    for field in ("rank", "organism_name"):
        if node.get(field) is not None and not isinstance(node[field], str):
            raise InvalidResponse(f"NCBI {field} must be a string")
    if node.get("current_scientific_name") is not None:
        name = _object(node["current_scientific_name"], "scientific name").get("name")
        if name is not None and not isinstance(name, str):
            raise InvalidResponse("NCBI scientific name must be a string")
    parents = node.get("parents", node.get("lineage", []))
    if parents is not None:
        if not isinstance(parents, list):
            raise InvalidResponse("NCBI parents must be an identifier list")
        for parent in parents:
            _identifier(parent)


def _report_payload(
    resp: httpx.Response, kind: str, *, empty_is_none: bool = False
) -> dict[str, Any]:
    body = _object(resp.json(), "response")
    if empty_is_none and not body:
        # The genome listing answers "no assemblies" with an empty object (protobuf
        # defaults): seen live for a real taxon whose filters match nothing (9606 with
        # reference_only + contig) and for an unrecognized taxid. Elsewhere an empty
        # object stays invalid, so interrupted acquisition never reads as absence.
        return {"reports": []}
    key = (
        "taxonomy_nodes"
        if kind == "taxonomy" and "reports" not in body and "taxonomy_nodes" in body
        else "reports"
    )
    rows = _objects(body.get(key), key)
    token = body.get("next_page_token")
    if token is not None and not isinstance(token, str):
        raise InvalidResponse("NCBI next_page_token must be a string")
    for row in rows:
        if kind == "taxonomy":
            if row.get("taxonomy") is not None:
                _validate_node(row["taxonomy"])
            else:
                errors = _objects(row.get("errors"), "taxonomy errors")
                if not errors or any(
                    not isinstance(error.get("invalid_identifiers"), list)
                    or not error["invalid_identifiers"]
                    for error in errors
                ):
                    raise InvalidResponse(
                        "NCBI taxonomy report lacks node or explicit invalid-identifier absence"
                    )
            if row.get("query") is not None and (
                not isinstance(row["query"], list)
                or any(not isinstance(q, (str, int)) or isinstance(q, bool) for q in row["query"])
            ):
                raise InvalidResponse("NCBI query must be an identifier list")
        elif kind == "genome":
            if not isinstance(row.get("accession"), str) or not row["accession"]:
                raise InvalidResponse("NCBI genome report must contain accession")
            for field in ("assembly_info", "assembly_stats", "annotation_info", "organism"):
                if row.get(field) is not None:
                    _object(row[field], field)
            if (row.get("annotation_info") or {}).get("stats") is not None:
                _object(row["annotation_info"]["stats"], "annotation stats")
        elif kind == "gene":
            gene = _object(row.get("gene"), "gene")
            _identifier(gene.get("gene_id"))
            for field in ("symbol", "description", "type", "taxname"):
                if gene.get(field) is not None and not isinstance(gene[field], str):
                    raise InvalidResponse(f"NCBI gene {field} must be a string")
            if row.get("query") is not None and (
                not isinstance(row["query"], list)
                or any(not isinstance(q, str) for q in row["query"])
            ):
                raise InvalidResponse("NCBI gene query must be a string list")
        elif kind == "product":
            product = _object(row.get("product"), "product")
            for transcript in _objects(product.get("transcripts", []), "transcripts"):
                if transcript.get("protein") is not None:
                    _object(transcript["protein"], "protein")
    return body


def _node_name(node: dict[str, Any]) -> str | None:
    """Scientific name of a taxonomy node, tolerant of both Datasets v2 shapes.

    Current schema nests it under ``current_scientific_name.name``; older responses
    exposed a flat ``organism_name``.
    """
    csn = node.get("current_scientific_name")
    if isinstance(csn, dict):
        return csn.get("name")
    return node.get("organism_name")


def _node_parents(node: dict[str, Any]) -> list[int]:
    """Ancestor taxids (root → immediate parent), tolerant of both shapes.

    Current schema calls this ``parents``; older responses used ``lineage``.
    """
    raw = node.get("parents")
    if raw is None:
        raw = node.get("lineage")
    return [int(t) for t in raw or []]


def _node_rank(node: dict[str, Any]) -> str | None:
    """Rank, lowercased for parity with the local backend (the API now upper-cases)."""
    rank = node.get("rank")
    return rank.lower() if isinstance(rank, str) else rank


def _rescore(query: str, name: str | None) -> float:
    """RapidFuzz token-set ratio on the 0..100 scale, matching the local fuzzy scale."""
    if not name:
        return 0.0
    return float(fuzz.token_set_ratio(query.lower(), name.lower()))


_SEQUENCE_CHUNK = 50  # genes or proteins per FASTA download (sequences can be long)
_HEADER_TAG = re.compile(r"\[(\w+)=([^\]]*)\]")


def _fasta(text: str) -> list[tuple[str, str]]:
    """FASTA text -> (header without ``>``, sequence) pairs, in file order."""
    records: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith(">"):
            records.append((line[1:].strip(), []))
        elif records and line.strip():
            records[-1][1].append(line.strip())
    return [(header, "".join(parts)) for header, parts in records]


def _zip_text(content: bytes, name: str) -> str:
    """One data file of an NCBI Datasets download, or "" when the zip has none."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            path = f"ncbi_dataset/data/{name}"
            return z.read(path).decode() if path in z.namelist() else ""
    except zipfile.BadZipFile as exc:
        raise InvalidResponse("NCBI download is not a zip archive") from exc


_NAME_KINDS = (
    ("homotypic_synonyms", "homotypic synonym"),
    ("heterotypic_synonyms", "heterotypic synonym"),
    ("informal_names", "informal name"),
)


def _taxon_names(taxon: dict[str, Any]) -> list[dict[str, Any]]:
    """One name report -> its names: scientific first, then synonyms, informal names,
    and the curators' common and group names, each as NCBI lists them."""
    current = taxon.get("current_scientific_name") or {}
    names = [{"name": current.get("name"), "kind": "scientific name",
              "authority": current.get("authority")}]  # fmt: skip
    for field, kind in _NAME_KINDS:
        for entry in current.get(field) or []:
            # Synonyms come as objects; informal names as plain strings.
            entry = {"name": entry} if isinstance(entry, str) else entry
            if entry.get("name"):
                names.append(
                    {"name": entry["name"], "kind": kind, "authority": entry.get("authority")}
                )
    for field, kind in (("curator_common_name", "common name"), ("group_name", "group name")):
        if taxon.get(field):
            names.append({"name": taxon[field], "kind": kind, "authority": None})
    return [n for n in names if n["name"]]


class DatasetsV2Backend(ApiBackend):
    """Resolution backend backed by the NCBI Datasets v2 REST API."""

    source = "ncbi"
    kind = "resolver"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = DEFAULT_BASE_URL

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
        allow_fuzzy: bool = True,
        max_report_pages: int = 1000,
        max_concurrency: int | None = None,
    ) -> None:
        if max_concurrency is not None and (
            isinstance(max_concurrency, bool)
            or not isinstance(max_concurrency, int)
            or max_concurrency < 1
        ):
            raise ValueError("max_concurrency must be a positive integer")
        super().__init__(base_url=base_url, client=client, max_in_flight=max_concurrency)
        if client is not None and api_key is not None and client.headers.get("api-key") != api_key:
            raise BackendConfigurationError("Set api-key on the injected client or omit api_key")
        self._api_key = api_key
        # the client this backend builds sends the key (NCBI's higher rate)
        self.client_headers = {"api-key": api_key} if api_key else {}
        self._allow_fuzzy = allow_fuzzy
        if (
            isinstance(max_report_pages, bool)
            or not isinstance(max_report_pages, int)
            or max_report_pages < 1
        ):
            raise ValueError("max_report_pages must be a positive integer")
        self._max_report_pages = max_report_pages

    def has_key(self) -> bool:
        return bool(self._api_key)

    def fingerprint(self) -> str:
        """Datasets v2 is a live service, so the fingerprint is a fixed identifier."""
        return remote_fingerprint(
            "ncbi_weaver-api",
            self._base_url,
            contract=f"datasets-v2:pages={self._max_report_pages}",
            allow_fuzzy=self._allow_fuzzy,
        )

    @property
    def request_rate(self) -> float:
        """NCBI's limit: 3 requests/s without an API key, 10 with one (#403)."""
        return self.request_policy.rate_for(has_key=bool(self._api_key))

    @handles(
        vocab.RESOLVE_NAME,
        vocab.DESCRIBE_TAXON,
        vocab.LIST_CHILDREN,
        vocab.LIST_GENOMES,
        vocab.DESCRIBE_GENOME,
        vocab.RESOLVE_GENE,
        vocab.DESCRIBE_GENE,
        vocab.LIST_ORTHOLOGS,
        vocab.MAP_TO_GENE,
        vocab.DESCRIBE_TAXON_NAMES,
        vocab.DESCRIBE_PROTEIN,
    )
    async def run(self, batch: Batch) -> list[Any]:
        """Every API capability, through the routing the local backend shares."""
        from ..records import answer

        return await answer(
            self, batch.capability_id, batch.queries, groups=batch.groups, params=batch.params
        )

    # --- paged reports ------------------------------------------------------

    async def _report_pages(
        self, path: str, params: dict[str, Any], kind: str, *, empty_is_none: bool = False
    ) -> AsyncIterator[dict[str, Any]]:
        """Each page of a paged Datasets report (``next_page_token``), within the page
        budget; core's ``paginate`` decides what an interrupted acquisition is."""

        def next_page(page: Page) -> tuple[str, dict[str, Any]] | None:
            token = page.body.get("next_page_token")
            return (path, {**params, "page_token": token}) if token else None

        async for body in self.paginate(
            path,
            params=params,
            next_page=next_page,
            max_pages=self._max_report_pages,
            label="NCBI report",
            parse=lambda resp: _report_payload(resp, kind, empty_is_none=empty_is_none),
        ):
            yield body

    async def _per_query(
        self,
        queries: list[dict[str, Any]],
        key: str,
        fetch_one: Callable[[str], Awaitable[dict[str, Any] | None]],
        *,
        source: str,
    ) -> list[LookupRecord]:
        """One request per distinct identifier, together; ``fetch_one`` returns the
        record's values or ``None`` for nothing found."""

        async def request(ids: list[str]) -> dict[str, dict[str, Any]]:
            (identifier,) = ids
            values = await fetch_one(identifier)
            return {} if values is None else {identifier: values}

        ids = [str(q.get(key, "") or "").strip() for q in queries]
        found = await self.lookup(ids, request, chunk_size=1, source=source)
        batch = Batch("", queries)
        return batch.records(ids, found, lambda q, values: LookupRecord(q, True, deepcopy(values)))

    # --- taxonomy -----------------------------------------------------------

    async def resolve(
        self, capability_id: str, queries: list, *, need_lineage: bool
    ) -> list[TaxonMatch]:
        """Resolve a batch: exact via dataset_report, fuzzy via taxon_suggest."""
        if capability_id not in (vocab.RESOLVE_NAME, vocab.DESCRIBE_TAXON):
            raise ValueError(f"unsupported capability {capability_id!r}")
        queries = [str(q) for q in queries]
        logger.info(
            "resolving %d quer%s via NCBI Datasets v2 over the network (%s)",
            len(queries),
            "y" if len(queries) == 1 else "ies",
            self._base_url,
        )
        matches: dict[str, TaxonMatch] = {}
        fuzzy_queries: list[str] = []
        # Names are asked for as given: many NCBI names contain underscores
        # ("Serratia sp. INBio_4362E"). Only a name that misses is retried in the form
        # the local backend normalizes to (underscores and runs of spaces), so
        # "Homo_sapiens" still finds Homo sapiens (#403, #407).
        key = str.strip
        distinct = sorted({key(query) for query in queries if key(query)})
        for q in queries:
            if not key(q):
                matches[key(q)] = TaxonMatch(query=q, status=TaxonMatchStatus.NO_MATCH)

        async def report(chunk: list[str]) -> dict[str, list[dict]]:
            # every name asked gets an entry: [] means "asked, no node" (then fuzzy),
            # while a 400/404 for the whole chunk is a plain miss
            nodes = await self._dataset_report(chunk)
            return {q: nodes.get(q, []) for q in chunk}

        # One request per chunk, so a failed request costs only its own names (#547).
        exact = await self.lookup(distinct, report, chunk_size=_TAXON_CHUNK, source="NCBI taxonomy")
        for q in distinct:
            if q in exact.failed:
                matches[q] = TaxonMatch(
                    query=q, status=TaxonMatchStatus.ERROR, error=exact.failed[q]
                )
                continue
            if q not in exact:
                matches[q] = TaxonMatch(query=q, status=TaxonMatchStatus.NO_MATCH)
                continue
            found = exact.get(q)
            if len(found) == 1:
                matches[q] = self._node_match(q, found[0], match_type="exact")
            elif len(found) > 1 and (named := _scientific_match(q, found)) is not None:
                matches[q] = self._node_match(q, named, match_type="exact")
            elif len(found) > 1:
                # A name NCBI gives to several taxa (a homonym): never pick one.
                matches[q] = _ambiguous_exact(q, found)
            elif capability_id == vocab.RESOLVE_NAME and self._allow_fuzzy:
                fuzzy_queries.append(q)
            else:
                matches[q] = TaxonMatch(query=q, status=TaxonMatchStatus.NO_MATCH)

        if capability_id == vocab.RESOLVE_NAME:
            variants = {q: _lookup_name(q) for q in fuzzy_queries if _lookup_name(q) != q}
            if variants:
                # a failure here is not an answer: the fuzzy fallback below still runs
                found_variants = (
                    await self.lookup(
                        sorted(set(variants.values())),
                        self._dataset_report,
                        chunk_size=_TAXON_CHUNK,
                        source="NCBI taxonomy",
                    )
                ).payloads
                for q, variant in variants.items():
                    nodes = found_variants.get(variant, [])
                    if len(nodes) == 1:
                        matches[q] = self._node_match(q, nodes[0], match_type="exact")
                    elif len(nodes) > 1 and (named := _scientific_match(variant, nodes)):
                        matches[q] = self._node_match(q, named, match_type="exact")
                    elif len(nodes) > 1:
                        matches[q] = _ambiguous_exact(q, nodes)
                fuzzy_queries = [q for q in fuzzy_queries if q not in matches]

        # A strain label after a binomial ("X y strain BW1"): look the binomial up exactly
        # and offer it for review before falling back to NCBI's autocomplete (#403).
        heads = {q: head for q in fuzzy_queries if (head := binomial_head(q.split()))}
        if heads:
            # a failure here is not an answer: the autocomplete fallback below still runs
            found_heads = (
                await self.lookup(
                    sorted(set(heads.values())),
                    self._dataset_report,
                    chunk_size=_TAXON_CHUNK,
                    source="NCBI taxonomy",
                )
            ).payloads
            for q, head in heads.items():
                nodes = found_heads.get(head, [])
                if len(nodes) == 1:
                    match = self._node_match(q, nodes[0], match_type="species_from_strain_label")
                    matches[q] = replace(
                        match, status=TaxonMatchStatus.FUZZY_UNIQUE, requires_review=True
                    )
            fuzzy_queries = [q for q in fuzzy_queries if q not in matches]

        async def suggest(names: list[str]) -> dict[str, TaxonMatch]:
            (name,) = names
            return {name: await self._fuzzy_match(name)}

        fuzzy = await self.lookup(fuzzy_queries, suggest, chunk_size=1, source="NCBI suggestion")
        for q in fuzzy_queries:
            if q in fuzzy.failed:
                matches[q] = TaxonMatch(
                    query=q, status=TaxonMatchStatus.ERROR, error=fuzzy.failed[q]
                )
            else:
                matches[q] = fuzzy.get(q) or TaxonMatch(query=q, status=TaxonMatchStatus.NO_MATCH)

        if need_lineage:
            await self._attach_lineage(matches)

        # Preserve input order (queries may contain duplicates → reuse the match).
        out = []
        for q in queries:
            match = matches[key(q)]
            out.append(match if match.query == q else replace(match, query=q))
        return out

    async def list_children(
        self, queries: list[dict[str, Any]], *, rank: str
    ) -> list[LookupRecord]:
        """One taxid -> its descendant taxids of ``rank`` (walks the subtree)."""
        rank_norm = (rank or "species").strip().lower()

        async def one(taxid: str) -> dict[str, Any] | None:
            children = await self._fetch_children(taxid, rank_norm)
            if not children:
                return None
            ids = [c["taxid"] for c in children]
            return {
                vocab.TAXON_ID: ids,
                vocab.CHILDREN_COUNT: len(ids),
                vocab.CHILDREN_RECORDS: children,
            }

        return await self._per_query(queries, vocab.TAXON_ID, one, source="NCBI children")

    async def _fetch_children(self, taxid: str, rank: str) -> list[dict[str, Any]]:
        """Walk dataset_report?children=true, keep distinct descendants of ``rank``."""
        out: dict[int, dict[str, Any]] = {}
        async for body in self._report_pages(
            f"/taxonomy/taxon/{taxid}/dataset_report",
            {"children": "true", "page_size": 1000},
            "taxonomy",
        ):
            for entry in body.get("reports") or []:
                if entry.get("taxonomy") is None:
                    continue  # an explicit "not a recognized taxon" entry (validated above)
                node = entry["taxonomy"]
                tid = _identifier(node.get("tax_id"))
                if tid is None or str(tid) == taxid:
                    continue  # skip the queried node itself
                if rank and (node.get("rank") or "").lower() != rank:
                    continue
                if tid not in out:
                    out[tid] = {
                        "taxid": tid,
                        "name": _node_name(node),
                        "rank": (node.get("rank") or "").lower(),
                    }
        # Deterministic order: ascending taxid.
        return [out[k] for k in sorted(out)]

    # --- genome capabilities ------------------------------------------------

    async def list_genomes(
        self,
        queries: list[dict[str, Any]],
        *,
        reference_only: bool = False,
        annotated_only: bool = False,
        assembly_level: str | None = None,
    ) -> list[LookupRecord]:
        """One taxid -> its genome assembly accessions, filtered per the parameters."""
        params: dict[str, Any] = {"page_size": 1000}
        if reference_only:
            params["filters.reference_only"] = "true"
        if annotated_only:
            params["filters.has_annotation"] = "true"
        if assembly_level:
            params["filters.assembly_level"] = assembly_level

        async def one(taxid: str) -> dict[str, Any] | None:
            assemblies = await self._fetch_genomes(taxid, params)
            if not assemblies:
                return None
            return {
                vocab.GENOME_ACCESSION: [a["accession"] for a in assemblies],
                vocab.ASSEMBLY_COUNT: len(assemblies),
                vocab.ASSEMBLY_RECORDS: assemblies,
            }

        return await self._per_query(queries, vocab.TAXON_ID, one, source="NCBI genomes")

    async def _fetch_genomes(self, taxid: str, base_params: dict) -> list[dict[str, Any]]:
        """Paginate genome/taxon/{taxid}/dataset_report into compact assembly rows."""
        out: dict[str, dict[str, Any]] = {}
        async for body in self._report_pages(
            f"/genome/taxon/{taxid}/dataset_report", base_params, "genome", empty_is_none=True
        ):
            for a in body.get("reports") or []:
                acc = a.get("accession")
                if not acc or acc in out:
                    continue
                info = a.get("assembly_info") or {}
                org = a.get("organism") or {}
                out[acc] = {
                    "accession": acc,
                    "organism": org.get("organism_name"),
                    "tax_id": org.get("tax_id"),
                    "assembly_level": info.get("assembly_level"),
                    "assembly_name": info.get("assembly_name"),
                    "refseq_category": info.get("refseq_category"),
                    "release_date": info.get("release_date"),
                }
        # Deterministic: accession ascending.
        return [out[k] for k in sorted(out)]

    async def describe_genome(
        self, queries: list[dict[str, Any]], *, groups: frozenset[str]
    ) -> list[LookupRecord]:
        """Genome accessions -> assembly detail (+ sequences if that group was asked).

        Assembly reports come from chunked multi-accession ``dataset_report`` requests;
        per-sequence reports, a genuinely per-accession endpoint, are fetched together.
        """
        want_sequences = "sequences" in groups
        accs = [str(q.get(vocab.GENOME_ACCESSION, "") or "").strip() for q in queries]
        reports = await self.lookup(
            accs, self._genome_reports, chunk_size=_ACC_CHUNK, source="NCBI report"
        )
        sequences = None
        if want_sequences:

            async def request(chunk: list[str]) -> dict[str, list[dict[str, Any]]]:
                (acc,) = chunk
                return {acc: await self._fetch_sequences(acc)}

            sequences = await self.lookup(
                sorted(reports.payloads),
                request,
                chunk_size=1,
                source="NCBI sequences",
                not_found_is_miss=False,
            )

        def build(q: dict[str, Any], report: dict[str, Any]) -> LookupRecord:
            acc = str(q.get(vocab.GENOME_ACCESSION, "") or "").strip()
            if sequences is not None and acc in sequences.failed:
                return LookupRecord(query=q, error=sequences.failed[acc])
            values = self._genome_values(report)
            if sequences is not None and acc in sequences:
                rows = sequences.get(acc)
                values[vocab.SEQUENCE_RECORDS] = rows
                values[vocab.SEQUENCE_COVERAGE] = {
                    "complete": True,
                    "observed_records": len(rows),
                    "returned_records": len(rows),
                    "scope": "sequence_reports",
                }
            return LookupRecord(query=q, found=True, values=values)

        return Batch("", queries).records(accs, reports, build)

    async def _genome_reports(self, accs: list[str]) -> dict[str, dict[str, Any]]:
        """Assembly reports for one chunk of accessions, keyed by ``accession``: the
        multi-accession ``genome/accession/{accs}/dataset_report`` endpoint, paginated."""
        out: dict[str, dict[str, Any]] = {}
        async for body in self._report_pages(
            f"/genome/accession/{','.join(accs)}/dataset_report",
            {"page_size": _PAGE_LIMIT},
            "genome",
        ):
            for a in body.get("reports") or []:
                acc = a.get("accession")
                if acc not in accs:
                    raise InvalidResponse("NCBI genome response contains unrequested accession")
                out[acc] = a
        return out

    @staticmethod
    def _genome_values(a: dict[str, Any]) -> dict[str, Any]:
        """One assembly dataset_report entry -> describe_genome assembly outputs."""
        info = a.get("assembly_info") or {}
        stats = a.get("assembly_stats") or {}
        ann = a.get("annotation_info") or {}
        org = a.get("organism") or {}
        values: dict[str, Any] = {
            vocab.ASSEMBLY_TITLE: info.get("assembly_name"),
            vocab.ASSEMBLY_LEVEL: info.get("assembly_level"),
            vocab.ASSEMBLY_ORGANISM: org.get("organism_name"),
            vocab.ASSEMBLY_DETAIL: {
                "accession": a.get("accession"),
                "assembly_name": info.get("assembly_name"),
                "assembly_level": info.get("assembly_level"),
                "submitter": info.get("submitter"),
                "release_date": info.get("release_date"),
                "refseq_category": info.get("refseq_category"),
                "organism": org.get("organism_name"),
                "tax_id": org.get("tax_id"),
                "total_sequence_length": stats.get("total_sequence_length"),
                "gc_percent": stats.get("gc_percent"),
                "contig_n50": stats.get("contig_n50"),
                "gene_counts": (ann.get("stats") or {}).get("gene_counts"),
            },
        }
        checkm = a.get("checkm_info") or {}
        if checkm:
            values[vocab.CHECKM_COMPLETENESS] = checkm.get("completeness")
            values[vocab.CHECKM_CONTAMINATION] = checkm.get("contamination")
            values[vocab.ASSEMBLY_DETAIL]["checkm"] = {
                "completeness": checkm.get("completeness"),
                "contamination": checkm.get("contamination"),
                "completeness_percentile": checkm.get("completeness_percentile"),
                "marker_set": checkm.get("checkm_marker_set"),
                "version": checkm.get("checkm_version"),
            }
        return values

    async def _fetch_sequences(self, acc: str) -> list[dict[str, Any]]:
        """Per-sequence reports for an assembly (chromosomes/plasmids/contigs)."""
        out: list[dict[str, Any]] = []
        async for body in self._report_pages(
            f"/genome/accession/{acc}/sequence_reports", {"page_size": 1000}, "sequence"
        ):
            for s in body.get("reports") or []:
                out.append(
                    {
                        "name": s.get("chr_name") or s.get("sequence_name"),
                        "role": s.get("role"),
                        "length": s.get("length"),
                        "refseq_accession": s.get("refseq_accession"),
                        "genbank_accession": s.get("genbank_accession"),
                    }
                )
        return out

    # --- gene capabilities --------------------------------------------------

    @staticmethod
    def _gene_locations(g: dict[str, Any]) -> list[dict[str, Any]]:
        """Every annotated position of a gene, in the order NCBI lists the assemblies."""
        out: list[dict[str, Any]] = []
        for annotation in g.get("annotations") or []:
            for loc in annotation.get("genomic_locations") or []:
                span = loc.get("genomic_range") or {}
                out.append(
                    {
                        "assembly": annotation.get("assembly_accession"),
                        "assembly_name": annotation.get("assembly_name"),
                        "sequence_accession": loc.get("genomic_accession_version"),
                        "chromosome": loc.get("sequence_name"),
                        "start": _position(span.get("begin")),
                        "end": _position(span.get("end")),
                        "orientation": span.get("orientation"),
                    }
                )
        return out

    @staticmethod
    def _gene_summary(g: dict[str, Any]) -> dict[str, Any]:
        return {
            vocab.GENE_LOCATIONS: DatasetsV2Backend._gene_locations(g),
            vocab.GENE_SYMBOL: g.get("symbol"),
            vocab.GENE_NAME: g.get("description"),
            vocab.GENE_TYPE: g.get("type"),
            vocab.GENE_ORGANISM: g.get("taxname"),
            vocab.GENE_DETAIL: {
                "gene_id": g.get("gene_id"),
                "symbol": g.get("symbol"),
                "description": g.get("description"),
                "type": g.get("type"),
                "taxname": g.get("taxname"),
                "tax_id": g.get("tax_id"),
                "chromosomes": g.get("chromosomes"),
                "synonyms": g.get("synonyms"),
                "ensembl_gene_ids": g.get("ensembl_gene_ids"),
                "swiss_prot_accessions": g.get("swiss_prot_accessions"),
                "transcript_count": g.get("transcript_count"),
                "protein_count": g.get("protein_count"),
            },
        }

    async def resolve_gene(
        self, queries: list[dict[str, Any]], *, taxon: str
    ) -> list[ResolverRecord]:
        """Gene symbols (in ``taxon``) -> their NCBI gene ids, or genes to review.

        All symbols in the batch share one ``taxon`` (a per-call param), so the whole
        batch is resolved with chunked multi-symbol ``dataset_report`` requests. Each
        report echoes its input ``query``, so results map back to the requested symbol
        even when NCBI resolves an alias to a different official symbol.

        Resolved only when one gene's official symbol is the input. An alias or previous
        symbol (``SEPT2`` -> SEPTIN2) and a symbol a spreadsheet turned into a date
        (``2-Sep``) are offered for review, never fixed silently (#438).
        """
        tx = (taxon or "9606").strip()
        symbols = [str(q.get(vocab.PROTEIN_QUERY, "") or "").strip() for q in queries]
        # NCBI gene symbols are ASCII. One with a look-alike letter (a Greek Ρ for P) is
        # a miss without a request: NCBI answers a whole batch with 500 for it (#530).
        lookups = {s: (date_symbol_candidates(s) or [s]) for s in symbols if s and s.isascii()}
        distinct = sorted({x for xs in lookups.values() for x in xs})

        async def request(chunk: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
            # NCBI pages the reports (20 by default): read every page, or the genes of
            # later symbols in the chunk are silently lost.
            reports: list[dict[str, Any]] = []
            async for body in self._report_pages(
                f"/gene/symbol/{','.join(quote(c, safe='') for c in chunk)}"
                f"/taxon/{tx}/dataset_report",
                {"page_size": 1000},
                "gene",
            ):
                reports += [
                    r
                    for r in body.get("reports") or []
                    if r.get("gene") and r["gene"].get("gene_id") is not None
                ]
            by_symbol: dict[str, dict[str, dict[str, Any]]] = {}
            correlated = 0
            for r in reports:
                gene = r["gene"]
                echoed_queries = r.get("query")
                if not isinstance(echoed_queries, list) or not echoed_queries:
                    raise InvalidResponse("NCBI gene report does not echo its query")
                # NCBI sometimes echoes the taxon ("9606") instead of the symbol (seen for
                # PTP4A3 and VPS4A, 2026-12-10): such a report cannot be attributed to an
                # input, so it is skipped, never guessed.
                echoed_queries = [echo for echo in echoed_queries if echo in chunk]
                correlated += bool(echoed_queries)
                for echoed in echoed_queries:
                    by_symbol.setdefault(echoed, {})[str(gene["gene_id"])] = gene
            if reports and not correlated:
                raise InvalidResponse("NCBI gene report cannot be correlated to requested symbol")
            return by_symbol

        found = await self.lookup(distinct, request, chunk_size=_SYMBOL_CHUNK, source="NCBI gene")

        def values(gene: dict[str, Any]) -> dict[str, Any]:
            return {
                vocab.GENE_ID: int(gene["gene_id"]),
                vocab.GENE_SYMBOL: gene.get("symbol"),
                vocab.GENE_NAME: gene.get("description"),
                vocab.GENE_ORGANISM: gene.get("taxname"),
            }

        records: list[ResolverRecord] = []
        for q, symbol in zip(queries, symbols):
            looked_up = lookups.get(symbol, [])
            failed = next((found.failed[x] for x in looked_up if x in found.failed), None)
            if failed:
                records.append(ResolverRecord(query=q, status=MatchStatus.ERROR, error=failed))
                continue
            genes: dict[str, dict[str, Any]] = {}
            for x in looked_up:
                genes.update(found.get(x) or {})
            ordered = sorted(genes.values(), key=lambda g: int(g["gene_id"]))
            official = [
                g for g in ordered if str(g.get("symbol", "")).casefold() == symbol.casefold()
            ]
            if not ordered:
                note: tuple[str, ...] = ()
                if symbol and not symbol.isascii():
                    reason = "it has non-ASCII letters (a look-alike Greek or Cyrillic letter?)"
                    note = (f"{symbol!r} is not an NCBI gene symbol: {reason}",)
                records.append(ResolverRecord(query=q, status=MatchStatus.NO_MATCH, warnings=note))
            elif len(official) == 1 and looked_up == [symbol]:
                # The input is a current official symbol: HGNC/MGI symbols are unique in
                # a species, so it wins over genes that list it only as an alias.
                records.append(
                    ResolverRecord(query=q, status=MatchStatus.RESOLVED, values=values(official[0]))
                )
            else:
                # One gene or several, offered for review. A single suggestion is still a
                # candidate the reviewer accepts, as for organism names (#403).
                records.append(
                    ResolverRecord(
                        query=q,
                        status=MatchStatus.AMBIGUOUS,
                        requires_review=True,
                        candidates=[Candidate(values=values(g)) for g in ordered],
                    )
                )
        return records

    async def describe_gene(
        self, queries: list[dict[str, Any]], *, groups: frozenset[str]
    ) -> list[LookupRecord]:
        """Gene ids -> summaries (+ products if that group was requested).

        Summaries come from chunked multi-id ``dataset_report`` requests; product reports,
        a genuinely per-gene endpoint, are fetched together.
        """
        want_products = "products" in groups
        want_sequences = "sequences" in groups
        gids = [str(q.get(vocab.GENE_ID, "") or "").strip() for q in queries]
        summaries = await self.lookup(
            gids, self._gene_reports, chunk_size=_GENE_ID_CHUNK, source="NCBI report"
        )
        products = None
        if want_products:

            async def request(chunk: list[str]) -> dict[str, list[dict[str, Any]]]:
                (gid,) = chunk
                return {gid: await self._fetch_gene_products(gid)}

            products = await self.lookup(
                sorted(summaries.payloads),
                request,
                chunk_size=1,
                source="NCBI products",
                not_found_is_miss=False,
            )

        sequences = None
        if want_sequences:
            sequences = await self.lookup(
                sorted(summaries.payloads),
                self._gene_sequences,
                chunk_size=_SEQUENCE_CHUNK,
                source="NCBI gene sequences",
                not_found_is_miss=False,
            )

        def build(q: dict[str, Any], gene: dict[str, Any]) -> LookupRecord:
            gid = str(q.get(vocab.GENE_ID, "") or "").strip()
            for part in (products, sequences):
                if part is not None and gid in part.failed:
                    return LookupRecord(query=q, error=part.failed[gid])
            values = self._gene_summary(gene)
            if sequences is not None:
                found = sequences.get(gid) if gid in sequences else {}
                values[vocab.GENE_SEQUENCES] = found.get("genes", [])
                values[vocab.GENE_PROTEIN_SEQUENCES] = found.get("proteins", [])
            if products is not None and gid in products:
                rows = products.get(gid)
                values[vocab.GENE_PRODUCTS] = rows
                values[vocab.GENE_PRODUCT_COVERAGE] = {
                    "complete": True,
                    "observed_records": len(rows),
                    "returned_records": len(rows),
                    "scope": "product_report_transcripts",
                }
            return LookupRecord(query=q, found=True, values=values)

        return Batch("", queries).records(gids, summaries, build)

    async def _gene_reports(self, gids: list[str]) -> dict[str, dict[str, Any]]:
        """Gene summaries for one chunk of ids, keyed by ``gene_id``: the multi-id
        ``gene/id/{ids}/dataset_report`` endpoint, paginated."""
        out: dict[str, dict[str, Any]] = {}
        async for body in self._report_pages(
            f"/gene/id/{','.join(gids)}/dataset_report", {"page_size": _PAGE_LIMIT}, "gene"
        ):
            for r in body.get("reports") or []:
                gene = r.get("gene")
                if str(gene["gene_id"]) not in gids:
                    raise InvalidResponse("NCBI gene response contains unrequested identifier")
                out[str(gene["gene_id"])] = gene
        return out

    async def _fetch_gene_products(self, gid: str) -> list[dict[str, Any]]:
        """Transcript + protein products of a gene (compact rows)."""
        out: list[dict[str, Any]] = []
        async for body in self._report_pages(
            f"/gene/id/{gid}/product_report", {"page_size": 1000}, "product"
        ):
            for report in body["reports"]:
                product = report.get("product") or {}
                for transcript in product.get("transcripts") or []:
                    protein = transcript.get("protein") or {}
                    out.append(
                        {
                            "transcript": transcript.get("accession_version"),
                            "name": transcript.get("name"),
                            "protein": protein.get("accession_version"),
                            "protein_name": protein.get("name"),
                        }
                    )
        return out

    async def _gene_sequences(self, gids: list[str]) -> dict[str, dict[str, list]]:
        """Gene and protein FASTA for one chunk of gene ids, in one download, mapped back
        by each header's ``[GeneID=…]``. Every requested id gets an entry (empty when
        NCBI has no sequence for it)."""
        resp = await self.http.get(
            f"/gene/id/{','.join(gids)}/download",
            params=[("include_annotation_type", "FASTA_GENE"),
                    ("include_annotation_type", "FASTA_PROTEIN")],
        )  # fmt: skip
        resp.raise_for_status()
        out: dict[str, dict[str, list]] = {g: {"genes": [], "proteins": []} for g in gids}
        for file, kind in (("gene.fna", "genes"), ("protein.faa", "proteins")):
            for header, sequence in _fasta(_zip_text(resp.content, file)):
                tags = dict(_HEADER_TAG.findall(header))
                if tags.get("GeneID") not in out:
                    continue
                first = header.split(" ", 1)[0]
                if kind == "genes":
                    row = {"location": first, "sequence": sequence}
                else:
                    row = {"accession": first, "isoform": tags.get("isoform"), "sequence": sequence}
                out[tags["GeneID"]][kind].append(row)
        return out

    async def describe_protein(self, queries: list[dict[str, Any]]) -> list[LookupRecord]:
        """RefSeq protein accessions -> sequence, name and organism, from chunked
        ``protein/accession/{accs}/download`` requests mapped back by accession."""
        accs = [str(q.get(vocab.REFSEQ_PROTEIN_ID, "") or "").strip() for q in queries]

        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            resp = await self.http.get(
                f"/protein/accession/{','.join(quote(a, safe='') for a in chunk)}/download",
                params={"include_annotation_type": "FASTA_PROTEIN"},
            )
            resp.raise_for_status()
            out: dict[str, dict[str, Any]] = {}
            # NCBI answers under the versioned accession (NP_000537 -> NP_000537.3): match
            # each asked id exactly, or by its unversioned form when it gave no version.
            asked: dict[str, list[str]] = {}
            for a in chunk:
                asked.setdefault(a.upper(), []).append(a)
                if "." not in a:
                    asked.setdefault(a.upper() + ".", []).append(a)
            for header, sequence in _fasta(_zip_text(resp.content, "protein.faa")):
                accession, _, title = header.partition(" ")
                base = accession.upper().split(".")[0] + "."
                matches = asked.get(accession.upper(), []) + asked.get(base, [])
                if not matches:
                    continue
                name, organism = title, None
                if title.endswith("]") and " [" in title:
                    name, _, organism = title[:-1].rpartition(" [")
                for query in matches:
                    out[query] = {
                        vocab.PROTEIN_SEQUENCE: sequence,
                        vocab.PROTEIN_NAME: name or None,
                        vocab.PROTEIN_ORGANISM: organism,
                    }
            return out

        found = await self.lookup(
            sorted({a for a in accs if a}), request, chunk_size=_SEQUENCE_CHUNK,
            source="NCBI protein sequences",
        )  # fmt: skip

        def build(q: dict[str, Any], values: dict[str, Any]) -> LookupRecord:
            return LookupRecord(query=q, found=True, values=dict(values))

        return Batch("", queries).records(accs, found, build)

    async def map_to_gene(self, queries: list[dict[str, Any]]) -> list[LookupRecord]:
        """RefSeq protein accessions -> their NCBI gene, in chunked multi-accession
        ``gene/accession/{accs}/dataset_report`` requests mapped back by the echoed
        ``query``. An accession NCBI does not know is a miss."""
        accs = [str(q.get(vocab.REFSEQ_PROTEIN_ID, "") or "").strip() for q in queries]

        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            out: dict[str, dict[str, Any]] = {}
            async for body in self._report_pages(
                f"/gene/accession/{','.join(quote(a, safe='') for a in chunk)}/dataset_report",
                {"page_size": _PAGE_LIMIT},
                "gene",
            ):
                for r in body.get("reports") or []:
                    gene = r.get("gene") or {}
                    if gene.get("gene_id") is None:
                        continue
                    for echoed in r.get("query") or []:
                        # One gene per accession; should two answer, the lowest id wins.
                        if echoed in chunk and (
                            echoed not in out or int(gene["gene_id"]) < int(out[echoed]["gene_id"])
                        ):
                            out[echoed] = gene
            return out

        found = await self.lookup(
            sorted({a for a in accs if a}), request, chunk_size=_ACC_CHUNK, source="NCBI gene"
        )

        def build(q: dict[str, Any], gene: dict[str, Any]) -> LookupRecord:
            values = {vocab.GENE_ID: int(gene["gene_id"]), vocab.GENE_SYMBOL: gene.get("symbol")}
            return LookupRecord(query=q, found=True, values=values)

        return Batch("", queries).records(accs, found, build)

    async def describe_taxon_names(self, queries: list[dict[str, Any]]) -> list[LookupRecord]:
        """Taxids -> every name NCBI records for each, from chunked multi-taxon
        ``taxonomy/taxon/{taxons}/name_report`` requests."""
        taxids = [str(q.get(vocab.TAXON_ID, "") or "").strip() for q in queries]

        async def request(chunk: list[str]) -> dict[str, dict[str, Any]]:
            out: dict[str, dict[str, Any]] = {}
            async for body in self._report_pages(
                f"/taxonomy/taxon/{','.join(chunk)}/name_report",
                {"page_size": _PAGE_LIMIT},
                "taxonomy",
            ):
                for r in body.get("reports") or []:
                    taxon = r.get("taxonomy") or {}
                    # Map back by the echoed query: an old taxid answers under its current one.
                    for asked in r.get("query") or [taxon.get("tax_id")]:
                        if str(asked) in chunk:
                            out[str(asked)] = taxon
            return out

        found = await self.lookup(
            sorted({t for t in taxids if t}), request, chunk_size=_TAXON_CHUNK, source="NCBI names"
        )

        def build(q: dict[str, Any], taxon: dict[str, Any]) -> LookupRecord:
            return LookupRecord(
                query=q, found=True, values={vocab.TAXON_NAMES: _taxon_names(taxon)}
            )

        return Batch("", queries).records(taxids, found, build)

    async def list_orthologs(
        self, queries: list[dict[str, Any]], *, taxon_filter: str | None = None
    ) -> list[LookupRecord]:
        """One gene id -> its ortholog gene ids across taxa (excludes the query gene)."""

        async def one(gid: str) -> dict[str, Any] | None:
            orthologs = await self._fetch_orthologs(gid, taxon_filter)
            if not orthologs:
                return None
            return {
                vocab.GENE_ID: [o["gene_id"] for o in orthologs],
                vocab.ORTHOLOG_COUNT: len(orthologs),
                vocab.ORTHOLOG_RECORDS: orthologs,
            }

        return await self._per_query(queries, vocab.GENE_ID, one, source="NCBI orthologs")

    async def _fetch_orthologs(self, gid: str, taxon_filter: str | None) -> list[dict[str, Any]]:
        """Paginate gene/id/{id}/orthologs, excluding the query gene; distinct + ordered."""
        out: dict[int, dict[str, Any]] = {}
        params: dict[str, Any] = {"page_size": 1000}
        if taxon_filter:
            params["taxon_filter"] = taxon_filter
        async for body in self._report_pages(f"/gene/id/{gid}/orthologs", params, "gene"):
            for r in body.get("reports") or []:
                g = r.get("gene") or {}
                oid = _identifier(g.get("gene_id"))
                if oid is None or str(oid) == gid or oid in out:
                    continue  # skip the query gene itself
                out[oid] = {
                    "gene_id": int(oid),
                    "symbol": g.get("symbol"),
                    "organism": g.get("taxname"),
                }
        return [out[k] for k in sorted(out)]

    # --- HTTP shape parsing ------------------------------------------------

    async def _dataset_report(self, taxons: list[str]) -> dict[str, list[dict]]:
        """Batch resolve taxons to nodes, keyed by the query string that matched.

        A name can match several taxa (homonyms such as *Lunularia*, a liverwort and an
        animal genus); every distinct node is kept, in taxid order.
        """
        out: dict[str, list[dict]] = {}
        chunk = taxons  # one request; callers chunk through self.lookup
        if chunk:
            resp = await self.http.post("/taxonomy/dataset_report", json={"taxons": chunk})
            resp.raise_for_status()
            payload = _report_payload(resp, "taxonomy")
            # Datasets v2 now returns "reports"; older responses used "taxonomy_nodes".
            for entry in payload.get("reports") or payload.get("taxonomy_nodes") or []:
                node = entry.get("taxonomy")
                echoed = entry.get("query")
                if (
                    not isinstance(echoed, list)
                    or not echoed
                    or any(str(q) not in chunk for q in echoed)
                ):
                    raise InvalidResponse(
                        "NCBI taxonomy report cannot be correlated to requested input"
                    )
                if node is None:
                    invalid = [
                        identifier
                        for error in entry["errors"]
                        for identifier in error["invalid_identifiers"]
                    ]
                    if any(
                        str(identifier) not in {str(q) for q in echoed} for identifier in invalid
                    ):
                        raise InvalidResponse(
                            "NCBI taxonomy absence contains unrequested identifiers"
                        )
                    continue
                for q in echoed:
                    found = out.setdefault(str(q), [])
                    if all(n.get("tax_id") != node.get("tax_id") for n in found):
                        found.append(node)
        for found in out.values():
            found.sort(key=lambda n: int(n.get("tax_id") or 0))
        return out

    async def _fuzzy_match(self, query: str) -> TaxonMatch:
        resp = await self.http.get(
            # Encoded: a name may contain "/" ("Bifidobacterium sp. MRM_5/18").
            f"/taxonomy/taxon_suggest/{quote(query, safe='')}",
            params={"exact_match": "false"},
        )
        resp.raise_for_status()
        body = _object(resp.json(), "suggestions response")
        # The live suggest endpoint returns {} for zero suggestions (protobuf defaults).
        if body and "sci_name_and_ids" not in body:
            raise InvalidResponse("NCBI suggestions response lacks sci_name_and_ids")
        suggestions = _objects(body.get("sci_name_and_ids", []), "suggestions")
        for suggestion in suggestions:
            _identifier(suggestion.get("tax_id"))
            for field in ("sci_name", "rank"):
                if suggestion.get(field) is not None and not isinstance(suggestion[field], str):
                    raise InvalidResponse(f"NCBI suggestion {field} must be a string")
        if not suggestions:
            return TaxonMatch(query=query, status=TaxonMatchStatus.NO_MATCH)
        candidates = [
            CandidateMatch(
                taxid=int(s["tax_id"]),
                name=s.get("sci_name", ""),
                rank=s.get("rank", "") or "",
                match_type="fuzzy",
                score=_rescore(query, s.get("sci_name")),
            )
            for s in suggestions
            if s.get("tax_id")
        ]
        # Ranking is source-local. Taxon identity, name and rank form a total
        # tie-break; duplicate suggestions must not create false ambiguity.
        candidates.sort(
            key=lambda candidate: (
                -(candidate.score or 0.0),
                candidate.taxid,
                candidate.name,
                candidate.rank,
            )
        )
        distinct_candidates: dict[int, CandidateMatch] = {}
        for candidate in candidates:
            distinct_candidates.setdefault(candidate.taxid, candidate)
        candidates = list(distinct_candidates.values())
        if not candidates:
            return TaxonMatch(query=query, status=TaxonMatchStatus.NO_MATCH)
        if len(candidates) == 1:
            top = candidates[0]
            return TaxonMatch(
                query=query,
                status=TaxonMatchStatus.FUZZY_UNIQUE,
                taxid=top.taxid,
                scientific_name=top.name,
                rank=top.rank,
                match_type="fuzzy",
                score=top.score,
                requires_review=True,
                candidates=candidates,
            )
        return TaxonMatch(
            query=query,
            status=TaxonMatchStatus.AMBIGUOUS,
            match_type="fuzzy",
            requires_review=True,
            candidates=candidates,
        )

    async def _attach_lineage(self, matches: dict[str, TaxonMatch]) -> None:
        """Resolve ancestor taxids (deduped across the batch) to name/rank entries."""
        ancestor_ids: set[int] = set()
        for m in matches.values():
            ancestor_ids.update(m.lineage_taxids)
        if not ancestor_ids:
            return

        async def ancestors(taxids: list[int]) -> dict[int, list[dict]]:
            nodes = await self._dataset_report([str(t) for t in taxids])
            return {int(t): found_nodes for t, found_nodes in nodes.items()}

        # integer ids, so chunks go out in taxid order
        found = await self.lookup(
            sorted(ancestor_ids),
            ancestors,
            chunk_size=_TAXON_CHUNK,
            source="NCBI lineage",
            not_found_is_miss=False,
        )
        failed_ancestors = dict(found.failed)
        by_taxid: dict[int, dict] = {}
        for found_nodes in found.payloads.values():
            node = found_nodes[0]
            tid = node.get("tax_id")
            if tid is not None:
                by_taxid[int(tid)] = node
        for m in matches.values():
            if not m.lineage_taxids or m.taxid is None:
                continue
            failed = next(
                (failed_ancestors[tid] for tid in m.lineage_taxids if tid in failed_ancestors), None
            )
            if failed is not None:
                m.status = TaxonMatchStatus.ERROR
                m.error = failed
                continue
            entries = [
                LineageEntry(
                    taxid=tid,
                    rank=(_node_rank(by_taxid.get(tid, {})) or ""),
                    name=(_node_name(by_taxid.get(tid, {})) or ""),
                )
                for tid in m.lineage_taxids
            ]
            entries.append(
                LineageEntry(taxid=m.taxid, rank=m.rank or "", name=m.scientific_name or "")
            )
            m.lineage = entries

    def _node_match(self, query: str, node: dict[str, Any], *, match_type: str) -> TaxonMatch:
        taxid = int(node["tax_id"]) if node.get("tax_id") is not None else None
        name = _node_name(node)
        lineage_taxids = _node_parents(node)
        parent = lineage_taxids[-1] if lineage_taxids else None
        match = TaxonMatch(
            query=query,
            status=TaxonMatchStatus.RESOLVED,
            taxid=taxid,
            scientific_name=name,
            rank=_node_rank(node),
            parent_taxid=parent,
            match_type=match_type,
            score=None if match_type == "exact" else _rescore(query, name),
        )
        match.lineage_taxids = lineage_taxids
        return match
