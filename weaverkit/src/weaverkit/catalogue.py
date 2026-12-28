"""The source catalogue (#488): every published source Braidworks knows about.

Built from the weaver specs and packages by ``make index`` and shipped inside core
(``braidworks/core/sources.json``), where ``braidworks sources`` reads it. A source is in
the core set when the ``braidworks`` meta-package depends on it; the others are add-ons
(``braidworks[all]`` installs them too). Only catalogue entries can be added, so a typo
cannot install an unrelated package.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from weaverkit.index import discover_specs
from weaverkit.spec import load_spec

CATALOGUE_PATH = Path("braidworks-core/src/braidworks/core/sources.json")
_META = Path("braidworks-meta/pyproject.toml")
_TEACHING = {"example"}  # the teaching weaver is not a published source


def _requirement_names(requirements: list[str]) -> set[str]:
    return {re.split(r"[<>=!~\[; ]", r, maxsplit=1)[0].strip().lower() for r in requirements}


def _needs_setup(spec: Any, providers: dict[str, str]) -> bool:
    """A source needs `braidworks setup` when it has no API to answer from and a dataset
    that does not ship with the package (FAPROTAX's rules do; NCBI answers from its API)."""
    if "api" in spec.backends:
        return False
    from importlib import import_module

    for target in providers.values():
        module, _, attr = target.partition(":")
        provider = getattr(import_module(module), attr)()
        if any(not d.bundled for d in provider.datasets()):
            return True
    return False


def build_catalogue(root: str | Path) -> list[dict[str, Any]]:
    """One entry per published source, sorted by name."""
    root = Path(root)
    meta = tomllib.loads((root / _META).read_text(encoding="utf-8"))["project"]
    core = _requirement_names(meta.get("dependencies", []))
    entries = []
    for spec_path in discover_specs(root / "weavers"):
        spec = load_spec(spec_path)
        project = tomllib.loads((spec_path.parent / "pyproject.toml").read_text(encoding="utf-8"))
        name = spec.weaver_id or spec.db_name
        if name in _TEACHING:
            continue
        package = project["project"]["name"]
        entry_points = project["project"].get("entry-points", {})
        local = "braidworks.local_data" in entry_points
        entries.append(
            {
                "name": name,
                "package": package,
                "title": spec.title,
                "licence": spec.license,
                "attribution": spec.attribution,
                "citation": spec.citation,
                "source_url": spec.source_url,
                "local_data": local,
                "needs_setup": local and _needs_setup(spec, entry_points["braidworks.local_data"]),
                "core": package.lower() in core,
            }
        )
    return sorted(entries, key=lambda e: e["name"])


def write_catalogue(root: str | Path) -> Path:
    """Write the catalogue core ships; returns its path."""
    path = Path(root) / CATALOGUE_PATH
    body = json.dumps({"sources": build_catalogue(root)}, indent=2, ensure_ascii=False)
    path.write_text(body + "\n", encoding="utf-8")
    return path
