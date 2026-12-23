"""Baseline shapes, merged over samples, and their diff (#456).

A baseline shape is the response shapes ``braidworks.core.observe`` records, merged, plus
``required``: the fields present in *every* sample. Only a required field going missing
is a removal, so an optional field that a run happens not to return is no alarm. A
field's type is judged as a set: a new type besides the old ones widens it (additive), a
type with no overlap retypes it (breaking). Null gaining a value widens; an empty list
in the baseline says nothing about its items.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

BREAKING = ("removed", "retyped")
ADDITIVE = ("added", "widened")


@dataclass(frozen=True)
class ShapeChange:
    kind: str  # removed | retyped | added | widened
    path: str  # rows[].name, {*}.n (a map's values), result

    @property
    def breaking(self) -> bool:
        return self.kind in BREAKING


def _types(shape: Mapping[str, Any] | None) -> set[str]:
    if not shape:
        return set()
    kind = shape.get("type", [])
    return {kind} if isinstance(kind, str) else set(kind)


def _type_value(types: set[str]) -> str | list[str]:
    ordered = sorted(types)
    return ordered[0] if len(ordered) == 1 else ordered


def baseline_shape(samples: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """One shape for many samples, with ``required`` on every object: the properties
    present in all of the samples that were objects."""
    merged: dict[str, Any] | None = None
    for sample in samples:
        merged = merge(merged, _with_required(sample))
    return merged or {}


def _with_required(shape: Mapping[str, Any]) -> dict[str, Any]:
    out = {
        k: v for k, v in shape.items() if k not in ("properties", "items", "additionalProperties")
    }
    if "properties" in shape:
        out["properties"] = {k: _with_required(v) for k, v in shape["properties"].items()}
        out["required"] = list(shape.get("required", sorted(shape["properties"])))
    if "items" in shape:
        out["items"] = _with_required(shape["items"])
    if "additionalProperties" in shape:
        out["additionalProperties"] = _with_required(shape["additionalProperties"])
    return out


def merge(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> dict[str, Any]:
    """Two baseline shapes as one: types unioned, ``required`` intersected."""
    if a is None:
        return dict(b or {})
    if b is None:
        return dict(a)
    out: dict[str, Any] = {"type": _type_value(_types(a) | _types(b))}
    if "properties" in a or "properties" in b:
        pa, pb = a.get("properties", {}), b.get("properties", {})
        out["properties"] = {
            name: merge(pa.get(name), pb.get(name)) for name in sorted(set(pa) | set(pb))
        }
        # required only where both sides were objects with properties
        if "properties" in a and "properties" in b:
            out["required"] = sorted(set(a.get("required", [])) & set(b.get("required", [])))
        else:
            out["required"] = list((a if "properties" in a else b).get("required", []))
    for key in ("items", "additionalProperties"):
        if key in a or key in b:
            out[key] = merge(a.get(key), b.get(key))
    return out


def diff_shapes(
    baseline: Mapping[str, Any], observed: Mapping[str, Any], path: str = ""
) -> list[ShapeChange]:
    """How ``observed`` differs from ``baseline``, field by field."""
    changes: list[ShapeChange] = []
    old, new = _types(baseline), _types(observed)
    if "number" in old:  # a whole number is a number: JSON writes 1.0 as 1
        new = {"number" if t == "integer" else t for t in new}
    here = path or "(root)"
    if old and new and not (new <= old):
        numbers = {"integer", "number"}
        if (
            old == {"null"}
            or (new - old) == {"null"}
            or (old & new)
            or (old & numbers and new & numbers)
        ):
            changes.append(ShapeChange("widened", here))
        else:
            changes.append(ShapeChange("retyped", here))
            return changes  # a different kind of value: nothing below compares
    if "properties" in baseline and "properties" in observed:
        old_props, new_props = baseline["properties"], observed["properties"]
        for name in baseline.get("required", []):
            if name not in new_props:
                changes.append(ShapeChange("removed", _join(path, name)))
        for name in sorted(new_props):
            if name not in old_props:
                changes.append(ShapeChange("added", _join(path, name)))
            else:
                changes += diff_shapes(old_props[name], new_props[name], _join(path, name))
    elif _only(baseline, "properties") and "additionalProperties" in observed:
        changes.append(ShapeChange("retyped", here))  # fixed fields became a map
    elif _only(baseline, "additionalProperties") and "properties" in observed:
        changes.append(ShapeChange("retyped", here))  # a map became fixed fields
    elif "additionalProperties" in baseline and "additionalProperties" in observed:
        changes += diff_shapes(
            baseline["additionalProperties"], observed["additionalProperties"], _join(path, "{*}")
        )
    if "items" in baseline and "items" in observed:
        changes += diff_shapes(baseline["items"], observed["items"], f"{path}[]" if path else "[]")
    return changes


def _only(shape: Mapping[str, Any], kind: str) -> bool:
    """The baseline saw only this structure (a map or fixed fields), never the other."""
    other = "additionalProperties" if kind == "properties" else "properties"
    return kind in shape and other not in shape


def _join(path: str, name: str) -> str:
    return f"{path}.{name}" if path else name
