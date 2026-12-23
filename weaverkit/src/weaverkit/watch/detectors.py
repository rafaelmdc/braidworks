"""Detectors: compare one run with the baseline and say what differs (#456).

Each detector is stateless: it sees one run's known answers and observations, and the
recorded baseline, and returns :class:`Finding`\\ s. History (has this failed before?) is
the classifier's business alone. A new kind of signal is a new detector.

Findings never carry upstream values: a field path, an endpoint key, a status, a count.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from weaverkit.watch.baseline import by_endpoint
from weaverkit.watch.model import (
    ADDITIVE,
    BREAKING,
    DATA,
    NOTICE,
    TRANSIENT,
    Evidence,
    Finding,
    KnownAnswer,
    safe,
)
from weaverkit.watch.shapes import baseline_shape, diff_shapes

# What core writes when the source could not be reached or failed on its side: transport
# errors by class name, a 5xx or 429 status, a spent retry budget. An outage is transient,
# and gone only when it lasts; a wrong answer is never one of these.
_TRANSIENT = re.compile(
    r"green-light if expected|timeout|timed out|rate limit|retry budget|"
    r"\b(429|5\d\d)\b|\b(Connect|Read|Write|Pool)(Error|Timeout)\b|"
    r"RemoteProtocolError|RetryBudgetExceeded|ProxyError|SSL|certificate",
    re.IGNORECASE,
)


class Detector(Protocol):
    name: str

    def detect(self, evidence: Evidence, baseline: Mapping[str, Any] | None) -> list[Finding]: ...


class KnownAnswerDetector:
    """Behaviour: does each positive control still give its known answer, and does each
    negative control still miss? Everything missing at once means an endpoint quietly
    went away (``lookup`` reads a 400/404 as a miss). Only answers that held when the
    baseline was recorded are judged: a golden written for fixtures that never held live
    (an input only the local backend takes) is no alarm."""

    name = "known-answer"

    def detect(self, evidence: Evidence, baseline) -> list[Finding]:
        answers = evidence.answers
        held = (baseline or {}).get("answers")
        settled = [
            a
            for a in answers
            if not _transient(a) and (held is None or held.get(a.key, {}).get("passed", False))
        ]
        positives = [a for a in settled if not a.miss]
        negatives = [a for a in settled if a.miss]
        if not positives:
            return []
        source, backend = positives[0].source, positives[0].backend
        if all(a.status == "no_match" for a in positives) and all(a.passed for a in negatives):
            return [
                Finding(
                    source, backend, self.name, "all-missing", BREAKING, key="goldens",
                    detail=f"all {len(positives)} known answers are now a miss",
                )
            ]  # fmt: skip
        findings = []
        for answer in positives:
            if not answer.passed:
                kind = "answer-missing" if answer.status == "no_match" else "answer-failed"
                findings.append(
                    Finding(
                        source, backend, self.name, kind, BREAKING, key=answer.key,
                        detail=f"status {answer.status}; {len(answer.problems)} field(s) missing",
                    )
                )  # fmt: skip
            recorded = (held or {}).get(answer.key, {}).get("digests", {})
            moved = [k for k, d in answer.digests.items() if k in recorded and recorded[k] != d]
            for field in sorted(moved):
                findings.append(
                    Finding(source, backend, self.name, "value-changed", DATA, key=answer.key,
                            path=field)
                )  # fmt: skip
        for answer in negatives:
            if not answer.passed:
                findings.append(
                    Finding(
                        source, backend, self.name, "control-found", NOTICE,
                        key=answer.key, detail=f"status {answer.status}",
                    )
                )  # fmt: skip
        return findings


class ShapeDetector:
    """Structure: each endpoint's answers against the recorded shape."""

    name = "shape"

    def detect(self, evidence: Evidence, baseline) -> list[Finding]:
        observations = evidence.observations
        endpoints = (baseline or {}).get("endpoints", {})
        findings = []
        for key, group in sorted(by_endpoint(observations).items()):
            shapes = [o.shape for o in group if o.shape is not None and 200 <= o.status < 300]
            if not shapes:
                continue
            source, backend = group[0].source, group[0].backend
            recorded = endpoints.get(key)
            if recorded is None or not recorded.get("shape"):
                findings.append(
                    Finding(source, backend, self.name, "new-endpoint", ADDITIVE, key=key)
                )
                continue
            for change in diff_shapes(recorded["shape"], baseline_shape(shapes)):
                findings.append(
                    Finding(
                        source, backend, self.name, change.kind,
                        BREAKING if change.breaking else ADDITIVE, key=key, path=change.path,
                    )
                )  # fmt: skip
        return findings


class ProtocolDetector:
    """How the source answers: newly required auth, statuses it never gave before, and
    headers announcing deprecation or shutdown (read later by the classifier)."""

    name = "protocol"

    def detect(self, evidence: Evidence, baseline) -> list[Finding]:
        observations = evidence.observations
        endpoints = (baseline or {}).get("endpoints", {})
        findings = []
        for key, group in sorted(by_endpoint(observations).items()):
            source, backend = group[0].source, group[0].backend
            known = set(endpoints.get(key, {}).get("statuses", []))
            for status in sorted({o.status for o in group} - known):
                if status == 401:
                    findings.append(
                        Finding(source, backend, self.name, "auth", BREAKING, key=key,
                                detail=f"status {status}")
                    )  # fmt: skip
                elif status == 403:  # a firewall or a rate block as often as an auth change
                    findings.append(
                        Finding(source, backend, self.name, "refused", NOTICE, key=key,
                                detail=f"status {status}")
                    )  # fmt: skip
                elif 400 <= status < 500 and status not in (400, 404, 429) and known:
                    findings.append(
                        Finding(source, backend, self.name, "new-status", NOTICE, key=key,
                                detail=f"status {status}")
                    )  # fmt: skip
            for header in ("deprecation", "sunset"):
                values = [o.headers[header] for o in group if header in o.headers]
                if values:
                    findings.append(
                        Finding(source, backend, self.name, header, NOTICE, key=key,
                                detail=safe(values[-1], 80))
                    )  # fmt: skip
        return findings


class ReleaseDetector:
    """The provider's release or API version moved (an expected data change, logged so a
    later break can be traced to it)."""

    name = "release"

    def detect(self, evidence: Evidence, baseline) -> list[Finding]:
        before = (baseline or {}).get("release", "")
        if not (before and evidence.release) or before == evidence.release:
            return []
        return [
            Finding(evidence.source, evidence.backend, self.name, "release-changed", DATA,
                    key="release", detail=f"{before} to {evidence.release}")
        ]  # fmt: skip


class ApiDefinitionDetector:
    """The provider's published API definition, for the operations the source calls:
    an operation or parameter gone, or a parameter newly required, warns before a known
    answer breaks; an operation marked deprecated announces a shutdown."""

    name = "api-definition"

    def detect(self, evidence: Evidence, baseline) -> list[Finding]:
        before = (baseline or {}).get("api_definition") or {}
        after = evidence.api_definition
        if not (before and after):
            return []
        out: list[Finding] = []

        def add(kind: str, severity: str, op: str, path: str = "") -> None:
            out.append(Finding(evidence.source, evidence.backend, self.name, kind, severity,
                               key=op, path=path or op))  # fmt: skip

        for op, old in sorted(before.items()):
            new = after.get(op)
            if new is None:
                add("removed-operation", BREAKING, op)
                continue
            for param, required in sorted(old["parameters"].items()):
                if param not in new["parameters"]:
                    add("removed-parameter", BREAKING, op, param)
                elif new["parameters"][param] and not required:
                    add("now-required", BREAKING, op, param)
            for param, required in sorted(new["parameters"].items()):
                if param not in old["parameters"]:
                    add("now-required" if required else "added-parameter",
                        BREAKING if required else ADDITIVE, op, param)  # fmt: skip
            if new["deprecated"] and not old["deprecated"]:
                add("deprecation", NOTICE, op)
        return out


class ReachabilityDetector:
    """Whether the source answered at all: timeouts, rate limits, server errors."""

    name = "reachability"

    def detect(self, evidence: Evidence, baseline) -> list[Finding]:
        answers = evidence.answers
        observations = evidence.observations
        findings = []
        for answer in answers:
            if _transient(answer):
                findings.append(
                    Finding(
                        answer.source, answer.backend, self.name, "unreachable", TRANSIENT,
                        key=answer.key,
                    )
                )  # fmt: skip
        for key, group in sorted(by_endpoint(observations).items()):
            errors = [o for o in group if o.status >= 500]
            if errors:
                findings.append(
                    Finding(
                        group[0].source, group[0].backend, self.name, "server-error", TRANSIENT,
                        key=key, detail=f"{len(errors)} of {len(group)} answers were 5xx",
                    )
                )  # fmt: skip
        return findings


DETECTORS: tuple[Detector, ...] = (
    KnownAnswerDetector(),
    ShapeDetector(),
    ProtocolDetector(),
    ReachabilityDetector(),
    ReleaseDetector(),
    ApiDefinitionDetector(),
)


def detect(
    evidence: Evidence,
    baseline: Mapping[str, Any] | None,
    detectors: Iterable[Detector] = DETECTORS,
) -> list[Finding]:
    """Every detector's findings for one source and backend, in a stable order."""
    findings = [f for d in detectors for f in d.detect(evidence, baseline)]
    return sorted(findings, key=lambda f: f.id)


def _transient(answer: KnownAnswer) -> bool:
    if answer.status != "error":
        return False
    return bool(_TRANSIENT.search(" ".join(answer.errors)))
