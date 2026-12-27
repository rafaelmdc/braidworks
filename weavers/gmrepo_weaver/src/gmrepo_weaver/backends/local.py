"""The local backend for gmrepo_weaver.

Serves microbe→abundance lookups from the small SQLite built by ``setup.py`` (a
per-taxon global ``overview`` row plus one ``association`` row per phenotype, both
keyed by NCBI taxon id). Two indexed queries per taxid fill all produced outputs;
the shared mapper emits only the requested slice:

- ``microbe.abundance.overview``        — global gut-metagenome summary (summary)
- ``microbe.abundance.phenotype_names`` — distinct phenotype names (summary)
- ``microbe.abundance.count``           — number of phenotype records (summary)
- ``microbe.abundance.associations``    — one compact row per phenotype (associations)
- ``microbe.abundance.records``         — the complete joined blob (full)

The DB is small, but queries still run via ``asyncio.to_thread`` so SQLite never
blocks the event loop, with one read-only connection per thread.
"""

from __future__ import annotations

import json
import sqlite3
from copy import deepcopy
from pathlib import Path
from typing import Any

from braidworks.core import Batch, Listing, LocalBackend, LookupRecord, handles

from gmrepo_weaver.setup import _coerce_taxid, db_is_valid, default_gmrepo_db_path

OVERVIEW = "microbe.abundance.overview"
NAMES = "microbe.abundance.phenotype_names"
COUNT = "microbe.abundance.count"  # distinct phenotypes (= len of NAMES)
ASSOCIATION_COUNT = "microbe.abundance.association_count"  # association rows
ASSOCIATIONS = "microbe.abundance.associations"
RECORDS = "microbe.abundance.records"
SAMPLE_PROFILES = "microbe.abundance.sample_profiles"

_PROFILES_CAPABILITY = "gmrepo.sample_profiles"


def _association_row(row: dict[str, Any]) -> dict[str, Any]:
    """The compact per-phenotype view (the prevalence + abundance signal)."""
    return {
        "mesh_id": row.get("mesh_id"),
        "phenotype": row.get("phenotype_name"),
        "rank": row.get("rank"),
        "samples": row.get("samples"),
        "prevalence_percentage": row.get("prevalence_percentage"),
        "abundance_mean": row.get("abundance_mean"),
        "abundance_median": row.get("abundance_median"),
        "abundance_sd": row.get("abundance_sd"),
    }


def _acquisition(con: sqlite3.Connection) -> dict[str, Any]:
    row = con.execute("SELECT value FROM meta WHERE key = 'acquisition'").fetchone()
    return json.loads(row[0]) if row else {"scope": "unknown", "taxa": {}, "profiles": {}}


class GmrepoLocalBackend(LocalBackend):
    """local backend reading the built GMrepo SQLite."""

    source = "gmrepo"
    fingerprint_key = "gmrepo"

    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__(Path(db_path) if db_path else default_gmrepo_db_path())

    def data_is_valid(self, path: Path) -> bool:
        return db_is_valid(path)

    @handles("gmrepo.list_runs", "gmrepo.describe_run", "gmrepo.list_phenotypes")
    def entities(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        return self._entity_queries(con, batch.capability_id, batch.queries, batch.params)

    @handles("gmrepo.list_taxa")
    def list_taxa(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        """A phenotype -> the taxa seen in its gut metagenomes (the crawled associations,
        read by phenotype), most prevalent first; ``rank`` keeps species or genera."""
        rank = batch.params.get("rank")
        taxa = _acquisition(con).get("taxa", {})
        failed = sum(1 for scope in taxa.values() if scope and scope.get("status") == "failed")
        out = []
        for query in batch.queries:
            mesh = str(query.get("disease.mesh.id") or "").strip()
            sql = (
                "SELECT a.ncbi_taxon_id, o.name, a.rank, a.samples, a.prevalence_percentage, "
                "a.abundance_mean, a.abundance_median, a.abundance_sd FROM association a "
                "LEFT JOIN overview o ON o.ncbi_taxon_id = a.ncbi_taxon_id AND o.rank = a.rank "
                "WHERE a.mesh_id = ?" + (" AND a.rank = ?" if rank else "")
            )
            rows = [dict(row) for row in con.execute(sql, (mesh, rank) if rank else (mesh,))]
            rows.sort(key=lambda r: (-(r["prevalence_percentage"] or 0.0), r["ncbi_taxon_id"]))
            if not rows:
                out.append(LookupRecord(query=query, found=False))
                continue
            ids = list(dict.fromkeys(r["ncbi_taxon_id"] for r in rows))
            warnings: tuple[str, ...] = ()
            if failed:
                # A taxon whose crawl failed is unknown here, not absent from the phenotype.
                noun = "taxon" if failed == 1 else "taxa"
                note = f"GMrepo: {failed} {noun} could not be acquired at setup"
                warnings = (note + ", so this list may be missing some",)
            values = {
                "ncbi.taxon.id": Listing(ids, total=None, complete=False) if failed else ids,
                "microbe.abundance.taxon_listing": {
                    "records": rows,
                    "scope": "retained source associations of the crawled taxa, not every taxon GMrepo holds",
                },
            }
            out.append(LookupRecord(query=query, found=True, values=values, warnings=warnings))
        return out

    @handles(_PROFILES_CAPABILITY)
    def sample_profiles(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        if "metadata" in batch.groups:
            return self._profiles_all(con, batch.queries, batch.groups)
        return self._profiles_all(con, batch.queries)

    @handles("gmrepo.list_abundances")
    def list_abundances(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        return self._lookup_all(con, batch.queries, batch.groups)

    def _entity_queries(self, con, capability, queries, params):
        acquisition = _acquisition(con)
        profiles = acquisition.get("profiles", {})
        out = []
        for query in queries:
            if capability == "gmrepo.list_phenotypes":
                taxid = _coerce_taxid(query.get("ncbi.taxon.id"))
                taxon_scope = acquisition.get("taxa", {}).get(str(taxid))
                if taxon_scope and taxon_scope.get("status") == "failed":
                    out.append(LookupRecord(query=query, error="GMrepo taxon acquisition failed"))
                    continue
                rows = [
                    dict(row)
                    for row in con.execute(
                        "SELECT mesh_id, phenotype_name, rank FROM association WHERE ncbi_taxon_id=? ORDER BY mesh_id,rank",
                        (taxid,),
                    )
                ]
                ids = sorted({row["mesh_id"] for row in rows})
                values = {
                    "disease.mesh.id": ids,
                    "microbe.abundance.phenotype_listing": {
                        "records": rows,
                        "coverage": acquisition.get("taxa", {}).get(str(taxid)),
                        "scope": "retained source associations, not all possible phenotypes",
                    },
                }
                out.append(LookupRecord(query=query, found=bool(ids), values=values if ids else {}))
                continue
            if capability == "gmrepo.list_runs":
                mesh = str(query.get("disease.mesh.id") or "").strip()
                scope = profiles.get(mesh)
                metadata = scope.get("run_metadata") if scope else None
                if params and metadata is None:
                    out.append(
                        LookupRecord(
                            query=query,
                            error="GMrepo metadata filters require acquired run metadata",
                        )
                    )
                    continue
                if scope and scope.get("status") == "failed":
                    out.append(
                        LookupRecord(query=query, error="GMrepo run listing acquisition failed")
                    )
                    continue
                if metadata is not None:
                    ids = sorted(
                        rid
                        for rid, row in metadata.items()
                        if all(row.get(key) == value for key, value in params.items())
                    )
                else:
                    ids = [
                        row[0]
                        for row in con.execute(
                            "SELECT DISTINCT run_id FROM sample_profile WHERE mesh_id=? ORDER BY run_id",
                            (mesh,),
                        )
                    ]
                    if not ids and scope is None:
                        out.append(
                            LookupRecord(
                                query=query, error="GMrepo runs not acquired for this phenotype"
                            )
                        )
                        continue
                out.append(
                    LookupRecord(
                        query=query,
                        found=True,
                        values={
                            # A capped acquisition saw only part of the runs.
                            "metagenome.run_id": (
                                Listing(ids, total=None, complete=False)
                                if scope and scope.get("capped")
                                else ids
                            ),
                            "microbe.abundance.run_listing": {
                                "mesh_id": mesh,
                                "records": [
                                    deepcopy(metadata[rid])
                                    if metadata is not None
                                    else {"run_id": rid}
                                    for rid in ids
                                ],
                                "metadata_available": metadata is not None,
                                "effective_filters": dict(params),
                                "filter_scope": "retained acquired runs; selection-before-cap requires builder profile_filters",
                                "coverage": {
                                    k: v for k, v in (scope or {}).items() if k != "run_metadata"
                                },
                            },
                        },
                    )
                )
                continue
            rid = str(query.get("metagenome.run_id") or "").strip()
            evidence = [
                {
                    "mesh_id": mesh,
                    "metadata": deepcopy(scope.get("run_metadata", {}).get(rid)),
                    "profile_outcome": deepcopy(scope.get("runs", {}).get(rid)),
                    "selection_filters": deepcopy(scope.get("selection_filters", {})),
                }
                for mesh, scope in sorted(profiles.items())
                if rid in scope.get("run_metadata", {}) or rid in scope.get("runs", {})
            ]
            rows = [
                dict(row)
                for row in con.execute(
                    "SELECT mesh_id,ncbi_taxon_id,rank,relative_abundance FROM sample_profile WHERE run_id=? ORDER BY mesh_id,ncbi_taxon_id,rank",
                    (rid,),
                )
            ]
            out.append(
                LookupRecord(
                    query=query,
                    found=bool(rows or evidence),
                    values={
                        "microbe.abundance.run": {
                            "run_id": rid,
                            "source_evidence": evidence,
                            "profiles": rows,
                            "scope": "acquired source rows; missing/failed/empty profiles remain explicit",
                        }
                    }
                    if rows or evidence
                    else {},
                )
            )
        return out

    def _lookup_all(
        self, con, queries: list[dict[str, Any]], groups: frozenset[str]
    ) -> list[LookupRecord]:
        # Legacy direct-backend callers use an empty group set for the full view.
        groups = groups or frozenset({"summary", "associations", "full"})
        return [self._lookup_one(con, q, groups) for q in queries]

    def _profiles_all(
        self, con, queries: list[dict[str, Any]], groups: frozenset[str] | None = None
    ) -> list[LookupRecord]:
        groups = groups or frozenset({"profiles"})
        records = []
        for query in queries:
            scope = (
                _acquisition(con)
                .get("profiles", {})
                .get(str(query.get("disease.mesh.id", "")).strip())
            )
            if "profiles" in groups:
                record = self._profiles_one(con, query)
            else:
                record = (
                    LookupRecord(query=query, found=True)
                    if scope
                    else LookupRecord(query=query, error="GMrepo run metadata not acquired")
                )
            if "metadata" in groups and record.found:
                metadata = scope.get("run_metadata") if scope else None
                record.values["microbe.abundance.run_metadata"] = {
                    "mesh_id": str(query.get("disease.mesh.id", "")).strip(),
                    "records": [dict(metadata[rid]) for rid in sorted(metadata)]
                    if metadata is not None
                    else [],
                    "available": metadata is not None,
                    "coverage": {k: v for k, v in scope.items() if k != "run_metadata"}
                    if scope
                    else None,
                    "selection_scope": "observed run listing before bounded profile acquisition; no additional metadata requests",
                    "interpretation": "provider metadata and units retained; unknown values not inferred",
                }
            records.append(record)
        return records

    def _profiles_one(self, con: sqlite3.Connection, query: dict[str, Any]) -> LookupRecord:
        mesh_id = query.get("disease.mesh.id")
        mesh_id = str(mesh_id).strip() if mesh_id is not None else None
        if not mesh_id:
            return LookupRecord(query=query, found=False)
        rows = [
            {
                "run_id": r["run_id"],
                "ncbi_taxon_id": r["ncbi_taxon_id"],
                "rank": r["rank"],
                "relative_abundance": r["relative_abundance"],
            }
            for r in con.execute(
                "SELECT run_id, ncbi_taxon_id, rank, relative_abundance "
                "FROM sample_profile WHERE mesh_id = ? ORDER BY run_id, ncbi_taxon_id, rank",
                (mesh_id,),
            ).fetchall()
        ]
        coverage = _acquisition(con).get("profiles", {}).get(mesh_id)
        if coverage is not None:
            coverage = {key: value for key, value in coverage.items() if key != "run_metadata"}
        if coverage is None:
            if not rows:
                return LookupRecord(
                    query=query, error=f"GMrepo profiles not acquired for {mesh_id}"
                )
            coverage = {
                "requested": None,
                "selected_runs": None,
                "fetched_runs": None,
                "empty_runs": None,
                "failed_runs": None,
                "complete": None,
                "scope": "caller-supplied",
                "cohort_total_runs": None,
            }
        if coverage.get("status") == "failed" or (coverage.get("failed_runs", 0) and not rows):
            return LookupRecord(
                query=query, error=f"GMrepo profile acquisition incomplete: {coverage}"
            )
        n_runs = len({r["run_id"] for r in rows})
        return LookupRecord(
            query=query,
            found=True,
            values={
                SAMPLE_PROFILES: {
                    "mesh_id": mesh_id,
                    "n_runs": n_runs,
                    "n_runs_with_rows": n_runs,
                    "profiles": rows,
                    "coverage": coverage,
                    "denominator": {
                        "fetched_runs": coverage.get("fetched_runs"),
                        "cohort_total_runs": coverage.get("cohort_total_runs"),
                    },
                }
            },
            warnings=(
                (
                    "GMrepo n_runs counts runs with retained rows; use coverage and "
                    "denominator to assess empty, failed and capped acquisition."
                ),
            ),
        )

    def _lookup_one(
        self, con: sqlite3.Connection, query: dict[str, Any], groups: frozenset[str]
    ) -> LookupRecord:
        taxid = _coerce_taxid(query.get("ncbi.taxon.id"))
        if taxid is None:
            return LookupRecord(query=query, found=False)
        coverage = _acquisition(con).get("taxa", {}).get(str(taxid))
        if coverage and coverage.get("status") == "failed":
            return LookupRecord(
                query=query, error=f"GMrepo taxon acquisition failed: {coverage.get('error')}"
            )
        want_rows = bool(groups & {"full", "associations"})
        rows = []
        summary_rows = []
        if want_rows:
            rows = [
                dict(r)
                for r in con.execute(
                    "SELECT rank, mesh_id, phenotype_name, samples, phenotype_valid_runs, "
                    "prevalence_percentage, abundance_mean, abundance_median, abundance_sd "
                    "FROM association WHERE ncbi_taxon_id = ? ORDER BY mesh_id, rank",
                    (taxid,),
                ).fetchall()
            ]
        else:
            summary_rows = con.execute(
                "SELECT phenotype_name, COUNT(*) FROM association "
                "WHERE ncbi_taxon_id = ? GROUP BY phenotype_name",
                (taxid,),
            ).fetchall()
        overview_row = con.execute(
            "SELECT rank, name, pct_of_all_samples, nr_phenotypes, presented_samples "
            "FROM overview WHERE ncbi_taxon_id = ? ORDER BY rank LIMIT 1",
            (taxid,),
        ).fetchone()
        overview = dict(overview_row) if overview_row is not None else None
        count = len(rows) if want_rows else sum(row[1] for row in summary_rows)
        if not count and overview is None:
            return LookupRecord(query=query, found=False)
        values = {}
        if "summary" in groups:
            names = (
                sorted({r["phenotype_name"] for r in rows if r.get("phenotype_name")})
                if want_rows
                else sorted(row[0] for row in summary_rows if row[0])
            )
            values.update(
                {
                    OVERVIEW: overview,
                    NAMES: names,
                    COUNT: len(names),  # .count is always the size of its list
                    ASSOCIATION_COUNT: count,
                }
            )
        if "associations" in groups:
            values[ASSOCIATIONS] = [_association_row(row) for row in rows]
        if "full" in groups:
            values[RECORDS] = {"overview": overview, "associations": rows}
        scope = coverage or {"scope": "caller-supplied", "complete": None, "rows": count}
        if "summary" in groups:
            values["microbe.abundance.coverage"] = scope
        if "full" in groups:
            values[RECORDS]["coverage"] = scope
        return LookupRecord(
            query=query,
            found=True,
            values=values,
            warnings=()
            if scope.get("complete")
            else (
                "GMrepo association counts describe retained rows; full acquisition is not established.",
            ),
        )
