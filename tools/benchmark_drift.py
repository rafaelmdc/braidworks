"""Reproducibility: the same query on live NCBI over time vs on a pinned snapshot (#407).

    UV_NO_SYNC=1 uv run python tools/benchmark_drift.py run --names NAMES.json \\
        --db path/to/ncbi_taxonomy.sqlite --out runs/snapshot-2026-12-09.crate.zip
    UV_NO_SYNC=1 uv run python tools/benchmark_drift.py run --names NAMES.json \\
        --api --out runs/live-2026-12-14.crate.zip
    UV_NO_SYNC=1 uv run python tools/benchmark_drift.py compare runs/*.crate.zip --out drift.json

`run` resolves every name to its NCBI taxon id, scientific name, rank and lineage, through
one source configuration: a pinned local snapshot (`--db`) or the live API (`--api`), and
saves the run as an RO-Crate (#443). `compare` reads only those crates: the answers from
the results table, and from the crate's metadata what Braidworks recorded about the run
(the source's version, i.e. the snapshot's build or the live endpoint, the package
versions and the date). It lines runs up field by field and counts what changed. A run's
label is its file name without `.crate.zip`.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import zipfile
from collections import Counter
from pathlib import Path

WANT = ["ncbi.taxon.id", "organism.scientific_name", "ncbi.taxon.rank", "ncbi.taxon.lineage"]
FIELDS = {"taxon id": "taxid", "name": "name", "rank": "rank", "lineage": "lineage"}


def run(names: list[str], *, db: str | None, api: bool) -> bytes:
    """Resolve ``names`` through one source configuration; the run as an RO-Crate."""
    import braidworks as bw
    from braidworks.core import BraidRegistry
    from ncbi_weaver.factory import build_ncbi_weaver

    weaver = build_ncbi_weaver(db_path=db) if db else build_ncbi_weaver(enable_api=True)
    backend = "local" if db else "api"
    registry = BraidRegistry()
    registry.register(weaver)
    with bw.Session(registry=registry, backend=f"{backend}_only") as session:
        result = session.get(names, have="organism.name", want=WANT)
        print(result.summary())
        return result.to_crate(include=["results"])


def _taxids(lineage: str) -> list[int]:
    """The taxon ids of a lineage cell, in order (each entry is a JSON object)."""
    return [int(t) for t in re.findall(r'"taxid":\s*"?(?:[A-Za-z.]+:)?(\d+)', lineage or "")]


def read_crate(path: Path) -> dict:
    """A run's answers and its record (source version, packages, date) from its crate."""
    with zipfile.ZipFile(path) as crate:
        graph = json.loads(crate.read("ro-crate-metadata.json"))["@graph"]
        if "results.csv" not in crate.namelist():
            raise SystemExit(f"{path}: no results.csv; save the run's results as CSV in the crate")
        table = crate.read("results.csv").decode("utf-8")
    entities = {e["@id"]: e for e in graph}
    action = next(e for e in graph if e.get("@type") == "CreateAction")
    sources = [e for e in graph if e.get("@type") == "Dataset" and e["@id"] != "./"]
    packages = {e["name"]: e["version"] for e in graph if e.get("@type") == "SoftwareApplication"}
    answers = {}
    statuses: Counter = Counter()
    for row in csv.DictReader(io.StringIO(table)):
        resolved = row["status"] == "resolved"
        statuses[row["status"]] += 1
        answers[row["input"]] = {
            "status": row["status"],
            "taxid": row["ncbi.taxon.id"].rsplit(":", 1)[-1] or None if resolved else None,
            "name": row["organism.scientific_name"] or None if resolved else None,
            "rank": row["ncbi.taxon.rank"] or None if resolved else None,
            "lineage": _taxids(row["ncbi.taxon.lineage"]) if resolved else None,
        }
    return {
        "crate": path.name,
        "date": action.get("startTime"),
        "source_fingerprint": ", ".join(s["version"] for s in sources),
        "packages": packages,
        "statuses": dict(statuses),
        "run": entities["./"]["name"],
        "answers": answers,
    }


def compare(runs: dict[str, dict]) -> dict:
    """For each pair of runs, how many names changed in each field (resolved in both)."""
    labels = list(runs)
    pairs = {}
    for i, a in enumerate(labels):
        for b in labels[i + 1 :]:
            left, right = runs[a]["answers"], runs[b]["answers"]
            names = sorted(set(left) & set(right))
            counts: Counter = Counter()
            examples: dict[str, list] = {}
            for name in names:
                x, y = left[name], right[name]
                if (x["status"] == "resolved") != (y["status"] == "resolved"):
                    key = "resolved in one only"
                    counts[key] += 1
                    examples.setdefault(key, []).append(
                        [name, x["status"], y["status"], x["taxid"], y["taxid"]]
                    )
                    continue
                if x["status"] != "resolved":
                    continue
                changed = [label for label, f in FIELDS.items() if x[f] != y[f]]
                for label in changed:
                    counts[label] += 1
                    if len(examples.setdefault(label, [])) < 5:
                        f = FIELDS[label]
                        detail = (x[f], y[f]) if f != "lineage" else ("…", "…")
                        examples[label].append([name, *detail])
                counts["any change" if changed else "identical"] += 1
            pairs[f"{a} vs {b}"] = {
                "names": len(names),
                "counts": dict(counts),
                "examples": examples,
                "fingerprints": [runs[a]["source_fingerprint"], runs[b]["source_fingerprint"]],
            }
    return pairs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--names", type=Path, required=True)
    source = r.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", help="a pinned local NCBI snapshot (SQLite)")
    source.add_argument("--api", action="store_true", help="the live NCBI Datasets API")
    r.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("runs", type=Path, nargs="+", help="run crates (.crate.zip)")
    c.add_argument("--out", type=Path)
    args = parser.parse_args()

    if args.command == "run":
        names = json.loads(args.names.read_text())["names"]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(run(names, db=args.db, api=args.api))
        print("saved", args.out)
    else:
        runs = {}
        for path in args.runs:
            runs[path.name.removesuffix(".crate.zip")] = read_crate(path)
        pairs = compare(runs)
        for pair, info in pairs.items():
            print(pair, info["counts"])
        if args.out:
            meta = {label: {k: v for k, v in data.items() if k != "answers"}
                    for label, data in runs.items()}  # fmt: skip
            args.out.write_text(json.dumps({"runs": meta, "pairs": pairs}, indent=1) + "\n")


if __name__ == "__main__":
    main()
