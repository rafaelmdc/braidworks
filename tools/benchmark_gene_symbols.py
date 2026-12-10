"""Gene symbols from published spreadsheets: Braidworks against baselines (#438).

    uv run --with openpyxl --with xlrd python -I tools/benchmark_gene_symbols.py sample \\
        --cache bench/gene-files --out bench/gene-candidates.json
    uv run python tools/benchmark_gene_symbols.py gold --candidates bench/gene-candidates.json \\
        --out docs/internal/benchmarks/438-gene-symbols-gold.json
    UV_NO_SYNC=1 uv run python tools/benchmark_gene_symbols.py run --system braidworks \\
        --gold docs/internal/benchmarks/438-gene-symbols-gold.json --out bench/run-braidworks.json
    uv run python tools/benchmark_gene_symbols.py table --gold ... bench/run-*.json --markdown

`sample` takes the human supplementary spreadsheets that Abeysooriya et al. (PLoS
Comput Biol 2021) found to contain gene names converted by Excel, in a fixed random
order, keeps those whose article is open access under a Creative Commons licence, and
downloads them from the PMC Open Access bucket. In each file it finds the gene-symbol
column and takes the cells Excel turned into dates (written as Excel shows them,
``2-Sep``), symbols that HGNC lists only as previous symbols or aliases, and a few
current symbols as controls.

`gold` gives each item the NCBI Gene id it should resolve to, from HGNC (previous
symbol -> current gene). Items HGNC does not settle need a row in the review table,
decided by hand.

Systems: `braidworks` (ncbi.resolve_gene through the NCBI API), `togoid` (TogoID
`hgnc_symbol` -> `hgnc` -> `ncbigene`), `ncbi-esearch` (NCBI Gene search, `<symbol>[Gene Name]
AND 9606[Taxonomy ID]`: one hit is an answer, several go to review).
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchmark_names import markdown, table

SEED = 438
ERRORS_COMMIT = "572b04c27565a534f36f5e950f14f2e72f22da18"
ERRORS_LIST = (
    "https://raw.githubusercontent.com/markziemann/GeneNameErrors2020/"
    f"{ERRORS_COMMIT}/results/genom/true_positive.txt"
)
HGNC = "https://storage.googleapis.com/public-download-files/hgnc/tsv/tsv/hgnc_complete_set.txt"
PMC_OA = "https://pmc-oa-opendata.s3.amazonaws.com"
TOGOID = "https://api.togoid.dbcls.jp/convert"
ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DATE_TEXT = re.compile(r"^\d{1,2}-(" + "|".join(MONTHS) + r")$", re.IGNORECASE)
PER_FILE = {"date": 10, "outdated": 5, "current": 3}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _get(url: str, **kw):
    import httpx

    for attempt in range(3):
        resp = httpx.get(url, timeout=120, follow_redirects=True, **kw)
        if resp.status_code not in (429, 500, 502, 503):
            return resp
        time.sleep(2 * (attempt + 1))
    return resp


# --- HGNC -------------------------------------------------------------------------


def load_hgnc(path: Path) -> dict:
    """current symbol -> entrez; previous symbol / alias -> {current symbols}."""
    current, previous, alias = {}, defaultdict(set), defaultdict(set)
    with path.open() as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            if row["status"] != "Approved":
                continue
            sym = row["symbol"]
            current[sym.upper()] = {"symbol": sym, "entrez": row["entrez_id"] or None}
            for old in filter(None, row["prev_symbol"].strip('"').split("|")):
                previous[old.upper()].add(sym)
            for alt in filter(None, row["alias_symbol"].strip('"').split("|")):
                alias[alt.upper()].add(sym)
    return {"current": current, "previous": previous, "alias": alias}


# --- sample -----------------------------------------------------------------------


def _date_text(value) -> str | None:
    """How Excel shows a date cell in a gene column (d-mmm), or a date already as text."""
    if isinstance(value, datetime.datetime | datetime.date):
        return f"{value.day}-{MONTHS[value.month - 1]}"
    if isinstance(value, str) and DATE_TEXT.match(value.strip()):
        day, mon = value.strip().split("-")
        return f"{int(day)}-{mon.title()}"
    return None


def _columns(path: Path):
    """Yield (sheet, column index, values) for every column, values as read."""
    if path.suffix.lower() == ".xls":
        import xlrd

        book = xlrd.open_workbook(str(path))
        for sheet in book.sheets():
            for c in range(min(sheet.ncols, 200)):
                values = []
                for r in range(min(sheet.nrows, 50_000)):
                    cell = sheet.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        values.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                    else:
                        values.append(cell.value)
                yield sheet.name, c, values
    else:
        import openpyxl

        book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        for sheet in book.worksheets:
            cols: dict[int, list] = defaultdict(list)
            for r, row in enumerate(sheet.iter_rows(values_only=True)):
                if r >= 50_000:
                    break
                for c, value in enumerate(row[:200]):
                    cols[c].append(value)
            for c, values in cols.items():
                yield sheet.title, c, values


def _gene_columns(path: Path, hgnc: dict):
    """Columns where most text cells are current HGNC symbols (at least 50 of them)."""
    for sheet, c, values in _columns(path):
        text = [v.strip() for v in values if isinstance(v, str) and v.strip()]
        hits = sum(v.upper() in hgnc["current"] for v in text)
        if hits >= 50 and hits >= 0.5 * len(text):
            yield sheet, c, values


def sample(cache: Path, hgnc: dict, *, files: int) -> dict:
    rng = random.Random(SEED)
    listing = _get(ERRORS_LIST).text.splitlines()
    rows = [line.split("\t") for line in listing if "\tHsapiens\t" in line]
    by_paper: dict[str, list[str]] = defaultdict(list)
    for pmcid, _org, _journal, _year, url in rows:
        by_paper[pmcid].append(url)
    papers = sorted(by_paper)
    rng.shuffle(papers)
    cache.mkdir(parents=True, exist_ok=True)
    items, used, skipped = [], [], Counter()
    for pmcid in papers:
        if len(used) >= files:
            break
        meta = None
        for version in (1, 2, 3):
            resp = _get(f"{PMC_OA}/metadata/{pmcid}.{version}.json")
            if resp.status_code == 200:
                meta = resp.json()
        if meta is None:
            skipped["not in the PMC Open Access bucket"] += 1
            continue
        if not str(meta.get("license_code", "")).startswith("CC"):
            skipped["not under a Creative Commons licence"] += 1
            continue
        names = {Path(u).name: u for u in by_paper[pmcid]}
        media = {Path(m.split("?")[0]).name: m.split("?")[0] for m in meta.get("media_urls", [])}
        name = next((n for n in sorted(names) if n in media), None)
        if name is None:
            skipped["flagged file not in the bucket"] += 1
            continue
        local = cache / f"{pmcid}-{name}"
        if not local.exists():
            resp = _get(media[name].replace("s3://pmc-oa-opendata", PMC_OA))
            if resp.status_code != 200:
                skipped["download failed"] += 1
                continue
            local.write_bytes(resp.content)
        found = {"date": [], "outdated": [], "current": []}
        try:
            for sheet, c, values in _gene_columns(local, hgnc):
                for v in values:
                    shown = _date_text(v)
                    if shown:
                        found["date"].append((sheet, c, shown))
                        continue
                    if not isinstance(v, str) or not v.strip():
                        continue
                    s = v.strip()
                    up = s.upper()
                    if up in hgnc["current"]:
                        found["current"].append((sheet, c, s))
                    elif up in hgnc["previous"] or up in hgnc["alias"]:
                        found["outdated"].append((sheet, c, s))
        except Exception as exc:  # noqa: BLE001 - any unreadable spreadsheet is skipped
            skipped[f"unreadable ({type(exc).__name__})"] += 1
            continue
        if not found["date"]:
            skipped["no date cell in a gene column"] += 1
            continue
        used.append({"pmcid": pmcid, "file": name, "license": meta.get("license_code"),
                     "citation": meta.get("citation"), "doi": meta.get("doi")})  # fmt: skip
        for kind, cap in PER_FILE.items():
            seen = list(dict.fromkeys(found[kind]))
            rng.shuffle(seen)
            for sheet, c, value in sorted(seen[:cap], key=lambda x: x[2]):
                items.append({"kind": kind, "input": value, "pmcid": pmcid, "file": name,
                              "sheet": sheet, "column": c})  # fmt: skip
    return {"made": _now(), "seed": SEED, "errors_list": ERRORS_LIST, "files": used,
            "skipped": dict(skipped), "items": items}  # fmt: skip


# --- gold -------------------------------------------------------------------------


def gold(candidates: dict, hgnc: dict, review_tsv: Path) -> dict:
    from ncbi_weaver.gene_symbols import date_symbol_candidates

    review = {}
    if review_tsv.exists():
        with review_tsv.open() as fh:
            review = {(r["pmcid"], r["input"]): r for r in csv.DictReader(fh, delimiter="\t")}
    out, undecided = [], []
    for item in candidates["items"]:
        key = (item["pmcid"], item["input"])
        base = {**item, "stratum": item["kind"]}
        if item["kind"] != "date" and item["input"] != item["input"].upper():
            continue  # mixed case is a mouse/rat symbol; this set is human (HGNC)
        if key in review:
            row = review[key]
            if row["expected"] == "exclude":
                continue
            keep = ("no_match", "needs_review")
            expected = row["expected"] if row["expected"] in keep else int(row["expected"])
            out.append({**base, "expected": expected, "checked": "by hand", "note": row["note"]})
            continue
        if item["kind"] == "current":
            entrez = hgnc["current"][item["input"].upper()]["entrez"]
            if entrez:
                out.append({**base, "expected": int(entrez), "checked": "HGNC current symbol",
                            "note": None})  # fmt: skip
                continue
        else:
            olds = (
                date_symbol_candidates(item["input"])
                if item["kind"] == "date"
                else [item["input"].upper()]
            )
            genes = {g for old in olds for g in hgnc["previous"].get(old.upper(), set())}
            if len(genes) == 1:
                (gene,) = genes
                entrez = hgnc["current"][gene.upper()]["entrez"]
                if entrez:
                    note = f"HGNC previous symbol {'/'.join(olds)} of {gene}"
                    out.append({**base, "expected": int(entrez),
                                "checked": "HGNC previous symbol", "note": note})  # fmt: skip
                    continue
        undecided.append(f"{item['pmcid']}\t{item['input']}\t{item['kind']}")
    if undecided:
        raise SystemExit(
            f"{len(undecided)} items need a row in {review_tsv}:\n" + "\n".join(undecided)
        )
    return {"made": _now(), "source": {"errors_list": candidates["errors_list"],
            "files": candidates["files"], "hgnc": HGNC},
            "strata": dict(Counter(i["stratum"] for i in out)), "items": out}  # fmt: skip


# --- systems ----------------------------------------------------------------------


def run_braidworks(values: list[str]) -> list[dict]:
    import braidworks as bw

    with bw.Session(sources="ncbi", backend="api_only") as session:
        result = session.get(values, have="protein.query", want=["gene.ncbi.id"])
    candidates = defaultdict(list)
    for item in result.review:
        for c in item.candidates:
            gid = c["values"].get("gene.ncbi.id")
            if gid is not None:
                candidates[item.row].append(int(gid))
    out = []
    for row in result.rows:
        gid = row.get("gene.ncbi.id")
        resolved = row["status"] == "resolved" and gid is not None
        cands = candidates.get(row["row"], [])
        if row["status"] == "review" and not cands and gid is not None:
            cands = [int(gid)]  # one gene offered for review
        out.append({"status": row["status"], "taxid": int(gid) if resolved else None,
                    "candidates": cands})  # fmt: skip
    return out


def run_togoid(values: list[str]) -> list[dict]:
    found: dict[str, list[int]] = defaultdict(list)
    valid = sorted({v for v in values if re.match(r"^[A-Za-z0-9_\-]+$", v)})
    for start in range(0, len(valid), 100):
        chunk = valid[start : start + 100]
        resp = _get(TOGOID, params={"ids": ",".join(chunk), "route": "hgnc_symbol,hgnc,ncbigene",
                                    "report": "pair", "format": "json"})  # fmt: skip
        if resp.status_code == 200:
            for source, target in resp.json().get("results", []):
                found[source].append(int(target))
        time.sleep(0.5)
    out = []
    for v in values:
        ids = sorted(set(found.get(v, [])))
        if len(ids) == 1:
            out.append({"status": "resolved", "taxid": ids[0]})
        elif ids:
            out.append({"status": "review", "candidates": ids})
        else:
            out.append({"status": "unresolved"})
    return out


def run_esearch(values: list[str]) -> list[dict]:
    out = []
    for v in values:
        term = f"{v}[Gene Name] AND 9606[Taxonomy ID]"
        resp = _get(ESEARCH, params={"db": "gene", "term": term, "retmode": "json"})
        ids = [int(i) for i in resp.json()["esearchresult"].get("idlist", [])] if (
            resp.status_code == 200) else None  # fmt: skip
        if ids is None:
            out.append({"status": "error"})
        elif len(ids) == 1:
            out.append({"status": "resolved", "taxid": ids[0]})
        elif ids:
            out.append({"status": "review", "candidates": ids})
        else:
            out.append({"status": "unresolved"})
        time.sleep(0.35)
    return out


SYSTEMS = {"braidworks": run_braidworks, "togoid": run_togoid, "ncbi-esearch": run_esearch}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--cache", type=Path, required=True)
    s.add_argument("--hgnc", type=Path)
    s.add_argument("--files", type=int, default=25)
    s.add_argument("--out", type=Path, required=True)
    g = sub.add_parser("gold")
    g.add_argument("--candidates", type=Path, required=True)
    g.add_argument("--hgnc", type=Path)
    g.add_argument("--review", type=Path,
                   default=Path("docs/internal/benchmarks/438-gene-symbols-review.tsv"))  # fmt: skip
    g.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("--gold", type=Path, required=True)
    r.add_argument("--system", choices=sorted(SYSTEMS), required=True)
    r.add_argument("--out", type=Path, required=True)
    t = sub.add_parser("table")
    t.add_argument("--gold", type=Path, required=True)
    t.add_argument("runs", type=Path, nargs="+")
    t.add_argument("--out", type=Path)
    t.add_argument("--markdown", action="store_true")
    args = parser.parse_args()

    def hgnc_table(path):
        if path is None:
            path = Path("bench/hgnc_complete_set.txt")
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(_get(HGNC).content)
        return load_hgnc(path)

    if args.command == "sample":
        data = sample(args.cache, hgnc_table(args.hgnc), files=args.files)
        args.out.write_text(json.dumps(data, indent=1) + "\n")
        print(len(data["files"]), "files", Counter(i["kind"] for i in data["items"]),
              data["skipped"])  # fmt: skip
    elif args.command == "gold":
        data = gold(json.loads(args.candidates.read_text()), hgnc_table(args.hgnc), args.review)
        args.out.write_text(json.dumps(data, indent=1) + "\n")
        print(len(data["items"]), data["strata"])
    elif args.command == "run":
        items = json.loads(args.gold.read_text())["items"]
        started = time.monotonic()
        answers = SYSTEMS[args.system]([i["input"] for i in items])
        args.out.write_text(json.dumps({"system": args.system, "date": _now(),
            "wall_seconds": round(time.monotonic() - started, 1), "answers": answers}) + "\n")  # fmt: skip
        print(args.system, Counter(a["status"] for a in answers))
    else:
        items = json.loads(args.gold.read_text())["items"]
        runs = [json.loads(p.read_text()) for p in args.runs]
        result = table(items, runs)
        if args.out:
            args.out.write_text(json.dumps({"table": result, "runs": {r["system"]: r for r in runs}},
                                           indent=1) + "\n")  # fmt: skip
        print(markdown(items, result) if args.markdown else
              {k: v["all"] for k, v in result.items()})  # fmt: skip


if __name__ == "__main__":
    main()
