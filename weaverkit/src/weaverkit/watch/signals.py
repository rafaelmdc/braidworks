"""Extra signals a provider publishes (#456 step 2): its release, and its API definition.

Declared per source in the spec's ``[watch]`` table (``version_url``, ``version_header``,
``openapi_url``). A release is a short version string. An API definition (OpenAPI, JSON
or YAML) is reduced to the operations the source actually calls, matched against its
recorded endpoints: each operation's parameters (and which are required), whether it
takes a body, and whether it is marked deprecated. The rest of a provider's API is
never stored or compared.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import httpx

from weaverkit.watch.model import safe

_MAX_RELEASE = 40
_METHODS = ("get", "post", "put", "patch", "delete", "head")
_TIMEOUT = httpx.Timeout(60.0, connect=15.0)
_HEADERS = {"User-Agent": "braidworks-weaverkit-watch"}


def parse_release(text: str) -> str:
    """A version string from a version endpoint's body: plain text, or JSON holding a
    ``version``-like field or ``major``/``minor``/``patch`` parts."""
    try:
        data: Any = json.loads(text)
    except ValueError:
        data = text.strip()
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        for key in ("version", "string_version", "release", "release_number"):
            if data.get(key) not in (None, ""):
                data = data[key]
                break
        else:
            parts = [data.get(k) for k in ("major", "minor", "patch")]
            if parts[0] is not None:
                data = ".".join(str(p) for p in parts if p is not None)
            else:
                data = json.dumps(data, sort_keys=True)
    return safe(str(data).strip(), _MAX_RELEASE)


def release_from_headers(observations: Iterable[Any], header: str) -> str:
    """The newest value of a release header among a run's observations."""
    values = [o.headers[header.lower()] for o in observations if header.lower() in o.headers]
    return safe(values[-1].strip(), _MAX_RELEASE) if values else ""


def fetch_text(url: str) -> str:
    """GET ``url`` (a provider's version or definition document)."""
    with httpx.Client(timeout=_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.text


def load_definition(text: str) -> dict[str, Any]:
    """An OpenAPI document, JSON or YAML."""
    try:
        data = json.loads(text)
    except ValueError:
        import yaml

        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:  # e.g. a web page served where the definition was
            raise ValueError("not an OpenAPI document") from exc
    if not isinstance(data, dict) or "paths" not in data:
        raise ValueError("not an OpenAPI document")
    return data


def load_definitions(urls: Iterable[str]) -> dict[str, Any]:
    """Several OpenAPI definitions read as one: their paths merged. Each service's paths
    already carry its prefix (``/uniprotkb/…``, ``/idmapping/…``)."""
    paths: dict[str, Any] = {}
    for url in urls:
        paths.update(load_definition(fetch_text(url)).get("paths") or {})
    return {"paths": paths}


def _segments(path: str) -> list[str]:
    return [s for s in path.split("/") if s]


def _matches(template: list[str], used: list[str]) -> bool:
    """An OpenAPI path matches the tail of a used path: ``{x}`` matches any segment, and
    a recorded ``{id}`` matches any OpenAPI segment."""
    if len(template) > len(used):
        return False
    tail = used[len(used) - len(template) :]
    return all(
        t == u or (t.startswith("{") and t.endswith("}")) or u == "{id}"
        for t, u in zip(template, tail, strict=True)
    )


def _used(endpoint_keys: Iterable[str]) -> list[tuple[str, list[str]]]:
    """(method, path segments) of each recorded endpoint key ``cap METHOD host/path``."""
    used = []
    for key in endpoint_keys:
        parts = key.split(" ")
        if len(parts) < 3:
            continue
        method, where = parts[-2].lower(), parts[-1]
        used.append((method, _segments(where.partition("/")[2])))
    return used


def _operation(op: Mapping[str, Any], shared: Sequence[Any]) -> dict[str, Any]:
    params: dict[str, bool] = {}
    for param in [*(shared or ()), *(op.get("parameters") or ())]:
        if isinstance(param, dict) and "name" in param:
            name = safe(f"{param.get('in', '')}:{param['name']}", 80)
            params[name] = bool(param.get("required", False))
    return {
        "parameters": dict(sorted(params.items())),
        "body": "requestBody" in op,
        "deprecated": bool(op.get("deprecated", False)),
    }


def fit(template: list[str], used: list[str]) -> tuple[int, int, int]:
    """How well an OpenAPI path fits a recorded path (higher is better): words that match
    exactly, then fewer words matched only by a hidden id, then the longer path. A hidden
    ``{id}`` should land on a placeholder (``{ids}``), not on a word (``graph``)."""
    tail = used[len(used) - len(template) :]
    exact = sum(t == u and not t.startswith("{") for t, u in zip(template, tail, strict=True))
    loose = sum(not t.startswith("{") and u == "{id}" for t, u in zip(template, tail, strict=True))
    return exact, -loose, len(template)


def api_surface(definition: Mapping[str, Any], endpoint_keys: Iterable[str]) -> dict[str, Any]:
    """The operations of ``definition`` that the source calls (by its recorded endpoint
    keys). Each used endpoint keeps its most specific match (most literal segments)."""
    used = _used(endpoint_keys)
    candidates = []
    for path, item in (definition.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        template = _segments(path)
        literal = sum(not s.startswith("{") for s in template)
        for method in _METHODS:
            if isinstance(item.get(method), dict):
                candidates.append((method, path, template, literal, item))
    surface: dict[str, Any] = {}
    for method, segments in used:
        matching = [c for c in candidates if c[0] == method and _matches(c[2], segments)]
        if not matching:
            continue
        best = max(matching, key=lambda c: fit(c[2], segments))
        op_method, path, _, _, item = best
        key = f"{op_method.upper()} {safe(path, 200)}"
        surface[key] = _operation(item[op_method], item.get("parameters") or [])
    return dict(sorted(surface.items()))
