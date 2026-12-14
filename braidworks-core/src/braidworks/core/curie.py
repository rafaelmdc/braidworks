"""Write identifier values as CURIEs (``prefix:local_id``) from each type's standard.

Domain-neutral: the prefixes come from the installed weavers' manifests
(:class:`~braidworks.core.capability.TypeStandard`); this module only joins strings.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from braidworks.core.capability import TypeStandard
from braidworks.core.listing import Listing

# Row bookkeeping columns: what the user typed and where it sits are never prefixed.
_ROW_COLUMNS = frozenset({"input", "row", "parent", "status", "missing", "why_missing"})


def curie(prefix: str, value: Any) -> Any:
    """``prefix:value``; lists element-wise; values already carrying the prefix,
    empty values and structured values are returned unchanged."""
    if not prefix or value is None:
        return value
    if isinstance(value, Listing):  # keep the list's true size ("25 of 321")
        return Listing(
            [curie(prefix, item) for item in value], total=value.total, complete=value.complete
        )
    if isinstance(value, list):
        return [curie(prefix, item) for item in value]
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return value
    text = str(value)
    if not text or text.lower().startswith(prefix.lower() + ":"):
        return value
    return f"{prefix}:{text}"


def curie_row(row: Mapping[str, Any], standards: Mapping[str, TypeStandard]) -> dict[str, Any]:
    """A copy of ``row`` with every value of a prefixed type written as a CURIE."""
    out = dict(row)
    for key, value in row.items():
        standard = standards.get(key)
        if key in _ROW_COLUMNS or standard is None or standard.text or not standard.prefix:
            continue
        out[key] = curie(standard.prefix, value)
    return out
