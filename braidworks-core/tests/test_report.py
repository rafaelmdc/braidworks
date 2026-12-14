"""A run can be written as a self-contained report that follows the approved template (#445)."""

from __future__ import annotations

import re

import braidworks as bw
import pytest
from braidworks.core import cli
from braidworks.core.report import report_facts
from tests.test_ro_crate import WANT, _registry


@pytest.fixture
def result():
    with bw.Session(registry=_registry()) as s:
        yield s.get(["P1", "P2", "AMB", "MISS"], have="protein.query", want=WANT)


def test_facts_count_outcomes_and_steps(result):
    facts = report_facts(result)
    assert facts["outcomes"] == {"resolved": 2, "review": 1, "unresolved": 1, "error": 0}
    steps = {s["step"]: s for s in facts["steps"]}
    resolve = steps["uniprot.resolve_protein"]
    assert (resolve["asked"], resolve["found"], resolve["nothing"], resolve["review"]) == (
        4,
        2,
        1,
        1,
    )
    assert steps["pdbe.list_structures"]["found"] == 2
    assert all(s["seconds"] is not None for s in facts["steps"])


def test_html_has_the_template_sections_in_order(result):
    html = result.to_report()
    headings = re.findall(r"<h2[^>]*>(.*?)</h2>", html)
    assert headings[:6] == [
        "1. Query",
        "2. Run results",
        "3. Data summary",
        "4. Limitations",
        "5. Provenance",
        "6. Methods text",
    ]
    assert "References" in headings and "Appendix A. Results per input" in headings
    assert "<script src=" not in html and "fonts.googleapis" not in html  # works offline


def test_summary_and_methods_follow_the_run_state(result):
    html = result.to_report()
    assert "4 inputs were submitted. 2 (50.0%) were matched" in html
    assert "1 (25.0%) need review" in html
    assert "left for review" in html
    assert "Braidworks, version" in html  # cited as software until a paper exists


def test_lists_are_profiled_and_incomplete_lists_flagged(result):
    facts = report_facts(result)
    field = next(f for f in facts["fields"] if f["type"] == "structure.pdb.ids")
    assert field["view"] == "list"
    assert field["with_value"] == 2
    assert facts["incomplete_lists"] == 2  # the source returned 2 of 5 for each


def test_identifiers_are_curies_linked_through_bioregistry(result):
    html = result.to_report()
    links = re.findall(r'href="([^"]+)"><code>pdb:ACC_P1-1</code>', html)
    assert links == ["https://bioregistry.io/pdb:ACC_P1-1"]


def test_embedded_files_include_the_crate_and_bibtex(result):
    html = result.to_report()
    assert 'download="results.crate.zip"' in html
    assert 'download="results.bib"' in html


def test_markdown_report(result):
    text = result.to_report(fmt="md")
    assert text.startswith("# protein.query →")
    assert "## 2. Run results" in text and "| Outcome |" in text


def test_hierarchy_view_groups_lineages_by_rank():
    from braidworks.core.report import profile_field

    def lineage(domain, phylum, cls):
        return [
            {"name": "root", "rank": "no rank"},
            {"name": domain, "rank": "domain"},
            {"name": "c1", "rank": "clade"},
            {"name": phylum, "rank": "phylum"},
            {"name": "c2", "rank": "clade"},
            {"name": cls, "rank": "class"},
        ]

    values = [lineage("Bacteria", "Bacillota", "Clostridia")] * 3 + [
        lineage("Bacteria", "Bacteroidota", "Bacteroidia"),
        lineage("Archaea", "Methanobacteriota", "Methanobacteria"),
    ]
    view = profile_field("organism.lineage", values, prefix="")
    assert view["view"] == "hierarchy"
    assert view["levels"] == ["domain", "phylum", "class"]
    assert view["top"] == [("Bacteria", 4), ("Archaea", 1)]
    assert view["groups"][0] == ("Bacillota", 3, [("Clostridia", 3)])


def test_category_view():
    from braidworks.core.report import profile_field

    view = profile_field("x.class", ["a", "a", "b", None], prefix="")
    assert view["view"] == "category"
    assert view["counts"] == [("a", 2), ("b", 1)]


def test_cli_writes_a_report(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "build_registry_from_entry_points", lambda only=None: _registry())
    out = tmp_path / "run.html"
    argv = ["get", "P1", "--have", "protein.query", "--want", ",".join(WANT)]
    assert cli.main([*argv, "--report", str(out)]) == 0
    assert "2. Run results" in out.read_text()


def test_a_step_name_is_not_doubled():
    from types import SimpleNamespace

    from braidworks.core.report import _step_rows

    done = {"weaver_id": "ncbi", "capability_id": "ncbi.resolve_name", "status": "ok"}
    fake = SimpleNamespace(
        route=[],
        _records=[{"completion": [{**done, "backend": "local"}]}],
        review=[],
        raw=SimpleNamespace(errors=[], step_seconds={}),
    )
    assert _step_rows(fake)[0]["step"] == "ncbi.resolve_name"


def test_report_rebuilds_from_a_saved_run_without_network(tmp_path, monkeypatch):
    import socket

    store = tmp_path / "runs.sqlite"
    with bw.Session(registry=_registry(), runs=store) as s:
        first = s.get(["P1", "P2"], have="protein.query", want=WANT)
        run_id = first.run_id
        expected = report_facts(first)

    def no_network(*args, **kwargs):
        raise AssertionError("the report must not use the network")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    with bw.Session(registry=_registry(), runs=store) as s:
        again = s.resume(run_id)
        facts = report_facts(again)
        html = again.to_report()
    assert facts["outcomes"] == expected["outcomes"]
    assert [x["found"] for x in facts["steps"]] == [x["found"] for x in expected["steps"]]
    assert "2. Run results" in html


def test_source_text_in_ranks_is_escaped():
    from braidworks.core.report import profile_field

    def lineage(a, b):
        return [{"name": a, "rank": "<img src=x onerror=alert(1)>"}, {"name": b, "rank": "kind"}]

    view = profile_field("x.lineage", [lineage("A", "a"), lineage("B", "b")], prefix="")
    assert view["view"] == "hierarchy"
    from braidworks.core import report

    html = report._hierarchy_html(view, 1, set())
    assert "<img" not in html and "&lt;img" in html


def test_payload_cannot_open_a_tag(result):
    from braidworks.core.report import _payload_json

    text = _payload_json({"x": "<!--<script></script>"})
    assert "<" not in text


def test_one_input_reads_in_the_singular():
    from braidworks.core.report import summary_text

    facts = {
        "inputs": 1, "rows": 1, "matched": 1, "fields": [], "noun": "input",
        "outcomes": {"resolved": 1, "review": 0, "unresolved": 0, "error": 0},
    }  # fmt: skip
    assert summary_text(facts).startswith("1 input was submitted.")


def test_methods_text_does_not_claim_review_choices(result):
    assert "manual choice" not in result.to_report()


def test_skipped_steps_are_counted_and_explained():
    from types import SimpleNamespace

    from braidworks.core.report import _step_rows

    done = {"weaver_id": "w", "capability_id": "c", "backend": "api"}
    fake = SimpleNamespace(
        route=[],
        _records=[{"completion": [{**done, "status": "skipped"}]}],
        review=[],
        raw=SimpleNamespace(errors=[], step_seconds={}),
    )
    assert _step_rows(fake)[0]["skipped"] == 1


def test_a_failed_lookup_is_counted_once():
    from types import SimpleNamespace

    from braidworks.core.report import _step_rows

    done = {"weaver_id": "w", "capability_id": "c", "backend": "api", "status": "error"}
    error = SimpleNamespace(capability_id="c", recovered=False)
    fake = SimpleNamespace(
        route=[],
        _records=[{"completion": [done]}],
        review=[],
        raw=SimpleNamespace(errors=[error], step_seconds={}),
    )
    step = _step_rows(fake)[0]
    assert (step["asked"], step["errors"]) == (1, 1)


def test_summary_mentions_step_errors_even_when_rows_were_matched():
    from braidworks.core.report import summary_text

    facts = {
        "inputs": 2, "rows": 2, "matched": 2, "fields": [], "noun": "input",
        "outcomes": {"resolved": 2, "review": 0, "unresolved": 0, "error": 0},
        "steps": [{"errors": 3}],
    }  # fmt: skip
    text = summary_text(facts)
    assert "No step returned an error" not in text
    assert "3 lookups returned an error" in text


def test_errors_are_listed_by_message():
    from types import SimpleNamespace

    from braidworks.core.report import _error_messages

    raw = SimpleNamespace(
        errors=[
            SimpleNamespace(
                message="needs a binomial name: Foo bar", recovered=False, capability_id="c"
            ),
            SimpleNamespace(
                message="needs a binomial name: Foo bar", recovered=False, capability_id="c"
            ),
            SimpleNamespace(message="gone", recovered=True, capability_id="c"),
        ]
    )
    assert _error_messages(raw) == [("needs a binomial name: Foo bar", 2)]
