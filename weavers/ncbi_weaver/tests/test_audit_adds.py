"""NCBI adds from the capability audit (#464): gene position, CheckM genome quality,
a gene from a RefSeq protein, and every name a taxon has had. Offline: httpx.MockTransport,
shapes copied from live answers on 2026-12-26."""

from __future__ import annotations

import httpx
from braidworks.core import Strand, StrandSet, WeaveStatus
from ncbi_weaver import build_ncbi_weaver, vocab

TP53 = {
    "gene_id": "7157",
    "symbol": "TP53",
    "description": "tumor protein p53",
    "type": "PROTEIN_CODING",
    "taxname": "Homo sapiens",
    "annotations": [
        {
            "assembly_accession": "GCF_000001405.40",
            "assembly_name": "GRCh38.p14",
            "annotation_name": "GCF_000001405.40-RS_2026_11",
            "genomic_locations": [
                {
                    "genomic_accession_version": "NC_000017.11",
                    "sequence_name": "17",
                    "genomic_range": {"begin": "7668421", "end": "7687490", "orientation": "minus"},
                }
            ],
        },
        {"assembly_accession": "GCF_009914755.1", "assembly_name": "T2T-CHM13v2.0",
         "genomic_locations": [{"genomic_accession_version": "NC_060941.1", "sequence_name": "17",
                                "genomic_range": {"begin": "7565097", "end": "7590856",
                                                  "orientation": "minus"}}]},
    ],
}  # fmt: skip
ECOLI = {
    "accession": "GCF_000005845.2",
    "assembly_info": {"assembly_name": "ASM584v2", "assembly_level": "Complete Genome"},
    "organism": {"organism_name": "Escherichia coli str. K-12 substr. MG1655", "tax_id": 511145},
    "checkm_info": {
        "checkm_marker_set": "Escherichia coli",
        "checkm_version": "v1.2.4",
        "completeness": 99.48,
        "contamination": 0.15,
        "completeness_percentile": 88.9478,
    },
}
NAMES = {
    "853": {
        "tax_id": "853",
        "rank": "SPECIES",
        "current_scientific_name": {
            "name": "Faecalibacterium prausnitzii",
            "authority": "(Hauduroy et al. 1937) Duncan et al. 2002",
            "homotypic_synonyms": [
                {"name": "Fusobacterium prausnitzii", "authority": "Moore and Holdeman 1970"},
            ],
            "heterotypic_synonyms": [{"name": "Faecalibacterium moorei"}],
            "informal_names": [
                "butyrate-producing bacterium A2-165"
            ],  # strings, as NCBI sends them
        },
    },
    "9606": {
        "tax_id": "9606",
        "rank": "SPECIES",
        "current_scientific_name": {"name": "Homo sapiens", "authority": "Linnaeus, 1758"},
        "curator_common_name": "human",
        "group_name": "primates",
    },
}
OLD = {"1000001": "853"}  # a merged taxid and the one it now answers under
BY_ACCESSION = {"NP_000537.3": TP53, "NM_000546.6": TP53}


def _handler(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if path.startswith("/datasets/v2/gene/id/") and path.endswith("/dataset_report"):
            ids = path.split("/gene/id/")[1].split("/")[0].split(",")
            return httpx.Response(
                200, json={"reports": [{"gene": TP53} for i in ids if i == "7157"]}
            )
        if path.startswith("/datasets/v2/gene/accession/"):
            accs = path.split("/gene/accession/")[1].split("/")[0].split(",")
            genes: dict[str, list[str]] = {}
            for acc in accs:
                if acc in BY_ACCESSION:
                    genes.setdefault(BY_ACCESSION[acc]["gene_id"], []).append(acc)
            reports = [{"gene": TP53, "query": q} for q in genes.values()]
            return httpx.Response(200, json={"reports": reports, "total_count": len(reports)})
        if path.startswith("/datasets/v2/genome/accession/"):
            return httpx.Response(200, json={"reports": [ECOLI]})
        if path.startswith("/datasets/v2/taxonomy/taxon/") and path.endswith("/name_report"):
            ids = path.split("/taxonomy/taxon/")[1].split("/")[0].split(",")
            # An old taxid answers under its current one, echoing what was asked.
            reports = [{"taxonomy": NAMES[OLD.get(i, i)], "query": [i]}
                       for i in ids if OLD.get(i, i) in NAMES]  # fmt: skip
            return httpx.Response(200, json={"reports": reports})
        return httpx.Response(404, json={})

    return handler


def _weaver(calls):
    client = httpx.AsyncClient(
        base_url="https://api.test/datasets/v2", transport=httpx.MockTransport(_handler(calls))
    )
    return build_ncbi_weaver(api_client=client)


async def _run(cap, type_id, values, outputs, calls=None):
    calls = calls if calls is not None else []
    sets = [StrandSet.from_strands(str(i), [Strand(type_id, v)]) for i, v in enumerate(values)]
    out = await _weaver(calls).execute_batch(
        cap, sets, requested_outputs=frozenset(outputs), backend="api"
    )
    return out, calls


def _values(result):
    return {s.type_id: s.value for s in result.strands}


async def test_describe_gene_gives_every_annotated_position():
    (r,), _ = await _run(vocab.DESCRIBE_GENE, vocab.GENE_ID, ["7157"], {vocab.GENE_LOCATIONS})
    rows = _values(r)[vocab.GENE_LOCATIONS]
    assert rows[0] == {
        "assembly": "GCF_000001405.40",
        "assembly_name": "GRCh38.p14",
        "sequence_accession": "NC_000017.11",
        "chromosome": "17",
        "start": 7668421,
        "end": 7687490,
        "orientation": "minus",
    }
    assert [row["assembly_name"] for row in rows] == ["GRCh38.p14", "T2T-CHM13v2.0"]


async def test_describe_genome_gives_checkm_quality():
    (r,), _ = await _run(
        vocab.DESCRIBE_GENOME, vocab.GENOME_ACCESSION, ["GCF_000005845.2"],
        {vocab.CHECKM_COMPLETENESS, vocab.CHECKM_CONTAMINATION, vocab.ASSEMBLY_DETAIL},
    )  # fmt: skip
    v = _values(r)
    assert (v[vocab.CHECKM_COMPLETENESS], v[vocab.CHECKM_CONTAMINATION]) == (99.48, 0.15)
    assert v[vocab.ASSEMBLY_DETAIL]["checkm"]["version"] == "v1.2.4"


async def test_map_to_gene_from_refseq_proteins_in_one_request():
    out, calls = await _run(
        vocab.MAP_TO_GENE, vocab.REFSEQ_PROTEIN_ID, ["NP_000537.3", "NP_999999.1", "NM_000546.6"],
        vocab.MAP_TO_GENE_OUTPUTS,
    )  # fmt: skip
    assert [r.status for r in out] == [WeaveStatus.OK, WeaveStatus.NO_MATCH, WeaveStatus.OK]
    assert _values(out[0])[vocab.GENE_ID] == 7157
    assert _values(out[0])[vocab.GENE_SYMBOL] == "TP53"
    assert len([p for p in calls if "/gene/accession/" in p]) == 1


async def test_describe_taxon_names_lists_every_name_form_in_one_request():
    out, calls = await _run(
        vocab.DESCRIBE_TAXON_NAMES, vocab.TAXON_ID, [853, 9606, 1], {vocab.TAXON_NAMES}
    )
    assert [r.status for r in out] == [WeaveStatus.OK, WeaveStatus.OK, WeaveStatus.NO_MATCH]
    names = _values(out[0])[vocab.TAXON_NAMES]
    assert [(n["name"], n["kind"]) for n in names] == [
        ("Faecalibacterium prausnitzii", "scientific name"),
        ("Fusobacterium prausnitzii", "homotypic synonym"),
        ("Faecalibacterium moorei", "heterotypic synonym"),
        ("butyrate-producing bacterium A2-165", "informal name"),
    ]
    assert names[1]["authority"] == "Moore and Holdeman 1970"
    human = [(n["name"], n["kind"]) for n in _values(out[1])[vocab.TAXON_NAMES]]
    assert human == [("Homo sapiens", "scientific name"), ("human", "common name"),
                     ("primates", "group name")]  # fmt: skip
    assert len([p for p in calls if p.endswith("/name_report")]) == 1


async def test_taxon_names_map_back_by_the_echoed_query():
    (record,), _ = await _run(
        vocab.DESCRIBE_TAXON_NAMES, vocab.TAXON_ID, ["1000001"], {vocab.TAXON_NAMES}
    )
    assert record.status is WeaveStatus.OK
    assert _values(record)[vocab.TAXON_NAMES][0]["name"] == "Faecalibacterium prausnitzii"
