"""NCBI gene and protein sequences (#464), offline. NCBI answers its download endpoints
with a zip; these build one in the shape seen live on 2026-12-26."""

from __future__ import annotations

import io
import zipfile

import httpx
from braidworks.core import Strand, StrandSet, WeaveStatus
from ncbi_weaver import build_ncbi_weaver, vocab

GENE_FNA = """>NC_000017.11:c7687490-7668421 TP53 [organism=Homo sapiens] [GeneID=7157] [chromosome=17]
CTCAAAAGTC
TAGAGCCACC
>NC_000913.3:c1318415-1317222 trpB [organism=Escherichia coli str. K-12 substr. MG1655] [GeneID=945768] [chromosome=]
ATGACAACAT
"""
GENE_FAA = """>NP_000537.3 TP53 [organism=Homo sapiens] [GeneID=7157] [isoform=a]
MEEPQSDPSV
EPPLSQETF
>NP_001119584.1 TP53 [organism=Homo sapiens] [GeneID=7157] [isoform=b]
MEEPQSDPSA
"""
PROTEIN_FAA = """>NP_000537.3 cellular tumor antigen p53 isoform a [Homo sapiens]
MEEPQSDPSV
EPPLSQETF
>WP_000001407.1 glutamyl-tRNA reductase, partial [Salmonella enterica]
MTLLALGINH
"""
SUMMARY = {"gene_id": "7157", "symbol": "TP53", "taxname": "Homo sapiens"}


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("README.md", "NCBI Datasets")
        for name, text in files.items():
            z.writestr(f"ncbi_dataset/data/{name}", text)
    return buf.getvalue()


def _handler(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append((path, request.url.params.get_list("include_annotation_type")))
        if path.endswith("/dataset_report") and "/gene/id/" in path:
            ids = path.split("/gene/id/")[1].split("/")[0].split(",")
            reports = [{"gene": {**SUMMARY, "gene_id": i}} for i in ids if i in ("7157", "945768")]
            return httpx.Response(200, json={"reports": reports})
        if "/gene/id/" in path and path.endswith("/download"):
            return httpx.Response(
                200, content=_zip({"gene.fna": GENE_FNA, "protein.faa": GENE_FAA})
            )
        if "/protein/accession/" in path and path.endswith("/download"):
            return httpx.Response(200, content=_zip({"protein.faa": PROTEIN_FAA}))
        return httpx.Response(404, json={})

    return handler


async def _run(cap, type_id, values, outputs):
    calls: list = []
    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(_handler(calls))
    )
    sets = [StrandSet.from_strands(str(i), [Strand(type_id, v)]) for i, v in enumerate(values)]
    out = await build_ncbi_weaver(api_client=client).execute_batch(
        cap, sets, requested_outputs=frozenset(outputs), backend="api"
    )
    return out, calls


def _values(result):
    return {s.type_id: s.value for s in result.strands}


async def test_gene_sequences_for_many_genes_in_one_download():
    out, calls = await _run(
        vocab.DESCRIBE_GENE, vocab.GENE_ID, ["7157", "945768"], vocab.GENE_SEQUENCES_GROUP
    )
    assert [r.status for r in out] == [WeaveStatus.OK, WeaveStatus.OK]
    tp53 = _values(out[0])
    assert tp53[vocab.GENE_SEQUENCES] == [
        {"location": "NC_000017.11:c7687490-7668421", "sequence": "CTCAAAAGTCTAGAGCCACC"}
    ]
    assert tp53[vocab.GENE_PROTEIN_SEQUENCES] == [
        {"accession": "NP_000537.3", "isoform": "a", "sequence": "MEEPQSDPSVEPPLSQETF"},
        {"accession": "NP_001119584.1", "isoform": "b", "sequence": "MEEPQSDPSA"},
    ]
    assert _values(out[1])[vocab.GENE_SEQUENCES][0]["sequence"] == "ATGACAACAT"
    assert _values(out[1])[vocab.GENE_PROTEIN_SEQUENCES] == []
    downloads = [c for c in calls if c[0].endswith("/download")]
    assert len(downloads) == 1
    assert sorted(downloads[0][1]) == ["FASTA_GENE", "FASTA_PROTEIN"]


async def test_gene_summary_alone_downloads_nothing():
    _, calls = await _run(vocab.DESCRIBE_GENE, vocab.GENE_ID, ["7157"], vocab.GENE_SUMMARY_GROUP)
    assert not any(c[0].endswith("/download") for c in calls)


async def test_protein_sequences_by_refseq_accession_in_one_download():
    out, calls = await _run(
        vocab.DESCRIBE_PROTEIN, vocab.REFSEQ_PROTEIN_ID,
        ["NP_000537.3", "NP_999999999.1", "WP_000001407.1"], vocab.PROTEIN_OUTPUTS,
    )  # fmt: skip
    assert [r.status for r in out] == [WeaveStatus.OK, WeaveStatus.NO_MATCH, WeaveStatus.OK]
    p53 = _values(out[0])
    assert p53[vocab.PROTEIN_SEQUENCE] == "MEEPQSDPSVEPPLSQETF"
    assert p53[vocab.PROTEIN_NAME] == "cellular tumor antigen p53 isoform a"
    assert p53[vocab.PROTEIN_ORGANISM] == "Homo sapiens"
    assert _values(out[2])[vocab.PROTEIN_NAME] == "glutamyl-tRNA reductase, partial"
    assert len([c for c in calls if c[0].endswith("/download")]) == 1


async def test_protein_accession_matches_without_version_or_case():
    out, _ = await _run(
        vocab.DESCRIBE_PROTEIN, vocab.REFSEQ_PROTEIN_ID, ["NP_000537", "np_000537.3"],
        vocab.PROTEIN_OUTPUTS,
    )  # fmt: skip
    assert [r.status for r in out] == [WeaveStatus.OK, WeaveStatus.OK]
    assert all(_values(r)[vocab.PROTEIN_SEQUENCE] == "MEEPQSDPSVEPPLSQETF" for r in out)
