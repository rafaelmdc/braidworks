"""describe_metabolism (#479): what a microbe consumes and produces — its carbon sources
and fermentation products, from VMH (getFermentationHandler), crawled at setup into a
small dataset of its own. Shapes as seen live on 2026-12-27."""

import json

from agora_weaver.backends.metabolism import AgoraMetabolismBackend
from agora_weaver.local_data import METABOLISM
from agora_weaver.metabolism import crawl, db_is_valid, write_db
from braidworks.core.localdata import stamp

FP = "Faecalibacterium_prausnitzii_A2_165"


def _row(sourcetype, metabolite, name, microbe=FP):
    return {"id": 1675, "sourcetype": sourcetype, "microbe": microbe,
            "organism": microbe.replace("_", " "), "metabolite": metabolite,
            "metaboliteName": name}  # fmt: skip


ROWS = {
    "Fermentation": [_row("Fermentation", "but", "Butyrate"), _row("Fermentation", "ac", "Acetate"),
                     _row("Fermentation", "for", "Formate")],
    "Carbon sources": [_row("Carbon sources", "glc_D", "D-glucose"),
                       _row("Carbon sources", "fru", "D-fructose", microbe="Other_microbe")],
}  # fmt: skip


def test_crawl_reads_every_page_of_both_source_types():
    asked = []

    def get(params):
        asked.append(dict(params))
        rows = ROWS[params["sourcetype"]]
        size = params["page_size"]
        start = (params["page"] - 1) * size
        return {"count": len(rows), "page": params["page"], "page_size": size,
                "results": rows[start:start + size]}  # fmt: skip

    rows = crawl(get, page_size=2)
    assert len(rows) == 5
    assert [(a["sourcetype"], a["page"]) for a in asked] == [
        ("Fermentation", 1),
        ("Fermentation", 2),
        ("Carbon sources", 1),
    ]


async def test_a_microbes_carbon_sources_and_fermentation_products(tmp_path):
    path = tmp_path / "metabolism.sqlite"
    write_db(path, [r for rows in ROWS.values() for r in rows])
    stamp(path, METABOLISM, release="test")
    assert db_is_valid(path)
    known, other_release, unknown = await AgoraMetabolismBackend(path).fetch(
        "describe_metabolism",
        [{"microbe.agora.reconstruction_id": f"AGORA2-v2.01:{FP}"},
         {"microbe.agora.reconstruction_id": f"AGORA1-v1.03:{FP}"},
         {"microbe.agora.reconstruction_id": "AGORA2-v2.01:Nobody"}],
        requested_outputs=frozenset(), groups_to_compute=frozenset(),
    )  # fmt: skip
    assert known.values["microbe.agora.fermentation_products"] == [
        {"metabolite": "ac", "name": "Acetate"},
        {"metabolite": "but", "name": "Butyrate"},
        {"metabolite": "for", "name": "Formate"},
    ]
    assert known.values["microbe.agora.carbon_sources"] == [
        {"metabolite": "glc_D", "name": "D-glucose"}
    ]
    assert other_release.error and "AGORA2-v2.01" in other_release.error
    assert unknown.found is False and unknown.error is None
    json.dumps(known.values)


def test_a_crawl_that_gets_fewer_rows_than_vmh_counts_fails():
    import pytest
    from braidworks.core import InvalidResponse

    def get(params):  # VMH caps the page below what was asked: 2 of 3 rows, then nothing
        rows = ROWS["Fermentation"] if params["sourcetype"] == "Fermentation" else []
        return {"count": len(rows), "results": rows[:2] if params["page"] == 1 else []}

    with pytest.raises(InvalidResponse, match="2 of 3"):
        crawl(get, page_size=1000)
