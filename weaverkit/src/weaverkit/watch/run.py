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

from braidworks.core.localdata import status_of
from braidworks.core.observe import Observation
from braidworks.core.releases import (
    GONE,
    NEWER,
    UNKNOWN,
    UNPUBLISHED,
    check_downloads,
    check_releases,
)

from weaverkit.spec import WeaverSpec, load_spec
from weaverkit.upstream import load as load_index
from weaverkit.upstream import new_calls, removed_calls
from weaverkit.watch import baseline as baselines
from weaverkit.watch.classify import Verdict, classify, history_from_rows
from weaverkit.watch.detectors import detect
from weaverkit.watch.issues import Action
from weaverkit.watch.model import (
    ADDITIVE,
    BREAKING,
    DATA,
    NOTICE,
    Evidence,
    Finding,
    KnownAnswer,
    Run,
    safe,
)
from weaverkit.watch.probes import probe_goldens
from weaverkit.watch.signals import (
    api_surface,
    fetch_text,
    load_definitions,
    parse_release,
    release_from_headers,
)


@dataclass
class SourceResult:
    """What one source's backend did in a run."""

    source: str
    backend: str
    answers: list[KnownAnswer] = field(default_factory=list)
    observations: list[Observation] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    baseline_recorded: bool = False
    release: str = ""
    pinned: str = ""  # local data: the release this repository names
    downloads: int = 0  # local data: how many of its files' addresses could be checked
    api_definition: dict[str, Any] = field(default_factory=dict)
    signal_errors: list[str] = field(default_factory=list)
    new_calls: list[str] = field(default_factory=list)  # in the provider's API, not upstream.toml
    removed_calls: list[str] = field(default_factory=list)  # used, but gone from the provider's API

    def to_json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "backend": self.backend,
            "answers": [a.to_json() for a in self.answers],
            "observations": len(self.observations),
            "findings": [f.to_json() for f in self.findings],
            "baseline_recorded": self.baseline_recorded,
            "release": self.release,
            "pinned": self.pinned,
            "downloads": self.downloads,
            "api_operations": len(self.api_definition),
            "signal_errors": self.signal_errors,
            "new_calls": self.new_calls,
            "removed_calls": self.removed_calls,
        }


def api_backends(spec: WeaverSpec) -> list[str]:
    """The backends a spec declares a request policy for (the ones that call an API),
    leaving out any it retired: a source that shut down is not watched (#461)."""
    return [b for b in sorted(spec.backend_policies) if not _retired(spec, b)]


def _retired(spec: Any, backend: str) -> bool:
    return any(not r.backends or backend in r.backends for r in getattr(spec, "retired", ()))


async def watch_backend(
    weaver: Any,
    spec: WeaverSpec,
    backend: str,
    *,
    baseline: dict[str, Any] | None,
    extra: Sequence[Observation] = (),
    include_mocks: bool = False,
    index_path: Path | None = None,
) -> SourceResult:
    """Probe one backend and compare what came back with its baseline."""
    answers, observations = await probe_goldens(weaver, spec, backend, include_mocks=include_mocks)
    source = weaver.MANIFEST.weaver_id
    observations += [o for o in extra if o.source == source and o.backend == backend]
    result = SourceResult(source, backend, answers, observations)
    watch_spec = spec.watch if spec.watch and spec.watch.backend == backend else None
    used = set((baseline or {}).get("endpoints", {})) | {o.key for o in observations}
    gather_signals(result, watch_spec, sorted(used), index_path=index_path)
    evidence = Evidence(
        source, backend, tuple(answers), tuple(observations),
        release=result.release, api_definition=result.api_definition,
        errors=tuple(result.signal_errors),
    )  # fmt: skip
    result.findings = (
        detect(evidence, baseline)
        + [
            Finding(source, backend, "upstream-index", "new-call", ADDITIVE, key=safe(call, 200))
            for call in result.new_calls  # logged: someone decides used, add, skip or later
        ]
        + [
            Finding(source, backend, "upstream-index", "removed-call", NOTICE, key=safe(call, 200))
            for call in result.removed_calls  # a call we use left the provider's definition
        ]
    )
    return result


def gather_signals(
    result: SourceResult,
    watch: Any,
    endpoint_keys: Sequence[str],
    *,
    index_path: Path | None = None,
) -> None:
    """Read the provider's release and API definition, as its ``[watch]`` table says.
    A signal that cannot be read is noted in the summary, never judged: it is ours to
    fix (a moved URL), not the source's answers."""
    if watch is None:
        return
    if watch.version_header:
        result.release = release_from_headers(result.observations, watch.version_header)
    if watch.version_url:
        try:
            result.release = parse_release(fetch_text(watch.version_url))
        except Exception as exc:  # noqa: BLE001 - a signal never stops the run
            result.signal_errors.append(f"version: {type(exc).__name__}")
    if watch.openapi_urls:
        try:
            definition = load_definitions(watch.openapi_urls)
            result.api_definition = api_surface(definition, endpoint_keys)
            if index_path is not None and index_path.is_file():  # calls not yet decided on
                index = load_index(index_path)
                result.new_calls = new_calls(definition, index)
                result.removed_calls = removed_calls(definition, index)
        except Exception as exc:  # noqa: BLE001 - a signal never stops the run
            result.signal_errors.append(f"api definition: {type(exc).__name__}")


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
                    weaver, spec, backend, baseline=baselines.load(path), extra=extra,
                    index_path=Path(weavers) / f"{source}_weaver" / "upstream.toml",
                )  # fmt: skip
                if record_baselines:
                    baselines.record(
                        path, result.observations, date, result.answers,
                        release=result.release, api_definition=result.api_definition,
                    )  # fmt: skip
                    result.baseline_recorded = True
                    result.findings = []
                results.append(result)
        finally:
            aclose = getattr(weaver, "aclose", None)
            if aclose is not None:
                await aclose()
    return results


def watch_local(
    providers: Mapping[str, Any], specs: Mapping[str, Any] | None = None
) -> list[SourceResult]:
    """Each local-data source's newest upstream release (#458), one result per source.

    Only a source whose release this repository names (GTDB's default, FAPROTAX's bundled
    file) can give a finding: a newer one needs a change here. The others get the newest
    at every ``braidworks setup``, so theirs is listed and never an issue.

    The files each source's setup downloads are looked for too (#572): one that is gone
    breaks the source's setup."""
    specs = specs or {}
    providers = {
        name: provider
        for name, provider in providers.items()
        if name not in specs or not _retired(specs[name], "local")
    }
    items = [
        (provider, dataset, status_of(dataset, dataset.default_path()))
        for provider in providers.values()
        for dataset in provider.datasets()
    ]
    results: dict[str, SourceResult] = {}
    for check in check_releases(items):
        if check.state == UNPUBLISHED or check.source in results:
            continue
        result = results[check.source] = SourceResult(check.source, "local")
        result.release, result.pinned = safe(check.latest, 40), safe(check.pinned, 40)
        if not check.latest:
            result.signal_errors.append(f"latest release: {check.detail}")
        elif check.pinned_state == NEWER:
            result.findings.append(
                Finding(check.source, "local", "local-release", "new-release", DATA,
                        key="release", detail=f"{result.pinned} to {result.release}")
            )  # fmt: skip
    for name, provider in providers.items():
        for check in check_downloads(provider):
            result = results.setdefault(name, SourceResult(name, "local"))
            where = safe(f"{check.dataset} {check.input}")
            if check.state == UNKNOWN:
                result.signal_errors.append(f"download {where}: {safe(check.detail, 60)}")
                continue
            result.downloads += 1
            if check.state == GONE:
                result.findings.append(
                    Finding(name, "local", "local-download", "download-gone", BREAKING,
                            key=where, detail=safe(check.detail, 60))
                )  # fmt: skip
    return list(results.values())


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
        if not r.baseline_recorded and (r.backend != "local" or r.release or r.downloads)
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
    for r in (r for r in results if r.backend != "local"):
        passed = sum(a.passed for a in r.answers)
        breaking = [f for f in r.findings if f.severity == BREAKING]
        other = len(r.findings) - len(breaking)
        verdict = "recorded" if r.baseline_recorded else decided.get((r.source, r.backend), "—")
        lines.append(
            f"| {r.source} | {r.backend} | {verdict} | {passed}/{len(r.answers)} "
            f"| {len(r.observations)} | {len(breaking)} | {other} |"
        )
    local = [r for r in results if r.backend == "local" and r.release]
    if local:
        lines += ["", "### Local data: newest releases upstream", "",
                  "| Source | Newest | Used here |", "| --- | --- | --- |"]  # fmt: skip
        lines += [f"| {r.source} | {r.release} | {r.pinned or '—'} |" for r in local]
    notes = [f"{r.source}: {e}" for r in results for e in r.signal_errors]
    if notes:
        lines += ["", "### Signals not read", ""] + [f"- {n}" for n in notes]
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
            lines.append(
                safe(f"[{f.severity}] {f.source}:{f.backend} {f.kind}{where} @ {f.key}{note}", 400)
            )
        lines.append("```")
    return "\n".join(lines) + "\n"
