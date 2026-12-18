"""Shared source-local response shape checks; no transport or domain selection."""

from typing import Any

from braidworks.core import InvalidResponse

__all__ = ["InvalidResponse", "_object", "_rows"]


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InvalidResponse(f"UniProt {label} must be an object")
    return value


def _rows(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise InvalidResponse(f"UniProt {label} must be an object list")
    return value
