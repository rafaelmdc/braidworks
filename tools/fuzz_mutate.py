"""Seeded mutations for the fuzz benchmark (#530): messy inputs and broken responses.

Standard library only, so the same file runs in each tool's own environment (it is
imported by ``silent_inject.py``). Every mutation takes a ``random.Random``; the same
seed gives the same mutation, so a failing case can be replayed.

Text kinds (inputs a person or a spreadsheet produces):
    typo, case, whitespace, invisible, lookalike, excel, truncate, punctuation, wrong_type
Response kinds (an upstream that changed or broke):
    drop, rename, retype, truncate_list, nest, null (valid JSON, changed);
    malformed, content_type, status (not a usable answer)
"""

from __future__ import annotations

import json
import random
from typing import Any

TEXT_KINDS = (
    "typo", "case", "whitespace", "invisible", "lookalike", "excel", "truncate",
    "punctuation", "wrong_type",
)  # fmt: skip
RESPONSE_KINDS = (
    "drop", "rename", "retype", "truncate_list", "nest", "null",
    "malformed", "content_type", "status",
)  # fmt: skip

_INVISIBLE = ("\u200b", "\u00a0", "\ufeff", "\u200d", "\u2060")
INVISIBLE_STRIP = {ord(c): None for c in _INVISIBLE}
# Latin letters and the Cyrillic or Greek letters that look the same.
_LOOKALIKE = {"a": "\u0430", "e": "\u0435", "o": "\u043e", "c": "\u0441", "p": "\u0440",
              "x": "\u0445", "i": "\u0456", "A": "\u0391", "B": "\u0392", "E": "\u0395",
              "P": "\u03a1", "T": "\u03a4", "O": "\u039f"}  # fmt: skip
_MONTHS = {"SEPT": "Sep", "SEP": "Sep", "MARCH": "Mar", "MAR": "Mar", "DEC": "Dec",
           "OCT": "Oct", "APR": "Apr", "FEB": "Feb", "NOV": "Nov"}  # fmt: skip


def _excel(text: str, rng: random.Random) -> str:
    """What a spreadsheet makes of the value: a gene symbol like SEPT2 becomes the date
    "2-Sep"; anything else gains a stray ".0", a leading apostrophe or a "(1)" copy mark."""
    for prefix, month in _MONTHS.items():
        rest = text.upper().removeprefix(prefix)
        if rest != text.upper() and rest.isdigit():
            return f"{int(rest)}-{month}"
    return rng.choice((text + ".0", "'" + text, text + " (1)"))


def mutate_text(text: str, kind: str, rng: random.Random) -> Any:
    """``text`` as a person or a spreadsheet might really give it."""
    if kind == "typo":
        i = rng.randrange(len(text))
        op = rng.choice(("swap", "drop", "insert", "replace")) if len(text) > 1 else "insert"
        if op == "swap" and i < len(text) - 1:
            return text[:i] + text[i + 1] + text[i] + text[i + 2 :]
        if op == "drop":
            return text[:i] + text[i + 1 :]
        letter = rng.choice("abcdefghijklmnopqrstuvwxyz")
        if op == "replace" and text[i].lower() != letter:
            return text[:i] + letter + text[i + 1 :]
        return text[:i] + letter + text[i:]
    if kind == "case":
        options = [t for t in (text.lower(), text.upper(), text.swapcase()) if t != text]
        return rng.choice(options) if options else text + " "
    if kind == "whitespace":
        return rng.choice((" " + text, text + " ", "\t" + text + "\n", text.replace(" ", "  ")
                           if " " in text else text + "  "))  # fmt: skip
    if kind == "invisible":
        i = rng.randrange(len(text) + 1)
        return text[:i] + rng.choice(_INVISIBLE) + text[i:]
    if kind == "lookalike":
        spots = [i for i, c in enumerate(text) if c in _LOOKALIKE]
        if not spots:
            return text + "\u0435"
        i = rng.choice(spots)
        return text[:i] + _LOOKALIKE[text[i]] + text[i + 1 :]
    if kind == "excel":
        return _excel(text, rng)
    if kind == "truncate":
        return text[: rng.randrange(1, len(text))] if len(text) > 1 else ""
    if kind == "punctuation":
        return rng.choice((text + ".", text + ";", f'"{text}"', text + ",", f"({text})"))
    if kind == "wrong_type":
        return rng.choice((42, 3.5, None, True, [text], {"value": text}))
    raise ValueError(f"unknown text mutation {kind!r}")


# --------------------------------------------------------------------------- responses


def _paths(value: Any, path: tuple = ()) -> list[tuple]:
    """Every location inside a JSON value (keys and list indexes)."""
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            found.append(path + (key,))
            found += _paths(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.append(path + (index,))
            found += _paths(child, path + (index,))
    return found


def _parent(root: Any, path: tuple) -> Any:
    for step in path[:-1]:
        root = root[step]
    return root


def _retype(value: Any, rng: random.Random) -> Any:
    if isinstance(value, str):
        return rng.choice((len(value), [value], {"value": value}))
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return {"items": value}
    if isinstance(value, dict):
        return list(value.values())
    return "null"


def _mutate_json(data: Any, kind: str, rng: random.Random) -> Any:
    keyed = [p for p in _paths(data) if isinstance(_parent(data, p), dict)]
    lists = [()] if isinstance(data, list) else []
    lists += [p for p in _paths(data) if isinstance(_value(data, p), list)]
    if kind == "truncate_list":
        long = [p for p in lists if len(_value(data, p)) >= 2]
        if long or lists:
            target = rng.choice(long or lists)
            items = _value(data, target)
            keep = rng.randrange(1, len(items)) if len(items) >= 2 else 0
            return _set(data, target, items[:keep])
        kind = "drop"
    if not keyed:  # a bare list or scalar: wrap it, the only change left
        return {"data": data}
    path = rng.choice(keyed)
    parent, key = _parent(data, path), path[-1]
    if kind == "drop":
        del parent[key]
    elif kind == "rename":
        parent[key + rng.choice(("_v2", "Id", "s", "_"))] = parent.pop(key)
    elif kind == "retype":
        parent[key] = _retype(parent[key], rng)
    elif kind == "nest":
        parent[key] = rng.choice(({"value": parent[key]}, [parent[key]]))
    elif kind == "null":
        parent[key] = None
    else:
        raise ValueError(f"unknown response mutation {kind!r}")
    return data


def _value(root: Any, path: tuple) -> Any:
    for step in path:
        root = root[step]
    return root


def _set(root: Any, path: tuple, value: Any) -> Any:
    if not path:
        return value
    _parent(root, path)[path[-1]] = value
    return root


_ODD_STATUSES = (204, 301, 400, 401, 403, 404, 408, 410, 418, 429, 500, 502, 503)


def mutate_response(
    status: int, content_type: str, body: str, kind: str, rng: random.Random
) -> tuple[int, str, str]:
    """One upstream response, broken one way: ``(status, content type, body)``."""
    if kind == "malformed":
        cut = rng.randrange(1, max(2, len(body)))
        return status, content_type, body[:cut] + rng.choice(("", "}", "\x00", "<"))
    if kind == "content_type":
        return (
            status,
            "text/html; charset=utf-8",
            rng.choice(("<html><body><h1>Service unavailable</h1></body></html>", body)),
        )
    if kind == "status":
        return rng.choice([s for s in _ODD_STATUSES if s != status]), content_type, body
    try:
        data = json.loads(body)
    except ValueError:
        return status, content_type, body[: len(body) // 2]  # not JSON: cut it instead
    return status, content_type, json.dumps(_mutate_json(data, kind, rng))
