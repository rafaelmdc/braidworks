"""Select validated wheel/sdist pairs for publishing.

One package: its exact package tag must be the workflow ref. ``all``: every package
except the teaching example, from ``main``, each unchanged since its own version tag.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tomllib
from pathlib import Path

ALL = "all"
NOT_PUBLISHED = frozenset({"braidworks-example"})


def _projects(root: Path) -> list[tuple[Path, dict]]:
    """(package directory, [project] table) for every workspace package."""
    dirs = [
        root / name
        for name in ("braidworks-core", "weaverkit", "braidworks-arq", "braidworks-meta")
    ]
    dirs.extend(sorted(p.parent for p in (root / "weavers").glob("*/pyproject.toml")))
    projects = []
    for directory in dirs:
        config = directory / "pyproject.toml"
        if config.is_file():
            projects.append((directory, tomllib.loads(config.read_text())["project"]))
    return projects


def _pair(artifacts: Path, project: dict) -> list[Path]:
    stem = f"{project['name'].replace('-', '_')}-{project['version']}"
    sources = [artifacts / f"{stem}-py3-none-any.whl", artifacts / f"{stem}.tar.gz"]
    for source in sources:
        if not source.is_file():
            raise FileNotFoundError(source)
    return sources


def _copy(sources: list[Path], destination: Path) -> list[Path]:
    destination.mkdir(parents=True, exist_ok=False)
    for source in sources:
        shutil.copy2(source, destination / source.name)
    return [destination / source.name for source in sources]


def stage_release(
    root: Path, package: str, artifacts: Path, destination: Path, *, ref: str | None = None
) -> list[Path]:
    for _, project in _projects(root):
        if project["name"] == package:
            break
    else:
        raise ValueError(f"unknown workspace package: {package}")
    expected_tag = f"refs/tags/{package}-v{project['version']}"
    if ref is not None and ref != expected_tag:
        raise ValueError(f"publishing requires {expected_tag}; got {ref}")
    return _copy(_pair(artifacts, project), destination)


def _git_ok(root: Path, *args: str) -> bool:
    return (
        subprocess.run(["git", *args], cwd=root, capture_output=True, check=False).returncode == 0
    )


def _shipped(root: Path, directory: Path) -> list[str]:
    """Paths that define what a package installs. Generated changelogs, READMEs and
    tests change after a tag without changing the installed code."""
    rel = directory.relative_to(root)
    return [str(rel / "pyproject.toml"), str(rel / "src")]


def stage_all(
    root: Path, artifacts: Path, destination: Path, *, ref: str | None = None
) -> list[Path]:
    """Stage every published package. With ``ref`` (publishing), it must be main and
    each package's code (``src/`` and ``pyproject.toml``) must match its
    ``<name>-v<version>`` tag."""
    projects = [(d, p) for d, p in _projects(root) if p["name"] not in NOT_PUBLISHED]
    if ref is not None:
        if ref != "refs/heads/main":
            raise ValueError(f"publishing all packages requires refs/heads/main; got {ref}")
        problems = []
        for directory, project in projects:
            tag = f"{project['name']}-v{project['version']}"
            if not _git_ok(root, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"):
                problems.append(f"tag {tag} is missing")
            elif not _git_ok(
                root, "diff", "--quiet", tag, "HEAD", "--", *_shipped(root, directory)
            ):
                problems.append(f"{project['name']} code changed since {tag}; bump its version")
        if problems:
            raise ValueError("cannot publish: " + "; ".join(problems))
    sources = [source for _, project in projects for source in _pair(artifacts, project)]
    return _copy(sources, destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", help="a workspace package name, or 'all'")
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--require-ref", help="exact GitHub tag ref; omitted for build-only rehearsal"
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.package == ALL:
        staged = stage_all(root, args.artifacts, args.destination, ref=args.require_ref)
    else:
        staged = stage_release(
            root, args.package, args.artifacts, args.destination, ref=args.require_ref
        )
    for path in staged:
        print(path)


if __name__ == "__main__":
    main()
