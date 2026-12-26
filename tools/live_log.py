"""Weekly live-run drift log: one row per source per live run (#436).

    uv run python tools/live_log.py parse live.log --run-id 123 --date 2026-12-14 \\
        --commit abc1234 >> docs/internal/live-runs.tsv
    uv run python tools/live_log.py backfill            # every live run whose log GitHub kept
    uv run python tools/live_log.py summary              # markdown table for the paper

The weekly Live E2E workflow (`.github/workflows/live.yml`) runs every weaver's suite
against the real upstream services. `parse` reads its log and gives each weaver one
result:

- `passed`: every test passed.
- `failed`: a live test failed: the upstream changed (schema, endpoint, data) or the
  weaver broke against it.
- `unavailable`: no failure, but a test reported the upstream unreachable (timeout,
  connection, rate limit) and skipped.
- `not run`: the weaver's suite did not run (before keep-going runs, an earlier
  failing package stopped the job).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

LOG = Path("docs/internal/live-runs.tsv")
FIELDS = [
    "run_date",
    "run_id",
    "commit",
    "source",
    "result",
    "passed",
    "failed",
    "skipped",
    "detail",
    "verdict",  # the upstream watch's verdict for the source (#456); empty before it
    "finding_keys",  # its findings' detector:kind, distinct and sorted
]
_PREFIX = re.compile(r"^\S+\s+[^\t]*\t\d{4}-\d\d-\d\dT[\d:.]+Z ")  # gh run view --log
_STAMP = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ")  # raw step log
_ENTER = re.compile(r"Entering directory '.*/weavers/(\w+)_weaver'")
_LEAVE = re.compile(r"Leaving directory '.*/weavers/(\w+)_weaver'")
# Counts can be two words ("10 subtests passed"); those are not tests and are not counted.
_SUMMARY = re.compile(r"^=*\s*(\d+ [a-z]+(?: [a-z]+)?(?:, \d+ [a-z]+(?: [a-z]+)?)*) in [\d.]+s")
_UPSTREAM = re.compile(r"upstream .*green-light if expected:.*")


def _clean(line: str) -> str:
    line = _PREFIX.sub("", line.rstrip("\n"))
    return _STAMP.sub("", line)


def parse(text: str, sources: list[str] | None = None) -> list[dict]:
    """One result per weaver from a Live E2E log."""
    found: dict[str, dict] = {}
    current = None
    for raw in text.splitlines():
        line = _clean(raw)
        if m := _ENTER.search(line):
            current = m.group(1)
            found[current] = {"source": current, "passed": 0, "failed": 0, "skipped": 0,
                              "errors": [], "upstream": []}  # fmt: skip
            continue
        if current is None:
            continue
        if _LEAVE.search(line):
            current = None
            continue
        if m := _SUMMARY.match(line.strip()):
            for count, kind in re.findall(r"(\d+) ([a-z]+(?: [a-z]+)?)", m.group(1)):
                key = {"passed": "passed", "failed": "failed", "error": "failed",
                       "errors": "failed", "skipped": "skipped"}.get(kind)  # fmt: skip
                if key:
                    found[current][key] += int(count)
        elif line.startswith("E   ") and len(found[current]["errors"]) < 1:
            found[current]["errors"].append(line[1:].strip())
        elif m := _UPSTREAM.search(line):
            found[current]["upstream"].append(m.group(0))
    rows = []
    for source in sources or sorted(found):
        entry = found.get(source)
        if entry is None:
            rows.append({"source": source, "result": "not run", "passed": "", "failed": "",
                         "skipped": "", "detail": ""})  # fmt: skip
            continue
        if entry["failed"]:
            result, detail = "failed", (entry["errors"] or [""])[0]
        elif entry["upstream"]:
            result, detail = "unavailable", entry["upstream"][0]
        else:
            result, detail = "passed", ""
        rows.append({"source": source, "result": result, "passed": entry["passed"],
                     "failed": entry["failed"], "skipped": entry["skipped"],
                     "detail": detail[:200]})  # fmt: skip
    return rows


WEAVERS = Path(__file__).resolve().parents[1] / "weavers"


def weaver_sources(root: Path = WEAVERS) -> list[str]:
    return sorted(
        p.name.removesuffix("_weaver")
        for p in root.glob("*_weaver")
        if (p / "pyproject.toml").exists() and p.name != "example_weaver"
    )


def read_log(path: Path = LOG) -> list[dict]:
    if not path.exists():
        return []
    with path.open() as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_rows(rows: list[dict], path: Path = LOG) -> None:
    rows = sorted(rows, key=lambda r: (r["run_date"], r["run_id"], r["source"]))
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=FIELDS, delimiter="\t", lineterminator="\n", restval=""
    )
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(buf.getvalue())


def add_run(log_text: str, run_id: str, run_date: str, commit: str, path: Path = LOG) -> int:
    """Parse one run's log and add its rows, replacing any earlier rows of that run."""
    rows = [r for r in read_log(path) if r["run_id"] != run_id]
    new = [{"run_date": run_date, "run_id": run_id, "commit": commit, **r}
           for r in parse(log_text, weaver_sources())]  # fmt: skip
    write_rows(rows + new, path)
    return len(new)


def add_verdicts(report: Path, run_id: str, path: Path = LOG) -> int:
    """Fill this run's rows with the upstream watch's verdicts (``weaverkit watch --json``):
    per source the verdict decided by the earliest rule across its backends."""
    import json

    verdicts: dict[str, dict] = {}
    for v in json.loads(report.read_text()).get("verdicts", []):
        if v["source"] not in verdicts or v["row"] < verdicts[v["source"]]["row"]:
            verdicts[v["source"]] = v
    rows = read_log(path)
    filled = 0
    for row in rows:
        v = verdicts.get(row["source"]) if row["run_id"] == run_id else None
        if v is not None:
            row["verdict"] = v["verdict"]
            keys = {f"{f['detector']}:{f['kind']}" for f in v.get("findings", [])}
            row["finding_keys"] = " ".join(sorted(keys))
            filled += 1
    write_rows(rows, path)
    return filled


def backfill(path: Path = LOG, workflow: str = "live.yml") -> None:
    runs = json.loads(subprocess.run(
        ["gh", "run", "list", "--workflow", workflow, "--limit", "200",
         "--json", "databaseId,createdAt,headSha,event"],
        check=True, capture_output=True, text=True).stdout)  # fmt: skip
    for run in sorted(runs, key=lambda r: r["createdAt"]):
        log = subprocess.run(["gh", "run", "view", str(run["databaseId"]), "--log"],
                             capture_output=True, text=True, check=False)  # fmt: skip
        if log.returncode != 0 or "Entering directory" not in log.stdout:
            print(f"{run['databaseId']} {run['createdAt'][:10]}: no log kept", file=sys.stderr)
            continue
        n = add_run(log.stdout, str(run["databaseId"]), run["createdAt"][:10],
                    run["headSha"][:7], path)  # fmt: skip
        print(f"{run['databaseId']} {run['createdAt'][:10]}: {n} sources", file=sys.stderr)


def summary(rows: list[dict]) -> str:
    """Per source: how often it ran, failed or was unreachable, and how long fixes took."""
    by_source: dict[str, list[dict]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: (r["run_date"], r["run_id"])):
        by_source[row["source"]].append(row)
    first = min((r["run_date"] for r in rows), default="")
    last = max((r["run_date"] for r in rows), default="")
    lines = [
        f"Live runs from {first} to {last}: {len({r['run_id'] for r in rows})} runs.",
        "",
        "| Source | Ran | Passed | Failed | Unreachable | Not run | Breaks | Days to fix |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for source, runs in sorted(by_source.items()):
        counts = defaultdict(int)
        for r in runs:
            counts[r["result"]] += 1
        # A break: a failed run after a passing (or first) run; fixed at the next pass.
        fixes, open_since, breaks = [], None, 0
        for r in runs:
            if r["result"] == "failed" and open_since is None:
                open_since, breaks = r["run_date"], breaks + 1
            elif r["result"] == "passed" and open_since is not None:
                fixes.append(
                    (date.fromisoformat(r["run_date"]) - date.fromisoformat(open_since)).days
                )
                open_since = None
        fix = ", ".join(str(d) for d in fixes)
        if open_since is not None:
            fix = (fix + ", " if fix else "") + f"open since {open_since}"
        ran = len(runs) - counts["not run"]
        lines.append(f"| {source} | {ran} | {counts['passed']} | {counts['failed']} | "
                     f"{counts['unavailable']} | {counts['not run']} | {breaks} | {fix or '-'} |")  # fmt: skip
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("add", help="add one run's results to the log")
    p.add_argument("logfile", type=Path)
    p.add_argument("--run-id", required=True)
    p.add_argument("--date", default=datetime.now(UTC).date().isoformat())
    p.add_argument("--commit", default="")
    p.add_argument("--log", type=Path, default=LOG)
    p.add_argument("--watch", type=Path, help="weaverkit watch --json report: add verdicts")
    b = sub.add_parser("backfill", help="add every live run whose log GitHub still keeps")
    b.add_argument("--log", type=Path, default=LOG)
    s = sub.add_parser("summary", help="print the per-source table")
    s.add_argument("--log", type=Path, default=LOG)
    args = parser.parse_args()
    if args.command == "add":
        n = add_run(args.logfile.read_text(errors="replace"), args.run_id, args.date,
                    args.commit, args.log)  # fmt: skip
        print(f"{n} sources recorded for run {args.run_id}")
        if args.watch and args.watch.is_file():
            print(f"{add_verdicts(args.watch, args.run_id, args.log)} verdicts recorded")
    elif args.command == "backfill":
        backfill(args.log)
    else:
        print(summary(read_log(args.log)))


if __name__ == "__main__":
    main()
