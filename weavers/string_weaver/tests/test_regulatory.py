"""network_type="regulatory" (#470): STRING's directed regulatory network. Its edges
name a source and a target (the query may be either), a sign, and a combined score.
Shape as seen live on 2026-12-27."""

from __future__ import annotations

import json

import httpx
from string_weaver.backends.api import StringApiBackend

TP53 = "9606.ENSP00000269305"
MDM2 = "9606.ENSP00000258149"
CDKN1A = "9606.ENSP00000244741"
ROWS = [
    {"source_string_id": TP53, "target_string_id": MDM2, "source_preferred_name": "TP53",
     "target_preferred_name": "MDM2", "ncbiTaxonId": "9606", "experimental_score": 0.85,
     "database_score": 0.8, "textmining_score": 0.885, "sign": "pos", "combined_score": 0.996},
    {"source_string_id": MDM2, "target_string_id": TP53, "source_preferred_name": "MDM2",
     "target_preferred_name": "TP53", "ncbiTaxonId": "9606", "experimental_score": 0.85,
     "database_score": 0.8, "textmining_score": 0.927, "sign": "neg", "combined_score": 0.997},
    {"source_string_id": TP53, "target_string_id": CDKN1A, "source_preferred_name": "TP53",
     "target_preferred_name": "CDKN1A", "ncbiTaxonId": "9606", "sign": "pos",
     "combined_score": 0.999},
]  # fmt: skip


def _backend(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/get_string_ids"):
            return httpx.Response(
                200, content=json.dumps([{"queryItem": "P04637", "stringId": TP53}])
            )
        if request.url.path.endswith("/interaction_partners"):
            return httpx.Response(200, content=json.dumps(ROWS))
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(base_url="https://s/api", transport=httpx.MockTransport(handler))
    return StringApiBackend(client=client)


async def _fetch():
    calls: list = []
    (record,) = await _backend(calls).fetch(
        "list_interactions",
        [{"protein.uniprot.accession": "P04637"}],
        requested_outputs=frozenset({"string.id", "protein.interaction.records"}),
        groups_to_compute=frozenset(),
        params={"network_type": "regulatory"},
    )
    return record, calls


async def test_regulatory_edges_carry_direction_and_sign():
    record, calls = await _fetch()
    assert record.error is None and record.found
    assert calls[1][1]["network_type"] == "regulatory"
    edges = [(r["partner"], r["direction"], r["sign"], r["score"])
             for r in record.values["protein.interaction.records"]]  # fmt: skip
    assert edges == [
        ("CDKN1A", "regulates", "positive", 0.999),
        ("MDM2", "regulated by", "negative", 0.997),
        ("MDM2", "regulates", "positive", 0.996),
    ]


async def test_a_partner_on_both_sides_is_one_fan_member():
    record, _ = await _fetch()
    assert list(record.values["string.id"]) == [CDKN1A, MDM2]


async def test_regulatory_channels_are_kept():
    record, _ = await _fetch()
    mdm2 = [r for r in record.values["protein.interaction.records"] if r["partner"] == "MDM2"]
    assert mdm2[0]["channels"] == {"experimental": 0.85, "database": 0.8, "textmining": 0.927}


async def test_partners_and_count_name_each_partner_once():
    record, _ = await _fetch()
    assert record.values["protein.interaction.partners"] == ["CDKN1A", "MDM2"]
    assert record.values["protein.interaction.count"] == 2


async def test_a_self_loop_is_not_a_partner():
    loop = {"source_string_id": TP53, "target_string_id": TP53, "source_preferred_name": "TP53",
            "target_preferred_name": "TP53", "ncbiTaxonId": "9606", "sign": "pos",
            "combined_score": 0.9}  # fmt: skip
    ROWS.append(loop)
    try:
        record, _ = await _fetch()
    finally:
        ROWS.remove(loop)
    assert "TP53" not in record.values["protein.interaction.partners"]
