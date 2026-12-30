"""Collect every scored ablation run into one table, a row per run (#413, #416).

    python tools/ablation/collect.py [--runs DIR] [--out runs.tsv]

Runs stopped by the environment (usage limit, workspace install) have no score; they
are listed apart, with their reason, and never enter the table.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import process

PRIVATE = Path.home() / "braidworks-ablation"
KINDS = ("tests", "verify", "live")


def _row(record: dict) -> dict:
    agent, score = record["agent"], record["score"]
    usage = (agent.get("result_event") or {}).get("usage") or {}
    proc = score.get("process") or {}
    # A single command longer than the whole run: the machine slept during it, so the
    # timestamps behind the time breakdown are not the run's time (correctness and tokens
    # are unaffected).
    gap = (proc.get("longest_command") or 0) > (agent.get("wall_seconds") or 0)
    row = {
        "run_id": record["run_id"],
        "condition": record["condition"],
        "source": record["source"],
        "model": record.get("model"),
        "pairs": score["pairs"],
        **{k: score["counts"][k] for k in ("correct", "silent_wrong", "honest_miss", "broken")},
        "silent_wrong_rate": score["silent_wrong_rate"],
        "correct_rate": score["correct_rate"],
        "list_precision": score.get("list_precision"),
        "list_recall": score.get("list_recall"),
        "stop": agent.get("stop"),
        "wall_seconds": agent.get("wall_seconds"),
        "turns": (agent.get("result_event") or {}).get("num_turns"),
        "tokens_counted": agent.get("counted_tokens"),
        "tokens_input": usage.get("input_tokens"),
        "tokens_output": usage.get("output_tokens"),
        "tokens_cache_write": usage.get("cache_creation_input_tokens"),
        "tokens_cache_read": usage.get("cache_read_input_tokens"),
        "declared_done": proc.get("declared_done"),
        "got_through": len((proc.get("got_through") or {}).get("fields", [])),
        "got_through_fields": ";".join((proc.get("got_through") or {}).get("fields", [])),
        "caught_share": proc.get("caught_share"),
        "leakage": len(score.get("leakage") or []),
        "time_model": round(
            ((agent.get("result_event") or {}).get("duration_api_ms") or 0) / 1000, 1
        ),
        **{f"time_{k}": None if gap else v for k, v in (proc.get("time_by_kind") or {}).items()},
        "clock_gap": gap,
        "step_in_of": (record.get("step_in") or {}).get("of"),
        "step_in_reason": (record.get("step_in") or {}).get("reason"),
    }
    for kind in KINDS:
        row[f"checks_{kind}"] = (proc.get("checks_run") or {}).get(kind)
        row[f"caught_{kind}"] = (proc.get("caught") or {}).get(kind)
        row[f"first_pass_{kind}"] = (proc.get("runs_to_first_pass") or {}).get(kind)
        row[f"final_pass_{kind}"] = (proc.get("final_pass") or {}).get(kind)
    return row


def collect(runs: Path) -> tuple[list[dict], list[dict]]:
    rows, failures = [], []
    for path in sorted(runs.glob("*/run.json")):
        record = json.loads(path.read_text())
        transcript = path.parent / "transcript.jsonl"
        proc = (record.get("score") or {}).get("process") or {}
        if "score" in record and "longest_command" not in proc and transcript.is_file():
            # scored before these measures existed: compute them from the transcript
            record["score"]["process"] = process.measure(
                transcript.read_text(), record["score"].get("per_pair", [])
            )
        if "score" in record:
            rows.append(_row(record))
        else:
            failures.append({k: record.get(k) for k in ("run_id", "outcome", "stage")})
    return rows, failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=PRIVATE / "runs")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    rows, failures = collect(args.runs)
    out = args.out.open("w", newline="") if args.out else sys.stdout
    if rows:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
    for failure in failures:
        print(f"not scored: {failure['run_id']} ({failure['stage']})", file=sys.stderr)


if __name__ == "__main__":
    main()
