"""map_to_go_slim (#468): GO terms up to a standard GO slim, so a protein's many specific
terms summarise into a few broad ones. Shapes as seen live on 2026-12-27."""

from __future__ import annotations

import json

import httpx
from quickgo_weaver.backends.api import QuickgoApiBackend

CAP = "map_to_go_slim"
OUT = frozenset({"go.slim.ids"})
PRESETS = {
    "goSlimSets": [
        {"name": "goslim_generic", "associations": [{"id": "GO:0008150"}, {"id": "GO:0005737"},
                                                    {"id": "GO:0012501"}]},
        {"name": "goslim_agr", "associations": [{"id": "GO:0005737"}]},
    ]
}  # fmt: skip
SLIMS = {
    "GO:0006915": ["GO:0012501", "GO:0008150"],
    "GO:0005829": ["GO:0005737"],
}


def _backend(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/internal/presets"):
            return httpx.Response(200, content=json.dumps(PRESETS))
        if request.url.path.endswith("/ontology/go/slim"):
            to = set(request.url.params["slimsToIds"].split(","))
            results = []
            for term in request.url.params["slimsFromIds"].split(","):
                hits = [t for t in SLIMS.get(term, []) if t in to]
                if hits:
                    results.append({"slimsFromId": term, "slimsToIds": hits})
            return httpx.Response(200, content=json.dumps({"numberOfHits": len(results),
                                                          "results": results}))  # fmt: skip
        return httpx.Response(404, content=b"{}")

    client = httpx.AsyncClient(
        base_url="https://q/services", transport=httpx.MockTransport(handler)
    )
    return QuickgoApiBackend(client=client)


async def _fetch(terms, params=None):
    calls: list = []
    records = await _backend(calls).fetch(
        CAP, [{"go.term": t} for t in terms], requested_outputs=OUT,
        groups_to_compute=frozenset(), params=params or {"slim": "goslim_generic"},
    )  # fmt: skip
    return records, calls


async def test_terms_map_up_to_the_generic_slim_in_one_request():
    records, calls = await _fetch(["GO:0006915", "GO:0005829", "GO:0000001"])
    assert records[0].values["go.slim.ids"] == ["GO:0008150", "GO:0012501"]
    assert records[1].values["go.slim.ids"] == ["GO:0005737"]
    assert records[2].found is False
    slim_calls = [c for c in calls if c[0].endswith("/ontology/go/slim")]
    assert len(slim_calls) == 1
    assert set(slim_calls[0][1]["slimsToIds"].split(",")) == {"GO:0008150", "GO:0005737",
                                                              "GO:0012501"}  # fmt: skip


async def test_another_slim_is_chosen_by_parameter():
    records, _ = await _fetch(["GO:0006915", "GO:0005829"], {"slim": "goslim_agr"})
    assert records[0].found is False
    assert records[1].values["go.slim.ids"] == ["GO:0005737"]


async def test_an_unknown_slim_is_an_error_not_a_miss():
    records, _ = await _fetch(["GO:0006915"], {"slim": "goslim_nonexistent"})
    assert records[0].error and "goslim_nonexistent" in records[0].error
