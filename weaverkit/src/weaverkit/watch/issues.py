"""The issue sink: tell someone when a source broke, without spamming (#456).

One issue per source and backend, found again by a hidden marker in its body. A repeat
edits the issue; it comments only when the findings change; it closes its own issue after
two working runs in a row. A dry run says what it would do and changes nothing.

Issues hold field paths, statuses and counts, never upstream text: the repair agent
(#457) will read the JSON block at the end, and a field name is upstream-controlled, so
paths are cut to a safe alphabet and length.

GitHub is reached through the :class:`IssueTracker` interface; :class:`GhTracker` uses
the ``gh`` CLI (the workflow's token), and the tests use a fake.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from weaverkit.watch.classify import GONE, ISSUE_LABELS, WORKING, Verdict
from weaverkit.watch.model import Finding, Run, safe

LABELS = {
    "upstream-break": ("b60205", "An upstream source changed and a known answer broke"),
    "upstream-notice": ("fbca04", "An upstream source changed; answers still hold"),
    "upstream-release": ("0e8a16", "A newer release of local data than the one used here"),
}
_BLOCK = re.compile(r"```json\n(.*?)\n```", re.DOTALL)


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    labels: tuple[str, ...]
    open: bool = True


class IssueTracker(Protocol):
    def list_open(self, labels: Sequence[str]) -> list[Issue]: ...
    def create(self, title: str, body: str, labels: Sequence[str]) -> int: ...
    def edit(self, number: int, title: str, body: str, labels: Sequence[str]) -> None: ...
    def comment(self, number: int, body: str) -> None: ...
    def close(self, number: int, comment: str) -> None: ...


@dataclass(frozen=True)
class Action:
    kind: str  # open | update | close
    source: str
    backend: str
    verdict: str
    number: int | None = None
    dry_run: bool = False
    body: str = ""  # the issue text posted (or, in a dry run, that would be)

    def line(self) -> str:
        what = f"#{self.number}" if self.number else "a new issue"
        prefix = "would " if self.dry_run else ""
        return f"{prefix}{self.kind} {what} for {self.source} ({self.backend}): {self.verdict}"


def marker(source: str, backend: str) -> str:
    return f"<!-- upstream-watch:{source}:{backend} -->"


def _finding_ids(findings: Sequence[Finding]) -> list[str]:
    """Short digests of the findings: enough to tell whether they changed."""
    return sorted(hashlib.sha256(f.id.encode()).hexdigest()[:12] for f in findings)


def render_body(verdict: Verdict, run: Run, run_url: str) -> str:
    """The issue: what failed, what changed in the answers, how to reproduce, and the
    machine-readable block."""
    answers = [f for f in verdict.findings if f.detector == "known-answer"]
    shapes = [f for f in verdict.findings if f.detector == "shape"]
    others = [f for f in verdict.findings if f.detector not in ("known-answer", "shape")]
    lines = [
        marker(verdict.source, verdict.backend),
        f"**{verdict.source}** ({verdict.backend}) — **{verdict.verdict}**: {verdict.reason}.",
        "",
        f"Seen in run {f'[{run.id}]({run_url})' if run_url else run.id} on {run.date}"
        + (f", commit `{run.commit}`." if run.commit else "."),
    ]
    if answers:
        lines += ["", "### Known answers", ""]
        lines += [f"- {f.kind}: `{safe(f.key, 200)}` (`{safe(f.detail)}`)" for f in answers]
    if shapes:
        lines += ["", "### What changed in the answers", "", "```"]
        for key in sorted({f.key for f in shapes}):
            lines.append(safe(key, 200))
            lines += [f"  {f.kind}: {safe(f.path)}" for f in shapes if f.key == key]
        lines.append("```")
    if others:
        lines += ["", "### Other signals", ""]
        lines += [
            f"- {f.detector} {f.kind} @ `{safe(f.key, 200)}` `{safe(f.detail)}`" for f in others
        ]
    block = {
        "source": verdict.source,
        "backend": verdict.backend,
        "verdict": verdict.verdict,
        "rule": verdict.row,
        "run": run.id,
        "date": run.date,
        "reproduce": f"make watch SOURCE={verdict.source}",
        "finding_ids": _finding_ids(verdict.findings),
        "findings": [
            {
                "detector": f.detector,
                "kind": f.kind,
                "severity": f.severity,
                "key": safe(f.key, 200),
                "path": safe(f.path),
            }
            for f in verdict.findings
        ],
    }
    if verdict.verdict == GONE:
        lines += [
            "",
            "### If it does not come back",
            "",
            (
                f"Retire it: add a `[[retired]]` table to `weavers/{verdict.source}_weaver/"
                "weaver.spec.toml` with the date and the reason, and regenerate its `vocab.py`. "
                "Routes then leave it out, and `braidworks doctor` tells users why. A maintainer "
                "decides; see [maintain a weaver](https://github.com/rafaelmdc/braidworks/blob/main/"
                "docs/how-to/maintain-a-weaver.md#retire-a-source)."
            ),
        ]
    lines += [
        "",
        f"Reproduce: `make watch SOURCE={verdict.source}` (real network).",
        "",
        "<details><summary>For tools</summary>",
        "",
        "```json",
        json.dumps(block, indent=1, sort_keys=True),
        "```",
        "</details>",
        "",
        (
            "This issue is kept up to date by the weekly upstream watch and closes itself "
            "after two working runs."
        ),
    ]
    return "\n".join(lines) + "\n"


def _recorded_ids(body: str) -> list[str]:
    match = _BLOCK.search(body)
    if not match:
        return []
    try:
        return list(json.loads(match.group(1)).get("finding_ids", []))
    except ValueError:
        return []


class IssueSink:
    def __init__(self, tracker: IssueTracker, *, dry_run: bool, run_url: str) -> None:
        self.tracker = tracker
        self.dry_run = dry_run
        self.run_url = run_url

    def apply(
        self,
        verdicts: Sequence[Verdict],
        history: Mapping[str, Sequence[str]],
        run: Run,
    ) -> list[Action]:
        """Open, update or close each source's issue; ``history`` holds each source's
        earlier verdicts, newest first."""
        existing = {}
        for issue in self.tracker.list_open(sorted(LABELS)):
            for verdict in verdicts:
                if marker(verdict.source, verdict.backend) in issue.body:
                    existing[(verdict.source, verdict.backend)] = issue
        actions = []
        for verdict in verdicts:
            issue = existing.get((verdict.source, verdict.backend))
            action = self._one(verdict, issue, history.get(verdict.source, ()), run)
            if action is not None:
                actions.append(action)
        return actions

    def _one(
        self, verdict: Verdict, issue: Issue | None, earlier: Sequence[str], run: Run
    ) -> Action | None:
        label = ISSUE_LABELS.get(verdict.verdict)
        act = lambda kind, number=None, body="": Action(
            kind, verdict.source, verdict.backend, verdict.verdict, number, self.dry_run, body
        )
        if label is not None:
            title = f"Upstream change: {verdict.source} ({verdict.backend}) — {verdict.verdict}"
            body = render_body(verdict, run, self.run_url)
            if issue is None:
                number = None if self.dry_run else self.tracker.create(title, body, [label])
                return act("open", number, body)
            if not self.dry_run:
                self.tracker.edit(issue.number, title, body, [label])
                if _recorded_ids(issue.body) != _finding_ids(verdict.findings):
                    self.tracker.comment(
                        issue.number,
                        f"The findings changed in run [{run.id}]({self.run_url}) "
                        f"({verdict.verdict}); the description is updated.",
                    )
            return act("update", issue.number, body)
        if issue is not None and verdict.verdict in WORKING and earlier and earlier[0] in WORKING:
            if not self.dry_run:
                self.tracker.close(
                    issue.number,
                    f"Working again for two runs in a row (latest: [{run.id}]({self.run_url})).",
                )
            return act("close", issue.number)
        return None


class GhTracker:
    """GitHub issues through the ``gh`` CLI (``GH_TOKEN`` and ``GH_REPO`` from the
    workflow). Only the bot's own issues are listed when ``author`` is given."""

    def __init__(self, author: str | None = None) -> None:
        self.author = author

    def _gh(self, *args: str, stdin: str | None = None) -> str:
        done = subprocess.run(
            ["gh", *args], input=stdin, capture_output=True, text=True, check=True, timeout=60
        )
        return done.stdout

    def ensure_labels(self) -> None:
        for name, (color, description) in LABELS.items():
            self._gh("label", "create", name, "--color", color, "--description", description,
                     "--force")  # fmt: skip

    def list_open(self, labels: Sequence[str]) -> list[Issue]:
        found: dict[int, Issue] = {}
        for label in labels:
            args = ["issue", "list", "--state", "open", "--label", label, "--limit", "200",
                    "--json", "number,title,body,labels"]  # fmt: skip
            if self.author:
                args += ["--author", self.author]
            for row in json.loads(self._gh(*args) or "[]"):
                found[row["number"]] = Issue(
                    row["number"], row["title"], row["body"],
                    tuple(lab["name"] for lab in row.get("labels", [])),
                )  # fmt: skip
        return list(found.values())

    def create(self, title: str, body: str, labels: Sequence[str]) -> int:
        args = ["issue", "create", "--title", title, "--body-file", "-"]
        for label in labels:
            args += ["--label", label]
        url = self._gh(*args, stdin=body).strip()
        return int(url.rstrip("/").rsplit("/", 1)[-1])

    def edit(self, number: int, title: str, body: str, labels: Sequence[str]) -> None:
        args = ["issue", "edit", str(number), "--title", title, "--body-file", "-"]
        for name in LABELS:
            args += ["--add-label" if name in labels else "--remove-label", name]
        self._gh(*args, stdin=body)

    def comment(self, number: int, body: str) -> None:
        self._gh("issue", "comment", str(number), "--body-file", "-", stdin=body)

    def close(self, number: int, comment: str) -> None:
        self._gh("issue", "close", str(number), "--comment", comment)


def default_author() -> str | None:
    """In GitHub Actions, the bot that opens the issues; elsewhere, no filter."""
    return "app/github-actions" if os.environ.get("GITHUB_ACTIONS") == "true" else None
