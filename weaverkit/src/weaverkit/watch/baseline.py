"""Recorded baselines: what each endpoint's answers looked like, kept in the repo (#456).

One file per source and backend, ``weavers/<source>_weaver/watch/<backend>.json``::

    {"version": 1, "recorded": "2026-12-19",
     "endpoints": {"<capability> <METHOD> <host><path>": {
         "statuses": [200, 404], "samples": 12, "shape": {...}}}}

Baselines change only through ``weaverkit watch --record`` and a reviewed PR, never by
a weekly job, so a change is always a readable diff.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from braidworks.core.observe import Observation

from weaverkit.watch.model import KnownAnswer
from weaverkit.watch.shapes import baseline_shape, merge

VERSION = 1


def baseline_path(weavers: Path, source: str, backend: str) -> Path:
    return Path(weavers) / f"{source}_weaver" / "watch" / f"{backend}.json"


def load(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if data.get("version") == VERSION else None


def by_endpoint(observations: Iterable[Observation]) -> dict[str, list[Observation]]:
    grouped: dict[str, list[Observation]] = defaultdict(list)
    for observation in observations:
        grouped[observation.key].append(observation)
    return dict(grouped)


def endpoint_entry(
    observations: list[Observation], previous: dict[str, Any] | None = None
) -> dict[str, Any]:
    """One endpoint's baseline: its statuses and the shape of its successful answers,
    merged with what was recorded before (so samples add up over runs)."""
    shapes = [o.shape for o in observations if o.shape is not None and 200 <= o.status < 300]
    if previous and previous.get("shape"):
        shapes.insert(0, previous["shape"])
    statuses = sorted({o.status for o in observations} | set((previous or {}).get("statuses", [])))
    samples = len(observations) + (previous or {}).get("samples", 0)
    entry: dict[str, Any] = {"statuses": statuses, "samples": samples}
    shape = _merge_with_previous(shapes, bool(previous and previous.get("shape")))
    if shape:
        entry["shape"] = shape
    return entry


def _merge_with_previous(shapes: list[dict[str, Any]], has_previous: bool) -> dict[str, Any]:
    if not shapes:
        return {}
    if not has_previous:
        return baseline_shape(shapes)
    # the previous baseline already carries ``required``; new samples narrow it
    previous, new = shapes[0], baseline_shape(shapes[1:]) if len(shapes) > 1 else None
    if new is None:
        return previous
    return merge(previous, new)


def record(
    path: Path,
    observations: Iterable[Observation],
    date: str,
    answers: Iterable[KnownAnswer] = (),
    *,
    release: str = "",
    api_definition: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge ``observations`` into the baseline at ``path`` and write it, with which known
    answers held (only those are judged later)."""
    current = load(path) or {"version": VERSION, "endpoints": {}}
    endpoints = dict(current["endpoints"])
    for key, group in sorted(by_endpoint(observations).items()):
        endpoints[key] = endpoint_entry(group, endpoints.get(key))
    held = dict(current.get("answers", {}))
    for answer in answers:
        held[answer.key] = {
            "miss": answer.miss,
            "passed": answer.passed,
            "digests": dict(sorted(answer.digests.items())),
        }
    data = {
        "version": VERSION,
        "recorded": date,
        "answers": dict(sorted(held.items())),
        "endpoints": dict(sorted(endpoints.items())),
    }
    if release or current.get("release"):
        data["release"] = release or current["release"]
    if api_definition or current.get("api_definition"):
        data["api_definition"] = api_definition or current["api_definition"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return data
