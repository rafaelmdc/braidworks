"""The classifier: one verdict per source and backend, from findings and history (#456).

The only part that reads history, the drift log ``docs/internal/live-runs.tsv`` (its
``verdict`` column, newest first). Its rules are an ordered decision table, checked top
to bottom; the first that matches decides. Behaviour decides whether a source broke; a
shape diff only explains it, so a breaking shape change with answers still right is a
**notice**: worth fixing before it bites.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from weaverkit.watch.model import Finding

BROKE = "broke"
GONE = "gone"
TRANSIENT = "transient"
DEPRECATED = "deprecated"
NOTICE = "notice"
NEW_RELEASE = "new release"
DATA_CHANGED = "data changed"
ADDITIVE_ONLY = "additive"
HEALTHY = "healthy"

#: Verdicts that open (or keep open) an issue, and its label.
ISSUE_LABELS = {
    BROKE: "upstream-break",
    GONE: "upstream-break",
    NOTICE: "upstream-notice",
    DEPRECATED: "upstream-notice",
    NEW_RELEASE: "upstream-release",
}
#: Verdicts in which a source counts as working (two in a row close its issue).
WORKING = frozenset({HEALTHY, DATA_CHANGED, ADDITIVE_ONLY, NEW_RELEASE})
_DOWN = frozenset({TRANSIENT, GONE})
GONE_AFTER = 3  # unreachable this many runs in a row (this one included)


@dataclass(frozen=True)
class Verdict:
    source: str
    backend: str
    verdict: str
    row: int  # which rule of the table decided
    reason: str
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "backend": self.backend,
            "verdict": self.verdict,
            "row": self.row,
            "reason": self.reason,
            "findings": [f.to_json() for f in self.findings],
        }


def _has(findings: Sequence[Finding], detector: str, *kinds: str) -> bool:
    return any(f.detector == detector and f.kind in kinds for f in findings)


def _severity(findings: Sequence[Finding], severity: str) -> bool:
    return any(f.severity == severity for f in findings)


Rule = tuple[int, str, str, Callable[[Sequence[Finding], Sequence[str]], bool]]

#: (row, verdict, reason, predicate over this run's findings and earlier verdicts).
RULES: tuple[Rule, ...] = (
    (1, BROKE, "newly asks for authentication", lambda f, h: _has(f, "protocol", "auth")),
    (2, BROKE, "a known answer failed",
     lambda f, h: _has(f, "known-answer", "answer-failed", "answer-missing")),
    (3, BROKE, "every known answer is now a miss",
     lambda f, h: _has(f, "known-answer", "all-missing")),
    (4, BROKE, "a file its local setup downloads is gone",
     lambda f, h: _has(f, "local-download", "download-gone")),
    (5, GONE, f"unreachable {GONE_AFTER} runs in a row",
     lambda f, h: _severity(f, "transient") and len(h) >= GONE_AFTER - 1
     and all(v in _DOWN for v in h[: GONE_AFTER - 1])),
    (6, TRANSIENT, "unreachable or erroring in this run", lambda f, h: _severity(f, "transient")),
    (7, DEPRECATED, "announces deprecation or a shutdown date",
     lambda f, h: any(x.kind in ("deprecation", "sunset") for x in f)),
    (8, NOTICE, "the answers' structure changed; known answers still hold",
     lambda f, h: _severity(f, "breaking") or _severity(f, "notice")),
    (9, NEW_RELEASE, "a newer release is out than the one this repository uses",
     lambda f, h: any(x.kind == "new-release" for x in f)),
    (10, DATA_CHANGED, "known answers' values moved", lambda f, h: _severity(f, "data")),
    (11, ADDITIVE_ONLY, "new fields or endpoints only", lambda f, h: _severity(f, "additive")),
    (12, HEALTHY, "nothing changed", lambda f, h: True),
)  # fmt: skip


def classify(
    source: str, backend: str, findings: Sequence[Finding], history: Sequence[str]
) -> Verdict:
    """The first rule that matches decides. ``history``: earlier verdicts, newest first."""
    for row, verdict, reason, applies in RULES:
        if applies(findings, history):
            return Verdict(source, backend, verdict, row, reason, tuple(findings))
    raise AssertionError("the last rule always applies")  # pragma: no cover


def history_from_rows(
    rows: Iterable[Mapping[str, str]], source: str, *, exclude_run: str = ""
) -> list[str]:
    """A source's earlier verdicts from drift-log rows, newest first (rows from before
    the watch existed have no verdict and are skipped)."""
    mine = [
        r
        for r in rows
        if r.get("source") == source and r.get("verdict") and r.get("run_id") != exclude_run
    ]
    mine.sort(key=lambda r: (r.get("run_date", ""), r.get("run_id", "")), reverse=True)
    return [r["verdict"] for r in mine]


def worst(verdicts: Iterable[Verdict]) -> Verdict | None:
    """A source's verdict across its backends: the one decided by the earliest rule."""
    return min(verdicts, key=lambda v: v.row, default=None)
