"""One watch run: probe each source, compare with its baseline, report (#456).

Step 1a stops at findings and a summary; the classifier (verdicts) and the issue sink
come in step 1b and read the JSON report this writes.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from braidworks.core.observe import Observation

from weaverkit.spec import WeaverSpec, load_spec
from weaverkit.watch import baseline as baselines
from weaverkit.watch.classify import Verdict, classify, history_from_rows
from weaverkit.watch.detectors import detect
from weaverkit.watch.issues import Action
from weaverkit.watch.model import BREAKING, Finding, KnownAnswer, Run
from weaverkit.watch.probes import probe_goldens


@dataclass
class SourceResult:
    """What one source's backend did in a run."""

    source: str
    backend: str
    answers: list[KnownAnswer] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    baseline_recorded: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "backend": self.backend,
            "answers": [a.to_json() for a in self.answers],
            "observations": len(self.observations),
            "findings": [f.to_json() for f in self.findings],
            "baseline_recorded": self.baseline_recorded,
        }


def api_backends(spec: WeaverSpec) -> list[str]:
    """The backends a spec declares a request policy for: the ones that call an API."""
    return sorted(spec.backend_policies)


async def watch_backend(
    weaver: Any,
    spec: WeaverSpec,
    backend: str,
    *,
    baseline: dict[str, Any] | None,
    extra: Sequence[Observation] = (),
    include_mocks: bool = False,
) -> SourceResult:
    """Probe one backend and compare what came back with its baseline."""
    answers, observations = await probe_goldens(weaver, spec, backend, include_mocks=include_mocks)
    source = weaver.MANIFEST.weaver_id
    observations += [o for o in extra if o.source == source and o.backend == backend]
    result = SourceResult(source, backend, answers, observations)
    result.findings = detect(answers, observations, baseline)
    return result


def build_weaver(source: str) -> Any:
    """The source's zero-config weaver (every backend wired; keyless APIs usable)."""
    factory = importlib.import_module(f"{source}_weaver.factory")
    return getattr(factory, f"build_{source}_weaver")()


async def watch(
    weavers: Path,
    sources: Sequence[str],
    *,
    extra: Sequence[Observation] = (),
    record_baselines: bool = False,
    date: str = "",
) -> list[SourceResult]:
    """Watch each source's API backends; with ``record_baselines``, write what came back
    into the baselines instead of judging it."""
    results = []
    for source in sources:
        spec = load_spec(Path(weavers) / f"{source}_weaver" / "weaver.spec.toml")
        weaver = build_weaver(source)
        try:
            for backend in api_backends(spec):
                path = baselines.baseline_path(weavers, source, backend)
                result = await watch_backend(
                    weaver, spec, backend, baseline=baselines.load(path), extra=extra
                )
                if record_baselines:
                    baselines.record(path, result.observations, date, result.answers)
                    result.baseline_recorded = True
                    result.findings = []
                results.append(result)
        finally:
            aclose = getattr(weaver, "aclose", None)
            if aclose is not None:
                await aclose()
    return results


def decide(
    results: Sequence[SourceResult], rows: Sequence[Mapping[str, str]], run: Run
) -> list[Verdict]:
    """Each backend's verdict, from its findings and the source's earlier verdicts in the
    drift log (this run's own rows left out)."""
    return [
        classify(
            r.source, r.backend, r.findings, history_from_rows(rows, r.source, exclude_run=run.id)
        )
        for r in results
        if not r.baseline_recorded
    ]


def summary(
    run: Run,
    results: Sequence[SourceResult],
    verdicts: Sequence[Verdict] = (),
    actions: Sequence[Action] = (),
) -> str:
    """The run as markdown, for the job summary: per source, its verdict and findings."""
    decided = {(v.source, v.backend): v.verdict for v in verdicts}
    lines = [
        f"## Upstream watch · {run.date} · run {run.id}",
        "",
        "| Source | Backend | Verdict | Known answers | Answers seen | Breaking | Other findings |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        passed = sum(a.passed for a in r.answers)
        breaking = [f for f in r.findings if f.severity == BREAKING]
        other = len(r.findings) - len(breaking)
        verdict = "recorded" if r.baseline_recorded else decided.get((r.source, r.backend), "—")
        lines.append(
            f"| {r.source} | {r.backend} | {verdict} | {passed}/{len(r.answers)} "
            f"| {len(r.observations)} | {len(breaking)} | {other} |"
        )
    if actions:
        lines += ["", "### Issues", ""] + [f"- {a.line()}" for a in actions]
        for a in actions:
            if a.dry_run and a.body:
                lines += ["", f"<details><summary>The issue for {a.source}</summary>", "",
                          a.body, "</details>"]  # fmt: skip
    detail = [f for r in results for f in r.findings]
    if detail:
        lines += ["", "### Findings", "", "```"]
        for f in detail:
            where = f" {f.path}" if f.path else ""
            note = f" — {f.detail}" if f.detail else ""
            lines.append(f"[{f.severity}] {f.source}:{f.backend} {f.kind}{where} @ {f.key}{note}")
        lines.append("```")
    return "\n".join(lines) + "\n"
