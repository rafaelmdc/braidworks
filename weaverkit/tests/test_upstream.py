"""Each source lists every call its provider offers, and what we decided about it (#463)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from weaverkit.upstream import (
    UpstreamCall,
    UpstreamIndex,
    from_definition,
    load,
    new_calls,
    problems,
    stale,
    write,
)

DEFINITION = {
    "paths": {
        "/gene/id/{gene_ids}/dataset_report": {"get": {"summary": "Get a gene data report"}},
        "/taxonomy/taxon/{taxon}/image": {"get": {"summary": "Get a taxonomy image"}},
        "/virus": {"post": {"summary": "Get a virus data report"}},
    }
}
ENDPOINTS = ["ncbi.describe_gene GET api.ncbi.nlm.nih.gov/datasets/v2/gene/id/{id}/dataset_report"]


def test_a_new_index_marks_what_is_used_and_leaves_the_rest_undecided():
    index = from_definition(
        DEFINITION, ENDPOINTS, url="https://x/openapi.yaml", today=date(2026, 12, 23)
    )
    calls = {c.id: c for c in index.calls}
    assert index.checked == "2026-12-23" and index.source == "https://x/openapi.yaml"
    used = calls["GET /gene/id/{gene_ids}/dataset_report"]
    assert (used.decision, used.capability) == ("used", "ncbi.describe_gene")
    assert calls["POST /virus"].decision == ""
    assert calls["GET /taxonomy/taxon/{taxon}/image"].summary == "Get a taxonomy image"


def test_regenerating_keeps_the_decisions_made(tmp_path):
    first = from_definition(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 1))
    decided = UpstreamIndex(first.checked, first.source, tuple(
        UpstreamCall(c.id, c.summary, "skip", reason="images", decided="2026-12-01")
        if "image" in c.id else c
        for c in first.calls
    ))  # fmt: skip
    again = from_definition(
        DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 23), previous=decided
    )
    image = next(c for c in again.calls if "image" in c.id)
    assert (image.decision, image.reason, image.decided) == ("skip", "images", "2026-12-01")
    assert again.checked == "2026-12-23"


def test_it_round_trips_through_its_file(tmp_path):
    index = UpstreamIndex("2026-12-23", "https://x", (
        UpstreamCall("GET /a", 'Says "hi"', "used", capability="cap"),
        UpstreamCall("GET /b", "B", "later", reason="needs a new key", decided="2026-12-23"),
    ))  # fmt: skip
    path = tmp_path / "upstream.toml"
    write(path, index)
    assert load(path) == index


@pytest.mark.parametrize(
    ("call", "problem"),
    [
        (UpstreamCall("GET /a", "", ""), "no decision"),
        (UpstreamCall("GET /a", "", "maybe"), "'maybe'"),
        (UpstreamCall("GET /a", "", "skip"), "reason"),
        (UpstreamCall("GET /a", "", "used"), "capability"),
        (UpstreamCall("GET /a", "", "used", capability="gone"), "'gone'"),
    ],
)
def test_every_call_needs_a_sound_decision(call, problem):
    index = UpstreamIndex("2026-12-23", "https://x", (call,))
    (found,) = problems(index, capabilities={"describe_gene"})
    assert problem in found


def test_a_complete_index_has_no_problems_and_duplicates_are_caught():
    ok = UpstreamCall("GET /a", "", "used", capability="describe_gene")
    assert problems(UpstreamIndex("2026-12-23", "u", (ok,)), {"describe_gene"}) == []
    assert any(
        "twice" in p
        for p in problems(UpstreamIndex("2026-12-23", "u", (ok, ok)), {"describe_gene"})
    )


def test_an_index_older_than_six_months_is_stale():
    index = UpstreamIndex("2026-06-01", "u", ())
    assert stale(index, today=date(2026, 12, 23))
    assert not stale(UpstreamIndex("2026-11-01", "u", ()), today=date(2026, 12, 23))


def test_calls_the_provider_added_since_are_found():
    index = from_definition(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 23))
    grown = {"paths": {**DEFINITION["paths"], "/gene/new": {"get": {"summary": "new"}}}}
    assert new_calls(grown, index) == ["GET /gene/new"]


def test_every_source_with_an_index_has_a_sound_one():
    from weaverkit.spec import load_spec

    root = Path(__file__).resolve().parents[2] / "weavers"
    for path in sorted(root.glob("*_weaver/upstream.toml")):
        spec = load_spec(path.parent / "weaver.spec.toml")
        assert problems(load(path), {c.id for c in spec.capabilities}) == [], path.parent.name


# --- wired into verify, the watch and the worklist -------------------------------------


def test_verify_reports_an_unsound_index_and_warns_about_a_missing_or_old_one(tmp_path):
    from types import SimpleNamespace

    from weaverkit.cli import _upstream_checks

    spec = SimpleNamespace(capabilities=[SimpleNamespace(id="describe_gene")])
    spec_path = tmp_path / "weaver.spec.toml"
    problems_, warnings = _upstream_checks(spec, spec_path, today=date(2026, 12, 23))
    assert problems_ == [] and "upstream.toml" in warnings[0]
    write(
        tmp_path / "upstream.toml",
        UpstreamIndex("2026-01-01", "u", (UpstreamCall("GET /a", "", ""),)),
    )
    problems_, warnings = _upstream_checks(spec, spec_path, today=date(2026, 12, 23))
    assert "no decision" in problems_[0] and "2026-01-01" in warnings[0]


def test_the_watch_notes_calls_the_provider_added(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from weaverkit.watch import run, signals

    write(
        tmp_path / "upstream.toml",
        from_definition(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 23)),
    )
    grown = {"paths": {**DEFINITION["paths"], "/gene/new": {"get": {"summary": "new"}}}}
    monkeypatch.setattr(run, "fetch_text", lambda url: __import__("json").dumps(grown))
    monkeypatch.setattr(signals, "fetch_text", lambda url: __import__("json").dumps(grown))
    result = run.SourceResult("ncbi", "api")
    watch = SimpleNamespace(version_header="", version_url="", openapi_urls=("https://o",))
    run.gather_signals(result, watch, ENDPOINTS, index_path=tmp_path / "upstream.toml")
    assert result.new_calls == ["GET /gene/new"]


def test_the_worklist_asks_for_the_index():
    from weaverkit.scaffold import _implementation_md_source
    from weaverkit.spec import load_spec

    spec = load_spec(Path(__file__).parent / "fixtures" / "valid.weaver.spec.toml")
    assert "upstream.toml" in _implementation_md_source(spec)


# --- several definitions, and calls listed by hand --------------------------------------


def test_calls_listed_by_hand_survive_regeneration():
    hand = UpstreamCall("GET /taxonomy/{id}", "a taxon", "later", reason="r", listed="by hand")
    previous = UpstreamIndex("2026-12-01", "u", (hand,))
    again = from_definition(
        DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 25), previous=previous
    )
    assert hand in again.calls


def test_a_spec_can_name_several_definitions_and_they_are_merged(monkeypatch):
    import json

    from weaverkit.spec import WatchSpec
    from weaverkit.watch import signals

    watch = WatchSpec.from_dict({"openapi_url": ["https://a/docs", "https://b/docs"]})
    assert watch.openapi_urls == ("https://a/docs", "https://b/docs")
    assert WatchSpec.from_dict({"openapi_url": "https://a/docs"}).openapi_urls == (
        "https://a/docs",
    )
    docs = {
        "https://a/docs": {"paths": {"/a": {"get": {}}}},
        "https://b/docs": {"paths": {"/b": {"get": {}}}},
    }
    monkeypatch.setattr(signals, "fetch_text", lambda url: json.dumps(docs[url]))
    assert sorted(signals.load_definitions(watch.openapi_urls)["paths"]) == ["/a", "/b"]


def test_a_used_decision_the_recording_missed_is_kept():
    # a call made only sometimes (polling a job that is usually done) may not be recorded
    status = UpstreamCall(
        "POST /virus", "s", "used", capability="ncbi.describe_gene", decided="2026-12-25"
    )
    previous = UpstreamIndex("2026-12-01", "u", (status,))
    again = from_definition(
        DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 25), previous=previous
    )
    assert next(c for c in again.calls if c.id == "POST /virus").decision == "used"


def test_a_hidden_id_prefers_a_placeholder_over_a_literal_word():
    # /terms/GO:0006915 is recorded as /terms/{id}; it is /terms/{ids}, not /terms/graph
    from weaverkit.watch.signals import api_surface

    definition = {"paths": {
        "/ontology/go/terms/graph": {"get": {"summary": "a sub-graph"}},
        "/ontology/go/terms/{ids}": {"get": {"summary": "terms by id"}},
        "/ontology/go/terms/{ids}/paths/{toIds}": {"get": {"summary": "paths"}},
    }}  # fmt: skip
    keys = ["describe_go_term GET h/QuickGO/services/ontology/go/terms/{id}",
            "describe_go_term GET h/QuickGO/services/ontology/go/terms/{id}/paths/{id}"]  # fmt: skip
    used = {c.id for c in from_definition(definition, keys, url="u", today=date(2026, 12, 25)).calls
            if c.decision == "used"}  # fmt: skip
    assert used == {"GET /ontology/go/terms/{ids}", "GET /ontology/go/terms/{ids}/paths/{toIds}"}
    assert set(api_surface(definition, keys)) == used


def test_a_generated_used_that_is_no_longer_derived_becomes_undecided():
    # no `decided` date: the generator wrote it, so it is re-derived, not kept
    stale = UpstreamCall("POST /virus", "s", "used", capability="ncbi.describe_gene")
    previous = UpstreamIndex("2026-12-01", "u", (stale,))
    again = from_definition(
        DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 25), previous=previous
    )
    assert next(c for c in again.calls if c.id == "POST /virus").decision == ""


# --- P1.18 review: regeneration keeps a person's used decision; removals are noticed ----


def test_regenerating_keeps_a_used_calls_date_reason_and_other_capabilities():
    from dataclasses import replace as _replace

    from weaverkit.upstream import from_definition as regenerate

    first = regenerate(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 23))
    gene = "GET /gene/id/{gene_ids}/dataset_report"
    edited = UpstreamIndex(first.checked, first.source, tuple(
        _replace(c, capability="ncbi.describe_gene, ncbi.map_to_gene", decided="2026-12-20")
        if c.id == gene else c for c in first.calls))  # fmt: skip
    again = regenerate(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 27), previous=edited)
    call = {c.id: c for c in again.calls}[gene]
    assert call.decision == "used" and call.decided == "2026-12-20"
    assert call.capability == "ncbi.describe_gene, ncbi.map_to_gene"


def test_calls_the_provider_removed_are_found():
    from weaverkit.upstream import removed_calls

    index = from_definition(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 23))
    shrunk = {"paths": {k: v for k, v in DEFINITION["paths"].items() if "gene" not in k}}
    assert removed_calls(shrunk, index) == ["GET /gene/id/{gene_ids}/dataset_report"]
    hand = UpstreamIndex(
        "2026-12-23",
        "u",
        index.calls + (UpstreamCall("POST /sparql", "", "used", capability="x", listed="by hand"),),
    )
    assert "POST /sparql" not in removed_calls(shrunk, hand)  # never in a definition


def test_the_watch_flags_a_used_call_the_provider_removed(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from weaverkit.watch import run, signals

    write(tmp_path / "upstream.toml",
          from_definition(DEFINITION, ENDPOINTS, url="u", today=date(2026, 12, 23)))  # fmt: skip
    shrunk = {"paths": {k: v for k, v in DEFINITION["paths"].items() if "gene" not in k}}
    monkeypatch.setattr(run, "fetch_text", lambda url: __import__("json").dumps(shrunk))
    monkeypatch.setattr(signals, "fetch_text", lambda url: __import__("json").dumps(shrunk))
    result = run.SourceResult("ncbi", "api")
    watch = SimpleNamespace(version_header="", version_url="", openapi_urls=("https://o",))
    run.gather_signals(result, watch, ENDPOINTS, index_path=tmp_path / "upstream.toml")
    assert result.removed_calls == ["GET /gene/id/{gene_ids}/dataset_report"]
