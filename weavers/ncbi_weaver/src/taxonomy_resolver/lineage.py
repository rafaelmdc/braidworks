"""Lineage access helpers.

Phase 2 and Phase 5 will populate and query lineage data from the taxonomy DB.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .db import fetch_lineage_entries
from .schemas import LineageEntry

DatabaseHandle = sqlite3.Connection | str | Path


def lineage_entries_from_json(lineage_json: str | None) -> list[LineageEntry]:
    """Deserialize lineage JSON already fetched with a candidate row."""

    if not lineage_json:
        return []
    entries: list[LineageEntry] = []
    for entry in json.loads(lineage_json):
        if isinstance(entry, dict):
            entries.append(
                LineageEntry(
                    taxid=int(entry["taxid"]),
                    rank=str(entry["rank"]),
                    name=str(entry["name"]),
                )
            )
            continue
        taxid, rank, name = entry
        entries.append(
            LineageEntry(
                taxid=int(taxid),
                rank=str(rank),
                name=str(name),
            )
        )
    return entries


# Lineage rows read in the current batch, by taxid. A batch reads one database
# generation, so a taxon's lineage cannot change within it (#452).
_BATCH: ContextVar[dict[int, list] | None] = ContextVar("lineage_batch", default=None)


@contextmanager
def batch_lineage_cache() -> Iterator[None]:
    """Read each taxon's lineage at most once inside this block."""
    token = _BATCH.set({})
    try:
        yield
    finally:
        _BATCH.reset(token)


def get_lineage_for_taxid(db_path: DatabaseHandle, taxid: int) -> list[LineageEntry]:
    """Return lineage entries for a taxid (fresh objects on every call)."""

    batch = _BATCH.get()
    if batch is None:
        rows = fetch_lineage_entries(db_path, taxid)
    else:
        rows = batch.get(taxid)
        if rows is None:
            rows = batch[taxid] = list(fetch_lineage_entries(db_path, taxid))
    entries: list[LineageEntry] = []
    for entry in rows:
        if isinstance(entry, dict):
            entries.append(
                LineageEntry(
                    taxid=int(entry["taxid"]),
                    rank=str(entry["rank"]),
                    name=str(entry["name"]),
                )
            )
            continue
        entry_taxid, rank, name = entry
        entries.append(
            LineageEntry(
                taxid=int(entry_taxid),
                rank=str(rank),
                name=str(name),
            )
        )
    return entries
