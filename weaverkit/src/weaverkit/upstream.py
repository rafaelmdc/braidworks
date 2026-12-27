"""Every call a source's provider offers, and what we decided about it (#463).

Each source keeps ``weavers/<source>_weaver/upstream.toml``::

    checked = "2026-12-23"   # when this list was last compared with the provider
    from = "https://…/openapi.yaml"

    [[call]]
    id = "GET /gene/id/{gene_ids}/dataset_report"
    summary = "Get a gene data report by GeneID"
    decision = "used"          # used | add | skip | later
    capability = "ncbi.describe_gene"

    [[call]]
    id = "GET /taxonomy/taxon/{taxon}/image"
    summary = "Get a taxonomy image by taxon"
    decision = "skip"
    reason = "images; nothing to query with"
    decided = "2026-12-23"

``weaverkit upstream`` writes it from the provider's OpenAPI definition, keeping the
decisions already made; for a provider without one, a person lists the calls from its
documentation. ``weaverkit verify`` checks every call is decided, and the weekly watch
notes calls the provider added since.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from weaverkit.watch.signals import _METHODS, _matches, _segments, _used, fit

DECISIONS = ("used", "add", "skip", "later")
STALE_AFTER_DAYS = 183
FILENAME = "upstream.toml"


@dataclass(frozen=True)
class UpstreamCall:
    id: str  # METHOD /path, as the provider names it
    summary: str
    decision: str  # used | add | skip | later; empty while undecided
    capability: str = ""  # for used: which capability makes the call
    reason: str = ""  # for skip (required) and later
    decided: str = ""  # YYYY-MM-DD
    listed: str = ""  # "by hand" for a call no definition lists; kept when regenerating


@dataclass(frozen=True)
class UpstreamIndex:
    checked: str  # YYYY-MM-DD
    source: str  # where the list was read: a definition or documentation URL
    calls: tuple[UpstreamCall, ...] = field(default_factory=tuple)


def load(path: Path) -> UpstreamIndex:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    calls = tuple(
        UpstreamCall(
            id=str(c["id"]),
            summary=str(c.get("summary", "")),
            decision=str(c.get("decision", "")),
            capability=str(c.get("capability", "")),
            reason=str(c.get("reason", "")),
            decided=str(c.get("decided", "")),
            listed=str(c.get("listed", "")),
        )
        for c in data.get("call", ())
    )
    return UpstreamIndex(str(data.get("checked", "")), str(data.get("from", "")), calls)


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # a TOML basic string is a JSON string


def write(path: Path, index: UpstreamIndex) -> None:
    lines = [
        "# Every call this source's provider offers, and what we decided about it (#463).",
        "# decision: used | add | skip (needs a reason) | later. `weaverkit upstream` rewrites",
        "# this from the provider's API definition and keeps the decisions.",
        "",
        f"checked = {_string(index.checked)}",
        f"from = {_string(index.source)}",
    ]
    for call in index.calls:
        lines += ["", "[[call]]", f"id = {_string(call.id)}", f"summary = {_string(call.summary)}"]
        lines.append(f"decision = {_string(call.decision)}")
        for name in ("capability", "reason", "decided", "listed"):
            if value := getattr(call, name):
                lines.append(f"{name} = {_string(value)}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _operations(definition: Mapping[str, Any]) -> list[tuple[str, str, list[str]]]:
    """``(id, summary, path segments)`` for every GET/POST/… operation, in order."""
    found = []
    for path, item in (definition.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in _METHODS:
            op = item.get(method)
            if isinstance(op, dict):
                summary = str(op.get("summary") or op.get("operationId") or "").strip()
                found.append((f"{method.upper()} {path}", summary[:200], _segments(path)))
    return found


def _used_by(definition: Mapping[str, Any], endpoint_keys: Iterable[str]) -> dict[str, str]:
    """Operation id → the capability whose recorded endpoint it is (most specific match)."""
    operations = _operations(definition)
    by_operation: dict[str, set[str]] = {}
    for key in endpoint_keys:
        capability = key.split(" ", 1)[0]
        for method, segments in _used([key]):
            matching = [
                (op_id, template)
                for op_id, _, template in operations
                if op_id.split(" ", 1)[0].lower() == method and _matches(template, segments)
            ]
            if matching:
                best, _ = max(matching, key=lambda m: fit(m[1], segments))
                by_operation.setdefault(best, set()).add(capability)
    return {op: ", ".join(sorted(caps)) for op, caps in by_operation.items()}


def from_definition(
    definition: Mapping[str, Any],
    endpoint_keys: Iterable[str],
    *,
    url: str,
    today: date,
    previous: UpstreamIndex | None = None,
) -> UpstreamIndex:
    """The index for a provider's definition: every operation in it, ``used`` where the
    source's recorded endpoints call it, and the decisions in ``previous`` kept."""
    used = _used_by(definition, endpoint_keys)
    kept = {c.id: c for c in (previous.calls if previous else ())}
    calls = []
    for op_id, summary, _ in _operations(definition):
        if op_id in used:
            before = kept.get(op_id)
            if before is not None and before.decision == "used":
                # a person's used decision: keep its date and reason, and any capability
                # the recording did not see, adding the ones it derived
                names = [c.strip() for c in f"{before.capability},{used[op_id]}".split(",")]
                capability = ", ".join(dict.fromkeys(n for n in names if n))
                calls.append(replace(before, summary=summary, capability=capability))
            else:
                calls.append(UpstreamCall(op_id, summary, "used", capability=used[op_id]))
        elif op_id in kept and (kept[op_id].decision != "used" or kept[op_id].decided):
            # a person's decision, a used one the recording missed included (it has a date);
            # a generated used that is no longer derived is decided again
            calls.append(replace(kept[op_id], summary=summary))
        else:
            calls.append(UpstreamCall(op_id, summary, ""))
    listed = {c.id for c in calls}
    calls += [c for c in kept.values() if c.listed and c.id not in listed]
    return UpstreamIndex(today.isoformat(), url, tuple(calls))


def problems(index: UpstreamIndex, capabilities: set[str]) -> list[str]:
    """What is wrong with an index: undecided calls, decisions missing what they need."""
    found = []
    try:
        date.fromisoformat(index.checked)
    except ValueError:
        found.append(f"checked {index.checked!r} must be a date, YYYY-MM-DD")
    seen: set[str] = set()
    for call in index.calls:
        where = f"call {call.id!r}"
        if call.id in seen:
            found.append(f"{where} is listed twice")
        seen.add(call.id)
        if not call.decision:
            found.append(f"{where} has no decision yet (used, add, skip or later)")
        elif call.decision not in DECISIONS:
            found.append(
                f"{where}: decision {call.decision!r} is not one of {', '.join(DECISIONS)}"
            )
        elif call.decision == "skip" and not call.reason:
            found.append(f"{where} is skipped without a reason")
        elif call.decision == "used":
            if not call.capability:
                found.append(f"{where} is used but names no capability")
            for name in filter(None, (c.strip() for c in call.capability.split(","))):
                if name not in capabilities:
                    found.append(f"{where} names capability {name!r}, which the spec lacks")
    return found


def stale(index: UpstreamIndex, *, today: date) -> bool:
    """Whether the list was last compared with the provider more than six months ago."""
    try:
        return (today - date.fromisoformat(index.checked)).days > STALE_AFTER_DAYS
    except ValueError:
        return True


def removed_calls(definition: Mapping[str, Any], index: UpstreamIndex) -> list[str]:
    """Calls we use that the provider's definition no longer offers (hand-listed calls
    were never in it, so they are not counted)."""
    offered = {op_id for op_id, _, _ in _operations(definition)}
    return [
        c.id for c in index.calls
        if c.decision == "used" and not c.listed and c.id not in offered
    ]  # fmt: skip


def new_calls(definition: Mapping[str, Any], index: UpstreamIndex) -> list[str]:
    """Operations the provider offers that the index does not list yet."""
    listed = {c.id for c in index.calls}
    return [op_id for op_id, _, _ in _operations(definition) if op_id not in listed]
