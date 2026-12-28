"""ncbi gene capabilities (resolve_gene / describe_gene / list_orthologs) — offline.

httpx.MockTransport. Exercises symbol+taxon -> gene id, the summary/products groups
(products fetched only when asked), and orthologs (set-output fan, excludes the query
gene, taxon_filter).
"""

from __future__ import annotations

import httpx
from braidworks.core import Strand, StrandSet, WeaveStatus
from ncbi_weaver import build_ncbi_weaver, vocab

GENES = {
    ("TP53", "9606"): {
        "gene_id": 7157,
        "symbol": "TP53",
        "description": "tumor protein p53",
        "type": "PROTEIN_CODING",
        "taxname": "Homo sapiens",
        "chromosomes": ["17"],
        "transcript_count": 26,
        "protein_count": 18,
    },
    ("Trp53", "10090"): {
        "gene_id": 22059,
        "symbol": "Trp53",
        "description": "transformation related protein 53",
        "type": "PROTEIN_CODING",
        "taxname": "Mus musculus",
    },
    ("Tp53", "10116"): {
        "gene_id": 24842,
        "symbol": "Tp53",
        "description": "tumor protein p53",
        "type": "PROTEIN_CODING",
        "taxname": "Rattus norvegicus",
    },
}
ORTHOLOGS = {
    "7157": [
        {"gene_id": 7157, "symbol": "TP53", "taxname": "Homo sapiens"},  # the query gene itself
        {"gene_id": 22059, "symbol": "Trp53", "taxname": "Mus musculus"},
        {"gene_id": 24842, "symbol": "Tp53", "taxname": "Rattus norvegicus"},
    ],
}
PRODUCTS = {
    "7157": [
        {
            "product": {
                "transcripts": [
                    {
                        "accession_version": "NM_000546.6",
                        "name": "variant 1",
                        "protein": {
                            "accession_version": "NP_000537.3",
                            "name": "cellular tumor antigen p53",
                        },
                    },
                ]
            }
        }
    ],
}


def _handler(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if "/gene/symbol/" in path and "/taxon/" in path and path.endswith("/dataset_report"):
            rest = path.split("/gene/symbol/", 1)[1]
            symbols = rest.split("/")[0].split(",")
            taxon = rest.split("/taxon/")[1].split("/")[0]
            reports = [
                {"gene": g, "query": [sym]} for sym in symbols if (g := GENES.get((sym, taxon)))
            ]
            return httpx.Response(200, json={"reports": reports})
        if "/gene/id/" in path and path.endswith("/dataset_report"):
            ids = path.split("/gene/id/", 1)[1].split("/")[0].split(",")
            reports = [
                {"gene": g}
                for gid in ids
                if (g := next((v for (s, t), v in GENES.items() if str(v["gene_id"]) == gid), None))
            ]
            return httpx.Response(200, json={"reports": reports})
        if "/gene/id/" in path and path.endswith("/orthologs"):
            gid = path.split("/gene/id/", 1)[1].split("/")[0]
            rows = ORTHOLOGS.get(gid, [])
            tf = request.url.params.get("taxon_filter")
            if tf == "10090":  # mouse only, for the filter test
                rows = [r for r in rows if r["taxname"] == "Mus musculus"]
            return httpx.Response(200, json={"reports": [{"gene": g} for g in rows]})
        if "/gene/id/" in path and path.endswith("/product_report"):
            gid = path.split("/gene/id/", 1)[1].split("/")[0]
            return httpx.Response(200, json={"reports": PRODUCTS.get(gid, [])})
        return httpx.Response(404, json={})

    return handler


def _weaver(calls):
    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(_handler(calls))
    )
    return build_ncbi_weaver(api_client=client)


async def _run(cap, type_id, value, outputs, *, params=None, calls=None):
    calls = calls if calls is not None else []
    out = await _weaver(calls).execute_batch(
        cap,
        [StrandSet.from_strands("e", [Strand(type_id, value)])],
        requested_outputs=frozenset(outputs),
        backend="api",
        params=params,
    )
    return out[0], calls


async def test_resolve_gene_symbol_to_id_default_human():
    r, _ = await _run(vocab.RESOLVE_GENE, vocab.PROTEIN_QUERY, "TP53", vocab.RESOLVE_GENE_OUTPUTS)
    assert r.status is WeaveStatus.OK
    sm = {s.type_id: s.value for s in r.strands}
    assert sm[vocab.GENE_ID] == 7157 and isinstance(sm[vocab.GENE_ID], int)
    assert sm[vocab.GENE_SYMBOL] == "TP53" and sm[vocab.GENE_ORGANISM] == "Homo sapiens"


async def test_resolve_gene_batches_many_into_one_request():
    """N symbols (same taxon) -> a single multi-symbol dataset_report request."""
    calls: list[str] = []
    sets = [StrandSet.from_strands(s, [Strand(vocab.PROTEIN_QUERY, s)]) for s in ("TP53", "NOPE")]
    out = await _weaver(calls).execute_batch(
        vocab.RESOLVE_GENE,
        sets,
        requested_outputs=frozenset(vocab.RESOLVE_GENE_OUTPUTS),
        backend="api",
        params={"taxon": "9606"},
    )
    assert out[0].status is WeaveStatus.OK and out[1].status is WeaveStatus.NO_MATCH
    assert {s.type_id: s.value for s in out[0].strands}[vocab.GENE_ID] == 7157
    reports = [p for p in calls if p.endswith("/dataset_report")]
    assert len(reports) == 1  # one bulk request for both symbols


async def test_resolve_gene_unknown_is_a_miss():
    r, _ = await _run(vocab.RESOLVE_GENE, vocab.PROTEIN_QUERY, "NOPE", vocab.RESOLVE_GENE_OUTPUTS)
    assert r.status is WeaveStatus.NO_MATCH


async def test_describe_gene_summary_skips_products_call():
    r, calls = await _run(vocab.DESCRIBE_GENE, vocab.GENE_ID, "7157", vocab.GENE_SUMMARY_GROUP)
    sm = {s.type_id: s.value for s in r.strands}
    assert sm[vocab.GENE_TYPE] == "PROTEIN_CODING"
    assert sm[vocab.GENE_DETAIL]["protein_count"] == 18
    assert vocab.GENE_PRODUCTS not in sm
    assert not any(p.endswith("/product_report") for p in calls)


async def test_describe_gene_products_group_fetches_products():
    r, calls = await _run(
        vocab.DESCRIBE_GENE, vocab.GENE_ID, "7157", frozenset({vocab.GENE_PRODUCTS})
    )
    sm = {s.type_id: s.value for s in r.strands}
    assert sm[vocab.GENE_PRODUCTS][0]["protein"] == "NP_000537.3"
    assert any(p.endswith("/product_report") for p in calls)


async def test_describe_gene_batches_many_into_one_request():
    """N gene ids -> a single multi-id dataset_report request, not one per gene."""
    calls: list[str] = []
    sets = [
        StrandSet.from_strands(str(g), [Strand(vocab.GENE_ID, g)]) for g in (7157, 22059, 24842)
    ]
    out = await _weaver(calls).execute_batch(
        vocab.DESCRIBE_GENE,
        sets,
        requested_outputs=frozenset(vocab.GENE_SUMMARY_GROUP),
        backend="api",
    )
    assert [r.status for r in out] == [WeaveStatus.OK] * 3
    names = [{s.type_id: s.value for s in r.strands}[vocab.GENE_NAME] for r in out]
    assert names[1] == "transformation related protein 53"  # mouse summary resolved
    reports = [p for p in calls if p.endswith("/dataset_report")]
    assert len(reports) == 1  # one bulk request for all three genes


async def test_list_orthologs_excludes_query_gene():
    r, _ = await _run(vocab.LIST_ORTHOLOGS, vocab.GENE_ID, "7157", vocab.ORTHOLOG_OUTPUTS)
    sm = {s.type_id: s.value for s in r.strands}
    assert 7157 not in sm[vocab.GENE_ID]  # query gene excluded
    assert set(sm[vocab.GENE_ID]) == {22059, 24842}
    assert sm[vocab.ORTHOLOG_COUNT] == 2


async def test_list_orthologs_taxon_filter():
    r, _ = await _run(
        vocab.LIST_ORTHOLOGS,
        vocab.GENE_ID,
        "7157",
        vocab.ORTHOLOG_OUTPUTS,
        params={"taxon_filter": "10090"},
    )
    sm = {s.type_id: s.value for s in r.strands}
    assert sm[vocab.GENE_ID] == [22059]  # mouse only


async def test_orthologs_fan_out_each_drillable():
    from braidworks.core import Braider, BraidRegistry, ExpandPolicy, LocalExecutor

    calls: list[str] = []
    reg = BraidRegistry()
    reg.register(_weaver(calls))
    # gene id -> orthologs (fan on gene.ncbi.id) -> describe_gene each
    braid = Braider(reg).plan(
        available_types=frozenset({vocab.GENE_ID}),
        target_types=frozenset({vocab.ORTHOLOG_COUNT}),
    )
    sets = [StrandSet.from_strands("tp53", [Strand(vocab.GENE_ID, 7157)])]
    result = await LocalExecutor(reg).execute(braid, sets, expand_policy=ExpandPolicy.all())
    assert len(result.resolved) == 2
    assert {ss.get(vocab.GENE_ID).value for ss in result.resolved} == {22059, 24842}
    assert all(ss.parent_id == "tp53" for ss in result.resolved)


async def test_multiple_echoed_gene_ids_require_review_independently_of_order():
    from braidworks.core import MatchStatus
    from ncbi_weaver.backends.datasets_v2 import DatasetsV2Backend

    genes = [{"gene_id": gid, "symbol": "OTHER"} for gid in [20, 10]]
    queries = [{vocab.PROTEIN_QUERY: "alias"}] * 2
    seen = []
    for rows in (genes, list(reversed(genes)), genes + [genes[0]]):
        async with httpx.AsyncClient(
            base_url="https://api.test",
            transport=httpx.MockTransport(
                lambda request, rows=rows: httpx.Response(
                    200, json={"reports": [{"gene": gene, "query": ["alias"]} for gene in rows]}
                )
            ),
        ) as client:
            records = await DatasetsV2Backend(client=client).resolve_gene(queries, taxon="9606")
        assert [record.query for record in records] == queries
        assert all(r.status is MatchStatus.AMBIGUOUS and r.requires_review for r in records)
        seen.append([c.values[vocab.GENE_ID] for c in records[0].candidates])
    assert seen == [[10, 20]] * 3  # deterministic, deduplicated, whatever NCBI's order


# --- symbols a spreadsheet mangled, and aliases (#438) -------------------------------

MANGLED = {
    # NCBI's real answers (2026-12-10): SEPT2 is an alias of two septins.
    ("SEPT2", "9606"): [
        {"gene_id": 4735, "symbol": "SEPTIN2", "taxname": "Homo sapiens"},
        {"gene_id": 23157, "symbol": "SEPTIN6", "taxname": "Homo sapiens"},
    ],
    ("MARCH1", "9606"): [{"gene_id": 55016, "symbol": "MARCHF1", "taxname": "Homo sapiens"}],
    ("DEC1", "9606"): [
        {"gene_id": 8553, "symbol": "BHLHE40", "taxname": "Homo sapiens"},
        {"gene_id": 50514, "symbol": "DELEC1", "taxname": "Homo sapiens"},
    ],
    ("TP53", "9606"): [
        {"gene_id": 7157, "symbol": "TP53", "taxname": "Homo sapiens"},
        {"gene_id": 999, "symbol": "TP53ALIASOF", "taxname": "Homo sapiens"},
    ],
}


def _mangled_weaver(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        rest = request.url.path.split("/gene/symbol/", 1)[1]
        symbols = rest.split("/")[0].split(",")
        reports = [
            {"gene": g, "query": [sym]} for sym in symbols for g in MANGLED.get((sym, "9606"), [])
        ]
        return httpx.Response(200, json={"reports": reports})

    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(handler)
    )
    return build_ncbi_weaver(api_client=client)


async def _resolve_all(values):
    calls: list[str] = []
    sets = [StrandSet.from_strands(v, [Strand(vocab.PROTEIN_QUERY, v)]) for v in values]
    out = await _mangled_weaver(calls).execute_batch(
        vocab.RESOLVE_GENE,
        sets,
        requested_outputs=frozenset(vocab.RESOLVE_GENE_OUTPUTS),
        backend="api",
    )
    return out, calls


def _candidate_ids(result):
    return [{s.type_id: s.value for s in c.strands}[vocab.GENE_ID] for c in result.candidates]


async def test_date_from_a_spreadsheet_offers_the_genes_for_review():
    (sept2, march1, sep02), calls = await _resolve_all(["2-Sep", "1-Mar", "Sep-02"])
    assert sept2.status is WeaveStatus.AMBIGUOUS and sept2.requires_review
    assert _candidate_ids(sept2) == [4735, 23157]
    assert march1.status is WeaveStatus.AMBIGUOUS and march1.requires_review
    assert _candidate_ids(march1) == [55016]  # one gene, offered for review
    assert _candidate_ids(sep02) == [4735, 23157]
    assert len([p for p in calls if p.endswith("/dataset_report")]) == 1  # one request


async def test_alias_or_previous_symbol_goes_to_review_not_resolved():
    (march1,), _ = await _resolve_all(["MARCH1"])
    assert march1.status is WeaveStatus.AMBIGUOUS and march1.requires_review
    (candidate,) = march1.candidates  # offered, not accepted
    assert {s.type_id: s.value for s in candidate.strands}[vocab.GENE_SYMBOL] == "MARCHF1"


async def test_official_symbol_wins_over_genes_that_list_it_as_an_alias():
    (tp53,), _ = await _resolve_all(["TP53"])
    assert tp53.status is WeaveStatus.OK and not tp53.requires_review
    assert {s.type_id: s.value for s in tp53.strands}[vocab.GENE_ID] == 7157


def test_date_symbol_candidates():
    from ncbi_weaver.gene_symbols import date_symbol_candidates as dates

    assert dates("2-Sep") == ["SEPT2", "SEP2"]
    assert dates("15-Sep") == ["SEPT15", "SEP15"]  # SEP15: selenoprotein, now SELENOF
    assert dates("02-Sep-2006") == ["SEPT2", "SEP2"]
    assert dates("Sep-2") == ["SEPT2", "SEP2"]
    assert dates("1-Mar") == ["MARCH1"]
    assert dates("1-Dec") == ["DEC1"]
    assert dates("4-Oct") == ["OCT4"]
    assert dates("2006-09-02") == ["SEPT2", "SEP2"]
    assert dates("9/2/2006") == ["SEPT2", "SEP2"]  # month/day
    assert dates("2/9/2006") == ["SEPT2", "SEP2"]  # day/month
    for not_a_date in ("TP53", "SEPT2", "2-Jan", "32-Sep", "BRCA1", "1-1"):
        assert dates(not_a_date) == [], not_a_date


async def test_a_report_echoing_something_else_is_skipped_not_fatal():
    """NCBI sometimes echoes the taxon ('9606') as a report's query (seen 2026-12-10 for
    PTP4A3 and VPS4A). That report cannot be attributed and is skipped; the rest of the
    chunk still resolves. A response where no report correlates is an error."""
    from braidworks.core import MatchStatus
    from ncbi_weaver.backends.datasets_v2 import DatasetsV2Backend

    good = {"gene": {"gene_id": 7157, "symbol": "TP53"}, "query": ["TP53"]}
    odd = {"gene": {"gene_id": 11156, "symbol": "PTP4A3"}, "query": ["9606"]}
    queries = [{vocab.PROTEIN_QUERY: "TP53"}, {vocab.PROTEIN_QUERY: "PRL3"}]
    for reports, expected in (
        ([good, odd], [MatchStatus.RESOLVED, MatchStatus.NO_MATCH]),
        ([odd], [MatchStatus.ERROR, MatchStatus.ERROR]),
    ):
        async with httpx.AsyncClient(
            base_url="https://api.test",
            transport=httpx.MockTransport(
                lambda request, reports=reports: httpx.Response(200, json={"reports": reports})
            ),
        ) as client:
            records = await DatasetsV2Backend(client=client).resolve_gene(queries, taxon="9606")
        assert [r.status for r in records] == expected


async def test_reads_every_page_of_gene_reports():
    """NCBI pages dataset_report (20 per page by default); a later page's genes count."""
    from braidworks.core import MatchStatus
    from ncbi_weaver.backends.datasets_v2 import DatasetsV2Backend

    pages = {
        None: {"reports": [{"gene": {"gene_id": 7157, "symbol": "TP53"}, "query": ["TP53"]}],
               "next_page_token": "p2"},
        "p2": {"reports": [{"gene": {"gene_id": 672, "symbol": "BRCA1"}, "query": ["BRCA1"]}]},
    }  # fmt: skip
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json=pages[request.url.params.get("page_token")])

    async with httpx.AsyncClient(
        base_url="https://api.test", transport=httpx.MockTransport(handler)
    ) as client:
        records = await DatasetsV2Backend(client=client).resolve_gene(
            [{vocab.PROTEIN_QUERY: "TP53"}, {vocab.PROTEIN_QUERY: "BRCA1"}], taxon="9606"
        )
    assert [r.status for r in records] == [MatchStatus.RESOLVED, MatchStatus.RESOLVED]
    assert records[1].values[vocab.GENE_ID] == 672
    assert seen[0]["page_size"] == "1000" and seen[1]["page_token"] == "p2"


async def test_a_symbol_with_lookalike_letters_is_a_miss_and_does_not_fail_its_batch():
    """#530: NCBI answers a whole batch with 500 when one symbol has a Greek or Cyrillic
    look-alike letter (NUBΡL), failing the good symbols beside it."""
    calls: list[str] = []
    sets = [StrandSet.from_strands(str(i), [Strand(vocab.PROTEIN_QUERY, s)])
            for i, s in enumerate(["TP53", "NUB\u03a1L"])]  # fmt: skip
    out = await _weaver(calls).execute_batch(
        vocab.RESOLVE_GENE, sets, requested_outputs=vocab.RESOLVE_GENE_OUTPUTS, backend="api"
    )
    assert out[0].status is WeaveStatus.OK
    assert out[1].status is WeaveStatus.NO_MATCH
    assert all("%CE" not in p and "\u03a1" not in p for p in calls)
    assert any("not an NCBI gene symbol" in w for w in out[1].warnings)  # says why
