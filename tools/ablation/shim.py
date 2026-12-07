#!/usr/bin/env python3
"""`weaverkit` for condition B of the ablation (#394): scaffolding only, no checks.

Copied into a B workspace as `bin/weaverkit`. Only `new` runs. After scaffolding it
removes everything that runs a check or tells the agent to run one: the generated
tests, the Makefile's verify target, the worklist and contributing guide, and README
lines about verifying. Comments in generated source may still mention `verify`; that
leak is recorded in the protocol and B transcripts are scanned for verify calls.
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
from pathlib import Path

REMOVED_FILES = (
    "tests/test_conformance.py",
    "tests/test_contract.py",
    "tests/test_e2e_live.py",
    "IMPLEMENTATION.md",
    "CONTRIBUTING.md",
)
CHECK_WORDS = re.compile(r"verify|conformance|contract", re.IGNORECASE)


def _prune_makefile(text: str) -> str:
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        if re.match(r"^[A-Za-z_-]*verify[A-Za-z_-]*:", line) or re.match(r"^test-live:", line):
            skipping = True
            continue
        if skipping and line.startswith("\t"):
            continue
        skipping = False
        if CHECK_WORDS.search(line):
            line = re.sub(r"\s*\bverify\b", "", line) if line.startswith(".PHONY") else ""
        out.append(line)
    return "".join(out)


def prune(dest: Path) -> None:
    """Remove the checks from a freshly scaffolded package in ``dest``."""
    for relative in REMOVED_FILES:
        (dest / relative).unlink(missing_ok=True)
    makefile = dest / "Makefile"
    if makefile.exists():
        makefile.write_text(_prune_makefile(makefile.read_text()))
    readme = dest / "README.md"
    if readme.exists():
        lines = readme.read_text().splitlines(keepends=True)
        readme.write_text("".join(line for line in lines if not CHECK_WORDS.search(line)))


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "new":
        print("Only `weaverkit new` is available in this workspace.", file=sys.stderr)
        return 2
    from weaverkit.cli import main as weaverkit_main

    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        code = weaverkit_main(argv)
    for line in captured.getvalue().splitlines():
        if not line.startswith("next:"):
            print(line)
    dest = next((a.split("=", 1)[1] for a in argv if a.startswith("--dest=")), None)
    if dest is None and "--dest" in argv:
        dest = argv[argv.index("--dest") + 1]
    if code == 0 and dest:
        prune(Path(dest))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
