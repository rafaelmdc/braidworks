"""Benchmark the same organism-name lookup through NCBI's API and its local dump (#402).

    UV_NO_SYNC=1 uv run python tools/benchmark_backends.py sample --out bench/names.json
    UV_NO_SYNC=1 uv run python tools/benchmark_backends.py run \\
        --names bench/names.json --n 10000 --backend api_only --out bench/api-10k.json
    UV_NO_SYNC=1 uv run python tools/benchmark_backends.py figure bench/*-*.json --out fig.svg

`sample` draws species names from the local NCBI taxonomy database with a fixed seed,
so the name set is the same on every rerun against the same dump. `run` sends them
through `braidworks.Session(backend=...)` with no lookup cache, and records wall time,
row outcomes, every HTTP request (status, time) and the time spent waiting on request
pacing. `figure` draws the results. Each result file records the environment it ran in.
"""

from __future__ import annotations

import argparse
import datetime
import json
import platform
import random
import sqlite3
import statistics
import time
from collections import Counter
from importlib import metadata
from pathlib import Path

SEED = 402
WANT = ["ncbi.taxon.id"]


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _default_db() -> Path:
    from ncbi_weaver.setup import default_db_path

    return Path(default_db_path())


def environment(db: Path | None) -> dict:
    env = {
        "date": _now(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpu_count": __import__("os").cpu_count(),
        "packages": {
            name: metadata.version(name)
            for name in ("braidworks-core", "braidworks-ncbi", "httpx")
            if _installed(name)
        },
    }
    if db and db.is_file():
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
            meta = dict(con.execute("SELECT key, value FROM metadata").fetchall())
            meta.pop("source_dump_path", None)  # a local path; may name the user
            env["local_db"] = meta
    return env


def _installed(name: str) -> bool:
    try:
        metadata.version(name)
    except metadata.PackageNotFoundError:
        return False
    return True


def sample(db: Path, size: int) -> dict:
    """``size`` distinct species names, drawn with a fixed seed from the local dump."""
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
        names = [
            row[0]
            for row in con.execute(
                "SELECT n.name_txt FROM taxon_names n JOIN taxa t ON t.taxid = n.taxid "
                "WHERE n.name_class = 'scientific name' AND t.rank = 'species' "
                "ORDER BY n.taxid"
            )
        ]
    names = sorted(set(names))
    rng = random.Random(SEED)
    return {
        "seed": SEED,
        "population": len(names),
        "rule": "distinct NCBI scientific names of rank species, sampled without replacement",
        "environment": environment(db),
        "names": rng.sample(names, size),
    }


class HttpRecorder:
    """Record every request httpx sends, and the time spent waiting on pacing."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.pacing_wait = 0.0

    def install(self):
        import httpx
        from braidworks.core import http_pacing

        original_send = httpx.AsyncClient.send
        original_pace = http_pacing._pace_request
        recorder = self

        async def send(client, request, *args, **kwargs):
            started = time.monotonic()
            try:
                response = await original_send(client, request, *args, **kwargs)
            except Exception as error:
                recorder.requests.append(
                    {"status": type(error).__name__, "seconds": time.monotonic() - started}
                )
                raise
            recorder.requests.append(
                {"status": response.status_code, "seconds": time.monotonic() - started}
            )
            return response

        async def pace(request):
            started = time.monotonic()
            try:
                return await original_pace(request)
            finally:
                recorder.pacing_wait += time.monotonic() - started

        httpx.AsyncClient.send = send
        http_pacing._pace_request = pace

        def restore():
            httpx.AsyncClient.send = original_send
            http_pacing._pace_request = original_pace

        return restore

    def summary(self) -> dict:
        seconds = [r["seconds"] for r in self.requests]
        statuses = Counter(str(r["status"]) for r in self.requests)
        return {
            "requests": len(self.requests),
            "statuses": dict(sorted(statuses.items())),
            "rate_limited": statuses.get("429", 0),
            "request_seconds_total": round(sum(seconds), 2),
            "request_seconds_median": round(statistics.median(seconds), 3) if seconds else None,
            "request_seconds_max": round(max(seconds), 2) if seconds else None,
            "pacing_wait_seconds": round(self.pacing_wait, 2),
        }


def run(names: list[str], backend: str, db: Path | None) -> dict:
    import braidworks as bw

    recorder = HttpRecorder()
    restore = recorder.install()
    try:
        with bw.Session(sources="ncbi", backend=backend) as session:
            started = time.monotonic()
            result = session.get(names, have="organism.name", want=WANT)
            wall = time.monotonic() - started
    finally:
        restore()
    rows = list(result.rows)
    statuses = Counter(row["status"] for row in rows)
    errors = Counter(
        f"{getattr(e.category, 'value', e.category)}: {e.message[:80]}" for e in result.errors
    )
    return {
        "backend": backend,
        "n": len(names),
        "wall_seconds": round(wall, 2),
        "rows_per_second": round(len(names) / wall, 1) if wall else None,
        "statuses": dict(sorted(statuses.items())),
        "errors": dict(errors.most_common(10)),
        "http": recorder.summary(),
        "taxon_ids": [row.get("ncbi.taxon.id") for row in rows],
        "environment": environment(db),
    }


def agreement(a: dict, b: dict) -> dict:
    pairs = list(zip(a["taxon_ids"], b["taxon_ids"]))
    both = [(x, y) for x, y in pairs if x is not None and y is not None]
    return {
        "both_answered": len(both),
        "same_taxon": sum(x == y for x, y in both),
        "only_" + a["backend"]: sum(x is not None and y is None for x, y in pairs),
        "only_" + b["backend"]: sum(x is None and y is not None for x, y in pairs),
    }


def figure(results: list[dict]) -> str:
    """A small SVG: rows per second for each backend at each size, log scale."""
    import math

    sizes = sorted({r["n"] for r in results})
    backends = ["local_only", "api_only"]
    colors = {"local_only": "#1f6fb4", "api_only": "#c8553d"}
    labels = {"local_only": "Local dump", "api_only": "NCBI API"}
    width, height, left, bottom, top = 520, 300, 70, 50, 30
    plot_w, plot_h = width - left - 20, height - bottom - top
    values = [r["wall_seconds"] for r in results if r["wall_seconds"]]
    ticks = [(1, "1 s"), (10, "10 s"), (60, "1 min"), (600, "10 min"), (3600, "1 h"),
             (36000, "10 h")]  # fmt: skip
    lo = max(t for t, _ in ticks if t <= min(values))
    hi = min(t for t, _ in ticks if t >= max(values))

    def y(v):
        return top + plot_h * (
            1 - (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))
        )

    group_w = plot_w / len(sizes)
    bar_w = group_w / (len(backends) + 1)
    out = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            'font-family="system-ui, sans-serif" font-size="12">'
        ),
        (
            f'<text x="{left}" y="18" font-size="13" font-weight="600">'
            "Time to resolve N organism names (log scale)</text>"
        ),
    ]
    for tick, label in ticks:
        if not lo <= tick <= hi:
            continue
        out.append(
            f'<line x1="{left}" x2="{width - 20}" y1="{y(tick):.1f}" y2="{y(tick):.1f}" '
            'stroke="#ddd"/>'
        )
        out.append(f'<text x="{left - 6}" y="{y(tick) + 4:.1f}" text-anchor="end">{label}</text>')
    for i, n in enumerate(sizes):
        x0 = left + i * group_w + bar_w / 2
        out.append(
            f'<text x="{left + (i + 0.5) * group_w:.1f}" y="{height - bottom + 18}" '
            f'text-anchor="middle">{n:,} names</text>'
        )
        for j, backend in enumerate(backends):
            match = [r for r in results if r["n"] == n and r["backend"] == backend]
            if not match:
                continue
            v = match[0]["wall_seconds"]
            x = x0 + j * bar_w
            # Dots, not bars: on a log axis a bar's length means nothing.
            cx = x + bar_w * 0.45
            out.append(
                f'<circle cx="{cx:.1f}" cy="{y(v):.1f}" r="6" fill="{colors[backend]}" '
                f'stroke="#fff" stroke-width="2"><title>{labels[backend]}, {n:,} names: '
                f"{v:,.1f} s ({match[0]['rows_per_second']:,} names/s)</title></circle>"
            )
            text = f"{v:.0f} s" if v < 120 else f"{v / 60:.0f} min"
            out.append(
                f'<text x="{cx:.1f}" y="{y(v) - 12:.1f}" text-anchor="middle" fill="#222">'
                f"{text}</text>"
            )
    for j, backend in enumerate(backends):
        lx = left + j * 130
        out.append(
            f'<rect x="{lx}" y="{height - 18}" width="10" height="10" fill="{colors[backend]}"/>'
        )
        out.append(f'<text x="{lx + 14}" y="{height - 9}">{labels[backend]}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--db", type=Path)
    s.add_argument("--size", type=int, default=100_000)
    s.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("--names", type=Path, required=True)
    r.add_argument("--n", type=int, required=True)
    r.add_argument("--backend", choices=["api_only", "local_only"], required=True)
    r.add_argument("--db", type=Path)
    r.add_argument("--out", type=Path, required=True)
    f = sub.add_parser("figure")
    f.add_argument("results", type=Path, nargs="+")
    f.add_argument("--out", type=Path, required=True)
    f.add_argument(
        "--summary", type=Path, help="also write the runs without per-row ids, plus agreement"
    )
    args = parser.parse_args()

    if args.command == "sample":
        data = sample(args.db or _default_db(), args.size)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1) + "\n")
        print(f"{len(data['names'])} names from {data['population']} species")
    elif args.command == "run":
        names = json.loads(args.names.read_text())["names"][: args.n]
        data = run(names, args.backend, args.db or _default_db())
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1) + "\n")
        print(
            json.dumps(
                {k: v for k, v in data.items() if k not in ("taxon_ids", "environment")}, indent=1
            )
        )
    else:
        results = []
        for path in args.results:
            data = json.loads(path.read_text())
            results.extend(data.get("runs", [data]))
        args.out.write_text(figure(results))
        agreements = {}
        for n in sorted({r["n"] for r in results}):
            pair = {r["backend"]: r for r in results if r["n"] == n}
            if len(pair) == 2 and "taxon_ids" in pair["local_only"]:
                agreements[str(n)] = agreement(pair["local_only"], pair["api_only"])
                print(n, json.dumps(agreements[str(n)]))
        if args.summary:
            runs = [{k: v for k, v in r.items() if k != "taxon_ids"} for r in results]
            runs.sort(key=lambda r: (r["n"], r["backend"]))
            summary = {"runs": runs, "agreement": agreements}
            args.summary.write_text(json.dumps(summary, indent=1) + "\n")


if __name__ == "__main__":
    main()
