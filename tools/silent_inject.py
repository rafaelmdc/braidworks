"""Replay recorded upstream responses to any Python HTTP client, with one fault applied.

Used by the silent-failure benchmark (#433, ``tools/benchmark_silent.py``). It patches
the transport layer of ``requests`` and ``httpx`` (sync and async), so every tool under
test sees the same upstream without knowing it is not the real one:

- ``record``: real requests go out; each response is stored in a cassette.
- ``replay``: responses come from the cassette; a request the cassette lacks gets a 599
  and is listed in ``unrecorded`` (the run is then invalid, not a tool failure).

A fault changes the replayed response for URLs matching its ``target`` pattern:

- ``error``: the upstream returns HTTP ``status`` (500 by default).
- ``empty``: the upstream returns 200 with ``body`` (an empty list or object).
- ``drop``: a field is removed (each of ``paths``, dotted; ``*`` walks every list item;
  a path absent from a response is skipped, so one fault covers several endpoints).
- ``rename``: a field gets a new name (``paths`` ending in the old name; ``to``).
- ``unwrap``: an object becomes its ``key`` member (``{"value": "x"}`` -> ``"x"``).
  ``rename`` and ``unwrap`` are changed schemas whose JSON is still valid.
- ``later_pages_fail``: requests whose ``param`` is past the first page get a 500,
  so a list is cut part-way through.
- ``mutate`` (the fuzz benchmark, #530): the ``nth`` response matching ``target`` is
  broken by ``fuzz_mutate.mutate_response`` of ``kind``, seeded with ``seed``.

Standard library only, plus whichever of requests/httpx is installed, so the same file
runs in each tool's own environment.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_DROP_HEADERS = {"content-encoding", "transfer-encoding", "content-length", "connection"}

STATE: dict[str, Any] = {
    "mode": "replay",
    "cassette": {},
    "fault": None,
    "requests": [],
    "unrecorded": [],
    "faulted": 0,
    "seen": {},  # target -> responses it matched so far (for ``mutate``'s ``nth``)
}


def _sorted_list(text: str) -> str:
    """A comma-separated list in a stable order (clients build some from sets)."""
    return ",".join(sorted(text.split(","))) if "," in text else text


def _key(method: str, url: str, body: bytes | str | None) -> str:
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    query = urlencode(sorted((k, _sorted_list(v)) for k, v in pairs))
    path = "/".join(_sorted_list(segment) for segment in parts.path.split("/"))
    norm = urlunsplit((parts.scheme, parts.netloc.lower(), path, query, ""))
    key = f"{method.upper()} {norm}"
    if body:
        raw = body.encode() if isinstance(body, str) else bytes(body)
        key += " #" + hashlib.sha256(raw).hexdigest()[:16]
    return key


def _walk_drop(node: Any, parts: list[str]) -> None:
    if not parts:
        return
    head, rest = parts[0], parts[1:]
    if head == "*":
        for item in node if isinstance(node, list) else []:
            _walk_drop(item, rest)
    elif isinstance(node, dict) and head in node:
        if rest:
            _walk_drop(node[head], rest)
        else:
            del node[head]


def _walk_rename(node: Any, parts: list[str], new: str) -> None:
    head, rest = parts[0], parts[1:]
    if head == "*":
        for item in node if isinstance(node, list) else []:
            _walk_rename(item, rest, new)
    elif isinstance(node, dict) and head in node:
        if rest:
            _walk_rename(node[head], rest, new)
        else:
            node[new] = node.pop(head)


def _walk_unwrap(node: Any, parts: list[str], key: str) -> Any:
    if not parts:
        return node[key] if isinstance(node, dict) and key in node else node
    head, rest = parts[0], parts[1:]
    if head == "*" and isinstance(node, list):
        return [_walk_unwrap(item, rest, key) for item in node]
    if isinstance(node, dict) and head in node:
        node[head] = _walk_unwrap(node[head], rest, key)
    return node


def _page_index(url: str, param: str) -> int | None:
    values = dict(parse_qsl(urlsplit(url).query))
    if param not in values:
        return None
    try:
        return int(values[param])
    except ValueError:
        return None


def apply_fault(
    fault: dict[str, Any] | None, url: str, status: int, headers: dict[str, str], body: bytes
) -> tuple[int, dict[str, str], bytes]:
    """The response a client sees for ``url`` under ``fault``."""
    if not fault or not re.search(fault["target"], url):
        return status, headers, body
    kind = fault["type"]
    if kind == "mutate":
        seen = STATE.setdefault("seen", {})
        index = seen.get(fault["target"], 0)
        seen[fault["target"]] = index + 1
        if index != fault.get("nth", 0):
            return status, headers, body
        import random

        import fuzz_mutate

        STATE["faulted"] += 1
        content_type = headers.get("content-type", "application/json")
        new_status, new_type, text = fuzz_mutate.mutate_response(
            status, content_type, body.decode("utf-8", errors="replace"), fault["kind"],
            random.Random(fault["seed"]),
        )  # fmt: skip
        return new_status, {**headers, "content-type": new_type}, text.encode()
    if kind == "later_pages_fail":
        index = _page_index(url, fault["param"])
        if index is None or index <= fault.get("first", 1):
            return status, headers, body
        STATE["faulted"] += 1
        return 500, {"content-type": "text/plain"}, b"Internal Server Error"
    STATE["faulted"] += 1
    if kind == "error":
        return fault.get("status", 500), {"content-type": "text/plain"}, b"Internal Server Error"
    if kind == "empty":
        original = json.loads(body) if body.strip() else None
        empty: Any = [] if isinstance(original, list) else {}
        if isinstance(original, dict):  # keep the envelope's list keys, emptied
            empty = {k: [] for k, v in original.items() if isinstance(v, list)}
        return 200, {"content-type": "application/json"}, json.dumps(empty).encode()
    data = copy.deepcopy(json.loads(body))
    for path in fault["paths"]:
        parts = path.split(".")
        if kind == "drop":
            _walk_drop(data, parts)
        elif kind == "rename":
            _walk_rename(data, parts, fault["to"])
        elif kind == "unwrap":
            data = _walk_unwrap(data, parts, fault["key"])
        else:
            raise ValueError(f"unknown fault {kind!r}")
    return status, {**headers, "content-type": "application/json"}, json.dumps(data).encode()


def _respond(method: str, url: str, body: Any, real) -> tuple[int, dict[str, str], bytes]:
    """Record or replay one exchange, then apply the fault."""
    key = _key(method, url, body)
    STATE["requests"].append(key)
    if STATE["mode"] == "record":
        status, headers, content = real()
        headers = {k.lower(): v for k, v in headers.items() if k.lower() not in _DROP_HEADERS}
        STATE["cassette"][key] = {
            "status": status,
            "headers": headers,
            "body": content.decode("utf-8", errors="replace"),
        }
    else:
        entry = STATE["cassette"].get(key)
        if entry is None:
            STATE["unrecorded"].append(key)
            return 599, {"content-type": "text/plain"}, b"not in the cassette"
        status, headers, content = entry["status"], entry["headers"], entry["body"].encode()
    return apply_fault(STATE["fault"], url, status, dict(headers), content)


def install(mode: str, cassette: dict[str, Any], fault: dict[str, Any] | None) -> None:
    """Patch every installed HTTP client library for this process."""
    STATE.update(mode=mode, cassette=cassette, fault=fault)
    try:
        _patch_requests()
    except ImportError:
        pass
    try:
        _patch_httpx()
    except ImportError:
        pass


def _patch_requests() -> None:
    import requests
    from requests.structures import CaseInsensitiveDict

    original = requests.adapters.HTTPAdapter.send

    def send(self, request, **kwargs):
        def real():
            response = original(self, request, **kwargs)
            return response.status_code, dict(response.headers), response.content

        status, headers, content = _respond(request.method, request.url, request.body, real)
        response = requests.Response()
        response.status_code = status
        response.headers = CaseInsensitiveDict(headers)
        response._content = content
        response.url = request.url
        response.request = request
        response.encoding = "utf-8"
        response.reason = "OK" if status < 400 else "Error"
        return response

    requests.adapters.HTTPAdapter.send = send


def _patch_httpx() -> None:
    import httpx

    sync_original = httpx.HTTPTransport.handle_request
    async_original = httpx.AsyncHTTPTransport.handle_async_request

    def build(request, status, headers, content):
        return httpx.Response(status, headers=headers, content=content, request=request)

    def handle_request(self, request):
        def real():
            response = sync_original(self, request)
            response.read()
            return response.status_code, dict(response.headers), response.content

        body = request.read() if request.method != "GET" else None
        return build(request, *_respond(request.method, str(request.url), body, real))

    async def handle_async_request(self, request):
        recorded: dict[str, Any] = {}
        body = await request.aread() if request.method != "GET" else None
        if STATE["mode"] == "record":
            response = await async_original(self, request)
            await response.aread()
            recorded["value"] = (response.status_code, dict(response.headers), response.content)
        return build(
            request, *_respond(request.method, str(request.url), body, lambda: recorded["value"])
        )

    httpx.HTTPTransport.handle_request = handle_request
    httpx.AsyncHTTPTransport.handle_async_request = handle_async_request


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {}


def save(path: Path, cassette: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cassette, indent=0, sort_keys=True) + "\n")
