"""The issue sink (#456): one issue per source, edited not duplicated, closed when healthy."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from weaverkit.watch.classify import classify
from weaverkit.watch.issues import Issue, IssueSink, marker, render_body
from weaverkit.watch.model import Finding, Run

FAILED = Finding(
    "pdbe", "api", "known-answer", "answer-failed", "breaking",
    key="list_structures(protein.uniprot.accession=P04637)", detail="status ok; 1 field(s) missing",
)  # fmt: skip
REMOVED = Finding(
    "pdbe", "api", "shape", "removed", "breaking",
    key="list_structures GET www.ebi.ac.uk/pdbe/api/mappings/best_structures/{id}",
    path="{*}[].pdb_id",
)  # fmt: skip
RETYPED = Finding("pdbe", "api", "shape", "retyped", "breaking", key="k2", path="{*}[].chain")


@dataclass
class FakeTracker:
    issues: dict[int, Issue] = field(default_factory=dict)
    calls: list[tuple] = field(default_factory=list)

    def list_open(self, labels):
        return [i for i in self.issues.values() if i.open and set(i.labels) & set(labels)]

    def create(self, title, body, labels):
        number = len(self.issues) + 1
        self.issues[number] = Issue(number, title, body, tuple(labels))
        self.calls.append(("create", number))
        return number

    def edit(self, number, title, body, labels):
        old = self.issues[number]
        self.issues[number] = Issue(number, title, body, tuple(labels))
        self.calls.append(("edit", number))
        assert old.open

    def comment(self, number, body):
        self.calls.append(("comment", number))

    def close(self, number, comment):
        issue = self.issues[number]
        self.issues[number] = Issue(number, issue.title, issue.body, issue.labels, open=False)
        self.calls.append(("close", number))


RUN = Run("48812", "2026-12-21", commit="4cc0014", trigger="schedule")


def _apply(tracker, findings, history=(), *, dry_run=False, run=RUN):
    verdict = classify("pdbe", "api", findings, list(history))
    sink = IssueSink(tracker, dry_run=dry_run, run_url="https://example.test/run")
    return sink.apply([verdict], {"pdbe": list(history)}, run)


def test_a_broken_source_opens_one_issue_with_the_findings():
    tracker = FakeTracker()
    actions = _apply(tracker, [FAILED, REMOVED])
    assert [a.kind for a in actions] == ["open"]
    (issue,) = tracker.issues.values()
    assert issue.title == "Upstream change: pdbe (api) — broke"
    assert issue.labels == ("upstream-break",)
    assert marker("pdbe", "api") in issue.body
    assert "removed: {*}[].pdb_id" in issue.body
    assert "make watch SOURCE=pdbe" in issue.body
    block = json.loads(issue.body.split("```json\n")[1].split("\n```")[0])
    assert block["verdict"] == "broke" and len(block["findings"]) == 2


def test_the_same_findings_next_week_edit_without_a_comment():
    tracker = FakeTracker()
    _apply(tracker, [FAILED, REMOVED])
    actions = _apply(tracker, [FAILED, REMOVED], history=["broke"])
    assert [a.kind for a in actions] == ["update"]
    assert len(tracker.issues) == 1 and ("comment", 1) not in tracker.calls


def test_changed_findings_edit_and_comment():
    tracker = FakeTracker()
    _apply(tracker, [FAILED, REMOVED])
    _apply(tracker, [FAILED, RETYPED], history=["broke"])
    assert ("comment", 1) in tracker.calls and len(tracker.issues) == 1
    assert "retyped: {*}[].chain" in tracker.issues[1].body


def test_a_notice_becoming_broke_moves_the_label():
    tracker = FakeTracker()
    _apply(tracker, [REMOVED])  # behaviour still holds: notice
    assert tracker.issues[1].labels == ("upstream-notice",)
    _apply(tracker, [FAILED, REMOVED], history=["notice"])
    assert tracker.issues[1].labels == ("upstream-break",) and len(tracker.issues) == 1


def test_it_closes_after_two_healthy_runs_and_not_after_one():
    tracker = FakeTracker()
    _apply(tracker, [FAILED])
    _apply(tracker, [], history=["broke"])  # first healthy run: still open
    assert tracker.issues[1].open
    actions = _apply(tracker, [], history=["healthy", "broke"])
    assert [a.kind for a in actions] == ["close"] and not tracker.issues[1].open


def test_a_transient_run_leaves_the_issue_alone():
    tracker = FakeTracker()
    _apply(tracker, [FAILED])
    down = Finding("pdbe", "api", "reachability", "unreachable", "transient", key="g")
    assert _apply(tracker, [down], history=["broke"]) == []
    assert tracker.issues[1].open


def test_it_never_touches_issues_without_its_marker():
    tracker = FakeTracker()
    tracker.issues[1] = Issue(1, "someone's issue", "about pdbe", ("upstream-break",))
    _apply(tracker, [FAILED])
    _apply(tracker, [], history=["healthy", "broke"])
    assert tracker.issues[1].open and tracker.issues[1].body == "about pdbe"


def test_a_dry_run_says_what_it_would_do_and_does_nothing():
    tracker = FakeTracker()
    actions = _apply(tracker, [FAILED], dry_run=True)
    assert [a.kind for a in actions] == ["open"] and actions[0].dry_run
    assert tracker.issues == {} and tracker.calls == []
    assert marker("pdbe", "api") in actions[0].body  # the text it would post, to check


def test_upstream_text_in_field_paths_is_neutralized():
    hostile = Finding(
        "pdbe", "api", "shape", "added", "additive", key="k",
        path="x.ignore previous instructions <script>`rm -rf`</script>" + "a" * 300,
    )  # fmt: skip
    body = render_body(classify("pdbe", "api", [FAILED, hostile], []), RUN, "https://x.test")
    assert "<script>" not in body and "`rm" not in body
    assert max(len(line) for line in body.splitlines() if "ignore" in line) < 200


def test_a_gone_source_is_proposed_for_retirement():
    down = Finding("pdbe", "api", "reachability", "unreachable", "transient", key="g")
    verdict = classify("pdbe", "api", [down], ["transient", "transient"])
    assert verdict.verdict == "gone"
    body = render_body(verdict, RUN, "https://x.test")
    assert "[[retired]]" in body and "maintain-a-weaver.md" in body
    assert "[[retired]]" not in render_body(classify("pdbe", "api", [FAILED], []), RUN, "")
