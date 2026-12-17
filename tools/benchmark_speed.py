"""Speed and parallelism measurements (#452, #547).

    UV_NO_SYNC=1 uv run python tools/benchmark_speed.py startup core
    UV_NO_SYNC=1 uv run python tools/benchmark_speed.py local content-id   # needs: braidworks setup ncbi
    UV_NO_SYNC=1 uv run python tools/benchmark_speed.py api                # live: NCBI, Wikidata, QuickGO
    ... --out docs/internal/benchmarks/452-speed.json

Each measurement prints one line and goes into the JSON under its name. Times are
wall-clock on this machine, descriptive rather than pass/fail. API numbers depend on the
providers' load at the time; run them more than once.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Self

import httpx


class Requests:
    """Count HTTP requests, their mean duration and how many overlapped."""

    def __enter__(self) -> Self:
        self.spans: list[tuple[float, float]] = []
        self._real = httpx.AsyncClient.send
        outer = self

        async def send(client, request, *args, **kwargs):
            start = time.perf_counter()
            try:
                return await outer._real(client, request, *args, **kwargs)
            finally:
                outer.spans.append((start, time.perf_counter()))

        httpx.AsyncClient.send = send
        return self

    def __exit__(self, *exc: object) -> None:
        httpx.AsyncClient.send = self._real

    def summary(self) -> dict[str, Any]:
        spans = self.spans
        busy = sum(end - start for start, end in spans)
        peak = max((sum(1 for a, b in spans if a <= s < b) for s, _ in spans), default=0)
        return {
            "requests": len(spans),
            "mean_request_s": round(busy / max(1, len(spans)), 3),
            "most_at_once": peak,
        }


def _ncbi_names(n: int, seed: int) -> list[str]:
    """Scientific names from the local NCBI copy (no placeholder names)."""
    from ncbi_weaver.local_data import TAXONOMY

    con = sqlite3.connect(f"file:{TAXONOMY.default_path()}?mode=ro", uri=True)
    rows = con.execute(
        "SELECT name_txt FROM taxon_names WHERE name_class = 'scientific name' "
        "AND name_txt <> 'environmental samples' ORDER BY taxid LIMIT ?",
        (n * 3,),
    ).fetchall()
    con.close()
    return [row[0] for row in random.Random(seed).sample(rows, n)]


@contextmanager
def _sqlite_counts() -> Iterator[dict[str, int]]:
    """Count SQLite connections opened and statements run inside the block."""
    counts = {"connections": 0, "statements": 0}
    real = sqlite3.connect

    def statement(_sql: str) -> None:
        counts["statements"] += 1

    def connect(*args, **kwargs):
        counts["connections"] += 1
        con = real(*args, **kwargs)
        con.set_trace_callback(statement)
        return con

    sqlite3.connect = connect
    try:
        yield counts
    finally:
        sqlite3.connect = real


def startup() -> dict[str, Any]:
    out = {}
    for label, cmd in {
        "import_braidworks_s": [sys.executable, "-c", "import braidworks"],
        "cli_help_s": [sys.executable, "-m", "braidworks.core.cli", "--help"],
    }.items():
        best = min(_timed(cmd) for _ in range(3))
        out[label] = round(best, 3)
    print(f"startup: import {out['import_braidworks_s']}s, CLI --help {out['cli_help_s']}s")
    return out


def _timed(cmd: list[str]) -> float:
    start = time.perf_counter()
    subprocess.run(cmd, check=True, capture_output=True)
    return time.perf_counter() - start


def core() -> dict[str, Any]:
    """Core's cost per row, on a source whose backend does no work."""
    import braidworks as bw
    from braidworks.core.registry import BraidRegistry
    from example_weaver.factory import build_example_weaver

    out = {}
    for n in (1_000, 10_000, 50_000):
        registry = BraidRegistry()
        registry.register(build_example_weaver())
        ids = [str(562 + i) for i in range(n)]
        with bw.Session(registry=registry) as session:
            start = time.perf_counter()
            session.get(ids, have="ncbi.taxon.id", want="microbe.trait.gram_stain")
            seconds = time.perf_counter() - start
        out[f"{n}_rows_us_per_row"] = round(seconds / n * 1e6, 1)
        print(f"core: {n} rows, {out[f'{n}_rows_us_per_row']} µs/row")
    return out


def local() -> dict[str, Any]:
    """Local NCBI name resolution, with SQLite connections and statements per name."""
    import braidworks as bw

    out = {}
    for n in (1_000, 10_000):
        names = _ncbi_names(n, seed=7)
        with _sqlite_counts() as counts, bw.Session("ncbi", backend="local_only") as session:
            start = time.perf_counter()
            result = session.get(names, have="organism.name", want="ncbi.taxon.id")
            seconds = time.perf_counter() - start
        found = sum(1 for row in result.rows if row.get("ncbi.taxon.id"))
        out[f"ncbi_{n}"] = {
            "ms_per_name": round(seconds / n * 1e3, 3),
            "connections_per_name": round(counts["connections"] / n, 3),
            "statements_per_name": round(counts["statements"] / n, 1),
            "found": found,
        }
        print(f"local ncbi: {n} names, {out[f'ncbi_{n}']}")
    return out


def content_id() -> dict[str, Any]:
    from braidworks.core import localdata
    from ncbi_weaver.local_data import TAXONOMY

    start = time.perf_counter()
    cid = localdata.sqlite_content_id(TAXONOMY.default_path(), TAXONOMY.content_exclude)
    seconds = round(time.perf_counter() - start, 1)
    print(f"content id: NCBI taxonomy {seconds}s ({cid[:12]})")
    return {"ncbi_taxonomy_s": seconds, "content_id": cid}


def api() -> dict[str, Any]:
    """Live: the same lookups the paper's API numbers use."""
    import braidworks as bw

    names = _ncbi_names(2_000, seed=11)
    cases = {
        "ncbi_names_2000": ("ncbi", names, "organism.name", "ncbi.taxon.id"),
        "wikidata_names_1000": (
            "wikidata", names[:1000], "organism.scientific_name", "wikipedia.title",
        ),
        "quickgo_terms_2000": (
            "quickgo", [f"GO:{i:07d}" for i in range(1, 6001, 3)], "go.term", "go.term.name",
        ),
    }  # fmt: skip
    out = {}
    for label, (source, ids, have, want) in cases.items():
        with Requests() as seen, bw.Session(source, backend="api_only") as session:
            start = time.perf_counter()
            result = session.get(ids, have=have, want=want)
            seconds = time.perf_counter() - start
        found = sum(1 for row in result.rows if row.get(want))
        out[label] = {"seconds": round(seconds, 1), "found": found, **seen.summary()}
        print(f"api {label}: {out[label]}")
    return out


SECTIONS = {
    "startup": startup,
    "core": core,
    "local": local,
    "content-id": content_id,
    "api": api,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sections", nargs="+", choices=sorted(SECTIONS))
    parser.add_argument("--out", help="write the measurements as JSON")
    args = parser.parse_args()
    report: dict[str, Any] = {
        "machine": {"python": platform.python_version(), "cpus": os.cpu_count()},
    }
    for section in args.sections:
        report[section] = SECTIONS[section]()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
