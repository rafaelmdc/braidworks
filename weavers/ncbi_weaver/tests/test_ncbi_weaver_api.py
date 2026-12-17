"""DatasetsV2Backend against a mocked NCBI Datasets v2 transport."""

from __future__ import annotations

import json
from urllib.parse import unquote

import httpx
from braidworks.core import Strand, StrandSet, WeaveStatus
from ncbi_weaver import build_ncbi_weaver, vocab

# Mirrors the live Datasets v2 schema: "reports" entries, current_scientific_name,
# parents (ancestor taxids), upper-cased rank. The backend lower-cases rank and
# tolerates the legacy shape too (see _node_name / _node_parents / _node_rank).
EXACT = {
    "Homo sapiens": {
        "tax_id": 9606,
        "current_scientific_name": {"name": "Homo sapiens"},
        "rank": "SPECIES",
        "parents": [131567, 9605],
    },
}
ANCESTORS = {
    "131567": {
        "tax_id": 131567,
        "current_scientific_name": {"name": "cellular organisms"},
        "rank": "NO_RANK",
        "parents": [],
    },
    "9605": {
        "tax_id": 9605,
        "current_scientific_name": {"name": "Homo"},
        "rank": "GENUS",
        "parents": [131567],
    },
}
SUGGEST = {
    "Homo sapeins": [{"sci_name": "Homo sapiens", "tax_id": "9606", "rank": "species"}],
    "Bacterium ambiguum": [
        {"sci_name": "Bacterium alpha", "tax_id": "111", "rank": "species"},
        {"sci_name": "Bacterium beta", "tax_id": "222", "rank": "species"},
    ],
}


# A homonym: NCBI answers one name with two reports (a liverwort and an animal genus).
HOMONYMS = {
    # One taxon's scientific name, another's synonym: the scientific name wins.
    "Xanthomonas graminis": [
        {
            "tax_id": 134874,
            "current_scientific_name": {"name": "Xanthomonas graminis pv. graminis"},
        },
        {
            "tax_id": 3390026,
            "current_scientific_name": {"name": "Xanthomonas graminis"},
            "rank": "SPECIES",
        },
    ],
    "Lunularia": [
        {"tax_id": 56930, "current_scientific_name": {"name": "Lunularia"}, "rank": "GENUS"},
        {"tax_id": 2865520, "current_scientific_name": {"name": "Lunularia"}, "rank": "GENUS"},
    ],
}


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if request.method == "POST" and path.endswith("/taxonomy/dataset_report"):
        taxons = json.loads(request.content)["taxons"]
        nodes = []
        for t in taxons:
            for node in HOMONYMS.get(t, []):
                nodes.append({"query": [t], "taxonomy": node})
            node = EXACT.get(t) or ANCESTORS.get(str(t))
            if node is not None:
                nodes.append({"query": [t], "taxonomy": node})
        return httpx.Response(200, json={"reports": nodes})
    if request.method == "GET" and "/taxonomy/taxon_suggest/" in path:
        name = unquote(path.split("/taxonomy/taxon_suggest/", 1)[1])
        return httpx.Response(200, json={"sci_name_and_ids": SUGGEST.get(name, [])})
    return httpx.Response(404, json={})


def _weaver():
    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(_handler)
    )
    return build_ncbi_weaver(api_client=client)


def _sm(result):
    return {s.type_id: s.value for s in result.strands}


async def _resolve(weaver, name, outputs):
    out = await weaver.execute_batch(
        vocab.RESOLVE_NAME,
        [StrandSet.from_strands("e", [Strand(vocab.ORGANISM_NAME, name)])],
        requested_outputs=frozenset(outputs),
        backend="api",
    )
    return out[0]


async def test_api_exact_core_only():
    r = await _resolve(_weaver(), "Homo sapiens", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.OK
    sm = _sm(r)
    assert sm[vocab.TAXON_ID] == 9606
    assert sm[vocab.PARENT_ID] == 9605
    assert vocab.LINEAGE not in sm
    assert r.computed_groups == frozenset({"core"})


async def test_api_logs_network_use_at_info(caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="ncbi_weaver.api"):
        await _resolve(_weaver(), "Homo sapiens", {vocab.TAXON_ID})
    messages = [rec.getMessage() for rec in caplog.records if rec.name == "ncbi_weaver.api"]
    assert any("NCBI Datasets v2 over the network" in m for m in messages)


async def test_api_lineage_resolves_ancestor_names():
    r = await _resolve(_weaver(), "Homo sapiens", {vocab.TAXON_ID, vocab.LINEAGE})
    assert r.status is WeaveStatus.OK
    lineage = _sm(r)[vocab.LINEAGE]
    assert [e["taxid"] for e in lineage] == [131567, 9605, 9606]
    assert lineage[0]["name"] == "cellular organisms"
    assert lineage[-1]["name"] == "Homo sapiens"
    assert r.computed_groups == frozenset({"core", "lineage"})


async def test_api_fuzzy_unique_requires_review():
    r = await _resolve(_weaver(), "Homo sapeins", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.OK
    assert r.requires_review is True
    sm = _sm(r)
    assert sm[vocab.TAXON_ID] == 9606
    assert sm[vocab.TAXON_ID] is not None
    # re-scored confidence is below an exact match
    assert r.strands[0].confidence < 1.0


async def test_api_ambiguous_has_candidates():
    r = await _resolve(_weaver(), "Bacterium ambiguum", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.AMBIGUOUS
    assert len(r.candidates) == 2
    assert r.requires_review is True


async def test_api_flags_a_name_ncbi_gives_to_several_taxa():
    # NCBI returns both Lunularia genera; picking either is a silent wrong answer (#403).
    r = await _resolve(_weaver(), "Lunularia", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.AMBIGUOUS
    assert len(r.candidates) == 2
    assert r.requires_review is True


async def test_api_prefers_the_taxon_whose_scientific_name_is_the_query():
    r = await _resolve(_weaver(), "Xanthomonas graminis", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.OK and _sm(r)[vocab.TAXON_ID] == 3390026


async def test_api_normalizes_underscores_and_spaces_like_the_local_backend():
    for name in ("Homo_sapiens", "Homo   sapiens"):
        r = await _resolve(_weaver(), name, {vocab.TAXON_ID})
        assert r.status is WeaveStatus.OK and _sm(r)[vocab.TAXON_ID] == 9606, name


async def test_a_flagged_match_lists_what_accepting_it_means():
    # A single fuzzy suggestion is flagged for review; the review item shows candidates,
    # so the suggestion must be one or the reviewer cannot see it (#403).
    r = await _resolve(_weaver(), "Homo sapeins", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.OK and r.requires_review is True
    assert [c.strands[0].value for c in r.candidates] == [9606]


async def test_api_offers_the_species_of_a_strain_label_for_review():
    r = await _resolve(_weaver(), "Homo sapiens strain BW9600", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.OK and r.requires_review is True
    assert [c.strands[0].value for c in r.candidates] == [9606]


async def test_api_asks_for_names_with_underscores_as_given_first():
    # "Serratia sp. INBio_4362E" is an NCBI name; turning "_" into " " first lost it (#407).
    EXACT["Serratia sp. INBio_4362E"] = {
        "tax_id": 1565882,
        "current_scientific_name": {"name": "Serratia sp. INBio_4362E"},
        "rank": "SPECIES",
        "parents": [],
    }
    try:
        r = await _resolve(_weaver(), "Serratia sp. INBio_4362E", {vocab.TAXON_ID})
        assert r.status is WeaveStatus.OK and _sm(r)[vocab.TAXON_ID] == 1565882
    finally:
        del EXACT["Serratia sp. INBio_4362E"]


async def test_api_fuzzy_lookup_encodes_a_slash_in_the_name():
    paths = []

    def handler(request):
        paths.append(request.url.raw_path.decode())
        return _handler(request)

    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(handler)
    )
    w = build_ncbi_weaver(api_client=client)
    await _resolve(w, "Bifidobacterium sp. MRM_5/18", {vocab.TAXON_ID})
    suggest = [p for p in paths if "taxon_suggest" in p]
    assert suggest and "MRM_5%2F18" in suggest[0]


async def test_api_no_match():
    r = await _resolve(_weaver(), "Totally unknown organism", {vocab.TAXON_ID})
    assert r.status is WeaveStatus.NO_MATCH


async def test_api_batch_preserves_order():
    w = _weaver()
    sets = [
        StrandSet.from_strands(f"e{i}", [Strand(vocab.ORGANISM_NAME, n)])
        for i, n in enumerate(["Homo sapiens", "Homo sapeins", "Totally unknown organism"])
    ]
    out = await w.execute_batch(
        vocab.RESOLVE_NAME, sets, requested_outputs=frozenset({vocab.TAXON_ID}), backend="api"
    )
    assert [r.status for r in out] == [WeaveStatus.OK, WeaveStatus.OK, WeaveStatus.NO_MATCH]


async def test_api_name_batches_stay_under_ncbis_request_time_limit():
    # NCBI answers 1000 names in one dataset_report POST with HTTP 500 (#402).
    from ncbi_weaver.backends import datasets_v2

    sizes = []

    def handler(request):
        if request.method == "POST":
            sizes.append(len(json.loads(request.content)["taxons"]))
        return _handler(request)

    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(handler)
    )
    w = build_ncbi_weaver(api_client=client, allow_fuzzy=False)
    names = ["Homo sapiens"] + [f"Organism {i}" for i in range(599)]
    sets = [
        StrandSet.from_strands(f"e{i}", [Strand(vocab.ORGANISM_NAME, n)])
        for i, n in enumerate(names)
    ]
    out = await w.execute_batch(
        vocab.RESOLVE_NAME, sets, requested_outputs=frozenset({vocab.TAXON_ID}), backend="api"
    )
    assert out[0].status is WeaveStatus.OK
    assert sum(sizes) == 600 and max(sizes) <= datasets_v2._TAXON_CHUNK


async def test_a_failed_name_request_only_fails_its_own_names():
    # One 502 among 400 requests errored 1000 rows when chunks were nested (#402).
    from ncbi_weaver.backends import datasets_v2

    calls = []

    def handler(request):
        if request.method == "POST":
            calls.append(1)
            # the second chunk (names 0250-0499) fails on every attempt, retries included
            if b'"Organism 0250"' in request.content:
                return httpx.Response(502, json={})
        return _handler(request)

    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(handler)
    )
    w = build_ncbi_weaver(api_client=client, allow_fuzzy=False)
    sets = [
        StrandSet.from_strands(f"e{i}", [Strand(vocab.ORGANISM_NAME, f"Organism {i:04d}")])
        for i in range(1000)
    ]
    out = await w.execute_batch(
        vocab.RESOLVE_NAME, sets, requested_outputs=frozenset({vocab.TAXON_ID}), backend="api"
    )
    failed = sum(r.status is WeaveStatus.ERROR for r in out)
    assert failed == datasets_v2._TAXON_CHUNK


def test_api_paces_requests_at_ncbis_published_limit():
    # 5 requests/s drew 429s from NCBI's fuzzy suggest endpoint without a key (#403).
    from ncbi_weaver.backends.datasets_v2 import DatasetsV2Backend

    assert DatasetsV2Backend().request_rate == 3.0
    assert DatasetsV2Backend(api_key="secret").request_rate == 10.0


def test_api_fingerprint():
    from ncbi_weaver.backends.datasets_v2 import DatasetsV2Backend

    # Source identity now includes effective endpoint and fuzzy policy; the old
    # global literal permitted different sources to collide.
    baseline = _weaver().backend_fingerprint("api")
    endpoint = "https://api.test/datasets/v2"
    assert baseline == _weaver().backend_fingerprint("api")
    assert baseline == DatasetsV2Backend(base_url=endpoint).fingerprint()
    assert baseline != DatasetsV2Backend(base_url="https://other.test").fingerprint()
    assert baseline != DatasetsV2Backend(base_url=endpoint, allow_fuzzy=False).fingerprint()
    assert baseline != DatasetsV2Backend(base_url=endpoint, max_report_pages=2).fingerprint()
    assert baseline == DatasetsV2Backend(base_url=endpoint, api_key="secret").fingerprint()
    assert "secret" not in baseline


async def test_fuzzy_taxon_ties_and_duplicate_suggestions_are_deterministic():
    from ncbi_weaver.backends.datasets_v2 import DatasetsV2Backend

    suggestions = [
        {"tax_id": taxid, "sci_name": "Same name", "rank": "species"} for taxid in [20, 10]
    ]
    results = []
    for rows in (suggestions, list(reversed(suggestions)), suggestions + [suggestions[0]]):
        async with httpx.AsyncClient(
            base_url="https://api.test",
            transport=httpx.MockTransport(
                lambda request, rows=rows: httpx.Response(200, json={"sci_name_and_ids": rows})
            ),
        ) as client:
            result = await DatasetsV2Backend(client=client)._fuzzy_match("Same name")
        assert result.requires_review
        results.append([candidate.taxid for candidate in result.candidates])
    assert results == [[10, 20]] * 3
