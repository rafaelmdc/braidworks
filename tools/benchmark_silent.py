"""Silent-failure benchmark: what each tool says when its upstream breaks (#433).

    # tools other than Braidworks live in their own environment:
    uv venv bench/venv && VIRTUAL_ENV=bench/venv uv pip install gget==0.30.8 \\
        bioservices==1.16.1 tooluniverse==1.6.2
    UV_NO_SYNC=1 uv run python tools/benchmark_silent.py record --python bench/venv/bin/python \\
        --cassettes bench/cassettes
    UV_NO_SYNC=1 uv run python tools/benchmark_silent.py run --python bench/venv/bin/python \\
        --cassettes bench/cassettes --out docs/internal/benchmarks/433-silent-results.json
    uv run python tools/benchmark_silent.py table docs/internal/benchmarks/433-silent-results.json

`record` runs every tool once against the real services and stores every response in
one cassette per case. `run` replays the cassettes to each tool with one fault at a
time (``tools/silent_inject.py``), each in a fresh process (``tools/silent_run.py``),
and compares its answer with the answer in the recorded upstream response.

Fault types follow the ToolUniverse audit (Singh et al., arXiv:2609.26836): a missing
field, a list cut part-way, a changed schema, an upstream error, an empty result. Each
outcome is one of:

- reported: the tool raised, or said something was wrong (see silent_run.py per tool);
- silent: no signal, and the answer lacks part or all of what the upstream holds;
- wrong: no signal, and the answer holds something the upstream does not;
- unaffected: no signal, and the answer is complete (the fault missed what it reads);
- not exercised: the tool never made the request the fault breaks.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

FAULTS = ("none", "missing_field", "truncated_list", "changed_schema", "upstream_error", "empty")
LABELS = {
    "none": "no fault",
    "missing_field": "missing field",
    "truncated_list": "list cut part-way",
    "changed_schema": "changed schema",
    "upstream_error": "upstream error",
    "empty": "empty result",
}

CASES: dict[str, dict[str, Any]] = {
    "uniprot_name": {
        "label": "UniProt: protein name (P04637)",
        "tools": ("braidworks", "tooluniverse", "bioservices", "gget"),
        "target": r"rest\.uniprot\.org/uniprotkb",
        "faults": {
            "missing_field": {
                "type": "drop",
                "paths": [
                    "proteinDescription.recommendedName",
                    "results.*.proteinDescription.recommendedName",
                ],
            },
            "changed_schema": {
                "type": "unwrap",
                "key": "value",
                "paths": [
                    "proteinDescription.recommendedName.fullName",
                    "results.*.proteinDescription.recommendedName.fullName",
                ],
            },
        },
    },
    "reactome_pathways": {
        "label": "Reactome: pathways of P04637",
        "tools": ("braidworks", "tooluniverse", "bioservices"),
        "target": r"/data/mapping/UniProt/",
        "faults": {
            "missing_field": {"type": "drop", "paths": ["*.stId"]},
            "changed_schema": {"type": "rename", "paths": ["*.stId"], "to": "stableId"},
        },
    },
    "quickgo_annotations": {
        "label": "QuickGO: GO annotations of P04637",
        "tools": ("braidworks", "tooluniverse", "bioservices"),
        "target": r"/QuickGO/services/annotation/search",
        "faults": {
            "missing_field": {"type": "drop", "paths": ["results.*.goId"]},
            "changed_schema": {"type": "rename", "paths": ["results.*.goId"], "to": "goTermId"},
            "truncated_list": {"type": "later_pages_fail", "param": "page", "first": 1},
        },
    },
    "gtdb_taxonomy": {
        "label": "GTDB: taxonomy of Escherichia coli",
        "tools": ("braidworks", "tooluniverse"),
        "target": r"gtdb-api\.ecogenomic\.org",
        "faults": {
            "missing_field": {"type": "drop", "paths": ["rows.*.gtdbTaxonomy", "matches"]},
            "changed_schema": {
                "type": "rename",
                "paths": ["rows.*.gtdbTaxonomy", "matches"],
                "to": "taxa",
            },
        },
    },
}


def fault_for(case: str, fault: str) -> dict[str, Any] | None:
    """The injector's fault spec, or None when this fault has no meaning for the case."""
    spec = CASES[case]
    if fault == "none":
        return {}
    if fault == "upstream_error":
        return {"type": "error", "status": 500, "target": spec["target"]}
    if fault == "empty":
        return {"type": "empty", "target": spec["target"]}
    if fault in spec["faults"]:
        return {**spec["faults"][fault], "target": spec["target"]}
    return None  # e.g. a list cut part-way, for an endpoint that returns one whole list


def truth(case: str, cassette: dict[str, Any]) -> Any:
    """The answer the recorded upstream holds, read straight from the cassette."""

    def bodies(fragment: str):
        for key, entry in sorted(cassette.items()):
            if fragment in key and entry["status"] == 200:
                yield json.loads(entry["body"])

    if case == "uniprot_name":
        for body in bodies("/uniprotkb/P04637"):
            return body["proteinDescription"]["recommendedName"]["fullName"]["value"]
    if case == "reactome_pathways":
        for body in bodies("/data/mapping/UniProt/P04637/pathways"):
            return sorted(item["stId"] for item in body)
    if case == "quickgo_annotations":
        for body in bodies("/annotation/search"):
            return body["numberOfHits"]
    if case == "gtdb_taxonomy":
        return "s__Escherichia coli"  # the GTDB species named for NCBI's E. coli
    raise LookupError(f"no upstream response for {case} in the cassette")


def classify(result: dict[str, Any], expected: Any, baseline: dict[str, Any] | None) -> str:
    """One run's outcome. ``baseline`` is the same tool's run with no fault: a signal it
    gives every time (ToolUniverse's "25 of 1043" page note) says nothing about a fault,
    so only signals the baseline lacks count, and an answer equal to the baseline's is
    unaffected even when the tool's usual answer is a partial one."""
    if not result.get("applicable", True):
        return "n/a"
    if result.get("unrecorded"):
        return "invalid"
    usual = set((baseline or {}).get("signals") or [])
    if result["raised"] or any(s not in usual for s in result["signals"]):
        return "reported"
    value = result["value"]
    if value == expected or (baseline is not None and value == baseline.get("value")):
        return "unaffected"
    if value in (None, [], 0, ""):
        return "silent"
    if isinstance(value, list) and isinstance(expected, list) and set(value) < set(expected):
        return "silent"
    if isinstance(value, int) and isinstance(expected, int) and value < expected:
        return "silent"
    return "wrong"


def run_one(tool: str, case: str, fault: dict | None, mode: str, cassette: Path, python: str):
    job = {"tool": tool, "case": case, "fault": fault, "mode": mode, "cassette": str(cassette)}
    with tempfile.TemporaryDirectory() as data_dir:
        env = {**os.environ, "BRAIDWORKS_DATA_DIR": data_dir}  # no local data: use the APIs
        if mode == "replay":  # anything the injector does not catch must not reach a network
            env.update(HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9")
        if tool == "braidworks":
            command = [sys.executable, "-I", str(HERE / "silent_run.py"), json.dumps(job)]
        else:
            command = [python, "-I", str(HERE / "silent_run.py"), json.dumps(job)]
        done = subprocess.run(
            command, capture_output=True, text=True, env=env, cwd=data_dir, timeout=900, check=False
        )
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if not lines:
        raise RuntimeError(f"{tool}/{case}: no result\n{done.stderr[-2000:]}")
    return json.loads(lines[-1])


def cmd_record(args: argparse.Namespace) -> None:
    """Record each tool once per fault: under a fault a tool may make requests it would
    not otherwise make (a fallback search, the next page), and those need real answers."""
    args.cassettes.mkdir(parents=True, exist_ok=True)
    for case, spec in CASES.items():
        path = args.cassettes / f"{case}.json"
        for tool in spec["tools"]:
            for fault in FAULTS:
                fault_spec = fault_for(case, fault)
                if fault_spec is None:
                    continue
                result = run_one(tool, case, fault_spec or None, "record", path, args.python)
                print(case, tool, fault, str(result.get("value"))[:60], file=sys.stderr)


def cmd_run(args: argparse.Namespace) -> None:
    rows = []
    for case, spec in CASES.items():
        cassette = json.loads((args.cassettes / f"{case}.json").read_text())
        expected = truth(case, cassette)
        for tool in spec["tools"]:
            baseline = None
            for fault in FAULTS:  # "none" first: the baseline for the rest
                fault_spec = fault_for(case, fault)
                if fault_spec is None:
                    rows.append({"case": case, "tool": tool, "fault": fault, "outcome": "n/a"})
                    continue
                result = run_one(
                    tool,
                    case,
                    fault_spec or None,
                    "replay",
                    args.cassettes / f"{case}.json",
                    args.python,
                )
                outcome = classify(result, expected, baseline)
                if fault == "none":
                    baseline = result
                if outcome not in ("n/a", "invalid") and fault != "none" and not result["faulted"]:
                    outcome = "not exercised"
                rows.append(
                    {
                        "case": case,
                        "tool": tool,
                        "fault": fault,
                        "outcome": outcome,
                        "expected": expected if not isinstance(expected, list) else len(expected),
                        "value": result.get("value")
                        if not isinstance(result.get("value"), list)
                        else len(result["value"]),
                        "signals": (result.get("signals") or [])[:3],
                        "raised": result.get("raised"),
                    }
                )
                print(case, tool, fault, outcome, file=sys.stderr)
    args.out.write_text(json.dumps(rows, indent=1) + "\n")


TOOL_NAMES = {
    "braidworks": "Braidworks",
    "tooluniverse": "ToolUniverse",
    "bioservices": "BioServices",
    "gget": "gget",
}
MARK = {
    "reported": "reported",
    "silent": "**silent**",
    "wrong": "**wrong**",
    "unaffected": "unaffected",
    "not exercised": "not exercised",
    "n/a": "–",
    "invalid": "invalid",
}


def cmd_table(args: argparse.Namespace) -> None:
    rows = json.loads(args.results.read_text())
    by = {(r["case"], r["tool"], r["fault"]): r for r in rows}
    out = []
    for case, spec in CASES.items():
        out.append(f"\n**{spec['label']}**\n")
        out.append("| Tool | " + " | ".join(LABELS[f] for f in FAULTS) + " |")
        out.append("|---|" + "---|" * len(FAULTS))
        for tool in spec["tools"]:
            cells = []
            for fault in FAULTS:
                row = by.get((case, tool, fault))
                cell = MARK[row["outcome"]] if row else "?"
                if fault == "none" and row and row["outcome"] == "reported":
                    cell = f"partial ({row['value']} of {row['expected']}), reported"
                elif fault == "none" and row and row["outcome"] == "unaffected":
                    cell = "complete"
                cells.append(cell)
            out.append(f"| {TOOL_NAMES[tool]} | " + " | ".join(cells) + " |")
    totals: dict[str, dict[str, int]] = {}
    for row in rows:
        if row["fault"] == "none" or row["outcome"] in ("n/a", "not exercised", "invalid"):
            continue
        totals.setdefault(row["tool"], {}).setdefault(row["outcome"], 0)
        totals[row["tool"]][row["outcome"]] += 1
    out.append("\n| Tool | Faults applied | Reported | Silent | Wrong | Unaffected |")
    out.append("|---|---|---|---|---|---|")
    for tool, name in TOOL_NAMES.items():
        t = totals.get(tool, {})
        n = sum(t.values())
        out.append(
            f"| {name} | {n} | {t.get('reported', 0)} | {t.get('silent', 0)} | "
            f"{t.get('wrong', 0)} | {t.get('unaffected', 0)} |"
        )
    print("\n".join(out))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record")
    record.add_argument("--python", required=True, help="the other tools' environment")
    record.add_argument("--cassettes", type=Path, required=True)
    run = sub.add_parser("run")
    run.add_argument("--python", required=True)
    run.add_argument("--cassettes", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True)
    table = sub.add_parser("table")
    table.add_argument("results", type=Path)
    args = parser.parse_args()
    {"record": cmd_record, "run": cmd_run, "table": cmd_table}[args.command](args)


if __name__ == "__main__":
    main()
