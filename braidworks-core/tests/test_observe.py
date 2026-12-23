"""observe(): recording what upstream sources answer, by shape (#456)."""

from __future__ import annotations

import json

import httpx
import pytest
from braidworks.core import ApiBackend, Batch, LookupRecord, RequestPolicy, handles
from braidworks.core.observe import Observation, observe, path_template, shape_of


def _client(handler):
    return httpx.AsyncClient(base_url="https://toy.test", transport=httpx.MockTransport(handler))


class Toy(ApiBackend):
    source = "toy"
    request_policy = RequestPolicy(chunk_size=5, retry_attempts=1)

    def fingerprint(self):
        return "toy-v1"

    @handles("describe_thing")
    async def describe(self, batch: Batch):
        async def ask(chunk):
            resp = await self.http.get(f"/things/{','.join(chunk)}", params={"fields": "all"})
            resp.raise_for_status()
            return resp.json()

        ids = batch.keys("thing.id")
        found = await self.lookup(ids, ask)
        return batch.records(ids, found, lambda q, v: LookupRecord(q, True, {"thing.name": v}))


def _things(request):
    return httpx.Response(
        200,
        json={"P04637": {"name": "p53", "len": 393}, "Q9Y6K9": {"name": "x", "len": None}},
        headers={"Deprecation": "@1735689600", "x-secret": "no"},
    )


async def _fetch(backend, ids=("P04637", "Q9Y6K9")):
    return await backend.fetch(
        "describe_thing",
        [{"thing.id": i} for i in ids],
        requested_outputs=frozenset(),
        groups_to_compute=frozenset(),
    )


async def test_nothing_is_recorded_outside_observe():
    seen: list[Observation] = []
    await _fetch(Toy(client=_client(_things)))
    assert seen == []


async def test_mock_traffic_is_skipped_unless_asked_for():
    seen: list[Observation] = []
    with observe(seen.append):
        await _fetch(Toy(client=_client(_things)))
    assert seen == []  # the weekly job runs mock tests too: never baseline them
    with observe(seen.append, include_mocks=True):
        await _fetch(Toy(client=_client(_things)))
    (obs,) = seen
    assert (obs.source, obs.backend, obs.capability) == ("toy", "api", "describe_thing")
    assert (obs.method, obs.host, obs.path) == ("GET", "toy.test", "/things/{id}")
    assert obs.status == 200 and obs.content_type.startswith("application/json")
    assert obs.headers == {"deprecation": "@1735689600"}  # selected headers only


async def test_the_shape_holds_types_not_values():
    seen: list[Observation] = []
    with observe(seen.append, include_mocks=True):
        await _fetch(Toy(client=_client(_things)))
    shape = seen[0].shape
    # keyed by ids: a map, not fixed fields; null is its own type
    assert shape == {
        "type": "object",
        "additionalProperties": {
            "type": "object",
            "properties": {
                "len": {"type": ["integer", "null"]},
                "name": {"type": "string"},
            },
            "required": ["len", "name"],
        },
    }
    assert "p53" not in json.dumps(shape) and "393" not in json.dumps(shape)


async def test_observations_round_trip_through_json():
    seen: list[Observation] = []
    with observe(seen.append, include_mocks=True):
        await _fetch(Toy(client=_client(_things)))
    assert Observation.from_json(json.loads(json.dumps(seen[0].to_json()))) == seen[0]


async def test_a_non_json_body_records_no_shape():
    def tsv(request):
        return httpx.Response(200, content=b"a\tb\n1\t2\n", headers={"content-type": "text/tsv"})

    seen: list[Observation] = []
    with observe(seen.append, include_mocks=True):
        await _fetch(Toy(client=_client(tsv)))
    assert seen[0].shape is None and seen[0].size == 8


async def test_observations_can_be_written_to_a_folder(tmp_path):
    with observe(tmp_path, include_mocks=True):
        await _fetch(Toy(client=_client(_things)))
    (written,) = list(tmp_path.glob("*.jsonl"))
    rows = [Observation.from_json(json.loads(line)) for line in written.read_text().splitlines()]
    assert rows[0].path == "/things/{id}"


@pytest.mark.parametrize(
    ("path", "template"),
    [
        ("/things/P04637", "/things/{id}"),
        ("/gene/id/7157,672/dataset_report", "/gene/id/{id}/dataset_report"),
        ("/idmapping/status/8c3a6f2e9b1d4a7e", "/idmapping/status/{id}"),
        ("/data/mapping/UniProt/P04637/pathways", "/data/mapping/UniProt/{id}/pathways"),
        ("/taxonomy/taxon/9606/dataset_report", "/taxonomy/taxon/{id}/dataset_report"),
        ("/genome/accession/GCF_000005845.2/dataset_report", "/genome/accession/{id}/dataset_report"),
        ("/api/prediction/P04637", "/api/prediction/{id}"),
        ("/json/interaction_partners", "/json/interaction_partners"),
        ("/sparql", "/sparql"),
        ("/v2/taxon/Escherichia/coli", "/v2/taxon/{id}/{id}"),
        ("/datasets/v2/taxonomy/dataset_report", "/datasets/v2/taxonomy/dataset_report"),
        ("/api/rest_v1/metrics", "/api/rest_v1/metrics"),
        ("/annotation/search", "/annotation/search"),
        ("/metrics/pageviews/per-article/en.wikipedia/all-access/user/Escherichia_coli/monthly/2025010100/2025120100",
         "/metrics/pageviews/per-article/en.wikipedia/all-access/user/{id}/monthly/{id}/{id}"),
    ],
)  # fmt: skip
def test_path_templates_hide_ids(path, template):
    assert path_template(path, {"Escherichia coli"}) == template


def test_shape_of_marks_empty_lists_as_unknown_items():
    assert shape_of({"items": []}) == {
        "type": "object",
        "properties": {"items": {"type": "array"}},
        "required": ["items"],
    }
    assert shape_of([{"a": 1}, {"a": "x", "b": True}]) == {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"a": {"type": ["integer", "string"]}, "b": {"type": "boolean"}},
            "required": ["a"],  # only the fields every item had
        },
    }
    assert shape_of({}) == {"type": "object"}  # an empty object: its fields are unknown
