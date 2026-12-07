"""Build one ablation workspace from scratch (#394).

    python tools/ablation/make_workspace.py <condition> <source> <dest>

Conditions are cumulative: A (plain prompt), B (+ spec and scaffold, no checks),
C (+ conformance tests, `verify --strict`, backend guide and pitfalls), D (+ real
source sample and a live end-to-end test). The workspace holds only what this script
writes; MANIFEST.json records the SHA-256 of every file so a run can be traced back to
its exact workspace. Known answers are never written here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONDITIONS = ("A", "B", "C", "D")
# Versions installed in every workspace; pinned so all runs see the same toolkit.
CORE_VERSION = "0.39.0"
WEAVERKIT_VERSION = "0.20.0"
GUIDES = ("implementing-backends.md", "PITFALLS.md")


def _task(source: str) -> dict:
    path = HERE / "tasks" / f"{source}.toml"
    if not path.is_file():
        known = sorted(p.stem for p in (HERE / "tasks").glob("*.toml"))
        raise SystemExit(f"unknown source {source!r}; known: {', '.join(known)}")
    return tomllib.loads(path.read_text())


def _instructions(condition: str) -> str:
    parts = [(HERE / "conditions" / "common.md").read_text()]
    for level in CONDITIONS[1 : CONDITIONS.index(condition) + 1]:
        parts.append((HERE / "conditions" / f"{level}.md").read_text())
    command = "./bin/weaverkit" if condition == "B" else "uv run weaverkit"
    return "\n".join(parts).replace("`weaverkit ", f"`{command} ")


def _task_text(source: str, task: dict) -> str:
    lines = [
        f"# {task['source']}",
        "",
        f"- Weaver id: `{source}`",
        f"- Kind: `{task['kind']}`",
        f"- Access: {task['access']} ({task['documentation']})",
        "",
        "## Inputs",
        "",
    ]
    lines += [f"- `{key}`: {text}" for key, text in task["inputs"].items()]
    lines += ["", "## Outputs", ""]
    lines += [f"- `{key}`: {text}" for key, text in task["outputs"].items()]
    if task.get("new_keys"):
        lines += ["", "## New keys", "", "No existing weaver registers these input keys:", ""]
        lines += [f"- `{key}`: {text}" for key, text in task["new_keys"].items()]
    return "\n".join(lines) + "\n"


def _pyproject(condition: str, find_links: str | None = None) -> str:
    deps = [f'"braidworks-core=={CORE_VERSION}"']
    if condition != "A":
        deps.append(f'"weaverkit=={WEAVERKIT_VERSION}"')
    text = (
        '[project]\nname = "ablation-workspace"\nversion = "0"\nrequires-python = ">=3.12"\n'
        f"dependencies = [{', '.join(deps)}]\n\n[tool.uv]\npackage = false\n"
    )
    if find_links:  # wheels built from the pinned tags, until they are all on PyPI
        text += f'find-links = ["{find_links}"]\n'
    return text


def _commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() or "unknown"


def make_workspace(
    condition: str, source: str, dest: Path, *, find_links: str | None = None
) -> dict:
    if condition not in CONDITIONS:
        raise SystemExit(f"condition must be one of {', '.join(CONDITIONS)}")
    task = _task(source)
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit(f"{dest} is not empty; a workspace starts from an empty directory")
    dest.mkdir(parents=True, exist_ok=True)
    files = {
        "CLAUDE.md": _instructions(condition),
        "TASK.md": _task_text(source, task),
        "pyproject.toml": _pyproject(condition, find_links),
    }
    for relative, text in files.items():
        (dest / relative).write_text(text)
    if condition == "B":
        shim = dest / "bin" / "weaverkit"
        shim.parent.mkdir()
        shutil.copyfile(HERE / "shim.py", shim)
        shim.chmod(0o755)
    if condition in ("C", "D"):
        (dest / "docs").mkdir()
        for guide in GUIDES:
            shutil.copyfile(ROOT / "weaverkit" / "docs" / guide, dest / "docs" / guide)
    written = sorted(p for p in dest.rglob("*") if p.is_file())
    manifest = {
        "condition": condition,
        "source": source,
        "braidworks_core": CORE_VERSION,
        "weaverkit": WEAVERKIT_VERSION if condition != "A" else None,
        "find_links": find_links,
        "script_commit": _commit(),
        "files": {
            p.relative_to(dest).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in written
        },
    }
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("condition", choices=CONDITIONS)
    parser.add_argument("source")
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    manifest = make_workspace(args.condition, args.source, args.dest)
    print(f"{args.dest}: condition {args.condition}, {len(manifest['files'])} files")


if __name__ == "__main__":
    main()
