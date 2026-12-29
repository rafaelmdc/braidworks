"""Run the full ablation (#414): every cell of the plan, results committed as they come.

    python tools/ablation/batch.py --model claude-opus-5-6 --results REPO_DIR

The plan is the 8 experiment sources × 4 conditions × 2 runs, shuffled once with a fixed
seed so that time of day and source drift do not line up with a condition. A cell already
scored in the runs folder is skipped, so the batch can be stopped and started again.

- A run stopped by the subscription's usage limit is not scored: the batch waits until
  the window resets and runs the cell again.
- Any other environment failure (the workspace did not install) is restarted from an
  empty workspace with the step-in recorded; after two restarts the cell is left as an
  environment failure and the batch moves on (protocol, #395).
- After each scored run, every scored run is written to
  docs/internal/benchmarks/ablation-runs.tsv in REPO_DIR, which is committed and pushed.
  The table holds outcomes, rates and counts only; transcripts, weavers and probe outputs
  (which contain the answers) stay in the private runs folder.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import random
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import collect
import make_workspace

HERE = Path(__file__).resolve().parent
PRIVATE = Path.home() / "braidworks-ablation"
SOURCES = ("bugsigdb", "chembl", "clinvar", "ensembl", "hpa", "interpro", "mgnify", "opentargets")
REPEATS = 2
SEED = 414
TABLE = Path("docs/internal/benchmarks/ablation-runs.tsv")
MAX_RESTARTS = 2


def plan(seed: int = SEED) -> list[tuple[str, str, int]]:
    cells = [
        (source, condition, repeat)
        for source in SOURCES
        for condition in make_workspace.CONDITIONS
        for repeat in range(1, REPEATS + 1)
    ]
    random.Random(seed).shuffle(cells)
    return cells


def _records(runs: Path):
    for path in sorted(runs.glob("*/run.json")):
        yield path.parent, json.loads(path.read_text())


def remaining(cells: list[tuple[str, str, int]], runs: Path) -> list[tuple[str, str, int]]:
    scored = Counter((r["source"], r["condition"]) for _, r in _records(runs) if "score" in r)
    return [cell for cell in cells if scored[cell[:2]] < cell[2]]


def resets_at(run_dir: Path) -> int | None:
    """When the usage window that stopped this run resets (epoch seconds)."""
    path = run_dir / "transcript.jsonl"
    if not path.is_file():
        return None
    reset = None
    for line in path.read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "rate_limit_event":
            reset = (event.get("rate_limit_info") or {}).get("resetsAt") or reset
    return reset


def _newest(runs: Path, source: str, condition: str, after: set[Path]) -> tuple[Path, dict]:
    new = [(d, r) for d, r in _records(runs) if d not in after and r.get("source") == source
           and r.get("condition") == condition]  # fmt: skip
    if not new:
        raise SystemExit(f"{source} {condition}: run.py left no run.json")
    return max(new, key=lambda item: item[0].name)


def _commit(repo: Path, runs: Path, message: str) -> None:
    rows, _ = collect.collect(runs)
    table = repo / TABLE
    with table.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    subprocess.run(["git", "-C", str(repo), "add", str(TABLE)], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", message], check=True)
    subprocess.run(["git", "-C", str(repo), "push", "-q"], check=False)


def _log(text: str) -> None:
    print(f"{datetime.datetime.now(datetime.UTC):%Y-%m-%d %H:%M} {text}", flush=True)


def run_cell(cell, args) -> None:
    source, condition, repeat = cell
    restarts, previous = 0, None
    while True:
        before = {d for d, _ in _records(args.runs)}
        argv = [sys.executable, str(HERE / "run.py"), condition, source,
                "--model", args.model, "--runs", str(args.runs)]  # fmt: skip
        if previous:
            argv += ["--step-in-of", previous, "--step-in-reason", "workspace install failed"]
        subprocess.run(argv, check=False)
        run_dir, record = _newest(args.runs, source, condition, before)
        if "score" in record:
            done = len(plan(args.seed)) - len(remaining(plan(args.seed), args.runs))
            score = record["score"]
            _log(f"{record['run_id']}: {score['counts']} ({done}/64)")
            _commit(args.results, args.runs,
                    f"Ablation run {done}/64: {source} {condition} (repeat {repeat})\n\n"
                    f"{record['run_id']}: silent wrong {score['counts']['silent_wrong']}/"
                    f"{score['pairs']}, correct {score['counts']['correct']}/{score['pairs']}")  # fmt: skip
            return
        if record.get("stage") == "usage limit":
            reset = resets_at(run_dir) or time.time() + 3600
            _log(f"{record['run_id']}: usage limit; waiting until "
                 f"{datetime.datetime.fromtimestamp(reset, datetime.UTC):%H:%M} UTC")  # fmt: skip
            time.sleep(max(0, reset - time.time()) + 60)
            continue
        restarts += 1
        _log(f"{record['run_id']}: environment failure ({record.get('stage')}), restart {restarts}")
        if restarts > MAX_RESTARTS:
            _log(
                f"{source} {condition}: left as an environment failure after {MAX_RESTARTS} restarts"
            )
            return
        previous = record["run_id"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--runs", type=Path, default=PRIVATE / "runs")
    parser.add_argument(
        "--results", type=Path, required=True, help="the git checkout to commit the table in"
    )
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    todo = remaining(plan(args.seed), args.runs)
    _log(f"{len(todo)} of {len(plan(args.seed))} cells to run")
    for cell in todo:
        if cell in remaining(plan(args.seed), args.runs):
            run_cell(cell, args)
    _log("plan complete")


if __name__ == "__main__":
    main()
