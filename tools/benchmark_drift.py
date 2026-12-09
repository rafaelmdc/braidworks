"""Reproducibility: the same query on live NCBI over time vs on a pinned snapshot (#407).

    UV_NO_SYNC=1 uv run python tools/benchmark_drift.py run --names NAMES.json \\
        --label snapshot-2026-11-05 --db path/to/ncbi_taxonomy.sqlite --out runs/a.json
    UV_NO_SYNC=1 uv run python tools/benchmark_drift.py run --names NAMES.json \\
        --label live-2026-12-09 --api --out runs/b.json
    UV_NO_SYNC=1 uv run python tools/benchmark_drift.py compare runs/*.json --out drift.json

`run` resolves every name to its NCBI taxon id, scientific name, rank and lineage, through
one source configuration: a pinned local snapshot (`--db`) or the live API (`--api`).
It records what Braidworks itself reports about the run: the source's fingerprint (the
snapshot's build or the live endpoint), the package versions and the date. `compare`
lines runs up against each other, field by field, and counts what changed.
"""

from __future__ import annotations

import argparse
import datetime
import json
import platform
from collections import Counter
from importlib import metadata
from pathlib import Path

WANT = ["ncbi.taxon.id", "organism.scientific_name", "ncbi.taxon.rank", "ncbi.taxon.lineage"]
FIELDS = {"taxon id": "taxid", "name": "name", "rank": "rank", "lineage": "lineage"}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _lineage(value) -> list:
    out = []
    for entry in value or []:
        if isinstance(entry, dict):
            out.append(entry.get("taxid") or entry.get("name"))
        else:
            out.append(entry)
    return out


def run(names: list[str], *, db: str | None, api: bool) -> dict:
    import braidworks as bw
    from braidworks.core import BraidRegistry
    from ncbi_weaver.factory import build_ncbi_weaver

    weaver = build_ncbi_weaver(db_path=db) if db else build_ncbi_weaver(enable_api=True)
    backend = "local" if db else "api"
    registry = BraidRegistry()
    registry.register(weaver)
    with bw.Session(registry=registry, backend=f"{backend}_only") as session:
        result = session.get(names, have="organism.name", want=WANT)
        answers = {}
        for row in result.rows:
            resolved = row["status"] == "resolved"
            answers[row["input"]] = {
                "status": row["status"],
                "taxid": row.get("ncbi.taxon.id") if resolved else None,
                "name": row.get("organism.scientific_name") if resolved else None,
                "rank": row.get("ncbi.taxon.rank") if resolved else None,
                "lineage": _lineage(row.get("ncbi.taxon.lineage")) if resolved else None,
            }
        return {
            "date": _now(),
            "backend": backend,
            "source_fingerprint": weaver.backend_fingerprint(backend),
            "summary": result.summary(),
            "errors": dict(
                Counter(
                    f"{e.category.value}: {e.message[:160]}" for e in result.errors
                ).most_common(10)
            ),
            "citation": result.cite(),
            "packages": {p: metadata.version(p) for p in ("braidworks-core", "braidworks-ncbi")},
            "python": platform.python_version(),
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
    r.add_argument("--label", required=True)
    source = r.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", help="a pinned local NCBI snapshot (SQLite)")
    source.add_argument("--api", action="store_true", help="the live NCBI Datasets API")
    r.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("runs", type=Path, nargs="+")
    c.add_argument("--out", type=Path)
    args = parser.parse_args()

    if args.command == "run":
        names = json.loads(args.names.read_text())["names"]
        data = {"label": args.label, **run(names, db=args.db, api=args.api)}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data) + "\n")
        print(args.label, data["source_fingerprint"], data["summary"])
    else:
        runs = {}
        for path in args.runs:
            data = json.loads(path.read_text())
            runs[data["label"]] = data
        pairs = compare(runs)
        for pair, info in pairs.items():
            print(pair, info["counts"])
        if args.out:
            meta = {label: {k: v for k, v in data.items() if k != "answers"}
                    for label, data in runs.items()}  # fmt: skip
            args.out.write_text(json.dumps({"runs": meta, "pairs": pairs}, indent=1) + "\n")


if __name__ == "__main__":
    main()
