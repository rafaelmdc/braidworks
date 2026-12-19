"""The offline proof of change detection (#456): one toy source, four upstream versions.

A records the baseline. B renames a field (the known answer fails: breaking). C changes
only values (nothing to report). D adds a field (additive only).
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
from braidworks.core import (
    ApiBackend,
    BackendDispatchWeaver,
    Batch,
    Capability,
    InvalidResponse,
    LookupRecord,
    OutputGroup,
    RequestPolicy,
    WeaverManifest,
    handles,
)
from weaverkit.spec import GoldenSpec
from weaverkit.watch import baseline as baselines
from weaverkit.watch.model import BREAKING, Run
from weaverkit.watch.run import SourceResult, summary, watch_backend

OUT = frozenset({"thing.name"})
CAP = Capability(
    id="describe_thing",
    consumes=frozenset({"thing.id"}),
    produces=OUT,
    output_groups=(OutputGroup(id="core", outputs=OUT),),
    backends=("api",),
)

VERSIONS = {
    "A": {"P1": {"name": "Alpha", "length": 10}},
    "B": {"P1": {"label": "Alpha", "length": 10}},  # name renamed to label
    "C": {"P1": {"name": "Alpha", "length": 99}},  # values only
    "D": {"P1": {"name": "Alpha", "length": 10, "note": "new"}},  # a field added
}


def _weaver(version: str):
    def handler(request):
        if request.url.path.endswith("/X0X0X0"):
            return httpx.Response(404)
        return httpx.Response(200, json=VERSIONS[version])

    class Toy(ApiBackend):
        source = "toy"
        request_policy = RequestPolicy(retry_attempts=1)

        def fingerprint(self):
            return "toy-v1"

        @handles("describe_thing")
        async def describe(self, batch: Batch):
            async def ask(chunk):
                (thing,) = chunk
                resp = await self.http.get(f"/things/{thing}")
                resp.raise_for_status()
                row = resp.json().get(thing)
                if not isinstance(row, dict):
                    raise InvalidResponse("thing must be an object")
                return {thing: row}

            ids = batch.keys("thing.id")
            found = await self.lookup(ids, ask)
            return batch.records(
                ids, found, lambda q, row: LookupRecord(q, True, {"thing.name": row.get("name")})
            )

    class ToyWeaver(BackendDispatchWeaver):
        def __init__(self, backends):
            super().__init__(backends)
            self.MANIFEST = WeaverManifest(weaver_id="toy", version="1", capabilities=(CAP,))

    client = httpx.AsyncClient(base_url="https://toy.test", transport=httpx.MockTransport(handler))
    return ToyWeaver({"api": Toy(client=client)})


SPEC = SimpleNamespace(
    golden=[
        GoldenSpec("describe_thing", {"thing.id": "P1"}, {"thing.name": "Alpha"}),
        GoldenSpec("describe_thing", {"thing.id": "X0X0X0"}, {}, miss=True),
    ],
    capability=lambda _id: CAP,
    watch=None,
)


async def _run(version: str, baseline):
    return await watch_backend(_weaver(version), SPEC, "api", baseline=baseline, include_mocks=True)


async def _baseline(tmp_path):
    first = await _run("A", None)
    path = baselines.baseline_path(tmp_path, "toy", "api")
    return baselines.record(path, first.observations, "2026-12-19", first.answers)


def _kinds(result: SourceResult):
    return sorted((f.severity, f.kind, f.path) for f in result.findings)


async def test_a_recorded_baseline_holds_shapes_and_statuses(tmp_path):
    data = await _baseline(tmp_path)
    (key,) = [k for k in data["endpoints"] if k.endswith("/things/{id}")]
    entry = data["endpoints"][key]
    assert entry["statuses"] == [200, 404]
    assert sorted(a["passed"] for a in data["answers"].values()) == [True, True]
    assert entry["shape"]["additionalProperties"]["required"] == ["length", "name"]
    assert "Alpha" not in str(data)


async def test_the_same_upstream_reports_nothing(tmp_path):
    assert _kinds(await _run("A", await _baseline(tmp_path))) == []


async def test_a_renamed_field_breaks_the_known_answer_and_the_shape_explains_it(tmp_path):
    result = await _run("B", await _baseline(tmp_path))
    assert _kinds(result) == [
        ("additive", "added", "{*}.label"),
        ("breaking", "answer-failed", ""),
        ("breaking", "removed", "{*}.name"),
    ]


async def test_changed_values_alone_report_nothing(tmp_path):
    assert _kinds(await _run("C", await _baseline(tmp_path))) == []


async def test_an_added_field_is_only_additive(tmp_path):
    assert _kinds(await _run("D", await _baseline(tmp_path))) == [("additive", "added", "{*}.note")]


async def test_the_summary_lists_breaking_findings_without_values(tmp_path):
    result = await _run("B", await _baseline(tmp_path))
    text = summary(Run("1", "2026-12-19"), [result])
    assert "| toy | api | — | 1/2 |" in text and "removed {*}.name" in text
    assert "Alpha" not in text
    assert any(f.severity == BREAKING for f in result.findings)


async def test_a_value_moved_since_the_baseline_is_data_not_breaking(tmp_path):
    # the known answer still comes back, with another value than when recorded
    VERSIONS["E"] = {"P1": {"name": "Alpha-2", "length": 10}}
    data = await _baseline(tmp_path)
    assert "Alpha" not in str(data)  # a digest of the value, never the value
    result = await _run("E", data)
    assert _kinds(result) == [("data", "value-changed", "thing.name")]
    assert all(a.passed for a in result.answers)


async def test_a_value_that_differs_from_the_spec_but_not_the_baseline_is_quiet(tmp_path):
    # live values differ from the fixture values the spec holds; only movement counts
    VERSIONS["F"] = {"P1": {"name": "Live-name", "length": 10}}
    first = await _run("F", None)
    path = baselines.baseline_path(tmp_path, "toy", "api")
    data = baselines.record(path, first.observations, "2026-12-19", first.answers)
    assert _kinds(await _run("F", data)) == []


async def test_an_answer_that_never_held_live_is_not_judged(tmp_path):
    data = await _baseline(tmp_path)
    data["answers"][next(iter(data["answers"]))]["passed"] = False  # recorded as failing
    result = await _run("B", data)
    assert ("breaking", "answer-failed", "") not in _kinds(result)


async def test_verdicts_use_the_drift_log_and_show_in_the_summary(tmp_path):
    from weaverkit.watch.issues import Action
    from weaverkit.watch.run import decide

    result = await _run("B", await _baseline(tmp_path))
    rows = [{"run_date": "2026-12-14", "run_id": "0", "source": "toy", "verdict": "healthy"}]
    (verdict,) = decide([result], rows, Run("1", "2026-12-21"))
    assert (verdict.verdict, verdict.row) == ("broke", 2)
    action = Action("open", "toy", "api", "broke", dry_run=True)
    text = summary(Run("1", "2026-12-21"), [result], [verdict], [action])
    assert "| toy | api | broke |" in text
    assert "would open a new issue for toy (api): broke" in text
