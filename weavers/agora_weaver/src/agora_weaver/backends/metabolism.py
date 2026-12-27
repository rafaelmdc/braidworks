"""The metabolism backend: AGORA2 microbes' carbon sources and fermentation products
(#479), from the small VMH-derived dataset ``braidworks setup agora`` builds."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from braidworks.core import Batch, LocalBackend, LookupRecord, handles

from agora_weaver import dataset
from agora_weaver.metabolism import db_is_valid, default_metabolism_db_path

_KINDS = {
    "Fermentation": "microbe.agora.fermentation_products",
    "Carbon sources": "microbe.agora.carbon_sources",
}


class AgoraMetabolismBackend(LocalBackend):
    """Reads the metabolism dataset; one indexed query per reconstruction."""

    source = "agora"
    fingerprint_key = "metabolism"

    def __init__(self, db_path: str | Path | None = None) -> None:
        super().__init__(Path(db_path) if db_path else default_metabolism_db_path())

    def data_is_valid(self, path: Path) -> bool:
        return db_is_valid(path)

    @handles("describe_metabolism")
    def describe_metabolism(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        out = []
        for query in batch.queries:
            key = str(query.get("microbe.agora.reconstruction_id") or "")
            release, separator, name = key.partition(":")
            if not separator or release != dataset.CROSSWALK_RELEASE:
                message = (
                    f"AGORA metabolism covers {dataset.CROSSWALK_RELEASE} reconstructions only"
                )
                out.append(LookupRecord(query=query, error=message))
                continue
            rows = con.execute(
                "SELECT sourcetype, metabolite, name FROM relation WHERE microbe = ? "
                "ORDER BY sourcetype, metabolite",
                (name,),
            ).fetchall()
            if not rows:
                out.append(LookupRecord(query=query, found=False))
                continue
            values: dict[str, list[dict[str, str | None]]] = {v: [] for v in _KINDS.values()}
            for sourcetype, metabolite, label in rows:
                if sourcetype in _KINDS:
                    values[_KINDS[sourcetype]].append({"metabolite": metabolite, "name": label})
            out.append(LookupRecord(query=query, found=True, values=values))
        return out
