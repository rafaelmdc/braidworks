"""Name-resolution accuracy: Braidworks against baselines (#403, #404, #405).

    UV_NO_SYNC=1 uv run python tools/benchmark_names.py gold --out bench/gold.json
    UV_NO_SYNC=1 uv run python tools/benchmark_names.py run --gold bench/gold.json \\
        --system braidworks-local --out bench/braidworks-local.json
    UV_NO_SYNC=1 uv run python tools/benchmark_names.py table bench/*.json --out results.json

`gold` draws organism names from the local NCBI taxonomy dump with a fixed seed and
derives messy variants whose right answer is known. Each item has an expected NCBI
taxon id, or `needs_review` (a name NCBI gives to several taxa), or `no_match`.

`run` sends every name to one system and records its answer. Systems:

- `braidworks-local`, `braidworks-api`: `braidworks.get` with `backend=local_only` or
  `api_only`.
- `ncbi-exact`: NCBI Datasets `taxonomy/dataset_report`, exact names only.
- `ncbi-suggest`: NCBI Datasets `taxon_suggest`, its top suggestion.
- `ncbi-esearch`: NCBI E-utilities `esearch` on the taxonomy database, the plain search
  a user types into NCBI; one hit is an answer, several go to the user to choose.
- `gnverifier`: Global Names Verifier against its NCBI data source, its best result.

`gold-real` builds the set of names as published (Disbiome), each checked against NCBI
by rule or by hand (#404).

`table` scores each run: correct, flagged for review, wrong, or no answer.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import random
import re
import sqlite3
import string
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

SEED = 403
NCBI = "https://api.ncbi.nlm.nih.gov/datasets/v2"
GNVERIFIER = "https://verifier.globalnames.org/api/v1/verifications"
ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
STRATA = {
    "exact": 150,
    "formatting": 150,
    "strain_suffix": 150,
    "typo": 200,
    "synonym": 150,
    "ambiguous": 100,
    "no_match": 100,
}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower().replace("_", " "))


# --- gold set ---------------------------------------------------------------------


def gold(db: Path) -> dict:
    rng = random.Random(SEED)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)

    def known(name: str) -> bool:
        row = con.execute(
            "SELECT 1 FROM taxon_names WHERE normalized_name = ? LIMIT 1", (_norm(name),)
        ).fetchone()
        return row is not None

    def taxa_named(name: str) -> set[int]:
        rows = con.execute(
            "SELECT DISTINCT taxid FROM taxon_names WHERE normalized_name = ?", (_norm(name),)
        ).fetchall()
        return {r[0] for r in rows}

    # Binomials of rank species whose scientific name is unique in the dump.
    species = con.execute(
        "SELECT n.name_txt, n.taxid FROM taxon_names n JOIN taxa t ON t.taxid = n.taxid "
        "WHERE n.name_class = 'scientific name' AND t.rank = 'species' ORDER BY n.taxid"
    ).fetchall()
    binomial = re.compile(r"^[A-Z][a-z]{2,} [a-z]{3,}$")
    species = [(n, t) for n, t in species if binomial.match(n)]
    rng.shuffle(species)
    pool = iter(species)

    def next_unique():
        for name, taxid in pool:
            if taxa_named(name) == {taxid}:
                return name, taxid
        raise RuntimeError("ran out of species")

    items: list[dict] = []

    def add(stratum, name, expected, source=None):
        items.append({"stratum": stratum, "input": name, "expected": expected, "from": source})

    for _ in range(STRATA["exact"]):
        name, taxid = next_unique()
        add("exact", name, taxid)

    formats = [
        lambda n: n.lower(),
        lambda n: n.upper(),
        lambda n: n.replace(" ", "_"),
        lambda n: "  " + n.replace(" ", "   ") + " ",
    ]
    for i in range(STRATA["formatting"]):
        name, taxid = next_unique()
        add("formatting", formats[i % len(formats)](name), taxid, name)

    suffixes = ["strain BW{n}", "isolate BW-{n}", "str. BW{n}", "sp. BW{n}"]
    for i in range(STRATA["strain_suffix"]):
        name, taxid = next_unique()
        variant = f"{name} {suffixes[i % len(suffixes)].format(n=rng.randint(100, 9999))}"
        if not known(variant):
            add("strain_suffix", variant, taxid, name)

    letters = string.ascii_lowercase
    while sum(i["stratum"] == "typo" for i in items) < STRATA["typo"]:
        name, taxid = next_unique()
        genus, epithet = name.split(" ")
        pos = rng.randint(1, len(epithet) - 1)
        kind = rng.choice(["substitute", "delete", "insert", "transpose"])
        if kind == "substitute":
            epithet = epithet[:pos] + rng.choice(letters) + epithet[pos + 1 :]
        elif kind == "delete":
            epithet = epithet[:pos] + epithet[pos + 1 :]
        elif kind == "insert":
            epithet = epithet[:pos] + rng.choice(letters) + epithet[pos:]
        elif pos < len(epithet) - 1:
            epithet = epithet[:pos] + epithet[pos + 1] + epithet[pos] + epithet[pos + 2 :]
        variant = f"{genus} {epithet}"
        if variant != name and not known(variant):
            add("typo", variant, taxid, name)

    # Synonyms and common names that NCBI gives to exactly one species.
    rows = con.execute(
        "SELECT n.name_txt, n.taxid, n.name_class FROM taxon_names n "
        "JOIN taxa t ON t.taxid = n.taxid WHERE t.rank = 'species' AND n.name_class IN "
        "('synonym', 'genbank common name', 'common name', 'equivalent name') "
        "ORDER BY n.id"
    ).fetchall()
    rng.shuffle(rows)
    for name, taxid, cls in rows:
        if sum(i["stratum"] == "synonym" for i in items) >= STRATA["synonym"]:
            break
        if len(name) < 60 and taxa_named(name) == {taxid}:
            add("synonym", name, taxid, cls)

    # Scientific names NCBI uses for more than one taxon (homonyms across kingdoms).
    homonyms = con.execute(
        "SELECT name_txt, GROUP_CONCAT(taxid) FROM taxon_names "
        "WHERE name_class = 'scientific name' GROUP BY name_txt HAVING COUNT(*) > 1 "
        "ORDER BY name_txt"
    ).fetchall()
    rng.shuffle(homonyms)
    for name, taxids in homonyms[: STRATA["ambiguous"]]:
        add("ambiguous", name, "needs_review", sorted(int(t) for t in taxids.split(",")))

    syllables = ["ka", "zo", "vri", "lum", "qe", "tox", "pin", "dra", "mel", "su", "xo", "fy"]
    while sum(i["stratum"] == "no_match" for i in items) < STRATA["no_match"]:
        genus = "".join(rng.choice(syllables) for _ in range(3)).capitalize()
        epithet = "".join(rng.choice(syllables) for _ in range(3)) + "ensis"
        name = f"{genus} {epithet}"
        if not known(name) and not known(genus):
            add("no_match", name, "no_match")

    meta = dict(con.execute("SELECT key, value FROM metadata").fetchall())
    meta.pop("source_dump_path", None)  # a local path; may name the user
    con.close()
    return {
        "seed": SEED,
        "made": _now(),
        "local_db": meta,
        "strata": dict(Counter(i["stratum"] for i in items)),
        "items": items,
    }


# --- real-name gold set (#404) ------------------------------------------------------


def gold_real(disbiome_db: Path, ncbi_db: Path, review_tsv: Path) -> dict:
    """Organism names as published, from Disbiome, with the right NCBI taxon checked.

    Disbiome copies each organism name from the paper that reports it and its curators
    give an NCBI taxon id. A name that is NCBI's own name for exactly that taxon is
    taken as checked. Every other name has a row in `review_tsv`, decided by hand
    with a note: the expected taxon, `no_match` (a label NCBI has no taxon for) or
    `exclude` (could not be verified). The build fails if any name is undecided.
    """
    import csv

    dis = sqlite3.connect(f"file:{disbiome_db}?mode=ro", uri=True)
    ncbi = sqlite3.connect(f"file:{ncbi_db}?mode=ro", uri=True)
    merged = dict(ncbi.execute("SELECT old_taxid, new_taxid FROM taxon_merged"))
    organisms: dict[int, dict] = {}
    for (doc,) in dis.execute("SELECT full_json FROM association"):
        org = json.loads(doc)["organism"]
        organisms[org["organism_id"]] = org
    with review_tsv.open() as fh:
        review = {int(r["organism_id"]): r for r in csv.DictReader(fh, delimiter="\t")}

    items, excluded, undecided = [], [], []
    for oid in sorted(organisms):
        org = organisms[oid]
        name, given = org["name"], org["ncbi_id"]
        hits = ncbi.execute(
            "SELECT taxid, name_class, name_txt FROM taxon_names WHERE normalized_name = ?",
            (_norm(name),),
        ).fetchall()
        taxa = {t for t, _, _ in hits}
        current = merged.get(given, given) if given else None
        item = {"organism_id": oid, "input": name, "disbiome_ncbi_id": given}
        if oid in review:
            row = review[oid]
            if row["expected"] == "exclude":
                excluded.append({**item, "note": row["note"]})
                continue
            expected = row["expected"] if row["expected"] == "no_match" else int(row["expected"])
            items.append({**item, "stratum": row["stratum"], "expected": expected,
                          "checked": "by hand", "note": row["note"]})  # fmt: skip
        elif current is not None and current in taxa:
            own = [(c, n) for t, c, n in hits if t == current]
            if len(taxa) > 1:
                stratum = "homonym"
            elif any(n == name.strip() and c == "scientific name" for c, n in own):
                stratum = "exact"
            elif any(n == name.strip() for c, n in own):
                stratum = "synonym"
            else:
                stratum = "formatting"
            items.append({**item, "stratum": stratum, "expected": current,
                          "checked": "NCBI name of the curated taxon", "note": None})  # fmt: skip
        else:
            undecided.append(f"{oid}\t{name}")
    if undecided:
        raise SystemExit(
            f"{len(undecided)} names need a row in {review_tsv}:\n" + "\n".join(undecided)
        )
    meta = dict(dis.execute("SELECT key, value FROM meta"))
    return {
        "made": _now(),
        "source": {
            "dataset": "Disbiome (Janssens et al. 2018, BMC Microbiology 18:225, "
            "doi:10.1186/s12866-018-1197-5), organism table",
            "build_completed_utc": meta.get("build_completed_utc"),
            "content_sha256": meta.get("content_sha256"),
        },
        "local_db": dict(ncbi.execute("SELECT key, value FROM metadata")),
        "strata": dict(Counter(i["stratum"] for i in items)),
        "excluded": excluded,
        "items": items,
    }


# --- systems ----------------------------------------------------------------------


def run_braidworks(names: list[str], backend: str) -> list[dict]:
    import braidworks as bw

    with bw.Session(sources="ncbi", backend=backend) as session:
        result = session.get(names, have="organism.name", want=["ncbi.taxon.id"])
    candidates = defaultdict(list)
    for item in result.review:
        for c in item.candidates:
            taxid = c["values"].get("ncbi.taxon.id")
            if taxid is not None:
                candidates[item.row].append(int(taxid))
    out = []
    for row in result.rows:
        taxid = row.get("ncbi.taxon.id")
        out.append(
            {
                "status": row["status"],
                "taxid": int(taxid) if taxid is not None and row["status"] == "resolved" else None,
                "candidates": candidates.get(row["row"], []),
            }
        )
    return out


async def _ncbi_exact(names: list[str]) -> list[dict]:
    import httpx

    found: dict[str, int] = {}
    async with httpx.AsyncClient(base_url=NCBI, timeout=60) as client:
        for start in range(0, len(names), 200):
            chunk = names[start : start + 200]
            resp = await client.post("/taxonomy/dataset_report", json={"taxons": chunk})
            resp.raise_for_status()
            for report in resp.json().get("reports", []):
                node = report.get("taxonomy")
                for q in report.get("query") or []:
                    if node:
                        found[q] = int(node["tax_id"])
            await asyncio.sleep(0.4)
    return [
        {"status": "resolved", "taxid": found[n]} if n in found else {"status": "unresolved"}
        for n in names
    ]


async def _ncbi_suggest(names: list[str]) -> list[dict]:
    import httpx

    out = []
    async with httpx.AsyncClient(base_url=NCBI, timeout=60) as client:
        for name in names:
            resp = await client.get(f"/taxonomy/taxon_suggest/{quote(name, safe='')}")
            if resp.status_code == 429:
                await asyncio.sleep(2)
                resp = await client.get(f"/taxonomy/taxon_suggest/{quote(name, safe='')}")
            hits = resp.json().get("sci_name_and_ids", []) if resp.status_code == 200 else []
            if hits:
                # An autocomplete: when what it matched is not the name asked for, its
                # top hit is a suggestion to check, not an answer.
                matched = hits[0].get("matched_term") or hits[0].get("sci_name") or ""
                out.append({"status": "resolved", "taxid": int(hits[0]["tax_id"]),
                            "uncertain": _norm(matched) != _norm(name)})  # fmt: skip
            else:
                out.append({"status": "unresolved" if resp.status_code < 500 else "error"})
            await asyncio.sleep(0.35)  # under NCBI's 3 requests/s without an API key
    return out


async def _ncbi_esearch(names: list[str]) -> list[dict]:
    """Plain NCBI search: the name typed into NCBI Taxonomy (E-utilities esearch).

    One hit is an answer; several are a choice the user has to make; none is no answer.
    """
    import httpx

    out = []
    async with httpx.AsyncClient(timeout=60) as client:
        for name in names:
            params = {"db": "taxonomy", "term": name, "retmode": "json", "retmax": 20}
            for attempt in range(3):
                resp = await client.get(ESEARCH, params=params)
                if resp.status_code != 429:
                    break
                await asyncio.sleep(2 * (attempt + 1))
            if resp.status_code != 200:
                out.append({"status": "error"})
            else:
                ids = [int(i) for i in resp.json()["esearchresult"].get("idlist", [])]
                if len(ids) == 1:
                    out.append({"status": "resolved", "taxid": ids[0]})
                elif ids:
                    out.append({"status": "review", "candidates": ids})
                else:
                    out.append({"status": "unresolved"})
            await asyncio.sleep(0.35)  # under NCBI's 3 requests/s without an API key
    return out


async def _gnverifier(names: list[str]) -> list[dict]:
    import httpx

    out = []
    async with httpx.AsyncClient(timeout=120) as client:
        for start in range(0, len(names), 200):
            chunk = names[start : start + 200]
            resp = await client.post(GNVERIFIER, json={"nameStrings": chunk, "dataSources": [4]})
            resp.raise_for_status()
            for entry in resp.json()["names"]:
                best = entry.get("bestResult")
                if best and best.get("recordId", "").isdigit():
                    taxid = int(best.get("currentRecordId") or best["recordId"])
                    # Only an exact match is an answer; fuzzy and partial (genus-only)
                    # matches are what the verifier itself marks as needing a look.
                    out.append({"status": "resolved", "taxid": taxid,
                                "match": entry.get("matchType"),
                                "uncertain": entry.get("matchType") != "Exact"})  # fmt: skip
                else:
                    out.append({"status": "unresolved", "match": entry.get("matchType")})
            await asyncio.sleep(1)
    return out


SYSTEMS = {
    "braidworks-local": lambda names: run_braidworks(names, "local_only"),
    "braidworks-api": lambda names: run_braidworks(names, "api_only"),
    "ncbi-exact": lambda names: asyncio.run(_ncbi_exact(names)),
    "ncbi-suggest": lambda names: asyncio.run(_ncbi_suggest(names)),
    "ncbi-esearch": lambda names: asyncio.run(_ncbi_esearch(names)),
    "gnverifier": lambda names: asyncio.run(_gnverifier(names)),
}


# --- scoring ----------------------------------------------------------------------


def outcome(item: dict, answer: dict) -> str:
    """correct, flagged (sent to review), wrong (a confident wrong answer), or no answer."""
    expected, status = item["expected"], answer.get("status")
    if status == "resolved" and answer.get("uncertain"):
        status = "review"  # the system itself signalled the answer needs checking
    if expected == "no_match":
        return (
            "correct"
            if status == "unresolved"
            else "wrong"
            if status == "resolved"
            else ("flagged" if status == "review" else "no_answer")
        )
    if expected == "needs_review":
        return (
            "correct" if status == "review" else "wrong" if status == "resolved" else ("no_answer")
        )
    if status == "resolved":
        return "correct" if answer.get("taxid") == expected else "wrong"
    if status == "review":
        return "flagged"
    return "no_answer"


def table(gold_items: list[dict], runs: list[dict]) -> dict:
    out = {}
    for run in runs:
        rows = defaultdict(Counter)
        for item, answer in zip(gold_items, run["answers"]):
            result = outcome(item, answer)
            rows[item["stratum"]][result] += 1
            rows["all"][result] += 1
            if result == "flagged" and isinstance(item["expected"], int):
                offered = set(answer.get("candidates") or []) | {answer.get("taxid")}
                hit = (
                    "flagged_with_right_candidate"
                    if item["expected"] in offered
                    else ("flagged_without_right_candidate")
                )
                rows[item["stratum"]][hit] += 1
                rows["all"][hit] += 1
        out[run["system"]] = {k: dict(v) for k, v in rows.items()}
    return out


# --- where sources disagree on a name (#435) -----------------------------------------


def _session_get(source: str, values: list[str], have: str, want: str, **opts) -> dict:
    """value -> ("resolved", id) | ("review", None) | ("none", None), via one source."""
    import braidworks as bw

    out: dict[str, tuple[str, str | None]] = {}
    unique = sorted(set(values))
    with bw.Session(sources=source, **opts) as session:
        result = session.get(unique, have=have, want=[want])
    for row in result.rows:
        value = row.get(want)
        if row["status"] == "resolved" and value is not None:
            out[row["input"]] = ("resolved", str(value))
        elif row["status"] == "review":
            out[row["input"]] = ("review", None)
        else:
            out[row["input"]] = ("none", None)
    return out


def sources(gold_items: list[dict], ncbi_run: dict, ncbi_db: Path) -> list[dict]:
    """For each name, what NCBI, Wikidata and GTDB say it is.

    NCBI's answer is Braidworks' local NCBI lookup: one taxon, or several (review).
    Wikidata and GTDB are compared through NCBI's taxon: the item a source gives the
    name is set against the item the same source gives NCBI's taxon (Wikidata by
    taxid, GTDB by NCBI's scientific name, since GTDB looks up only its own names).
    """
    con = sqlite3.connect(f"file:{ncbi_db}?mode=ro", uri=True)

    def sci(taxid: int) -> str | None:
        row = con.execute(
            "SELECT name_txt FROM taxon_names WHERE taxid = ? AND name_class = 'scientific name'",
            (taxid,),
        ).fetchone()
        return row[0] if row else None

    names = [i["input"] for i in gold_items]
    ncbi = [
        ("resolved", a["taxid"]) if a["status"] == "resolved" else (a["status"], None)
        for a in ncbi_run["answers"]
    ]
    taxa = sorted({t for s, t in ncbi if s == "resolved"})
    sci_names = {t: sci(t) for t in taxa}
    wd_name = _session_get("wikidata", names, "organism.scientific_name", "wikidata.qid",
                           backend="api_only")  # fmt: skip
    wd_hub = _session_get("wikidata", [str(t) for t in taxa], "ncbi.taxon.id", "wikidata.qid",
                          backend="api_only")  # fmt: skip
    gt_name = _session_get("gtdb", names, "organism.scientific_name", "gtdb.taxon.id")
    gt_hub = _session_get("gtdb", [n for n in sci_names.values() if n],
                          "organism.scientific_name", "gtdb.taxon.id")  # fmt: skip

    def compare(by_name, hub_value, ncbi_state):
        state, value = by_name
        if state == "none":
            return "no answer"
        if state == "review":
            return "ambiguous here only" if ncbi_state == "resolved" else "ambiguous in both"
        if ncbi_state != "resolved":
            return "ambiguous in NCBI only" if ncbi_state == "review" else "NCBI has no answer"
        if hub_value is None:
            return "no item for NCBI's taxon"
        return "agree" if value == hub_value else "differ"

    rows = []
    for name, (state, taxid) in zip(names, ncbi):
        hub_wd = wd_hub.get(str(taxid), ("none", None))[1] if taxid else None
        hub_gt = gt_hub.get(sci_names.get(taxid) or "", ("none", None))[1] if taxid else None
        rows.append({
            "input": name,
            "ncbi": {"state": state, "taxid": taxid, "scientific_name": sci_names.get(taxid)},
            "wikidata": {"by_name": wd_name.get(name), "for_ncbi_taxon": hub_wd,
                         "verdict": compare(wd_name.get(name, ("none", None)), hub_wd, state)},
            "gtdb": {"by_name": gt_name.get(name), "for_ncbi_taxon": hub_gt,
                     "verdict": compare(gt_name.get(name, ("none", None)), hub_gt, state)},
        })  # fmt: skip
    return rows


DISAGREE = {"differ", "ambiguous here only", "ambiguous in NCBI only"}


def _kind(row: dict) -> str | None:
    """Why the sources disagree on this name, or None if they do not."""
    kinds = []
    for source in ("wikidata", "gtdb"):
        verdict = row[source]["verdict"]
        if verdict == "differ":
            sci = row["ncbi"].get("scientific_name") or ""
            # Wikidata keeps an item per name: an old combination ("Ruminococcus
            # productus") has its own item, apart from the current one. Same organism,
            # a different identity model, so counted apart from real disagreements.
            same_name = _norm(row["input"]) == _norm(sci)
            kinds.append("different item for the same name" if same_name else
                         "old name has its own item")  # fmt: skip
        elif verdict in ("ambiguous here only", "ambiguous in NCBI only"):
            kinds.append("ambiguous in one source only")
    order = ["different item for the same name", "ambiguous in one source only",
             "old name has its own item"]  # fmt: skip
    return next((k for k in order if k in kinds), None)


def disagreement_table(gold_items: list[dict], rows: list[dict], runs: list[dict]) -> dict:
    """How many names the sources disagree on, and what each system did with them."""
    kinds = [_kind(r) for r in rows]
    split = [i for i, k in enumerate(kinds) if k]
    real = [i for i in split if kinds[i] != "old name has its own item"]
    verdicts = {s: dict(Counter(r[s]["verdict"] for r in rows)) for s in ("wikidata", "gtdb")}

    def score(run: dict, indices: list[int]) -> dict:
        counts = Counter()
        for i in indices:
            answer = run["answers"][i]
            result = outcome(gold_items[i], answer)
            single = answer.get("status") == "resolved" and not answer.get("uncertain")
            counts["single answer, right" if single and result == "correct" else
                   "single answer, wrong" if single else
                   "flagged" if answer.get("status") == "review" or answer.get("uncertain") else
                   "no answer"] += 1  # fmt: skip
        return dict(counts)

    return {
        "names": len(rows),
        "disagree": len(split),
        "by_kind": dict(Counter(k for k in kinds if k)),
        "verdicts": verdicts,
        "inputs": {rows[i]["input"]: kinds[i] for i in split},
        "systems_all": {run["system"]: score(run, split) for run in runs},
        "systems_real": {run["system"]: score(run, real) for run in runs},
    }


def markdown(gold_items: list[dict], result: dict) -> str:
    """The overall table and the per-group table, as in the benchmark write-ups."""

    def cell(rows: dict, key: str) -> int:
        return rows.get(key, 0)

    lines = [
        "| System | Correct | Flagged (right answer offered) | Wrong | No answer |",
        "|---|---|---|---|---|",
    ]
    for system, groups in result.items():
        a = groups["all"]
        lines.append(
            f"| {system} | {cell(a, 'correct')} | {cell(a, 'flagged')} "
            f"({cell(a, 'flagged_with_right_candidate')}) | **{cell(a, 'wrong')}** "
            f"| {cell(a, 'no_answer')} |"
        )
    strata = Counter(i["stratum"] for i in gold_items)
    lines += ["", "| Group (n) | " + " | ".join(result) + " |", "|---" * (len(result) + 1) + "|"]
    for stratum, n in strata.most_common():
        cells = []
        for groups in result.values():
            g = groups.get(stratum, {})
            cells.append(
                " / ".join(str(cell(g, k)) for k in ("correct", "flagged", "wrong", "no_answer"))
            )
        lines.append(f"| {stratum.replace('_', ' ')} ({n}) | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    g = sub.add_parser("gold")
    g.add_argument("--db", type=Path)
    g.add_argument("--out", type=Path, required=True)
    gr = sub.add_parser("gold-real")
    gr.add_argument("--disbiome-db", type=Path)
    gr.add_argument("--db", type=Path)
    gr.add_argument(
        "--review", type=Path, default=Path("docs/internal/benchmarks/404-names-review.tsv")
    )
    gr.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run")
    r.add_argument("--gold", type=Path, required=True)
    r.add_argument("--system", choices=sorted(SYSTEMS), required=True)
    r.add_argument("--out", type=Path, required=True)
    t = sub.add_parser("table")
    t.add_argument("--gold", type=Path, required=True)
    t.add_argument("runs", type=Path, nargs="+")
    t.add_argument("--out", type=Path)
    t.add_argument("--markdown", action="store_true", help="print the tables as markdown")
    so = sub.add_parser("sources", help="what NCBI, Wikidata and GTDB say each name is (#435)")
    so.add_argument("--gold", type=Path, required=True)
    so.add_argument("--ncbi-run", type=Path, required=True, help="a braidworks-local run")
    so.add_argument("--db", type=Path)
    so.add_argument("--out", type=Path, required=True)
    dt = sub.add_parser("disagree", help="score systems on the names sources disagree on")
    dt.add_argument("--gold", type=Path, required=True)
    dt.add_argument("--sources", type=Path, required=True)
    dt.add_argument("runs", type=Path, nargs="+")
    dt.add_argument("--out", type=Path)
    args = parser.parse_args()

    if args.command == "gold":
        from ncbi_weaver.setup import default_db_path

        data = gold(args.db or Path(default_db_path()))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1) + "\n")
        print(data["strata"])
    elif args.command == "gold-real":
        from disbiome_weaver.setup import default_disbiome_db_path
        from ncbi_weaver.setup import default_db_path

        data = gold_real(
            args.disbiome_db or Path(default_disbiome_db_path()),
            args.db or Path(default_db_path()),
            args.review,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1) + "\n")
        print(len(data["items"]), data["strata"], "excluded", len(data["excluded"]))
    elif args.command == "run":
        items = json.loads(args.gold.read_text())["items"]
        started = time.monotonic()
        answers = SYSTEMS[args.system]([i["input"] for i in items])
        data = {"system": args.system, "date": _now(),
                "wall_seconds": round(time.monotonic() - started, 1), "answers": answers}  # fmt: skip
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data) + "\n")
        print(args.system, Counter(a["status"] for a in answers))
    elif args.command == "sources":
        from ncbi_weaver.setup import default_db_path

        items = json.loads(args.gold.read_text())["items"]
        run = json.loads(args.ncbi_run.read_text())
        rows = sources(items, run, args.db or Path(default_db_path()))
        args.out.write_text(json.dumps({"date": _now(), "rows": rows}, indent=1) + "\n")
        print({s: Counter(r[s]["verdict"] for r in rows) for s in ("wikidata", "gtdb")})
    elif args.command == "disagree":
        items = json.loads(args.gold.read_text())["items"]
        rows = json.loads(args.sources.read_text())["rows"]
        runs = [json.loads(p.read_text()) for p in args.runs]
        result = disagreement_table(items, rows, runs)
        if args.out:
            args.out.write_text(json.dumps(result, indent=1) + "\n")
        print(json.dumps({k: v for k, v in result.items() if k != "inputs"}, indent=1))
    else:
        items = json.loads(args.gold.read_text())["items"]
        runs = [json.loads(p.read_text()) for p in args.runs]
        result = table(items, runs)
        if args.out:
            record = {"table": result, "runs": {run["system"]: run for run in runs}}
            args.out.write_text(json.dumps(record, separators=(",", ":")) + "\n")
        if args.markdown:
            print(markdown(items, result))
        else:
            for system, rows in result.items():
                print(system, rows["all"])


if __name__ == "__main__":
    main()
