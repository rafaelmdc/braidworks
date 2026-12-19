"""Each package must work with the oldest braidworks-core it says it supports (#459).

Inside this workspace every package runs with the current core, so a floor that is too low
(``braidworks-core>=X``, while the code uses something newer) goes unnoticed until someone
installs the two together. This takes core as it was at each declared floor, from its
release tag, and loads every module of the package against it; a source also builds its
weaver.

    uv run python tools/check_core_floors.py      # needs the release tags (git fetch --tags)
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_FLOOR = re.compile(r"^braidworks-core(?:\[[^]]*\])?>=([\d.]+)$")

# Runs in its own process, with the old core first on the path.
_LOAD = """
import importlib, pkgutil, sys
from pathlib import Path
import braidworks.core
core, package = sys.argv[1], sys.argv[2]
assert Path(braidworks.core.__file__).is_relative_to(core), "loaded another core"
module = importlib.import_module(package)
for found in pkgutil.walk_packages(module.__path__, package + "."):
    if not found.name.endswith("__main__"):
        importlib.import_module(found.name)
if package.endswith("_weaver"):
    getattr(importlib.import_module(package + ".factory"), "build_" + package)()
"""


def floor_of(pyproject: dict) -> str | None:
    """The core version a package declares as its minimum, if it depends on core."""
    for requirement in pyproject["project"].get("dependencies", []):
        if match := _FLOOR.match(requirement.replace(" ", "")):
            return match[1]
    return None


def packages(root: Path = ROOT) -> list[tuple[str, Path, str]]:
    """``(import name, its src folder, core floor)`` of every package that needs core."""
    found = []
    for path in sorted([*root.glob("*/pyproject.toml"), *root.glob("weavers/*/pyproject.toml")]):
        floor = floor_of(tomllib.loads(path.read_text(encoding="utf-8")))
        src = path.parent / "src"
        for package in sorted(p.parent for p in src.glob("*/__init__.py")):
            if floor:
                found.append((package.name, src, floor))
    return found


def core_at(version: str, into: Path) -> Path:
    """Core's source at ``version``: this checkout's if that is the current version, else
    its release tag's."""
    current = tomllib.loads((ROOT / "braidworks-core/pyproject.toml").read_text(encoding="utf-8"))
    if version == current["project"]["version"]:
        return ROOT / "braidworks-core" / "src"
    target = into / version
    if not target.exists():
        archive = subprocess.run(
            ["git", "archive", f"braidworks-core-v{version}", "braidworks-core/src"],
            cwd=ROOT, check=True, capture_output=True,
        ).stdout  # fmt: skip
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(target, filter="data")
    return target / "braidworks-core" / "src"


def problem_with(package: str, src: Path, core: Path) -> str:
    """Why ``package`` does not load with ``core``, or an empty string."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(core), str(src)])}
    done = subprocess.run(
        [sys.executable, "-c", _LOAD, str(core), package], env=env, capture_output=True, text=True
    )
    return "" if done.returncode == 0 else (done.stderr.strip().splitlines() or ["failed"])[-1]


def main() -> int:
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for package, src, floor in packages():
            try:
                problem = problem_with(package, src, core_at(floor, Path(tmp)))
            except subprocess.CalledProcessError as exc:
                problem = f"no release tag: {exc.stderr.decode(errors='replace').strip()}"
            failed += bool(problem)
            print(f"{'✗' if problem else '✓'} {package} with core {floor}  {problem}".rstrip())
    if failed:
        print(f"\n{failed} package(s) need a higher braidworks-core floor in pyproject.toml")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
