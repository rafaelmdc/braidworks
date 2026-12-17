"""Versioned canonical JSON identities; never stringify unsupported input values."""

import json
import math
from typing import Any

CODEC_VERSION = 1


def validate_json(value: Any) -> None:
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return
    if type(value) is list:
        for item in value:
            validate_json(item)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            validate_json(item)
        return
    raise TypeError(f"Unsupported JSON value: {type(value).__name__}")


_IMMUTABLE = (str, int, float, bool, type(None))


def copy_json(value: Any) -> Any:
    """A deep copy of plain JSON data (dicts, lists, tuples, scalars).

    Same result as ``copy.deepcopy`` for such data, several times faster: it skips the
    memo bookkeeping that only objects with shared or cyclic references need. Anything
    else falls back to ``deepcopy``.
    """
    kind = type(value)
    if kind is dict:
        return {key: copy_json(item) for key, item in value.items()}
    if kind is list:
        return [copy_json(item) for item in value]
    if kind in _IMMUTABLE:
        return value
    if kind is tuple:
        return tuple(copy_json(item) for item in value)
    from copy import deepcopy

    return deepcopy(value)


def canonical_json(value: Any) -> str:
    validate_json(value)
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def decode_json(payload: str) -> Any:
    value = json.loads(payload)
    validate_json(value)
    return value
