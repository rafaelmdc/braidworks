"""Fuzz benchmark: messy inputs and broken upstream responses, from a seed (#530).

    # record once against the real services (every request goes into a cassette):
    UV_NO_SYNC=1 uv run python tools/benchmark_fuzz.py inputs --record --cassettes bench/fuzz
    UV_NO_SYNC=1 uv run python tools/benchmark_fuzz.py responses --record --cassettes bench/fuzz
    UV_NO_SYNC=1 uv run python tools/benchmark_fuzz.py competitors --record \
        --python bench/venv/bin/python --cassettes bench/fuzz/competitors
    # then replay offline, as often as wanted, from the same seed:
    UV_NO_SYNC=1 uv run python tools/benchmark_fuzz.py inputs --cassettes bench/fuzz \\
        --out docs/internal/benchmarks/530-fuzz-inputs.json
    UV_NO_SYNC=1 uv run python tools/benchmark_fuzz.py responses --cassettes bench/fuzz \\
        --out docs/internal/benchmarks/530-fuzz-responses.json
    uv run python tools/benchmark_fuzz.py table docs/internal/benchmarks/530-fuzz-*.json

**inputs**: gold-set inputs (#404 organism names, #438 gene symbols, UniProt accessions)
mutated the ways people and spreadsheets mangle them (``fuzz_mutate.TEXT_KINDS``), run
through ``bw.get``. Each item's outcome against its unmutated run: ``same`` (the same
answer), ``review`` (paused for a person), ``unresolved``, ``error`` (reported as an
error), ``different`` (a different answer, given as resolved, with no signal),
``dropped`` (no row at all for the input), or ``crash`` (an exception out of ``bw.get``: the rule is that failures are values).

**responses**: every source's golden queries (its spec's ``[[golden]]``), with one
recorded upstream response broken at random (``fuzz_mutate.RESPONSE_KINDS``; which
response and how come from the seed). Outcomes as #433: ``reported``, ``silent`` (an
answer with part missing and no signal), ``wrong`` (a different answer and no signal),
``unaffected``, ``not exercised`` (the response broken was never read), ``crash``, and
``invalid`` (the break made the source ask for something never recorded).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import tomllib
import traceback
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import fuzz_mutate
import silent_inject

SEED = 530

# ------------------------------------------------------------------- shared helpers


def _session(sources: str | None = None):
    import braidworks as bw

    return bw.Session(sources=sources, backend="api_only")


def _reset(mode: str, cassette: dict, fault: dict | None) -> None:
    silent_inject.STATE.update(requests=[], unrecorded=[], faulted=0, seen={})
    silent_inject.install(mode, cassette, fault)


def _plain(value: Any) -> Any:
    """A comparable value: Listings as lists, sets sorted."""
    try:
        from braidworks.core.listing import Listing
    except ImportError:  # pragma: no cover
        Listing = ()
    if isinstance(value, Listing):
        return [_plain(v) for v in value]
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _signals(result: Any) -> list[str]:
    """What a Braidworks result says went wrong (as #433's silent_run.py reads it)."""
    from braidworks.core.listing import Listing

    signals = [f"error: {str(e)[:160]}" for e in result.errors]
    detail = result.to_json()["result"]

    def entries(node: Any):
        if isinstance(node, dict):
            yield node
        elif isinstance(node, list):
            for item in node:
                yield from entries(item)

    for group in ("resolved", "unresolved", "review_queue"):
        for entry in entries(detail.get(group)):
            signals += [f"warning: {w[:160]}" for w in entry.get("warnings") or []]
    signals += [f"truncation: {t}" for t in detail.get("truncations") or []]
    for row in result.rows:
        if row["status"] != "resolved":
            signals.append(f"status: {row['status']}")
        if row.get("missing"):
            signals.append(f"missing: {row['missing']}")
        for value in row.values():  # each wanted field is a key of the row
            if isinstance(value, Listing) and (
                not value.complete or (value.total is not None and value.total > len(value))
            ):
                signals.append(f"list: {len(value)} of {value.total}")
    return signals


# --------------------------------------------------------------------------- inputs

INPUT_SETS = {
    # name: (have, want, per-query params)
    "organisms": ("organism.name", "ncbi.taxon.id", {}),
    "genes": ("protein.query", "gene.ncbi.id", {"taxon": "9606"}),
    "accessions": ("protein.uniprot.accession", "protein.name", {}),
}
PER_SET = 30


def input_items(cassettes: Path, record: bool) -> dict[str, list[Any]]:
    """The inputs, sampled from the gold sets with the seed; accessions are read from
    UniProt once at record time and kept beside the cassettes."""
    rng = random.Random(SEED)
    bench = ROOT / "docs/internal/benchmarks"
    names = json.loads((bench / "404-names-gold.json").read_text())["items"]
    genes = json.loads((bench / "438-gene-symbols-gold.json").read_text())["items"]
    items = {
        "organisms": [i["input"] for i in rng.sample(names, PER_SET)],
        "genes": [i["input"] for i in rng.sample(genes, PER_SET)],
    }
    path = cassettes / "accessions.json"
    if record:
        import httpx

        resp = httpx.get(
            "https://rest.uniprot.org/uniprotkb/search",
            params={
                "query": "reviewed:true AND organism_id:9606",
                "fields": "accession",
                "size": str(PER_SET),
                "format": "json",
            },  # fmt: skip
            timeout=60,
        )
        resp.raise_for_status()
        accessions = [r["primaryAccession"] for r in resp.json()["results"]]
        path.write_text(json.dumps(accessions, indent=1) + "\n")
    items["accessions"] = json.loads(path.read_text())
    return items


def _input_outcome(baseline: dict | None, row: dict | None, crashed: bool) -> str:
    if crashed:
        return "crash"
    if row is None:
        return "dropped"  # no row at all for this input: a silent loss
    status = row["status"]
    if status == "error":
        return "error"
    if status == "review":
        return "review"
    if status != "resolved" or row.get("missing"):
        return "unresolved"
    if baseline is None or baseline["status"] != "resolved":
        return "different"  # resolved where the clean input was not
    return "same" if row["values"] == baseline["values"] else "different"


def _rows(result: Any, want: str, count: int) -> list[dict | None]:
    """One row per input, by its position (``row``); an input with no row stays None,
    which counts as dropped: every input must come back as a row."""
    column = result.column(want)
    out: list[dict | None] = [None] * count
    for row in result.rows:
        index = row.get("row")  # counted from 1
        index = index - 1 if isinstance(index, int) else -1
        if 0 <= index < count and out[index] is None:
            out[index] = {"status": row["status"], "missing": row.get("missing"),
                          "values": _plain(column.get(row.get("input")))}  # fmt: skip
    return out


def cmd_inputs(args: argparse.Namespace) -> list[dict]:
    args.cassettes.mkdir(parents=True, exist_ok=True)
    items = input_items(args.cassettes, args.record)
    rows: list[dict] = []
    for name, (have, want, params) in INPUT_SETS.items():
        path = args.cassettes / f"inputs-{name}.json"
        cassette = {} if args.record else json.loads(path.read_text())
        clean = items[name]
        runs = [("none", clean)] + [
            (
                kind,
                [
                    fuzz_mutate.mutate_text(v, kind, random.Random(f"{SEED}:{name}:{kind}:{i}"))
                    for i, v in enumerate(clean)
                ],
            )  # fmt: skip
            for kind in fuzz_mutate.TEXT_KINDS
        ]
        baseline: list[dict] = []
        for kind, values in runs:
            _reset("record" if args.record else "replay", cassette, None)
            crashed, result_rows = False, []
            try:
                with _session() as s:
                    result = s.get(values, have=have, want=[want], params=params or None)
                result_rows = _rows(result, want, len(values))
            except Exception:  # noqa: BLE001 - a crash is the finding
                crashed = True
                print(
                    f"CRASH inputs/{name}/{kind}\n{traceback.format_exc()[-1500:]}", file=sys.stderr
                )
            for i, value in enumerate(values):
                row = result_rows[i] if i < len(result_rows) else None
                if kind == "none":
                    baseline.append(row)
                    continue
                outcome = _input_outcome(baseline[i], row, crashed)
                rows.append({"set": name, "kind": kind, "input": repr(value)[:80],
                             "clean": clean[i], "outcome": outcome,
                             "invalid": bool(silent_inject.STATE["unrecorded"])})  # fmt: skip
            print(name, kind, "crash" if crashed else "ok", file=sys.stderr)
        if args.record:
            path.write_text(json.dumps(cassette, indent=1, sort_keys=True) + "\n")
    return rows


# ------------------------------------------------------------------------ responses

PER_KIND = 3  # random breaks per golden query and mutation kind


def golden_queries() -> list[dict]:
    """Every API-reachable golden of every source's spec (not the negative controls)."""
    queries = []
    for spec_path in sorted((ROOT / "weavers").glob("*_weaver/weaver.spec.toml")):
        spec = tomllib.loads(spec_path.read_text())
        source = spec["weaver"].get("weaver_id") or spec["weaver"]["db_name"]
        if source == "example" or "api" not in spec["weaver"].get("backends", []):
            continue
        produces = {
            c["id"]: {o for g in c.get("group", []) for o in g.get("outputs", [])}
            for c in spec.get("capability", [])
        }
        for g in spec.get("golden", []):
            if g.get("miss") or not g.get("expect") or len(g["input"]) != 1:
                continue
            ((have, value),) = g["input"].items()
            # golden keys may reach into a value (``structure.pdb.ids.total``): ask for fields
            want = sorted(k for k in g["expect"] if k in produces.get(g["capability"], ()))
            if want:
                queries.append({"source": source, "capability": g["capability"], "have": have,
                                "value": value, "want": want})  # fmt: skip
    return queries


def _response_outcome(base: dict, run: dict) -> str:
    if run["crashed"]:
        return "crash"
    if run["unrecorded"]:
        return "invalid"
    if not run["faulted"]:
        return "not exercised"
    if any(s not in base["signals"] for s in run["signals"]):
        return "reported"
    if run["values"] == base["values"]:
        return "unaffected"

    def size(v: Any) -> int:
        return len(json.dumps(v, sort_keys=True, default=str))

    missing = any(v in (None, [], "", {}) for v in run["values"].values())
    smaller = size(run["values"]) < size(base["values"])
    return "silent" if missing or smaller else "wrong"


def _run_query(q: dict, mode: str, cassette: dict, fault: dict | None) -> dict:
    _reset(mode, cassette, fault)
    out = {"crashed": False, "signals": [], "values": {}}
    try:
        with _session(q["source"]) as s:
            result = s.get([q["value"]], have=q["have"], want=q["want"])
        out["signals"] = _signals(result)
        out["values"] = {w: _plain(result.column(w).get(result.rows[0].get("input")))
                         for w in q["want"]} if result.rows else {}  # fmt: skip
    except Exception:  # noqa: BLE001 - a crash is the finding
        out["crashed"] = True
        out["trace"] = traceback.format_exc()[-1500:]
    out["faulted"] = silent_inject.STATE["faulted"]
    out["unrecorded"] = list(silent_inject.STATE["unrecorded"])
    out["requests"] = list(silent_inject.STATE["requests"])
    return out


def cmd_responses(args: argparse.Namespace) -> list[dict]:
    args.cassettes.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for n, q in enumerate(golden_queries()):
        path = args.cassettes / f"responses-{q['source']}-{n}.json"
        if args.record:
            cassette: dict = {}
            _run_query(q, "record", cassette, None)
            path.write_text(json.dumps(cassette, indent=1, sort_keys=True) + "\n")
            print("recorded", q["source"], q["capability"], len(cassette), file=sys.stderr)
            continue
        cassette = json.loads(path.read_text())
        base = _run_query(q, "replay", cassette, None)
        count = len(base["requests"])
        if not count:  # answered without a request (or needs local data): nothing to break
            continue
        for kind in fuzz_mutate.RESPONSE_KINDS:
            for k in range(PER_KIND):
                rng = random.Random(f"{SEED}:{n}:{kind}:{k}")
                fault = {"type": "mutate", "kind": kind, "seed": rng.random(),
                         "nth": rng.randrange(max(count, 1)), "target": "."}  # fmt: skip
                run = _run_query(q, "replay", cassette, fault)
                outcome = _response_outcome(base, run)
                rows.append({"source": q["source"], "capability": q["capability"],
                             "kind": kind, "nth": fault["nth"], "seed": fault["seed"],
                             "outcome": outcome,
                             "trace": run.get("trace", "")[-600:] if outcome == "crash" else ""})  # fmt: skip
        print(q["source"], q["capability"], "done", file=sys.stderr)
    return rows


# ---------------------------------------------------------------------- competitors


def cmd_competitors(args: argparse.Namespace) -> list[dict]:
    """#433's four questions, with the same seeded breaks, for every tool that answers
    them (Braidworks, ToolUniverse, BioServices, gget): outcomes as #433's classify, except
    that Braidworks raising out of ``bw.get`` is a crash (for the others a raised error is
    how a library reports)."""
    import benchmark_silent as silent

    args.cassettes.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    for case, spec in silent.CASES.items():
        path = args.cassettes / f"{case}.json"
        if args.record:
            for tool in spec["tools"]:
                silent.run_one(tool, case, None, "record", path, args.python)
                print("recorded", case, tool, file=sys.stderr)
            continue
        expected = silent.truth(case, json.loads(path.read_text()))
        for tool in spec["tools"]:
            base = silent.run_one(tool, case, None, "replay", path, args.python)
            for kind in fuzz_mutate.RESPONSE_KINDS:
                for k in range(PER_KIND):
                    rng = random.Random(f"{SEED}:{case}:{kind}:{k}")
                    fault = {"type": "mutate", "kind": kind, "seed": rng.random(),
                             "nth": rng.randrange(max(base.get("requests", 1), 1)),
                             "target": "."}  # fmt: skip
                    run = silent.run_one(tool, case, fault, "replay", path, args.python)
                    outcome = silent.classify(run, expected, base)
                    if outcome not in ("n/a", "invalid") and not run.get("faulted"):
                        outcome = "not exercised"
                    if tool == "braidworks" and run.get("raised"):
                        outcome = "crash"
                    rows.append({"tool": tool, "case": case, "kind": kind, "outcome": outcome,
                                 "raised": run.get("raised")})  # fmt: skip
            print(case, tool, "done", file=sys.stderr)
    return rows


# ---------------------------------------------------------------------------- table


def cmd_table(args: argparse.Namespace) -> None:
    for path in args.results:
        rows = json.loads(Path(path).read_text())
        group = next(g for g in ("set", "tool", "source") if rows and g in rows[0])
        outcomes = sorted({r["outcome"] for r in rows})
        print(f"\n**{Path(path).name}**\n")
        print(f"| {group} | " + " | ".join(outcomes) + " |")
        print("|---|" + "---|" * len(outcomes))
        for key in sorted({r[group] for r in rows}):
            mine = [r for r in rows if r[group] == key]
            print(f"| {key} | " + " | ".join(str(sum(r["outcome"] == o for r in mine))
                                             for o in outcomes) + " |")  # fmt: skip
        print("| **all** | " + " | ".join(str(sum(r["outcome"] == o for r in rows))
                                           for o in outcomes) + " |")  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("inputs", "responses", "competitors"):
        p = sub.add_parser(name)
        p.add_argument("--cassettes", type=Path, required=True)
        p.add_argument("--record", action="store_true", help="call the real services once")
        p.add_argument("--out", type=Path)
        if name == "competitors":
            p.add_argument("--python", required=True, help="the other tools' environment")
    t = sub.add_parser("table")
    t.add_argument("results", nargs="+")
    args = parser.parse_args()
    if args.command == "table":
        cmd_table(args)
        return
    with tempfile.TemporaryDirectory() as data_dir:
        import os

        os.environ["BRAIDWORKS_DATA_DIR"] = data_dir  # no local data: the APIs only
        commands = {"inputs": cmd_inputs, "responses": cmd_responses,
                    "competitors": cmd_competitors}  # fmt: skip
        rows = commands[args.command](args)
    if args.out and not args.record:
        args.out.write_text(json.dumps(rows, indent=1) + "\n")
    if not args.record:
        print(json.dumps({o: sum(r["outcome"] == o for r in rows)
                          for o in sorted({r["outcome"] for r in rows})}))  # fmt: skip


if __name__ == "__main__":
    main()
