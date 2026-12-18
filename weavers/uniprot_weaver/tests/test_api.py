"""Unit tests for the UniProt api backend — the novel search + mapping logic.

Driven by ``httpx.MockTransport`` so they are offline and deterministic. They
exercise: field extraction, taxid coercion to int (the bridge key), FUNCTION
evidence-stripping, the reviewed→unreviewed fallback, sparse unreviewed entries,
misses, blank queries, and per-entity error handling.
"""

from __future__ import annotations

import json

import httpx
from uniprot_weaver.backends.api import UniprotApiBackend, _pick

CAP = "resolve_protein"
ALL_OUTPUTS = frozenset(
    {
        "protein.uniprot.accession",
        "protein.name",
        "protein.gene",
        "protein.organism",
        "protein.reviewed",
        "ncbi.taxon.id",
        "protein.function",
        "protein.length",
    }
)

_TP53 = {
    "entryType": "UniProtKB reviewed (Swiss-Prot)",
    "primaryAccession": "P04637",
    "organism": {"scientificName": "Homo sapiens", "taxonId": 9606},
    "proteinDescription": {
        "recommendedName": {"fullName": {"value": "Cellular tumor antigen p53"}}
    },
    "genes": [{"geneName": {"value": "TP53"}}],
    "comments": [
        {
            "commentType": "FUNCTION",
            "texts": [{"value": "Acts as a tumor suppressor (PubMed:11025664) in many tumors."}],
        }
    ],
    "sequence": {"length": 393},
}


def _backend(*, reviewed=None, unreviewed=None, status=200, calls=None):
    """A backend whose search returns ``reviewed`` for reviewed:true queries, else ``unreviewed``."""

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        if status != 200:
            return httpx.Response(status, content=b"{}")
        if not request.url.path.endswith("/uniprotkb/search"):
            return httpx.Response(404, content=b"{}")
        is_reviewed = "reviewed:true" in request.url.params.get("query", "")
        hit = reviewed if is_reviewed else unreviewed
        return httpx.Response(200, content=json.dumps({"results": [hit] if hit else []}))

    client = httpx.AsyncClient(base_url="https://u", transport=httpx.MockTransport(handler))
    return UniprotApiBackend(client=client)


async def _one(backend, term):
    records = await backend.fetch(
        CAP, [{"protein.query": term}], requested_outputs=ALL_OUTPUTS, groups_to_compute=frozenset()
    )
    assert len(records) == 1
    return records[0]


async def test_extracts_all_fields():
    record = await _one(_backend(reviewed=_TP53), "TP53")
    v = record.values
    assert record.found is True
    assert v["protein.uniprot.accession"] == "P04637"
    assert v["protein.gene"] == "TP53"
    assert v["protein.name"] == "Cellular tumor antigen p53"
    assert v["protein.organism"] == "Homo sapiens"
    assert v["protein.reviewed"] == "reviewed"
    assert v["protein.length"] == 393


async def test_taxid_is_the_bridge_key_as_int():
    v = (await _one(_backend(reviewed=_TP53), "TP53")).values
    assert v["ncbi.taxon.id"] == 9606 and isinstance(v["ncbi.taxon.id"], int)


async def test_function_evidence_is_stripped():
    fn = (await _one(_backend(reviewed=_TP53), "TP53")).values["protein.function"]
    assert "PubMed" not in fn and fn == "Acts as a tumor suppressor in many tumors."


async def test_falls_back_to_unreviewed_when_no_reviewed_hit():
    unreviewed = {
        "entryType": "UniProtKB unreviewed (TrEMBL)",
        "primaryAccession": "A0A0X1",
        "organism": {"scientificName": "Escherichia coli", "taxonId": 562},
    }
    record = await _one(_backend(reviewed=None, unreviewed=unreviewed), "someprotein")
    assert record.found is True
    assert record.values["protein.reviewed"] == "unreviewed"
    assert record.values["protein.uniprot.accession"] == "A0A0X1"


async def test_sparse_unreviewed_entry_does_not_crash():
    # TrEMBL entries often lack recommendedName / genes / function / sequence.
    sparse = {
        "entryType": "UniProtKB unreviewed (TrEMBL)",
        "primaryAccession": "X1",
        "organism": {"scientificName": "Bacillus subtilis", "taxonId": 1423},
    }
    v = (await _one(_backend(reviewed=None, unreviewed=sparse), "x")).values
    assert v["protein.uniprot.accession"] == "X1"
    assert "protein.gene" not in v and "protein.function" not in v


async def test_unreviewed_entry_is_named_by_its_submission_name():
    # Shape observed on rest.uniprot.org (A0ACI8Q3K4): no recommendedName, only
    # submissionNames. 25 of 200 unreviewed entries sampled on 2026-12-10 look like this.
    entry = {
        "entryType": "UniProtKB unreviewed (TrEMBL)",
        "primaryAccession": "A0ACI8Q3K4",
        "organism": {"scientificName": "Homo sapiens", "taxonId": 9606},
        "proteinDescription": {
            "submissionNames": [{"fullName": {"value": "Acyl-CoA dehydrogenase very long chain"}}]
        },
    }
    v = (await _one(_backend(reviewed=None, unreviewed=entry), "x")).values
    assert v["protein.name"] == "Acyl-CoA dehydrogenase very long chain"


async def test_an_alternative_name_never_stands_in_for_the_entry_name():
    # Found by the silent-failure benchmark (#433): with recommendedName missing, an
    # alias ("Antigen NY-CO-13") came back as TP53's protein.name with no warning.
    entry = {
        **_TP53,
        "proteinDescription": {"alternativeNames": [{"fullName": {"value": "Antigen NY-CO-13"}}]},
    }
    v = (await _one(_backend(reviewed=entry), "TP53")).values
    assert "protein.name" not in v


async def test_no_results_is_a_miss():
    record = await _one(_backend(reviewed=None, unreviewed=None), "nonsense")
    assert record.found is False and record.error is None


async def test_blank_query_makes_no_call():
    calls: list[str] = []
    record = await _one(_backend(calls=calls), "   ")
    assert record.found is False and record.error is None and calls == []


async def test_http_error_becomes_per_entity_error():
    record = await _one(_backend(status=500), "TP53")
    assert record.found is False and record.error is not None and "UniProt" in record.error


def test_pick_is_deterministic_best_score_then_accession():
    # Same candidate set, any input order -> same pick: max annotation score, then
    # accession ascending. (Determinism is the contract; relevance ranking is not stable.)
    page = [
        {"primaryAccession": "P99999", "annotationScore": 5.0},
        {"primaryAccession": "O09185", "annotationScore": 5.0},
        {"primaryAccession": "P04637", "annotationScore": 5.0},
        {"primaryAccession": "A0HIGH", "annotationScore": 3.0},
    ]
    assert _pick(page)["primaryAccession"] == "O09185"  # score-5 tie -> lowest accession
    assert _pick(list(reversed(page)))["primaryAccession"] == "O09185"  # order-independent
    assert _pick([{"primaryAccession": "Z9", "annotationScore": 2.0}])["primaryAccession"] == "Z9"


def test_fingerprint_is_stable_and_real():
    fp = UniprotApiBackend().fingerprint()
    assert fp and fp.lower() not in ("", "unknown") and "TODO" not in fp


# --- ID mapping (map_to_accession / map_from_accession) ----------------------

from urllib.parse import parse_qs

ACC = "protein.uniprot.accession"
COUNT = "protein.uniprot.mapping.count"
RECORDS = "protein.uniprot.mapping.records"


def _idmap_backend(maps, *, run_calls=None, run_status=200):
    """A backend serving the ID-mapping flow from ``maps`` = {(from,to): {src: [target]}}."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/idmapping/run"):
            form = parse_qs(request.content.decode())
            if run_calls is not None:
                run_calls.append((form.get("from", [""])[0], form.get("to", [""])[0]))
            if run_status != 200:
                return httpx.Response(run_status, content=b"{}")
            frm, to = form.get("from", [""])[0], form.get("to", [""])[0]
            return httpx.Response(200, content=json.dumps({"jobId": f"{frm}|{to}"}))
        if "/idmapping/status/" in path:
            return httpx.Response(200, content=json.dumps({"jobStatus": "FINISHED"}))
        if "/idmapping/results/" in path:
            frm, to = path.rsplit("/", 1)[-1].split("|")
            rows = [{"from": s, "to": t} for s, ts in maps.get((frm, to), {}).items() for t in ts]
            return httpx.Response(200, content=json.dumps({"results": rows}))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(base_url="https://u", transport=httpx.MockTransport(handler))
    return UniprotApiBackend(client=client)


async def test_map_to_accession_reviewed_first_and_picks_from_db():
    backend = _idmap_backend(
        {
            ("GeneID", "UniProtKB-Swiss-Prot"): {"7157": ["P04637"]},
            ("GeneID", "UniProtKB"): {"7157": ["A0A087WT22", "P04637"]},
        }
    )
    rec = (
        await backend.fetch(
            "map_to_accession",
            [{"gene.ncbi.id": "7157"}],
            requested_outputs=frozenset({ACC}),
            groups_to_compute=frozenset(),
        )
    )[0]
    assert rec.found and rec.values[ACC] == ["P04637", "A0A087WT22"]
    assert rec.values[RECORDS][0] == {"id": "P04637", "reviewed": True}


async def test_map_to_accession_groups_inputs_by_source_db():
    run_calls: list = []
    backend = _idmap_backend(
        {
            ("GeneID", "UniProtKB-Swiss-Prot"): {"7157": ["P04637"]},
            ("GeneID", "UniProtKB"): {"7157": ["P04637"]},
            ("Ensembl", "UniProtKB-Swiss-Prot"): {"ENSG1": ["P04637"]},
            ("Ensembl", "UniProtKB"): {"ENSG1": ["P04637"]},
        },
        run_calls=run_calls,
    )
    recs = await backend.fetch(
        "map_to_accession",
        [{"gene.ncbi.id": "7157"}, {"gene.ensembl.id": "ENSG1"}],
        requested_outputs=frozenset({ACC}),
        groups_to_compute=frozenset(),
    )
    assert [r.values[ACC] for r in recs] == [["P04637"], ["P04637"]]
    # two source dbs × reviewed+full = 4 jobs; the from db is chosen per input type.
    assert set(run_calls) == {
        ("GeneID", "UniProtKB-Swiss-Prot"),
        ("GeneID", "UniProtKB"),
        ("Ensembl", "UniProtKB-Swiss-Prot"),
        ("Ensembl", "UniProtKB"),
    }


async def test_map_from_accession_picks_to_db_from_requested_output():
    run_calls: list = []
    backend = _idmap_backend(
        {("UniProtKB_AC-ID", "KEGG"): {"P04637": ["hsa:7157"]}}, run_calls=run_calls
    )
    rec = (
        await backend.fetch(
            "map_from_accession",
            [{ACC: "P04637"}],
            requested_outputs=frozenset({"pathway.kegg.id"}),
            groups_to_compute=frozenset(),
        )
    )[0]
    assert rec.values["pathway.kegg.id"] == ["hsa:7157"]
    assert run_calls == [("UniProtKB_AC-ID", "KEGG")]  # single job, only the requested target


async def test_map_from_accession_summary_only_reports_observed_zero():
    backend = _idmap_backend({})
    rec = (
        await backend.fetch(
            "map_from_accession",
            [{ACC: "P04637"}],
            requested_outputs=frozenset({COUNT}),  # full supported-target summary
            groups_to_compute=frozenset(),
        )
    )[0]
    assert rec.found and rec.values[COUNT] == 0 and rec.values[RECORDS] == []


async def test_map_to_accession_miss_and_blank():
    backend = _idmap_backend({})
    recs = await backend.fetch(
        "map_to_accession",
        [{"gene.ncbi.id": "999"}, {"gene.ncbi.id": "  "}],
        requested_outputs=frozenset({ACC}),
        groups_to_compute=frozenset(),
    )
    assert recs[0].found is False and recs[1].found is False


async def test_map_job_failure_is_per_query_error():
    backend = _idmap_backend({}, run_status=500)
    recs = await backend.fetch(
        "map_to_accession",
        [{"gene.ncbi.id": "7157"}],
        requested_outputs=frozenset({ACC}),
        groups_to_compute=frozenset(),
    )
    assert recs[0].error is not None and "ID-mapping" in recs[0].error


async def test_lookup_batch_is_bounded_concurrent_and_keeps_query_order():
    import asyncio

    accessions = [f"P{i:05d}" for i in range(6)]
    active = peak = calls = 0

    async def handler(request):
        nonlocal active, peak, calls
        accession = next(a for a in accessions if a in request.url.params["query"])
        assert "organism_id:9606" in request.url.params["query"]
        active += 1
        peak = max(peak, active)
        calls += 1
        try:
            await asyncio.sleep(0.02 if accession == accessions[0] else 0.001)
            if accession == accessions[3]:
                return httpx.Response(503, json={})
            return httpx.Response(200, json={"results": [{**_TP53, "primaryAccession": accession}]})
        finally:
            active -= 1

    backend = UniprotApiBackend(
        client=httpx.AsyncClient(
            base_url="https://fixture",
            transport=httpx.MockTransport(handler),
        ),
        max_concurrency=2,
    )
    queries = [{"protein.query": accession} for accession in accessions]
    records = await backend.fetch(
        CAP,
        queries,
        requested_outputs=ALL_OUTPUTS,
        groups_to_compute=frozenset(),
        params={"organism": "9606"},
    )
    # the failing lookup is retried (3 more attempts, #550) before its row errors
    assert peak == 2 and active == 0 and calls == len(queries) + 3
    assert [record.query for record in records] == queries
    for accession, record in zip(accessions, records):
        if accession == accessions[3]:
            assert record.error and not record.found
        else:
            assert record.found and record.values["protein.uniprot.accession"] == accession


async def test_explicit_unreviewed_accession_never_falls_through_to_reviewed_gene():
    calls = []
    exact = {
        **_TP53,
        "primaryAccession": "A0A087WT22",
        "entryType": "UniProtKB unreviewed (TrEMBL)",
    }
    record = await _one(_backend(reviewed=_TP53, unreviewed=exact, calls=calls), "a0a087wt22")
    assert record.values[ACC] == "A0A087WT22"
    assert len(calls) == 1
    assert "gene_exact" not in calls[0]


async def test_explicit_accession_rejects_wrong_identity_and_species():
    backend = _backend(unreviewed=_TP53)
    assert not (await _one(backend, "Q99999")).found
    records = await backend.fetch(
        CAP,
        [{"protein.query": "P04637"}],
        requested_outputs=ALL_OUTPUTS,
        groups_to_compute=frozenset(),
        params={"organism": "10090"},
    )
    assert not records[0].found
    assert (await _one(backend, "P04637")).values[ACC] == "P04637"


async def test_mapping_sets_are_distinct_sorted_with_reviewed_first():
    for targets in (
        ["Q99999", "A0A087WT22", "Q99999", "P04637"],
        ["P04637", "Q99999", "A0A087WT22", "Q99999"],
    ):
        backend = _idmap_backend(
            {
                ("GeneID", "UniProtKB-Swiss-Prot"): {"7157": ["Q99999", "P04637", "P04637"]},
                ("GeneID", "UniProtKB"): {"7157": targets},
            }
        )
        record = (
            await backend.fetch(
                "map_to_accession",
                [{"gene.ncbi.id": "7157"}],
                requested_outputs=frozenset({ACC}),
                groups_to_compute=frozenset(),
            )
        )[0]
        assert record.values[ACC] == ["P04637", "Q99999", "A0A087WT22"]
        assert record.values[COUNT] == 3
        assert [r["reviewed"] for r in record.values[RECORDS]] == [True, True, False]


async def test_idmapping_deduplicates_across_result_pages():
    def handler(request):
        if request.url.path.endswith("/run"):
            return httpx.Response(200, json={"jobId": "job"})
        if "/status/" in request.url.path:
            return httpx.Response(200, json={"jobStatus": "FINISHED"})
        targets = (
            ["Q99999", "P04637"] if request.url.path.endswith("/job") else ["P04637", "A0A087WT22"]
        )
        headers = (
            {"Link": '<https://u/page2>; rel="next"'} if request.url.path.endswith("/job") else {}
        )
        return httpx.Response(
            200,
            headers=headers,
            json={"results": [{"from": "7157", "to": target} for target in targets]},
        )

    async with httpx.AsyncClient(
        base_url="https://u", transport=httpx.MockTransport(handler)
    ) as client:
        result = await UniprotApiBackend(client=client)._idmap("GeneID", "UniProtKB", ["7157"])
    assert result == {"7157": ["A0A087WT22", "P04637", "Q99999"]}


async def test_string_ids_use_exact_bulk_mapping_without_name_search():
    calls = []
    backend = _idmap_backend(
        {
            ("STRING", "UniProtKB-Swiss-Prot"): {
                "9606.PROTEIN_A": ["P04637"],
                "10090.PROTEIN_A": ["P02340"],
            },
            ("STRING", "UniProtKB"): {"9606.PROTEIN_A": ["P04637"], "10090.PROTEIN_A": ["P02340"]},
        },
        run_calls=calls,
    )
    records = await backend.fetch(
        "map_to_accession",
        [{"string.id": identity} for identity in ["9606.PROTEIN_A", "10090.PROTEIN_A"]],
        requested_outputs=frozenset({ACC}),
        groups_to_compute=frozenset(),
    )
    assert [record.values[ACC] for record in records] == [["P04637"], ["P02340"]]
    # the reviewed and full jobs run together; only which jobs ran is fixed
    assert sorted(calls) == sorted([("STRING", "UniProtKB-Swiss-Prot"), ("STRING", "UniProtKB")])
