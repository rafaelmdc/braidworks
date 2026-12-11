"""What a source costs to add and to keep working (#434; shared with #415).

    UV_NO_SYNC=1 uv run python tools/benchmark_source_cost.py lines \\
        --out docs/internal/benchmarks/434-source-cost.json
    uv run python tools/benchmark_source_cost.py table docs/internal/benchmarks/434-source-cost.json

`lines` re-scaffolds every scaffolded weaver from its own current spec (``weaverkit
new``, into a scratch directory) and compares each Python file with what the scaffold
writes. A line in the weaver that the scaffold also writes, in the same place, is
generated; every other non-blank line was written by hand (by a person or an agent).
The spec is counted on its own: it is written by hand, and the scaffold turns it into
the generated code. ``ncbi_weaver`` (hand-written on purpose, the "bring your own
plumbing" reference) and ``example_weaver`` (a teaching example) are left out.

It also reads, from git, the commit that first added each weaver and, from GitHub, that
pull request's times, and lists the commits that repaired an upstream change with the
size of each repair. ``table`` prints the numbers for the paper.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WEAVERS = ROOT / "weavers"
SKIP = {"ncbi_weaver", "example_weaver"}

# Commits that repaired a weaver after its upstream changed, found by reading the
# history and the live-run log (docs/internal/benchmarks/436-live-drift.md). "broken"
# is the first day the break is known; "fixed" the day the repair merged.
REPAIRS = [
    {
        "source": "ncbi",
        "change": "NCBI Datasets v2 renamed its taxonomy response fields",
        "commit": "abbbb76",
        "pr": 18,
        "path": "taxon_weaver/",  # the NCBI weaver's name in June
        "broken": "2026-06-09",
        "fixed": "2026-06-09",
    },
    {
        "source": "agora",
        "change": "VMH changed how AGORA2 models are served",
        "commit": "270accc",
        "pr": None,
        "broken": "2026-09-14",  # first live run with a per-source log
        "fixed": "2026-10-10",
    },
    {
        "source": "gtdb",
        "change": "GTDB R232 split NCBI species across GTDB species",
        "commit": "bb16e90",
        "pr": 524,
        "broken": "2026-11-09",
        "fixed": "2026-12-10",
    },
    {
        "source": "pdbe",
        "change": "a PDB id the tests used as unknown became a real entry",
        "commit": None,
        "pr": 523,
        "broken": "2026-12-10",
        "fixed": "2026-12-10",
    },
]


def _lines(path: Path) -> list[str]:
    return [line.rstrip() for line in path.read_text(encoding="utf-8").splitlines()]


def _nonblank(lines: list[str]) -> int:
    return sum(1 for line in lines if line.strip())


def compare(real: Path, generated: Path) -> dict[str, int]:
    """Non-blank lines of ``real`` that the scaffold wrote (generated) or not (hand)."""
    ours = _lines(real)
    if not generated.exists():
        return {"generated": 0, "hand": _nonblank(ours)}
    theirs = _lines(generated)
    matcher = difflib.SequenceMatcher(a=theirs, b=ours, autojunk=False)
    kept = sum(
        _nonblank(ours[j1:j2]) for tag, _i1, _i2, j1, j2 in matcher.get_opcodes() if tag == "equal"
    )
    total = _nonblank(ours)
    return {"generated": kept, "hand": total - kept}


def scaffold(weaver: Path, scratch: Path) -> Path:
    spec = scratch / f"{weaver.name}.spec.toml"
    shutil.copy(weaver / "weaver.spec.toml", spec)  # outside weavers/ (AGENTS.md)
    dest = scratch / weaver.name
    subprocess.run(
        ["weaverkit", "new", "--spec", str(spec), "--dest", str(dest)],
        check=True,
        capture_output=True,
        text=True,
    )
    return dest


def weaver_lines(weaver: Path, scratch: Path) -> dict[str, Any]:
    dest = scaffold(weaver, scratch)
    totals = {"src": {"generated": 0, "hand": 0}, "tests": {"generated": 0, "hand": 0}}
    for path in sorted(weaver.rglob("*.py")):
        rel = path.relative_to(weaver)
        if "__pycache__" in rel.parts:
            continue
        part = "tests" if rel.parts[0] == "tests" else "src"
        counts = compare(path, dest / rel)
        for key in counts:
            totals[part][key] += counts[key]
    spec_lines = _nonblank(_lines(weaver / "weaver.spec.toml"))
    return {"weaver": weaver.name, "spec": spec_lines, **totals}


def first_version(weaver: Path, commit: str, scratch: Path) -> dict[str, Any] | None:
    """The same split for the weaver as first committed, against that day's scaffold.

    The scaffold has changed since the early weavers were added, so today's scaffold
    would misjudge them. This extracts the commit's own weaverkit and core, scaffolds the
    commit's spec with them, and compares the weaver as it was then.
    """
    files = _git("ls-tree", "-r", "--name-only", commit).splitlines()
    spec = next((f for f in files if f.endswith(f"{weaver.name}/weaver.spec.toml")), None)
    cli = next((f for f in files if f.endswith("src/weaverkit/cli.py")), None)
    core = next((f for f in files if f.endswith("src/braidworks/core/__init__.py")), None)
    if not (spec and cli and core):
        return None
    tree = scratch / f"tree-{commit}"
    if not tree.exists():
        tree.mkdir()
        archive = subprocess.run(
            ["git", "archive", commit], cwd=ROOT, check=True, capture_output=True
        ).stdout
        subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
    weaverkit_src = tree / cli.removesuffix("/weaverkit/cli.py")
    core_src = tree / core.removesuffix("/braidworks/core/__init__.py")
    spec_copy = scratch / f"{weaver.name}-{commit}.spec.toml"
    shutil.copy(tree / spec, spec_copy)
    dest = scratch / f"gen-{commit}" / weaver.name
    code = (
        "import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]];"
        "from weaverkit.cli import main; sys.argv = sys.argv[2:3] + sys.argv[3:]; main()"
    )
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            code,
            str(weaverkit_src),
            str(core_src),
            "new",
            "--spec",
            str(spec_copy),
            "--dest",
            str(dest),
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=scratch,
    )
    real = tree / spec.removesuffix("/weaver.spec.toml")
    totals = {"src": {"generated": 0, "hand": 0}, "tests": {"generated": 0, "hand": 0}}
    for path in sorted(real.rglob("*.py")):
        rel = path.relative_to(real)
        part = "tests" if rel.parts[0] == "tests" else "src"
        counts = compare(path, dest / rel)
        for key in counts:
            totals[part][key] += counts[key]
    return {"commit": commit, "spec": _nonblank(_lines(tree / spec)), **totals}


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()


def first_added(weaver: Path) -> dict[str, Any]:
    log = _git(
        "log",
        "--diff-filter=A",
        "--follow",
        "--format=%h|%aI|%s",
        "--",
        str((weaver / "weaver.spec.toml").relative_to(ROOT)),
    ).splitlines()
    commit, date, subject = log[-1].split("|", 2)
    match = re.search(r"\(#(\d+)\)", subject)
    return {
        "commit": commit,
        "date": date,
        "subject": subject,
        "pr": int(match.group(1)) if match else None,
    }


def pr_times(number: int) -> dict[str, Any] | None:
    try:
        out = subprocess.run(
            ["gh", "pr", "view", str(number), "--json", "createdAt,mergedAt,commits"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    data = json.loads(out)
    commits = data.get("commits") or []
    return {
        "created": data.get("createdAt"),
        "merged": data.get("mergedAt"),
        "first_commit": commits[0]["authoredDate"] if commits else None,
    }


def repair_size(entry: dict[str, Any]) -> dict[str, Any]:
    ref = entry["commit"]
    if ref is None and entry["pr"]:
        ref = _pr_merge_commit(entry["pr"])
    if ref is None:
        return {**entry, "code_lines_changed": None, "test_lines_changed": None}
    stat = _git("show", "--numstat", "--format=", ref)
    code = tests = 0
    for line in stat.splitlines():
        added, deleted, path = line.split("\t", 2)
        if not added.isdigit() or path.endswith((".md", ".lock")) or "CHANGELOG" in path:
            continue
        # the PR may fix other things too
        if entry.get("path", f"{entry['source']}_weaver/") not in path:
            continue
        changed = int(added) + int(deleted)
        if "/tests/" in path:
            tests += changed
        else:
            code += changed
    return {**entry, "commit": ref, "code_lines_changed": code, "test_lines_changed": tests}


def _pr_merge_commit(number: int) -> str | None:
    try:
        out = subprocess.run(
            ["gh", "pr", "view", str(number), "--json", "mergeCommit"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    commit = (json.loads(out).get("mergeCommit") or {}).get("oid")
    return commit[:7] if commit else None


def cmd_lines(args: argparse.Namespace) -> None:
    weavers = sorted(
        p
        for p in WEAVERS.iterdir()
        if p.is_dir() and (p / "weaver.spec.toml").exists() and p.name not in SKIP
    )
    rows = []
    with tempfile.TemporaryDirectory() as scratch:
        for weaver in weavers:
            row = weaver_lines(weaver, Path(scratch))
            added = first_added(weaver)
            row["added"] = added
            row["pr_times"] = pr_times(added["pr"]) if added["pr"] else None
            row["first_version"] = first_version(weaver, added["commit"], Path(scratch))
            rows.append(row)
    out = {"weavers": rows, "repairs": [repair_size(r) for r in REPAIRS]}
    args.out.write_text(json.dumps(out, indent=1) + "\n")


def cmd_table(args: argparse.Namespace) -> None:
    data = json.loads(args.results.read_text())
    rows = data["weavers"]
    print(
        "| Source | Spec (hand) | Code: generated | Code: by hand | Tests: generated | "
        "Tests: by hand |"
    )
    print("|---|---|---|---|---|---|")
    for r in rows:
        print(
            f"| {r['weaver'].removesuffix('_weaver')} | {r['spec']} | "
            f"{r['src']['generated']} | {r['src']['hand']} | {r['tests']['generated']} | "
            f"{r['tests']['hand']} |"
        )
    hand = sorted(r["src"]["hand"] for r in rows)
    gen = sum(r["src"]["generated"] for r in rows)
    total = gen + sum(hand)
    median = (
        hand[len(hand) // 2]
        if len(hand) % 2
        else (hand[len(hand) // 2 - 1] + hand[len(hand) // 2]) / 2
    )
    print(
        f"\n{len(rows)} sources. Code written by hand per source: median {median}, "
        f"range {hand[0]}–{hand[-1]}. Generated: {gen} of {total} code lines "
        f"({100 * gen / total:.0f}%)."
    )
    print("\n**First version** (as first committed, against that day's scaffold)\n")
    print("| Source | Added | Spec | Code: generated | Code: by hand | Tests: by hand |")
    print("|---|---|---|---|---|---|")
    firsts = [r for r in rows if r.get("first_version")]
    for r in firsts:
        f = r["first_version"]
        print(
            f"| {r['weaver'].removesuffix('_weaver')} | {r['added']['date'][:10]} | "
            f"{f['spec']} | {f['src']['generated']} | {f['src']['hand']} | "
            f"{f['tests']['hand']} |"
        )
    first_hand = sorted(r["first_version"]["src"]["hand"] for r in firsts)
    if first_hand:
        mid = len(first_hand) // 2
        median_first = (
            first_hand[mid] if len(first_hand) % 2 else (first_hand[mid - 1] + first_hand[mid]) / 2
        )
        print(
            f"\nFirst versions: code by hand median {median_first}, range "
            f"{first_hand[0]}–{first_hand[-1]} ({len(firsts)} sources)."
        )
    print(
        "\n| Source | Upstream change | Broken | Fixed | Days | Code lines changed | "
        "Test lines changed |"
    )
    print("|---|---|---|---|---|---|---|")
    from datetime import date

    for r in data["repairs"]:
        days = (date.fromisoformat(r["fixed"]) - date.fromisoformat(r["broken"])).days
        print(
            f"| {r['source']} | {r['change']} | {r['broken']} | {r['fixed']} | {days} | "
            f"{r['code_lines_changed']} | {r['test_lines_changed']} |"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    lines = sub.add_parser("lines")
    lines.add_argument("--out", type=Path, required=True)
    table = sub.add_parser("table")
    table.add_argument("results", type=Path)
    args = parser.parse_args()
    {"lines": cmd_lines, "table": cmd_table}[args.command](args)


if __name__ == "__main__":
    main()
