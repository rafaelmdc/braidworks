"""What ``weaverkit verify`` flags in an API backend's code (#552).

Every API backend extends :class:`braidworks.core.ApiBackend`, which owns batching,
limits, retries and failure handling. These rules catch the hand-written copies of
those that a backend could still add inside its handlers. They read the code (no
import): each module under ``<package>/backends/`` that talks HTTP, and every module of
the same package it imports. There is no allow-comment: a source that does not fit gets
a new hook in core instead.

Design: docs/superpowers/specs/2026-12-18-api-backend-design.md.
"""

from __future__ import annotations

import ast
import importlib.util
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RULES = {
    "BW001": "runs requests concurrently by hand; use self.lookup",
    "BW002": "cuts ids into chunks by hand; use self.lookup",
    "BW003": "builds its own HTTP client; use self.http",
    "BW004": "defines its own invalid-response exception; raise braidworks.core.InvalidResponse",
    "BW005": "decides by hand what an HTTP status means; self.lookup does (a 400/404 is a miss)",
    "BW006": "waits by hand; the request policy retries, braidworks.core.wait_until polls",
    "BW007": "pages through results by hand; use self.paginate",
}

_CONCURRENCY = {
    "asyncio.gather",
    "asyncio.create_task",
    "asyncio.TaskGroup",
    "asyncio.wait",
    "asyncio.as_completed",
    "braidworks.core.map_bounded",
    "braidworks.core.concurrency.map_bounded",
}
_CLIENTS = {
    "httpx.AsyncClient",
    "httpx.Client",
    "braidworks.core.http_pacing.PacedHTTPClient",
    "braidworks.core.PacedHTTPClient",
}
_STATUS = {"braidworks.core.is_not_found_status", "braidworks.core.http.is_not_found_status"}
_SLEEP = {"asyncio.sleep", "time.sleep"}
_HTTP_MARKERS = (
    "braidworks.core.http_pacing",
    "braidworks.core.api_backend",
    "braidworks.core.ApiBackend",
    "braidworks.core.lifecycle.HTTPClientLifecycle",
    "braidworks.core.HTTPClientLifecycle",
)
_NOT_FOLLOWED = {"vocab.py", "fixture.py"}  # generated vocabulary; offline test transport


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str  # relative to the package's parent, e.g. "pdbe_weaver/backends/api.py"
    line: int

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule} {RULES[self.rule]}"


def _aliases(tree: ast.Module) -> dict[str, str]:
    """Local name -> dotted name it was imported as."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _dotted(node: ast.AST, aliases: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value, aliases)
        return f"{base}.{node.attr}" if base else None
    return None


def _is_chunk_range(call: ast.AST) -> bool:
    """``range(0, len(x), n)`` with a step other than the literal 1."""
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "range"
        and len(call.args) == 3
        and isinstance(call.args[0], ast.Constant)
        and call.args[0].value == 0
        and isinstance(call.args[1], ast.Call)
        and isinstance(call.args[1].func, ast.Name)
        and call.args[1].func.id == "len"
        and not (isinstance(call.args[2], ast.Constant) and call.args[2].value == 1)
    )


def _is_request(node: ast.AST) -> bool:
    """A call to ``self.http.<verb>`` or ``self.get_if_found``."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    func = node.func
    if func.attr == "get_if_found":
        return True
    owner = func.value
    return (
        func.attr in {"get", "post", "put", "patch", "delete", "request", "stream"}
        and isinstance(owner, ast.Attribute)
        and owner.attr == "http"
    )


def _except_types(handler: ast.ExceptHandler) -> list[ast.AST]:
    if handler.type is None:
        return []
    return list(handler.type.elts) if isinstance(handler.type, ast.Tuple) else [handler.type]


def _findings(tree: ast.Module) -> Iterator[tuple[str, int]]:
    aliases = _aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _dotted(node.func, aliases)
            if name in _CONCURRENCY:
                yield "BW001", node.lineno
            elif name in _CLIENTS:
                yield "BW003", node.lineno
            elif name in _STATUS:
                yield "BW005", node.lineno
            elif name in _SLEEP:
                yield "BW006", node.lineno
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            if _is_chunk_range(node.iter):
                yield "BW002", getattr(node, "lineno", node.iter.lineno)
        elif isinstance(node, ast.While):
            if any(_is_request(inner) for inner in ast.walk(node)):
                yield "BW007", node.lineno
        elif isinstance(node, ast.ClassDef) and "InvalidResponse" in node.name:
            yield "BW004", node.lineno
        elif isinstance(node, ast.ExceptHandler) and any(
            _dotted(t, aliases) == "httpx.HTTPStatusError" for t in _except_types(node)
        ):
            yield "BW005", node.lineno


def _talks_http(tree: ast.Module) -> bool:
    """Uses core's HTTP plumbing, or builds an HTTP client itself."""
    aliases = _aliases(tree)
    if any(name.startswith(_HTTP_MARKERS) for name in aliases.values()):
        return True
    return any(
        isinstance(node, ast.Call) and _dotted(node.func, aliases) in _CLIENTS
        for node in ast.walk(tree)
    )


def _imported_modules(tree: ast.Module, module: str, package: str) -> Iterator[str]:
    """Dotted names of same-package modules this module imports."""
    parts = module.split(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == package:
                    yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = parts[: len(parts) - node.level]
                target = ".".join([*base, *([node.module] if node.module else [])])
            else:
                target = node.module or ""
            if target.split(".")[0] != package:
                continue
            yield target
            for alias in node.names:  # "from pkg import helpers" may name a module
                yield f"{target}.{alias.name}"


def _module_file(root: Path, package: str, module: str) -> Path | None:
    rel = module.split(".")[1:]
    base = root.joinpath(*rel) if rel else root
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def scan_package(root: Path, package: str) -> list[Finding]:
    """Findings for a package's API backends and the package modules they import.

    ``root`` is the package directory (holding ``__init__.py``)."""
    root = Path(root)
    trees: dict[Path, ast.Module] = {}

    def parse(path: Path) -> ast.Module:
        if path not in trees:
            trees[path] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        return trees[path]

    def module_of(path: Path) -> str:
        rel = path.relative_to(root).with_suffix("")
        parts = [p for p in rel.parts if p != "__init__"]
        return ".".join([package, *parts])

    queue = [
        path
        for path in sorted((root / "backends").glob("*.py"))
        if path.name != "__init__.py" and _talks_http(parse(path))
    ]
    seen: set[Path] = set()
    findings: list[Finding] = []
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        tree = parse(path)
        shown = path.relative_to(root.parent).as_posix()
        findings += [Finding(rule, shown, line) for rule, line in _findings(tree)]
        for module in _imported_modules(tree, module_of(path), package):
            target = _module_file(root, package, module)
            if (
                target is not None
                and target != root / "__init__.py"  # the package's public re-exports
                and target.name not in _NOT_FOLLOWED
                and target not in seen
            ):
                queue.append(target)
    return sorted(set(findings), key=lambda f: (f.path, f.line, f.rule))


def pattern_findings(package: str) -> list[Finding]:
    """:func:`scan_package` for an installed package, found by name (not imported)."""
    found = importlib.util.find_spec(package)
    if found is None or not found.submodule_search_locations:
        return []
    return scan_package(Path(next(iter(found.submodule_search_locations))), package)


def _local_backend_problems(
    name: str, backend: Any, weaver: Any, spec: Any, has_policy: bool
) -> list[str]:
    """A backend that is not an ``ApiBackend`` extends ``LocalBackend``, with its source the
    weaver id and handlers matching the spec's capabilities for it."""
    from braidworks.core import LocalBackend

    if not isinstance(backend, LocalBackend):
        if has_policy:
            return []  # reported above: it should be an ApiBackend
        return [
            (
                f"backend {name!r} ({type(backend).__name__}) extends neither "
                "braidworks.core.ApiBackend nor braidworks.core.LocalBackend"
            )
        ]
    problems = []
    weaver_id = getattr(getattr(weaver, "MANIFEST", None), "weaver_id", None)
    if weaver_id is not None and backend.source != weaver_id:
        problems.append(
            f"backend {name!r} has source {backend.source!r}; it must be the weaver id "
            f"{weaver_id!r} (`braidworks setup {weaver_id}` rebuilds its data)"
        )
    expected = {cap.id for cap in spec.capabilities if not cap.backends or name in cap.backends}
    handled = set(type(backend)._handlers)
    if handled != expected:
        missing = ", ".join(sorted(expected - handled)) or "-"
        extra = ", ".join(sorted(handled - expected)) or "-"
        problems.append(
            f"backend {name!r} handlers differ from the spec: missing {missing}; "
            f"not in the spec {extra}"
        )
    return problems


def api_backend_problems(weaver: Any, spec: Any) -> list[str]:
    """The wired backends against the spec: a backend with a ``[backend.<name>]`` policy
    is an ``ApiBackend``, an ``ApiBackend`` has one, and it handles exactly the spec's
    capabilities for that backend."""
    from braidworks.core import ApiBackend

    try:
        policies = spec.request_policies()
    except (TypeError, ValueError):
        return []  # validate_spec reports it
    problems = []
    for name, backend in sorted(getattr(weaver, "_backends", {}).items()):
        is_api = isinstance(backend, ApiBackend)
        if name in policies and not is_api:
            problems.append(
                f"backend {name!r} declares [backend.{name}] but {type(backend).__name__} "
                "does not extend braidworks.core.ApiBackend"
            )
        if not is_api:
            problems += _local_backend_problems(name, backend, weaver, spec, name in policies)
            continue
        if name not in policies:
            problems.append(
                f"backend {name!r} is an ApiBackend but the spec declares no [backend.{name}]"
            )
        weaver_id = getattr(getattr(weaver, "MANIFEST", None), "weaver_id", None)
        if weaver_id is not None and backend.source != weaver_id:
            problems.append(
                f"backend {name!r} has source {backend.source!r}; it must be the weaver id "
                f"{weaver_id!r} (it keys the shared limiter and BRAIDWORKS_RATE_LIMITS)"
            )
        expected = {cap.id for cap in spec.capabilities if not cap.backends or name in cap.backends}
        sizes = {
            cap.id: cap.chunk_size
            for cap in spec.capabilities
            if cap.id in expected and getattr(cap, "chunk_size", None)
        }
        if dict(type(backend).chunk_sizes) != sizes:
            problems.append(
                f"backend {name!r} chunk sizes {dict(type(backend).chunk_sizes)} differ from the "
                f"spec's capability chunk_size {sizes}; set chunk_sizes = CHUNK_SIZES from vocab"
            )
        handled = set(type(backend)._handlers)
        if handled != expected:
            missing = ", ".join(sorted(expected - handled)) or "-"
            extra = ", ".join(sorted(handled - expected)) or "-"
            problems.append(
                f"backend {name!r} handlers differ from the spec: missing {missing}; "
                f"not in the spec {extra}"
            )
    return problems


def check_api_backends(weaver: Any, spec: Any, package: str) -> list[str]:
    """Everything verify reports about API backends: the wiring, then the code."""
    return api_backend_problems(weaver, spec) + [str(f) for f in pattern_findings(package)]
