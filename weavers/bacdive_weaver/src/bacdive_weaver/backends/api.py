"""The api backend for bacdive_weaver — BacDive (DSMZ) v2 REST API.

Strategy (MVP — type strain as the species representative):
  * ``organism.scientific_name`` is split into genus + species epithet and looked
    up via ``GET /taxon/{genus}/{species}``, which returns a paginated list of
    *strain* BacDive IDs (BacDive is strain-level; there is no species summary).
  * IDs are fetched in batches via ``GET /fetch/{id1;id2;...}`` (semicolon-joined,
    ≤100 per call), after sorting the complete distinct ID listing. The smallest
    ID flagged ``type strain == "yes"`` is the explicit representative policy.
  * That record's phenotype fields are normalized into a ``LookupRecord``.

Cost: there is no "type strains only" filter, so finding the type strain means
scanning records until the flag matches (capped by ``max_strains_scanned``). Batch
fetch keeps that cheap (e.g. E. coli's type strain is ~500 strains in → ~5 calls).
See CONTRIBUTING.md "Expansion notes" for caching and the aggregate / strain-level
modes that lift this MVP's remaining limitations.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport``. JSON paths were validated against real records (fetch/24,
fetch/4409); subfields are a dict for one entry, a list of dicts for many, so every
read collects all observations through ``_as_list``.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import replace
from typing import Any
from urllib.parse import quote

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

from bacdive_weaver.identifiers import collection_id, genome_id, project_identifiers
from bacdive_weaver.vocab import REQUEST_POLICIES

DEFAULT_BASE_URL = "https://api.bacdive.dsmz.de/v2"
_FETCH_BATCH = 100  # /fetch accepts up to 100 semicolon-joined ids per call


def _strain_id(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isdigit():
        raise InvalidResponse("BacDive strain identifier must be a positive integer")
    try:
        result = int(value)
    except ValueError as exc:
        raise InvalidResponse("BacDive strain identifier is too large") from exc
    if result < 1:
        raise InvalidResponse("BacDive strain identifier must be positive")
    return result


def _validated_record(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict) or "Name and taxonomic classification" not in record:
        raise InvalidResponse("BacDive strain must contain taxonomic classification")
    for section in (
        "Name and taxonomic classification",
        "Morphology",
        "Physiology and metabolism",
        "Culture and growth conditions",
    ):
        value = record.get(section)
        if value is not None and (
            not isinstance(value, (dict, list))
            or (isinstance(value, list) and any(not isinstance(row, dict) for row in value))
        ):
            raise InvalidResponse(f"BacDive {section} must be an object or object list")
    for row in _as_list(record["Name and taxonomic classification"]):
        if row.get("type strain") is not None and not isinstance(row["type strain"], str):
            raise InvalidResponse("BacDive type strain flag must be a string or null")
    for section, keys in (
        ("Morphology", ("cell morphology",)),
        ("Physiology and metabolism", ("oxygen tolerance", "spore formation")),
        ("Culture and growth conditions", ("culture temp", "culture pH")),
    ):
        for section_row in _as_list(record.get(section)):
            for key in keys:
                value = section_row.get(key)
                if value is not None and (
                    not isinstance(value, (dict, list))
                    or (isinstance(value, list) and any(not isinstance(row, dict) for row in value))
                ):
                    raise InvalidResponse(f"BacDive {key} must be an object or object list")
    return record


def _as_list(value: Any) -> list[Any]:
    """BacDive subfields are a dict for one entry, a list for many — unify to a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _is_type_strain(record: dict[str, Any]) -> bool:
    flags = {
        str(row.get("type strain", "")).strip().lower()
        for row in _as_list(record.get("Name and taxonomic classification"))
    }
    if "yes" in flags and "no" in flags:
        raise InvalidResponse("Conflicting BacDive type-strain flags require review")
    return "yes" in flags


def _canonical_evidence(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _canonical_evidence(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return sorted(
            (_canonical_evidence(item) for item in value),
            key=lambda item: json.dumps(item, sort_keys=True),
        )
    return value


def _trait_projection(record: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Project only agreeing observations; raw evidence retains units/references."""
    observations: dict[str, set[str]] = {}
    fields = (
        ("Morphology", "cell morphology", "gram stain", "microbe.trait.gram_stain", False),
        ("Morphology", "cell morphology", "cell shape", "microbe.trait.cell_shape", False),
        ("Morphology", "cell morphology", "motility", "microbe.trait.motility", False),
        (
            "Physiology and metabolism",
            "spore formation",
            "spore formation",
            "microbe.trait.spore_formation",
            False,
        ),
        (
            "Physiology and metabolism",
            "spore formation",
            "ability",
            "microbe.trait.spore_formation",
            False,
        ),
        (
            "Physiology and metabolism",
            "oxygen tolerance",
            "oxygen tolerance",
            "microbe.trait.oxygen_tolerance",
            False,
        ),
        (
            "Culture and growth conditions",
            "culture temp",
            "temperature",
            "microbe.trait.optimum_temp",
            True,
        ),
        ("Culture and growth conditions", "culture pH", "pH", "microbe.trait.optimum_ph", True),
    )
    for section, field, key, output, optimum in fields:
        for section_row in _as_list(record.get(section)):
            for observation in _as_list(section_row.get(field)):
                if isinstance(observation, dict) and (
                    not optimum or observation.get("type") == "optimum"
                ):
                    value = observation.get(key)
                    if value is not None:
                        observations.setdefault(output, set()).add(str(value))
    values = {
        key: next(iter(observed)) for key, observed in observations.items() if len(observed) == 1
    }
    conflicts = {
        key: sorted(observed) for key, observed in sorted(observations.items()) if len(observed) > 1
    }
    return values, conflicts


def _extract_traits(record: dict[str, Any]) -> dict[str, Any]:
    return _trait_projection(record)[0]


def _split_name(name: str) -> tuple[str, str | None]:
    """Split a scientific name into (genus, species_epithet | None) for the taxon path."""
    parts = name.strip().split()
    if not parts:
        return "", None
    genus = parts[0]
    species = parts[1] if len(parts) > 1 else None
    return genus, species


_BINOMIAL_ONLY = {"sp.", "spp.", "cf.", "aff."}

# A culture-collection number: a collection's letters and a number ("DSM 1234",
# "ATCC BAA-2647", "NCTC 9343", "NBRC 107345", "JCM 30199").
_COLLECTION = re.compile(r"[A-Z]{2,8}[ :-]?(?:[A-Z]{1,4}-)?\d+[A-Za-z]?")


class _NotApplicable(str):
    """No value, and why: an input BacDive has no record for (#536)."""


def _input_kind(name: str) -> tuple[str, Any]:
    """What a scientific name asks BacDive for (#536): a species, a subspecies, a
    strain by its collection number, or something BacDive does not describe."""
    clean = " ".join(name.replace("[", "").replace("]", "").split())
    tokens = clean.split()
    lowered = clean.casefold()
    if not tokens:
        return "none", None
    if tokens[0].casefold() == "candidatus":
        return "na", _NotApplicable(
            f"{name!r}: Candidatus taxa are uncultured; BacDive describes cultured strains"
        )
    if "incertae sedis" in lowered:
        return "na", _NotApplicable(f"{name!r}: not a taxon (an unplaced group)")
    if len(tokens) == 1:
        return "na", _NotApplicable(
            f"{name!r}: a genus or higher rank; BacDive describes strains, so ask about a species"
        )
    genus, epithet, rest = tokens[0], tokens[1], " ".join(tokens[2:])
    if epithet.casefold() in _BINOMIAL_ONLY:
        if rest and _COLLECTION.fullmatch(rest):
            return "collection", (genus, rest)
        return "na", _NotApplicable(f"{name!r}: no species named ({epithet})")
    if not rest:
        return "species", (genus, epithet)
    if tokens[2].casefold() in ("subsp.", "subsp") and len(tokens) == 4:
        return "subspecies", (genus, epithet, tokens[3])
    if _COLLECTION.fullmatch(rest):
        return "collection", (genus, rest)
    return "na", _NotApplicable(
        f"{name!r}: strain {rest!r}; BacDive finds strains by culture-collection number "
        "(DSM, ATCC, NCTC, …), not by designation"
    )


class BacdiveApiBackend(ApiBackend):
    """BacDive v2 REST backend. Always configured — the v2 API is free, no key."""

    source = "bacdive"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = DEFAULT_BASE_URL

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.AsyncClient | None = None,
        max_strains_scanned: int = 1000,
        max_concurrency: int | None = None,
    ) -> None:
        if max_concurrency is not None and (
            isinstance(max_concurrency, bool)
            or not isinstance(max_concurrency, int)
            or max_concurrency < 1
        ):
            raise ValueError("max_concurrency must be a positive integer")
        super().__init__(base_url=base_url, client=client, max_in_flight=max_concurrency)
        if (
            isinstance(max_strains_scanned, bool)
            or not isinstance(max_strains_scanned, int)
            or max_strains_scanned < 1
        ):
            raise ValueError("max_strains_scanned must be a positive integer")
        self._max_strains_scanned = max_strains_scanned

    def fingerprint(self) -> str:
        """BacDive v2 is a live service; the fingerprint pins the API contract version."""
        return remote_fingerprint(
            "bacdive_weaver-api",
            self._base_url,
            contract=f"bacdive-api-v2:source={self._base_url}:scan={self._max_strains_scanned}",
        )

    @handles("describe_traits")
    async def describe_traits(self, batch: Batch) -> list[LookupRecord]:
        """A species' type strain and its traits. The whole record arrives in one fetch,
        so every trait is computed and the shared mapper filters to what was asked."""

        async def request(names: list[str]) -> dict[str, Any]:
            (name,) = names
            kind, detail = _input_kind(name)
            if kind == "none":
                return {}
            if kind == "na":
                return {name: detail}
            if kind == "collection":
                return {name: await self._strain_by_collection(*detail)}
            if kind == "subspecies":
                strain = await self._find_type_strain(detail[0], detail[1], subspecies=detail[2])
            else:
                strain = await self._find_type_strain(*detail)
            return {} if strain is None else {name: strain}

        def build(query: dict[str, Any], strain: Any) -> LookupRecord:
            if isinstance(strain, _NotApplicable):
                return LookupRecord(query=query, found=False, warnings=(str(strain),))
            return _type_strain_record(query, strain)

        names = batch.keys("organism.scientific_name")
        found = await self.lookup(names, request, chunk_size=1, source="BacDive API")
        return batch.records(names, found, build)

    @handles("list_strains")
    async def list_strains(self, batch: Batch) -> list[LookupRecord]:
        async def request(names: list[str]) -> dict[str, Any]:
            (name,) = names
            genus, species = _split_name(name)
            if not genus:
                return {}
            if len(name.split()) != 2 or species.lower() in _BINOMIAL_ONLY:
                return {
                    name: InvalidResponse(
                        "BacDive strain listing requires an unqualified binomial species name"
                    )
                }
            ids = await self._strain_ids(genus, species)
            return {name: ids} if ids else {}

        names = batch.keys("organism.scientific_name")
        found = await self.lookup(names, request, chunk_size=1, source="BacDive listing")
        return batch.records(
            names,
            found,
            lambda query, ids: LookupRecord(
                query,
                True,
                {
                    "microbe.bacdive.strain_id": ids if isinstance(ids, Listing) else list(ids),
                    "microbe.bacdive.strain_coverage": {
                        "scope": "observed provider binomial listing; type and non-type strains",
                    },
                },
            ),
        )

    @handles("map_to_strain")
    async def map_to_strain(self, batch: Batch) -> list[LookupRecord]:
        """A culture collection number, genome accession or 16S rRNA accession -> the
        BacDive strains listed under it (multiplicity kept)."""

        def key(query: dict[str, Any]) -> Any:
            if query.get("nucleotide.insdc.accession") is not None:
                # BacDive lists 16S accessions without a version (AB681963, not AB681963.1)
                value = str(query["nucleotide.insdc.accession"]).strip().upper().split(".")[0]
                return ("sequence_16s", value) if value else ""
            if query.get("culture.collection.id") is not None:
                value = collection_id(query["culture.collection.id"])
                return ("culturecollectionno", value) if value else ""
            value = genome_id(query.get("genome.accession"))
            return ("sequence_genome", value) if value else ""

        async def request(keys: list[tuple[str, str]]) -> dict[Any, Any]:
            ((endpoint, value),) = keys
            ids = await self._ids_for_path(f"/{endpoint}/{quote(value, safe='')}")
            return {(endpoint, value): ids} if ids else {}

        keys = [key(query) for query in batch.queries]
        found = await self.lookup(keys, request, chunk_size=1, source="BacDive identifier mapping")
        return batch.records(
            keys,
            found,
            lambda query, ids: LookupRecord(
                query,
                True,
                {
                    "microbe.bacdive.strain_id": ids if isinstance(ids, Listing) else list(ids),
                    "microbe.bacdive.strain_coverage": {
                        "input": key(query)[1],
                        "source_endpoint": key(query)[0],
                        "scope": "exact provider identifier listing; multiplicity retained",
                    },
                },
            ),
        )

    @handles("describe_strain")
    async def describe_strain(self, batch: Batch) -> list[LookupRecord]:
        return await self._describe_strains(batch)

    @handles("map_from_strain")
    async def map_from_strain(self, batch: Batch) -> list[LookupRecord]:
        results = await self._describe_strains(batch)
        for index, result in enumerate(results):
            if result.found:
                try:
                    result = replace(
                        result,
                        values=deepcopy(
                            project_identifiers(result.values["microbe.trait.records"]["source"])
                        ),
                    )
                except ValueError as exc:
                    result = replace(result, found=False, values={}, error=str(exc))
            results[index] = result
        return results

    async def _describe_strains(self, batch: Batch) -> list[LookupRecord]:
        """Exact strain ids -> their records, up to 100 per ``/fetch`` request. A strain id
        that is not a positive integer is an error for that query alone."""
        keys: list[Any] = []
        invalid: dict[Any, str] = {}
        for index, query in enumerate(batch.queries):
            try:
                keys.append(_strain_id(query.get("microbe.bacdive.strain_id")))
            except InvalidResponse as exc:
                keys.append(("invalid", index))
                invalid[("invalid", index)] = str(exc)
        valid = [k for k in keys if isinstance(k, int)]

        async def request(chunk: list[int]) -> dict[int, dict[str, Any]]:
            return await self._fetch_records(chunk, allow_missing=True)

        found = await self.lookup(
            valid, request, chunk_size=_FETCH_BATCH, source="BacDive exact fetch"
        )
        found = found | Found(failed=invalid)
        return batch.records(keys, found, _strain_record)

    async def _strain_ids(self, genus: str, species: str) -> list[int]:
        return await self._ids_for_path(f"/taxon/{genus}/{species}")

    async def _ids_for_path(self, path: str) -> list[int]:
        """Every strain id a BacDive listing names, across its pages (``next`` URLs),
        within the scan budget; a missing or repeated page is an incomplete scan."""

        def parse(resp: httpx.Response) -> dict[str, Any]:
            page = resp.json()
            if not isinstance(page, dict) or not isinstance(page.get("results"), list):
                raise InvalidResponse("BacDive taxon response must contain an identifier list")
            if page.get("next") is not None and not isinstance(page["next"], str):
                raise InvalidResponse("BacDive next page must be a URL string or null")
            return page

        identifiers: set[int] = set()
        seen, count = 0, None
        async for page in self.paginate(
            path,
            next_page=lambda page: (page.body["next"], None) if page.body.get("next") else None,
            max_pages=self._max_strains_scanned,
            label="BacDive incomplete strain scan",
            parse=parse,
        ):
            identifiers.update(_strain_id(identifier) for identifier in page["results"])
            seen += len(page["results"])
            if count is None and isinstance(page.get("count"), int):
                count = page["count"]
        if count is not None and seen < count:
            # BacDive said how many there are and fewer arrived (a page cut short or a
            # lost next link): an incomplete list, never a complete one (#530).
            return Listing(sorted(identifiers), total=count, complete=False)
        return sorted(identifiers)

    async def _strain_by_collection(self, genus: str, number: str) -> Any:
        """The strain a culture-collection number names (#536): the smallest id BacDive
        lists under it, if its genus is the one asked; else no value, with the reason."""
        ids = await self._ids_for_path(f"/culturecollectionno/{quote(number, safe='')}")
        if not ids:
            return _NotApplicable(f"BacDive has no strain under the collection number {number!r}")
        records = await self._fetch_records([min(ids)])
        record = records[min(ids)]
        genera = {
            str(row.get("genus") or "").casefold()
            for row in _as_list(record["Name and taxonomic classification"])
        }
        if genus.casefold() not in genera:
            return _NotApplicable(
                f"the collection number {number!r} names a strain of another genus in BacDive"
            )
        return {
            **record,
            "_braidworks_strain_id": min(ids),
            "_braidworks_scope": "culture_collection_strain",
        }

    async def _find_type_strain(
        self, genus: str, species: str | None, *, subspecies: str | None = None
    ) -> dict[str, Any] | None:
        """Sort the complete ID listing before bounded detail scans; smallest type ID wins.
        A subspecies is looked up under its own listing (#536); a record that names
        another species but lists the requested one as an LPSN synonym is accepted, and
        says so (#536)."""
        if subspecies:
            ids = await self._ids_for_path(f"/taxon/{genus}/{species}/{subspecies}")
            expected = f"{genus} {species} subsp. {subspecies}".casefold()
        else:
            ids = await self._strain_ids(genus, species)
            expected = f"{genus} {species}".casefold()
        budgeted = ids[: self._max_strains_scanned]
        # BacDive lists a species' subspecies under it ("Alistipes onderdonkii subsp.
        # vulgaris"). They belong to the species; the nominate subspecies' type strain
        # (subsp. onderdonkii) is the species' type strain (#406).
        subspecies_prefix = f"{expected} subsp. "
        nominate = f"{subspecies_prefix}{str(species).casefold()}"
        nominate_type: dict[str, Any] | None = None
        synonym_type: dict[str, Any] | None = None
        matched_any = False
        # One chunk at a time, in id order: the smallest matching type strain wins, so
        # the scan stops as soon as it is found.
        async for chunk, records in self.scan(
            budgeted, self._fetch_records, chunk_size=_FETCH_BATCH
        ):
            for identifier in chunk:
                record = records[identifier]
                taxonomy_rows = _as_list(record["Name and taxonomic classification"])
                names = {str(row.get("species") or "").strip().casefold() for row in taxonomy_rows}
                if not names or "" in names:
                    raise InvalidResponse("BacDive record lacks matched species identity")
                renamed = _renamed_from(taxonomy_rows, expected)
                if renamed is not None:
                    matched_any = True
                    if _is_type_strain(record) and synonym_type is None:
                        synonym_type = {**record, "_braidworks_strain_id": identifier,
                                        "_braidworks_renamed": renamed}  # fmt: skip
                    continue
                if any(
                    name != expected and not name.startswith(subspecies_prefix) for name in names
                ) or any(
                    row.get("genus") and str(row["genus"]).casefold() != genus.casefold()
                    for row in taxonomy_rows
                ):
                    # BacDive's species listing also carries strains filed under another
                    # name: a split-off species (Pseudomonas paraeruginosa under
                    # P. aeruginosa) or an old one (Ruminococcus gnavus under
                    # Mediterraneibacter gnavus). Never use them; they do not void the
                    # lookup, because only an exactly matching record is selected (#406).
                    continue
                matched_any = True
                if not _is_type_strain(record):
                    continue
                if names == {expected}:
                    return {**record, "_braidworks_strain_id": identifier}
                if names == {nominate} and nominate_type is None:
                    nominate_type = {**record, "_braidworks_strain_id": identifier}
        if nominate_type is not None:
            return nominate_type
        if synonym_type is not None:
            return synonym_type
        if budgeted and not matched_any:
            # Not one listed record is this species: the listing is not about it.
            raise InvalidResponse("BacDive record species conflicts with requested binomial")
        if len(ids) > len(budgeted):
            raise InvalidResponse(
                f"incomplete strain scan: scanned={len(budgeted)}, limit={self._max_strains_scanned}, complete=false; type-strain absence is not established"
            )
        return None

    async def _fetch_records(
        self, strain_ids: list[int], *, allow_missing: bool = False
    ) -> dict[int, dict[str, Any]]:
        """Batch-fetch ``GET /fetch/{id1;id2;...}`` -> {strain_id: record}."""
        if not strain_ids:
            return {}
        joined = ";".join(str(i) for i in strain_ids)
        resp = await self.get_if_found(f"/fetch/{joined}")
        if resp is None:  # a 400/404
            if allow_missing:
                return {}
            # the listing named these strains, so their records must exist
            raise InvalidResponse("BacDive listed strain records are unavailable")
        body = resp.json()
        if not isinstance(body, dict) or not isinstance(body.get("results"), dict):
            raise InvalidResponse("BacDive fetch response must contain records keyed by strain id")
        results = {
            _strain_id(key): _validated_record(value) for key, value in body["results"].items()
        }
        for identifier, record in results.items():
            general = record.get("General")
            if general is not None and not isinstance(general, dict):
                raise InvalidResponse("BacDive General section must be an object")
            if (
                general
                and general.get("BacDive-ID") is not None
                and _strain_id(general["BacDive-ID"]) != identifier
            ):
                raise InvalidResponse("BacDive record ID conflicts with keyed identity")
        if set(results) - set(strain_ids) or (
            not allow_missing and set(results) != set(strain_ids)
        ):
            raise InvalidResponse(
                "BacDive fetch response does not match requested strain identifiers"
            )
        return results


def _renamed_from(taxonomy_rows: list[dict[str, Any]], expected: str) -> str | None:
    """The record's species when it lists ``expected`` as an LPSN synonym, else None."""
    for row in taxonomy_rows:
        lpsn = row.get("LPSN") if isinstance(row, dict) else None
        for entry in _as_list((lpsn or {}).get("synonyms")):
            synonym = entry.get("synonym") if isinstance(entry, dict) else entry
            if str(synonym or "").strip().casefold() == expected:
                species = row.get("species") or (lpsn or {}).get("species")
                return str(species) if species else None
    return None


def _type_strain_record(query: dict[str, Any], type_strain: dict[str, Any]) -> LookupRecord:
    values, conflicts = _trait_projection(type_strain)
    renamed = type_strain.get("_braidworks_renamed")
    scope = type_strain.get("_braidworks_scope", "type_strain_representative")
    values["microbe.trait.records"] = {
        "scope": scope,
        "strain_id": type_strain["_braidworks_strain_id"],
        "matched_taxonomy": _canonical_evidence(type_strain["Name and taxonomic classification"]),
        "conflicts": conflicts,
        "source": {
            key: _canonical_evidence(value)
            for key, value in type_strain.items()
            if not key.startswith("_braidworks_")
        },
        **({"matched_as": renamed} if renamed else {}),
    }
    return LookupRecord(
        query=query,
        found=True,
        values=values,
        warnings=tuple(
            f"Conflicting BacDive observations for {key}; scalar omitted: {observed}"
            for key, observed in conflicts.items()
        )
        + _renamed_note(query, renamed),
    )


def _renamed_note(query: dict[str, Any], renamed: str | None) -> tuple[str, ...]:
    """Say which species answered when BacDive files the requested one under another."""
    if not renamed:
        return ()
    asked = query.get("organism.scientific_name")
    return (f"BacDive files {asked!r} as {renamed!r} (an LPSN synonym); answered for that",)


def _isolation_categories(record: dict[str, Any]) -> list[list[str]]:
    """BacDive's isolation source categories (``#Host`` > ``#Mollusca`` …) as paths."""
    section = record.get("Isolation, sampling and environmental information") or {}
    rows = _as_list(section.get("isolation source categories")) if isinstance(section, dict) else []
    paths = []
    for row in rows:
        if isinstance(row, dict):
            keys = sorted(
                (k for k in row if k.startswith("Cat") and k[3:].isdigit()),
                key=lambda k: int(k[3:]),
            )
            path = [str(row[k]).lstrip("#") for k in keys if row[k]]
            if path:
                paths.append(path)
    return paths


def _yes(value: Any) -> bool | None:
    return {"yes": True, "no": False}.get(str(value).strip().lower()) if value is not None else None


def _antibiotic_resistance(record: dict[str, Any]) -> list[dict[str, Any]]:
    """BacDive's antibiotic resistance tests, one row per substance, sorted by name."""
    section = record.get("Physiology and metabolism") or {}
    rows = _as_list(section.get("antibiotic resistance")) if isinstance(section, dict) else []
    out = [
        {
            "substance": row.get("metabolite"),
            "resistant": _yes(row.get("is resistant")),
            "sensitive": _yes(row.get("is sensitive")),
            "concentration": row.get("resistance conc."),
            "reference": row.get("@ref"),
        }
        for row in rows
        if isinstance(row, dict) and row.get("metabolite")
    ]
    return sorted(out, key=lambda r: (str(r["substance"]).lower(), str(r["reference"])))


def _strain_record(query: dict[str, Any], record: dict[str, Any]) -> LookupRecord:
    identifier = _strain_id(query.get("microbe.bacdive.strain_id"))
    values, conflicts = _trait_projection(record)
    values["microbe.bacdive.isolation_categories"] = _isolation_categories(record)
    values["microbe.bacdive.antibiotic_resistance"] = _antibiotic_resistance(record)
    values["microbe.trait.records"] = {
        "scope": "exact_strain",
        "strain_id": identifier,
        "matched_taxonomy": _canonical_evidence(record["Name and taxonomic classification"]),
        "conflicts": conflicts,
        "source": _canonical_evidence(record),
    }
    taxonomy = _as_list(record["Name and taxonomic classification"])
    flags = {row.get("type strain") for row in taxonomy if row.get("type strain") is not None}
    literature = record.get("Literature")
    sequences = record.get("Sequence information")
    values["microbe.bacdive.strain"] = {
        "strain_id": identifier,
        "taxonomy": deepcopy(taxonomy),
        "type_strain": next(iter(flags)) if len(flags) == 1 else None,
        "culture_collection_references": [
            {
                "source_text": row["culture collection no."],
                "source_reference": row.get("@ref"),
            }
            for row in _as_list(literature)
            if isinstance(row, dict) and row.get("culture collection no.")
        ]
        if literature is not None
        else None,
        "sequence_references": deepcopy(sequences),
        "isolation_references": deepcopy(
            record.get("Isolation, sampling and environmental information")
        ),
        "source": deepcopy(record),
        "scope": "this exact BacDive strain; traits do not apply to every strain of its species",
    }
    return LookupRecord(
        query=query,
        found=True,
        values=values,
        warnings=tuple(
            f"Conflicting BacDive observations for {key}; scalar omitted: {observed}"
            for key, observed in conflicts.items()
        ),
    )
