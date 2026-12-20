"""The classifier's decision table (#456): one test per row, checked top to bottom."""

from __future__ import annotations

import pytest
from weaverkit.watch.classify import (
    ADDITIVE_ONLY,
    BROKE,
    DATA_CHANGED,
    DEPRECATED,
    GONE,
    HEALTHY,
    NEW_RELEASE,
    NOTICE,
    TRANSIENT,
    classify,
    history_from_rows,
)
from weaverkit.watch.model import Finding


def f(detector, kind, severity, key="k", path=""):
    return Finding("pdbe", "api", detector, kind, severity, key=key, path=path)


AUTH = f("protocol", "auth", "breaking")
FAILED = f("known-answer", "answer-failed", "breaking")
MISSING = f("known-answer", "answer-missing", "breaking")
ALL_MISSING = f("known-answer", "all-missing", "breaking", key="goldens")
DOWN = f("reachability", "unreachable", "transient")
SERVER = f("reachability", "server-error", "transient")
SUNSET = f("protocol", "sunset", "notice")
REMOVED = f("shape", "removed", "breaking", path="rows[].name")
CONTROL = f("known-answer", "control-found", "notice")
MOVED = f("known-answer", "value-changed", "data", path="go.count")
NEWER = f("local-release", "new-release", "data", key="release")
NO_FILE = f("local-download", "download-gone", "breaking", key="reactions sbml")
ADDED = f("shape", "added", "additive", path="note")


@pytest.mark.parametrize(
    ("row", "findings", "history", "verdict"),
    [
        (1, [AUTH, ADDED], [], BROKE),
        (2, [FAILED, REMOVED], [], BROKE),
        (2, [MISSING], [], BROKE),
        (3, [ALL_MISSING], [], BROKE),
        (4, [NO_FILE], [], BROKE),
        (5, [DOWN], [TRANSIENT, TRANSIENT], GONE),
        (5, [SERVER], [GONE, GONE], GONE),
        (6, [DOWN], [HEALTHY, TRANSIENT], TRANSIENT),
        (6, [SERVER], [], TRANSIENT),
        (7, [SUNSET, ADDED], [], DEPRECATED),
        (8, [REMOVED], [], NOTICE),
        (8, [CONTROL], [], NOTICE),
        (9, [NEWER], [], NEW_RELEASE),
        (10, [MOVED, ADDED], [], DATA_CHANGED),
        (11, [ADDED], [], ADDITIVE_ONLY),
        (12, [], [], HEALTHY),
    ],
)
def test_the_decision_table(row, findings, history, verdict):
    result = classify("pdbe", "api", findings, history)
    assert (result.verdict, result.row) == (verdict, row)


def test_broke_outranks_transient():
    # a known answer that really failed is not hidden by a 5xx elsewhere in the run
    assert classify("pdbe", "api", [FAILED, SERVER], []).verdict == BROKE


def test_history_is_read_per_source_newest_first():
    rows = [
        {"run_date": "2026-12-07", "run_id": "1", "source": "pdbe", "verdict": "transient"},
        {"run_date": "2026-12-14", "run_id": "2", "source": "pdbe", "verdict": "gone"},
        {"run_date": "2026-12-14", "run_id": "2", "source": "string", "verdict": "healthy"},
        {"run_date": "2026-11-30", "run_id": "0", "source": "pdbe", "verdict": ""},  # pre-watch
    ]
    assert history_from_rows(rows, "pdbe") == ["gone", "transient"]
    assert history_from_rows(rows, "pdbe", exclude_run="2") == ["transient"]
