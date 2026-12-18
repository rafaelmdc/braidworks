"""The local backend for disbiome_weaver.

Serves microbe→disease lookups from the small SQLite built by ``setup.py`` (one
row per Disbiome experiment, keyed by exact NCBI taxid). Summary queries aggregate
indexed light columns; compact queries read projected columns. Full JSON is parsed
only for the full group. Distinct inputs share work within one batch:

- ``microbe.disease.names``        — distinct disease names (summary)
- ``microbe.disease.count``        — number of experiment records (summary)
- ``microbe.disease.associations`` — one compact row per experiment (associations)
- ``microbe.disease.records``      — the complete joined blob per experiment (full)

The DB is tiny, but queries still run via ``asyncio.to_thread`` so SQLite never
blocks the event loop, with one read-only connection per thread.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from braidworks.core import Batch, LocalBackend, LookupRecord, handles

from disbiome_weaver.setup import _coerce_taxid, db_is_valid, default_disbiome_db_path

NAMES = "microbe.disease.names"
COUNT = "microbe.disease.count"  # distinct diseases (= len of NAMES)
EXPERIMENT_COUNT = "microbe.disease.experiment_count"  # association experiments
ASSOCIATIONS = "microbe.disease.associations"
RECORDS = "microbe.disease.records"


def _association_row(record: dict[str, Any]) -> dict[str, Any]:
    """The compact per-experiment view (the association signal + minimal context)."""
    return {
        "experiment_id": _coerce_taxid(record.get("experiment_id")),
        "publication_id": _coerce_taxid(record.get("publication_id")),
        "organism_id": _coerce_taxid(record.get("organism_id")),
        "disease_id": _coerce_taxid(record.get("disease_id")),
        "disease_name": record.get("disease_name"),
        "meddra_id": record.get("meddra_id"),
        "meddra_level": record.get("meddra_level"),
        "direction": record.get("qualitative_outcome"),
        "sample": record.get("sample_name"),
        "host": record.get("host_type"),
        "method": record.get("method_name"),
    }


class DisbiomeLocalBackend(LocalBackend):
    """local backend reading the built Disbiome SQLite."""

    source = "disbiome"
    fingerprint_key = "disbiome"

    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__(Path(db_path) if db_path else default_disbiome_db_path())

    def data_is_valid(self, path: Path) -> bool:
        return db_is_valid(path)

    @staticmethod
    def _bad_filters(batch: Batch) -> list[LookupRecord] | None:
        if any(not isinstance(value, str) or not value for value in batch.params.values()):
            return [
                LookupRecord(query=q, error="Disbiome filters must be nonempty strings")
                for q in batch.queries
            ]
        return None

    @handles("disbiome.list_diseases")
    def list_diseases(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        if (bad := self._bad_filters(batch)) is not None:
            return bad

        def key(query: dict[str, Any]) -> Any:
            # A generic identity is authoritative when both alternatives occur. Never fall
            # back to a different species/ancestor after an exact miss.
            field = (
                "ncbi.taxon.id"
                if query.get("ncbi.taxon.id") is not None
                else "ncbi.taxon.species_id"
            )
            taxid = _coerce_taxid(query.get(field))
            return "" if taxid is None else taxid

        return self.each(
            batch,
            key,
            lambda taxid: self._lookup_one(con, taxid, batch.groups, batch.params or None),
        )

    @handles("disbiome.list_taxa", "disbiome.describe_disease")
    def disease(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        if (bad := self._bad_filters(batch)) is not None:
            return bad
        return self._disease_queries(con, batch.capability_id, batch.queries, batch.params)

    def _disease_queries(self, con, capability, queries, filters):
        results = []
        for query in queries:
            provider_id = _coerce_taxid(query.get("disease.disbiome.id"))
            has_provider = query.get("disease.disbiome.id") is not None
            code = query.get("disease.meddra.id")
            value = provider_id if has_provider else _coerce_taxid(code)
            if value is None:
                results.append(LookupRecord(query=query, found=False))
                continue
            column = "disease_id" if has_provider else "meddra_id"
            where = f"({column}=? OR {column}=?)"
            bindings = [value, str(value)]
            for name, col in {
                "sample": "sample_name",
                "method": "method_name",
                "outcome": "qualitative_outcome",
            }.items():
                if name in filters:
                    where += f" AND {col}=?"
                    bindings.append(filters[name])
            rows = [
                json.loads(row[0])
                for row in con.execute(
                    f"SELECT full_json FROM association WHERE {where} ORDER BY experiment_id",
                    bindings,
                )
            ]
            if not rows:
                results.append(LookupRecord(query=query, found=False))
                continue
            if capability == "disbiome.describe_disease":
                diseases = []
                for row in rows:
                    disease = row.get("disease")
                    if disease is not None and disease not in diseases:
                        diseases.append(disease)
                values = {
                    "disease.disbiome.record": {
                        "id": provider_id,
                        "source_records": diseases,
                        "observed_experiments": len(rows),
                    }
                }
            else:
                ids = sorted(
                    {
                        taxid
                        for row in rows
                        if (taxid := _coerce_taxid(row.get("organism_ncbi_id"))) is not None
                    }
                )
                values = {
                    "ncbi.taxon.id": ids,
                    "microbe.disease.taxa": {
                        "records": [
                            {
                                **_association_row(row),
                                "taxid": _coerce_taxid(row.get("organism_ncbi_id")),
                                "organism": row.get("organism"),
                                "publication": row.get("publication"),
                            }
                            for row in rows
                        ],
                        "experiment_count": len(rows),
                        "matched_disease_ids": sorted(
                            {
                                did
                                for row in rows
                                if (did := _coerce_taxid(row.get("disease_id"))) is not None
                            }
                        ),
                        "scope": "exact provider disease/code; all code-linked disease records retained; no ancestor propagation",
                        "effective_filters": dict(filters),
                    },
                }
            results.append(LookupRecord(query=query, found=True, values=values))
        return results

    def _lookup_one(
        self,
        con: sqlite3.Connection,
        taxid: int,
        groups: frozenset[str],
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """One taxon's values, or ``None`` when Disbiome holds nothing for it."""
        filters = params or {}
        columns = {
            "sample": "sample_name",
            "method": "method_name",
            "outcome": "qualitative_outcome",
        }
        where = "ncbi_id = ?"
        bindings = [taxid]
        for name, column in columns.items():
            if name in filters:
                where += f" AND {column} = ?"
                bindings.append(filters[name])
        values: dict[str, Any] = {}
        if "full" in groups:
            rows = con.execute(
                f"SELECT full_json FROM association WHERE {where} ORDER BY experiment_id",
                bindings,
            ).fetchall()
            records = [json.loads(row[0]) for row in rows]
            if not records:
                return None
            values[RECORDS] = records
            if "summary" in groups:
                names = sorted({r["disease_name"] for r in records if r.get("disease_name")})
                values.update({NAMES: names, COUNT: len(names), EXPERIMENT_COUNT: len(records)})
            if "associations" in groups:
                values[ASSOCIATIONS] = [_association_row(record) for record in records]
        elif "associations" in groups:
            rows = con.execute(
                "SELECT experiment_id, publication_id, organism_id, disease_id, disease_name, meddra_id, meddra_level, qualitative_outcome, sample_name, host_type, method_name "
                f"FROM association WHERE {where} ORDER BY experiment_id",
                bindings,
            ).fetchall()
            if not rows:
                return None
            keys = (
                "experiment_id",
                "publication_id",
                "organism_id",
                "disease_id",
                "disease_name",
                "meddra_id",
                "meddra_level",
                "qualitative_outcome",
                "sample_name",
                "host_type",
                "method_name",
            )
            records = [dict(zip(keys, row)) for row in rows]
            values[ASSOCIATIONS] = [_association_row(record) for record in records]
            if "summary" in groups:
                names = sorted({r["disease_name"] for r in records if r.get("disease_name")})
                values.update({NAMES: names, COUNT: len(names), EXPERIMENT_COUNT: len(records)})
        elif "summary" in groups:
            rows = con.execute(
                f"SELECT disease_name, COUNT(*) FROM association WHERE {where} GROUP BY disease_name",
                bindings,
            ).fetchall()
            if not rows:
                return None
            names = sorted(row[0] for row in rows if row[0])
            values.update(
                {NAMES: names, COUNT: len(names), EXPERIMENT_COUNT: sum(row[1] for row in rows)}
            )
        elif not con.execute(
            f"SELECT 1 FROM association WHERE {where} LIMIT 1", bindings
        ).fetchone():
            return None
        if "identity" in groups:
            rows = con.execute(
                f"SELECT DISTINCT disease_id,meddra_id,meddra_level,disease_name FROM association WHERE {where} ORDER BY disease_id,meddra_id",
                bindings,
            ).fetchall()
            identities = [
                {
                    "provider_id": _coerce_taxid(row[0]),
                    "meddra_id": str(row[1]) if row[1] is not None else None,
                    "meddra_level": row[2],
                    "name": row[3],
                }
                for row in rows
            ]
            values["disease.disbiome.id"] = sorted(
                {r["provider_id"] for r in identities if r["provider_id"] is not None}
            )
            values["disease.meddra.id"] = sorted(
                {r["meddra_id"] for r in identities if r["meddra_id"]}
            )
            values["microbe.disease.identities"] = identities
        if "coverage" in groups:
            # Rank is source evidence, never inferred from the caller's input key.
            rows = con.execute(
                f"SELECT full_json FROM association WHERE {where} ORDER BY experiment_id",
                bindings,
            ).fetchall()
            organisms = []
            for row in rows:
                record = json.loads(row[0])
                organism = record.get("organism") or {}
                identity = {
                    "taxid": _coerce_taxid(record.get("organism_ncbi_id")),
                    "organism_id": _coerce_taxid(record.get("organism_id")),
                    "name": organism.get("scientific_name") or organism.get("name"),
                    "rank": organism.get("rank"),
                }
                if identity not in organisms:
                    organisms.append(identity)
            values["microbe.disease.coverage"] = {
                "matched_taxid": taxid,
                "lookup_policy": "exact",
                "ancestor_rollup": False,
                "propagated_to_descendants": False,
                "organisms": organisms,
                "rank_available": all(item["rank"] is not None for item in organisms),
                "experiment_count": len(rows),
            }
        return values
