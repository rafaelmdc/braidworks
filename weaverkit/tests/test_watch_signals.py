"""Step 2 signals (#456): releases, API definitions, deprecation and sunset notices."""

from __future__ import annotations

from braidworks.core.observe import Observation
from weaverkit.watch.classify import DATA_CHANGED, DEPRECATED, NOTICE, classify
from weaverkit.watch.detectors import detect
from weaverkit.watch.model import Evidence
from weaverkit.watch.signals import api_surface, parse_release

USED = ["taxonomy GET api.test/datasets/v2/taxonomy/taxon/{id}/dataset_report",
        "genomes POST api.test/datasets/v2/genome/dataset_report"]  # fmt: skip


def _definition(*, required=False, extra_param=None, deprecated=False, drop_genome=False):
    params = [{"name": "taxons", "in": "path", "required": True},
              {"name": "returned_content", "in": "query", "required": required}]  # fmt: skip
    if extra_param:
        params.append(extra_param)
    paths = {
        "/taxonomy/taxon/{taxons}/dataset_report": {
            "get": {"parameters": params, "deprecated": deprecated}
        },
        "/gene/id/{gene_ids}": {"get": {"parameters": []}},  # not used by the source
    }
    if not drop_genome:
        paths["/genome/dataset_report"] = {"post": {"requestBody": {"content": {}}}}
    return {"openapi": "3.0.1", "paths": paths}


def test_only_the_operations_a_source_uses_are_kept():
    surface = api_surface(_definition(), USED)
    assert sorted(surface) == ["GET /taxonomy/taxon/{taxons}/dataset_report",
                               "POST /genome/dataset_report"]  # fmt: skip
    assert surface["GET /taxonomy/taxon/{taxons}/dataset_report"]["parameters"] == {
        "query:returned_content": False,
        "path:taxons": True,
    }


def _findings(before, after, *, release=("", "")):
    baseline = {"endpoints": {}, "release": release[0], "api_definition": api_surface(before, USED)}
    evidence = Evidence(release=release[1], api_definition=api_surface(after, USED))
    return detect(evidence, baseline)


def test_an_unchanged_definition_reports_nothing():
    assert _findings(_definition(), _definition()) == []


def test_a_removed_operation_or_newly_required_parameter_is_a_notice():
    kinds = sorted(
        (f.kind, f.path) for f in _findings(_definition(), _definition(drop_genome=True))
    )
    assert kinds == [("removed-operation", "POST /genome/dataset_report")]
    found = _findings(_definition(), _definition(required=True))
    assert [(f.kind, f.path) for f in found] == [("now-required", "query:returned_content")]
    assert classify("ncbi", "api", found, []).verdict == NOTICE


def test_a_new_optional_parameter_is_additive():
    found = _findings(_definition(), _definition(extra_param={"name": "x", "in": "query"}))
    assert [(f.kind, f.severity) for f in found] == [("added-parameter", "additive")]


def test_an_operation_marked_deprecated_gives_deprecated():
    found = _findings(_definition(), _definition(deprecated=True))
    assert [f.kind for f in found] == ["deprecation"]
    assert classify("ncbi", "api", found, []).verdict == DEPRECATED


def test_a_new_release_is_data_changed_with_both_versions():
    (finding,) = _findings(_definition(), _definition(), release=("18.44.1", "18.45.0"))
    assert (finding.kind, finding.detail) == ("release-changed", "18.44.1 -> 18.45.0")
    assert classify("ncbi", "api", [finding], []).verdict == DATA_CHANGED


def test_a_sunset_header_is_deprecated_and_carries_its_date():
    obs = Observation("ncbi", "api", "taxonomy", "GET", "api.test", "/x", 200,
                      headers={"sunset": "Sat, 31 Oct 2027 23:59:59 GMT"})  # fmt: skip
    (finding,) = detect(
        Evidence(observations=(obs,)),
        {"endpoints": {"taxonomy GET api.test/x": {"statuses": [200]}}},
    )
    assert (finding.kind, finding.detail) == ("sunset", "Sat, 31 Oct 2027 23:59:59 GMT")
    assert classify("ncbi", "api", [finding], []).verdict == DEPRECATED


def test_releases_are_read_from_text_json_and_version_parts():
    assert parse_release("99\n") == "99"
    assert parse_release('[{"string_version": "12.5", "stable_address": "x"}]') == "12.5"
    assert parse_release('{"version":"18.44.1","major_ver":18}') == "18.44.1"
    assert parse_release('{"major":2,"minor":28,"patch":1}') == "2.28.1"
    hostile = parse_release("<script>alert(1)</script>" + "9" * 80)
    assert "<" not in hostile and len(hostile) <= 40


def test_the_watch_table_is_read_and_checked():
    from weaverkit.spec import WatchSpec, validate_watch

    watch = WatchSpec.from_dict(
        {"version_url": "https://x.test/v", "openapi_url": "https://x.test/o"}
    )
    assert (watch.backend, watch.version_url, watch.version_header) == (
        "api",
        "https://x.test/v",
        "",
    )
    assert validate_watch(watch, {"api"}) == []
    bad = WatchSpec.from_dict({"backend": "local", "openapi_url": "http://x.test", "oops": 1})
    problems = " ".join(validate_watch(bad, {"api"}))
    assert "https" in problems and "oops" in problems and "local" in problems
