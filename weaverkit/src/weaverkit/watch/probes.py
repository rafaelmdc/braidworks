"""Probes: ask a source things and record what came back (#456).

``probe_goldens`` runs a source's spec goldens against a live backend, with the
recorder on: each golden becomes a :class:`KnownAnswer` (a positive control, or a
negative one for ``miss = true``), and every request it sent becomes an
:class:`~braidworks.core.observe.Observation`. The pytest live suites add their own
observations through ``BRAIDWORKS_OBSERVE_DIR`` (``load_observations``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from braidworks.core.observe import Observation, observe

from weaverkit.conformance import run_golden
from weaverkit.spec import WeaverSpec
from weaverkit.watch.model import KnownAnswer

_MAX_TEXT = 160  # error and problem text is cut short: it can carry upstream text


class _Capture:
    """The weaver, keeping the last result ``run_golden`` got (its status and errors)."""

    def __init__(self, weaver: Any) -> None:
        self._weaver = weaver
        self.result: Any = None

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.result = await self._weaver.execute(*args, **kwargs)
        return self.result


def _served_by(weaver: Any, capability: str, backend: str) -> bool:
    cap = weaver.MANIFEST.capability(capability)
    return cap is not None and (not cap.backends or backend in cap.backends)


async def probe_goldens(
    weaver: Any,
    spec: WeaverSpec,
    backend: str,
    *,
    include_mocks: bool = False,
) -> tuple[list[KnownAnswer], list[Observation]]:
    """Run each golden the backend serves; its known answers and the traffic it caused."""
    observations: list[Observation] = []
    answers: list[KnownAnswer] = []
    source = weaver.MANIFEST.weaver_id
    with observe(observations.append, include_mocks=include_mocks):
        for golden in spec.golden:
            if not _served_by(weaver, golden.capability, backend):
                continue
            capture = _Capture(weaver)
            try:
                problems = await run_golden(capture, spec, golden, backend=backend)
            except Exception as exc:  # noqa: BLE001 - a crash is a result to report
                problems = [f"raised {type(exc).__name__}"]
            answers.append(_judge(source, backend, golden, capture.result, problems))
    return answers, observations


def _judge(source: str, backend: str, golden: Any, result: Any, problems: list[str]) -> KnownAnswer:
    """A live known answer. Upstream values move (counts grow, lists change), so live it
    holds when the source answers and produces every expected field; each field's value
    is kept as a digest, to tell later whether it moved. Exact values are for the
    offline conformance run, against fixtures."""
    status = result.status.value if result is not None else "error"
    errors = tuple(e[:_MAX_TEXT] for e in (result.errors if result is not None else ()))
    if golden.miss or result is None or status != "ok":
        return KnownAnswer(
            source, backend, golden.capability, dict(golden.input), golden.miss, status,
            passed=not problems, problems=tuple(p[:_MAX_TEXT] for p in problems), errors=errors,
        )  # fmt: skip
    got = {s.type_id: s.value for s in result.strands}
    missing, digests = [], {}
    for key in golden.expect:
        field = key if key in got else key.removesuffix(".total")
        if field not in got or got[field] in (None, "", [], {}):
            missing.append(key)
        else:
            digests[key] = _digest(got[field])
    return KnownAnswer(
        source, backend, golden.capability, dict(golden.input), False, status,
        passed=not missing, problems=tuple(missing), errors=errors, digests=digests,
    )  # fmt: skip


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def load_observations(folder: Path, sources: Iterable[str] | None = None) -> list[Observation]:
    """The observations the live pytest suites wrote to ``folder`` (JSON lines)."""
    wanted = set(sources) if sources is not None else None
    out = []
    for path in sorted(Path(folder).glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            observation = Observation.from_json(json.loads(line))
            if wanted is None or observation.source in wanted:
                out.append(observation)
    return out
