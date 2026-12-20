"""Write the README's example table from a real run of the README's own example (#460).

The query is the first ```python block in README.md, so the table always answers the code
above it. The numbers change as the databases grow, so the text carries the run's date.

    uv run python tools/gen_readme_example.py           # run it and rewrite the table
    uv run python tools/gen_readme_example.py --diff    # run it and only say what moved
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

README = Path(__file__).resolve().parents[1] / "README.md"
START, END = "<!-- example: start (make readme-example) -->\n", "<!-- example: end -->"
# Wanted field -> (column heading, what its items are called, shown as code)
COLUMNS = {
    "structure.pdb.ids": ("PDBe structures", "structures", True),
    "go.term": ("QuickGO terms", "terms", True),
    "pathway.reactome.names": ("Reactome pathways", "pathways", False),
}


def example_code(readme: str) -> str:
    """The README's first Python block."""
    found = re.search(r"```python\n(.*?)```", readme, re.DOTALL)
    if found is None:
        raise ValueError("README.md has no ```python block")
    return found[1]


def table(result: Any) -> str:
    """One row per input: each list's first item and the list's full size."""
    lines = [
        "| Gene | " + " | ".join(heading for heading, _, _ in COLUMNS.values()) + " |",
        "| --- " * (len(COLUMNS) + 1) + "|",
    ]
    for row in result.rows:
        if row["status"] != "resolved" or row["missing"]:
            raise ValueError(f"{row['input']} did not resolve fully; the README was not changed")
        cells = []
        for field, (_, noun, as_code) in COLUMNS.items():
            items = row[field]
            first = f"`{items[0]}`" if as_code else str(items[0])
            cells.append(f"{first}<br>{items.total} {noun}")
        lines.append(f"| {row['input']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def section(result: Any, day: date) -> str:
    return (
        "`result.to_pandas()` returns one row per gene, with a list in each requested field. "
        f"Both genes resolved in this run on {day.day} {day:%B %Y}. The table shows the first "
        f"item of each list alongside the list's size.\n\n{table(result)}\n"
    )


def current(readme: str) -> str:
    return readme[readme.index(START) + len(START) : readme.index(END)]


def rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("|")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--diff", action="store_true", help="print what moved; write nothing")
    args = parser.parse_args(argv)
    readme = README.read_text(encoding="utf-8")
    names: dict[str, Any] = {}
    exec(compile(example_code(readme), str(README), "exec"), names)  # the README's own code
    new, old = section(names["result"], datetime.now(UTC).date()), current(readme)
    if not args.diff:
        README.write_text(readme.replace(START + old, START + new), encoding="utf-8")
        print("README.md example table written")
    elif rows(new) == rows(old):
        print("The README's example table matches a run today.")
    else:
        print("The README's example table has moved (`make readme-example` rewrites it):\n")
        print("```diff")
        print("\n".join([f"- {x}" for x in rows(old)[2:]] + [f"+ {x}" for x in rows(new)[2:]]))
        print("```")
    return 0


if __name__ == "__main__":
    sys.exit(main())
