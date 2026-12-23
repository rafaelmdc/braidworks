"""Recording what upstream sources answer, by shape, for change detection (#456).

Nothing is recorded unless a caller opts in with :func:`observe`. Inside it, every request
an :class:`~braidworks.core.ApiBackend` sends (they all pass ``PacedHTTPClient``) yields one
:class:`Observation`: which source, backend and capability asked, the method, host and a
path template (ids replaced by ``{id}``), the status, content type, size, retries, a few
headers that announce change (``Deprecation``, ``Sunset``, release numbers), and the
JSON body's **shape**: types, never values. ``weaverkit watch`` compares shapes with
recorded baselines.

Opt-in matters: the weekly live job also runs the offline tests, whose mock responses
must never become baselines, so mock traffic is skipped unless ``include_mocks=True``.

Design: docs/superpowers/specs/2026-12-18-self-maintenance-design.md.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

#: Response headers that announce change; everything else is left out.
WATCHED_HEADERS = (
    "deprecation",
    "sunset",
    "link",
    "retry-after",
    "x-uniprot-release",
    "x-uniprot-release-date",
    "x-api-version",
    "x-release",
)
MAX_SHAPE_BYTES = 8 * 1024 * 1024  # larger bodies: status, headers and size only
_MAX_DEPTH = 32


@dataclass(frozen=True)
class Observation:
    """One upstream answer, without its values."""

    source: str
    backend: str
    capability: str
    method: str
    host: str
    path: str  # a template: ids replaced by {id}
    status: int
    content_type: str = ""
    size: int = 0
    retries: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    shape: dict[str, Any] | None = None  # JSON bodies only

    @property
    def key(self) -> str:
        """Which endpoint this answer is for, the same across runs."""
        return f"{self.capability} {self.method} {self.host}{self.path}"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Observation:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


# --- opting in -------------------------------------------------------------------------


@dataclass
class _Observer:
    write: Callable[[Observation], None]
    include_mocks: bool


_observer: ContextVar[_Observer | None] = ContextVar("braidworks_observer", default=None)
# set by ApiBackend.fetch: which capability is asking, and the batch's input values
_asking: ContextVar[tuple[str, frozenset[str]] | None] = ContextVar(
    "braidworks_observe_asking", default=None
)


@contextmanager
def observe(
    sink: Callable[[Observation], None] | str | Path, *, include_mocks: bool = False
) -> Iterator[None]:
    """Record every upstream answer inside this block. ``sink`` is a function given each
    :class:`Observation`, or a folder to append JSON lines to (one file per process)."""
    write = _folder_writer(Path(sink)) if isinstance(sink, (str, Path)) else sink
    token = _observer.set(_Observer(write, include_mocks))
    try:
        yield
    finally:
        _observer.reset(token)


def observe_from_env() -> AbstractContextManager[None] | None:
    """``observe(folder)`` when ``BRAIDWORKS_OBSERVE_DIR`` is set, else ``None``."""
    folder = os.environ.get("BRAIDWORKS_OBSERVE_DIR")
    return observe(folder) if folder else None


def _folder_writer(folder: Path) -> Callable[[Observation], None]:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"observations-{os.getpid()}-{uuid.uuid4().hex[:8]}.jsonl"
    lock = threading.Lock()

    def write(observation: Observation) -> None:
        line = json.dumps(observation.to_json(), sort_keys=True)
        with lock, path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    return write


@contextmanager
def asking(capability: str, inputs: Iterable[Any]) -> Iterator[None]:
    """Tell the recorder which capability the requests in this block are for (set by
    ``ApiBackend.fetch``); its input values are hidden in path templates."""
    values: set[str] = set()
    for value in inputs:
        text = str(value) if value is not None else ""
        # a multi-word input can be split over path segments (/taxon/Escherichia/coli)
        values.update(part for part in (text, *text.split()) if len(part) >= 2)
    token = _asking.set((capability, frozenset(values)))
    try:
        yield
    finally:
        _asking.reset(token)


def watching() -> bool:
    """Whether anything is recording (a cheap check before doing any work)."""
    return _observer.get() is not None


# --- called by PacedHTTPClient ---------------------------------------------------------


def record(
    response: Any,
    *,
    source: str,
    backend: str,
    client: Any,
    retries: int = 0,
) -> None:
    """Record one answer if someone is observing. Never raises: observing must not
    change what a request returns."""
    observer = _observer.get()
    if observer is None:
        return
    try:
        import httpx

        if not observer.include_mocks and isinstance(
            getattr(client, "_transport", None), httpx.MockTransport
        ):
            return
        capability, inputs = _asking.get() or ("", frozenset())
        request = response.request
        content_type = response.headers.get("content-type", "")
        body = getattr(response, "_content", None)  # None for a stream not read
        size = len(body) if body is not None else int(response.headers.get("content-length") or 0)
        shape = None
        if body is not None and size <= MAX_SHAPE_BYTES and "json" in content_type:
            try:
                shape = shape_of(json.loads(body))
            except (ValueError, UnicodeDecodeError):
                shape = None
        headers = {
            name: response.headers[name][:200]
            for name in WATCHED_HEADERS
            if name in response.headers
        }
        observer.write(
            Observation(
                source=source,
                backend=backend,
                capability=capability,
                method=request.method,
                host=request.url.host,
                path=path_template(request.url.path, inputs),
                status=response.status_code,
                content_type=content_type.split(";")[0].strip(),
                size=size,
                retries=retries,
                headers=headers,
                shape=shape,
            )
        )
    except Exception:  # noqa: BLE001 - observing never breaks a request
        return


# --- path templates ----------------------------------------------------------------------

_WORD = re.compile(r"^[a-z][a-z0-9]*(?:[_\-.][a-z0-9]+)*$")  # dataset_report, en.wikipedia
_VERSION = re.compile(r"^(?:[a-z]+_)?v\d+(?:\.\d+)*$")  # v2, rest_v1, v1.2
_CAMEL = re.compile(r"^[A-Za-z][a-z]+[A-Z][A-Za-z]*$")  # UniProt, ContentService


def _is_id(segment: str, inputs: frozenset[str]) -> bool:
    from urllib.parse import unquote

    plain = unquote(segment)
    if plain in inputs or any(value in plain.split(",") for value in inputs):
        return True
    if _VERSION.match(plain):
        return False
    if any(ch.isdigit() for ch in plain) or "," in plain or "%" in segment:
        return True
    if _WORD.match(plain) or _CAMEL.match(plain):
        return False
    if "_" in plain or " " in plain:  # Escherichia_coli, article titles
        return True
    return plain.isupper() and len(plain) >= 4  # NOTAREALACC, accession-like codes


def path_template(path: str, inputs: Iterable[str] = ()) -> str:
    """``path`` with id-like segments replaced by ``{id}``: the batch's own input values,
    and anything that looks like an identifier (digits, comma lists, codes, titles)."""
    values = frozenset(part for value in inputs for part in (value, *str(value).split()))
    return "/".join(
        "{id}" if segment and _is_id(segment, values) else segment for segment in path.split("/")
    )


# --- shapes ----------------------------------------------------------------------------

_ID_KEY = re.compile(r"^(?=.*\d)[A-Za-z0-9:_.\-]+$")  # keys that are identifiers


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def shape_of(value: Any, _depth: int = 0) -> dict[str, Any]:
    """A JSON value's shape as a small JSON Schema (``type``, ``properties``, ``items``,
    ``additionalProperties``): types only. An object whose keys are identifiers
    (``{"P04637": {...}}``) is a map; an empty list's items, and an empty object's fields,
    are unknown. ``required`` lists the fields an object had; over a list's items, the
    fields every item had."""
    kind = _type_name(value)
    if _depth >= _MAX_DEPTH or kind not in ("array", "object"):
        return {"type": kind}
    if kind == "array":
        if not value:
            return {"type": "array"}
        items = None
        for item in value:
            items = merge_shapes(items, shape_of(item, _depth + 1))
        return {"type": "array", "items": items}
    keys = list(value)
    if not keys:
        return {"type": "object"}
    if all(_ID_KEY.match(str(k)) for k in keys):
        merged = None
        for item in value.values():
            merged = merge_shapes(merged, shape_of(item, _depth + 1))
        return {"type": "object", "additionalProperties": merged}
    return {
        "type": "object",
        "properties": {str(k): shape_of(v, _depth + 1) for k, v in sorted(value.items())},
        "required": sorted(str(k) for k in keys),
    }


def _types(shape: Mapping[str, Any]) -> list[str]:
    kind = shape.get("type", [])
    return [kind] if isinstance(kind, str) else list(kind)


def merge_shapes(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> dict[str, Any]:
    """One shape covering both: types unioned, properties and items merged."""
    if a is None:
        return dict(b or {})
    if b is None:
        return dict(a)
    types = sorted(set(_types(a)) | set(_types(b)))
    out: dict[str, Any] = {"type": types[0] if len(types) == 1 else types}
    if "properties" in a or "properties" in b:
        props: dict[str, Any] = {}
        for name in sorted(set(a.get("properties", {})) | set(b.get("properties", {}))):
            props[name] = merge_shapes(
                a.get("properties", {}).get(name), b.get("properties", {}).get(name)
            )
        out["properties"] = props
        if "properties" in a and "properties" in b:
            out["required"] = sorted(set(a.get("required", ())) & set(b.get("required", ())))
        else:
            out["required"] = list((a if "properties" in a else b).get("required", ()))
    if "additionalProperties" in a or "additionalProperties" in b:
        out["additionalProperties"] = merge_shapes(
            a.get("additionalProperties"), b.get("additionalProperties")
        )
    if "items" in a or "items" in b:
        out["items"] = merge_shapes(a.get("items"), b.get("items"))
    return out
