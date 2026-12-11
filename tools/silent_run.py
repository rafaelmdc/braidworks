"""Run one tool on one case under one fault, inside that tool's own environment (#433).

    python -I tools/silent_run.py '<job json>'

The job names the tool, the case, the fault, the mode (record or replay) and the
cassette path. Prints one JSON object: what the tool returned (``value``, normalised
per case), every signal it gave that something was wrong (``signals``), and what the
injector saw. Called by ``tools/benchmark_silent.py``; each run is a fresh process so
no tool can keep state (a cache, a session) between faults.

What counts as a signal, per tool:

- braidworks: a row status other than resolved, a non-empty ``missing``, an execution
  error, a warning, or a list whose size is less than its known total.
- tooluniverse: an ``error`` key, a status other than success, or its own completeness
  fields (``complete: false``, ``possible_more``, ``has_more``, a total above the page).
- bioservices: an exception, an int returned in place of data (its HTTP error value), a
  logged warning, or paging fields in the raw response that show pages left unread.
- gget: an exception or a logged warning.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # silent_inject, beside this file

import silent_inject

ACCESSION = "P04637"  # TP53
ENSEMBL = "ENSG00000141510"  # TP53, for gget info
ORGANISM = "Escherichia coli"


class _Logs(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(f"log: {record.getMessage()[:200]}")


# --- normalisers: the comparable answer from each tool's output ---------------------


def _st_ids(items: Any) -> list[str] | None:
    if not isinstance(items, list):
        return None
    ids = [i.get("stId") or i.get("st_id") for i in items if isinstance(i, dict)]
    return sorted(i for i in ids if i)


def _with_go_id(items: Any) -> int | None:
    """Annotations that still carry a GO term id (a dropped field shows up here)."""
    if not isinstance(items, list):
        return None
    return sum(1 for i in items if isinstance(i, dict) and (i.get("goId") or i.get("go_id")))


def _get(data: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


# --- tools --------------------------------------------------------------------------


def run_braidworks(case: str) -> tuple[Any, list[str]]:
    import braidworks as bw
    from braidworks.core.listing import Listing

    ids, have, want, source = {
        "uniprot_name": ([ACCESSION], "protein.uniprot.accession", "protein.name", "uniprot"),
        "reactome_pathways": (
            [ACCESSION],
            "protein.uniprot.accession",
            "pathway.reactome.records",
            "reactome",
        ),
        "quickgo_annotations": (
            [ACCESSION],
            "protein.uniprot.accession",
            "go.annotation.records",
            "quickgo",
        ),
        "gtdb_taxonomy": ([ORGANISM], "organism.scientific_name", "gtdb.taxon.id", "gtdb"),
    }[case]
    result = bw.get(ids, have=have, want=[want], sources=source)
    signals: list[str] = []
    row = result.rows[0]
    if row["status"] != "resolved":
        signals.append(f"status: {row['status']}")
    if row.get("missing"):
        signals.append(f"missing: {row['missing']}")
    signals += [f"error: {str(e)[:200]}" for e in result.errors]
    detail = result.to_json()["result"]

    def entries(node: Any):  # groups hold entries, or lists of them per input
        if isinstance(node, dict):
            yield node
        elif isinstance(node, list):
            for item in node:
                yield from entries(item)

    for group in ("resolved", "unresolved", "review_queue"):
        for entry in entries(detail.get(group)):
            signals += [f"warning: {w[:200]}" for w in entry.get("warnings") or []]
    signals += [f"truncation: {t}" for t in detail.get("truncations") or []]
    value = result.column(want).get(ids[0])
    if isinstance(value, Listing):
        if not value.complete or (value.total is not None and value.total > len(value)):
            signals.append(f"list: {len(value)} of {value.total if value.total else 'unknown'}")
        value = list(value)
    if case == "reactome_pathways":
        value = _st_ids(value)
    elif case == "quickgo_annotations":
        value = _with_go_id(value)
    return value, signals


def _tu_signals(out: Any) -> list[str]:
    signals: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, val in node.items():
                if key == "error" and val:
                    signals.append(f"error: {str(val)[:200]}")
                elif key == "status" and isinstance(val, str) and val != "success":
                    signals.append(f"status: {val}")
                elif key in ("warning", "warnings") and val:
                    signals.append(f"warning: {str(val)[:200]}")
                elif key in ("complete", "complete_known") and val is False:
                    signals.append(f"{key}: false")
                elif key in ("possible_more", "has_more", "truncated") and val is True:
                    signals.append(f"{key}: true")
                elif key != "data":
                    walk(val)

    walk(out)
    meta = out.get("metadata") if isinstance(out, dict) else None
    if isinstance(meta, dict):
        total, page = meta.get("total_annotations"), meta.get("page_size")
        if isinstance(total, int) and isinstance(page, int) and total > page:
            signals.append(f"page: {page} of {total}")
    if isinstance(out, str) and out.lower().startswith(("error", "failed")):
        signals.append(f"error: {out[:200]}")
    return signals


def run_tooluniverse(case: str) -> tuple[Any, list[str]]:
    from tooluniverse import ToolUniverse

    tu = ToolUniverse()
    with contextlib.redirect_stdout(io.StringIO()):
        tu.load_tools()
    name, args = {
        "uniprot_name": ("UniProt_get_recommended_name_by_accession", {"accession": ACCESSION}),
        "reactome_pathways": ("Reactome_map_uniprot_to_pathways", {"uniprot_id": ACCESSION}),
        "quickgo_annotations": (
            "QuickGO_annotations_by_gene",
            {"gene_product_id": f"UniProtKB:{ACCESSION}"},
        ),
        "gtdb_taxonomy": ("GTDB_search_taxon", {"query": ORGANISM}),
    }[case]
    out = tu.run({"name": name, "arguments": args})
    signals = _tu_signals(out)
    data = out.get("data") if isinstance(out, dict) else out
    if case == "uniprot_name":
        value = data if isinstance(data, str) and not signals else None
    elif case == "reactome_pathways":
        value = _st_ids(data)
    elif case == "quickgo_annotations":
        value = _with_go_id(data)
    else:
        matches = _get(data, "matches")
        value = (
            "s__Escherichia coli"
            if isinstance(matches, list) and "s__Escherichia coli" in matches
            else (matches[0] if isinstance(matches, list) and matches else None)
        )
    return value, signals


def run_bioservices(case: str) -> tuple[Any, list[str]]:
    signals: list[str] = []
    if case == "uniprot_name":
        from bioservices import UniProt

        out = UniProt(cache=False, verbose=False).retrieve(ACCESSION, frmt="json")
        value = _get(out, "proteinDescription", "recommendedName", "fullName", "value")
    elif case == "reactome_pathways":
        from bioservices import Reactome

        out = Reactome(cache=False, verbose=False).get_mapping_identifier_pathways(
            "UniProt", ACCESSION
        )
        value = _st_ids(out)
    elif case == "quickgo_annotations":
        from bioservices import QuickGO

        out = QuickGO(cache=False, verbose=False).Annotation(
            geneProductId=f"UniProtKB:{ACCESSION}", limit=100
        )
        value = _with_go_id(_get(out, "results"))
        pages = _get(out, "pageInfo")
        if isinstance(pages, dict) and (pages.get("total") or 0) > (pages.get("current") or 1):
            signals.append(f"raw response: page {pages.get('current')} of {pages.get('total')}")
    else:
        raise NotImplementedError(case)
    if isinstance(out, int) and not isinstance(out, bool):
        signals.append(f"returned HTTP status {out}")
    return value, signals


def run_gget(case: str) -> tuple[Any, list[str]]:
    if case != "uniprot_name":
        raise NotImplementedError(case)
    import gget

    out = gget.info([ENSEMBL], ncbi=False, pdb=False, verbose=False)
    value = None
    if out is not None and "protein_names" in getattr(out, "columns", []):
        names = out["protein_names"].iloc[0]
        value = names[0] if isinstance(names, list) and names else names
        value = value if isinstance(value, str) else None
    return value, []


TOOLS = {
    "braidworks": run_braidworks,
    "tooluniverse": run_tooluniverse,
    "bioservices": run_bioservices,
    "gget": run_gget,
}


def main() -> None:
    job = json.loads(sys.argv[1])
    cassette_path = Path(job["cassette"])
    silent_inject.install(job["mode"], silent_inject.load(cassette_path), job.get("fault"))
    logs = _Logs()
    logging.getLogger().addHandler(logs)
    # BioServices checks its base URL is reachable when a service starts, outside the
    # patched clients; the replay's network block fails that check. It is the harness,
    # not the upstream, so that one message is not counted as a signal.
    logs.addFilter(lambda record: "provided cannot be reached" not in record.getMessage())
    raised = None
    value: Any = None
    signals: list[str] = []
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            value, signals = TOOLS[job["tool"]](job["case"])
    except NotImplementedError:
        print(json.dumps({"applicable": False}))
        return
    except Exception as exc:  # noqa: BLE001 - any raised error is the tool signalling
        raised = f"{type(exc).__name__}: {str(exc)[:200]}"
    if job["mode"] == "record":
        cassette = silent_inject.load(cassette_path)
        cassette.update(silent_inject.STATE["cassette"])
        silent_inject.save(cassette_path, cassette)
    print(
        json.dumps(
            {
                "applicable": True,
                "value": value,
                "signals": signals + logs.messages,
                "raised": raised,
                "requests": len(silent_inject.STATE["requests"]),
                "faulted": silent_inject.STATE["faulted"],
                "unrecorded": silent_inject.STATE["unrecorded"],
            },
            default=str,
        )
    )


if __name__ == "__main__":
    main()
