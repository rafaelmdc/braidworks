"""AGORA2 microbes' carbon sources and fermentation products, from VMH (#479).

VMH serves them through ``/api/public/getFermentationHandler``, filtered by source type
(``Fermentation`` or ``Carbon sources``). ``crawl`` reads every page of both into rows
at setup, and ``write_db`` keeps them in a small SQLite of their own, so the large
reactions database is not rebuilt for them.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from braidworks.core import InvalidResponse
from braidworks.core.localdb import default_db_path as _core_default_db_path

API_URL = "https://www.vmh.life/api/public/getFermentationHandler"
SOURCE_TYPES = ("Fermentation", "Carbon sources")
FILENAME = "agora_metabolism.sqlite"
_PAGE_SIZE = 1000  # VMH accepts this; ~11 requests for the whole table
_TIMEOUT = 120
_USER_AGENT = "braidworks (https://github.com/rafaelmdc/braidworks)"
_SCHEMA = "1"


def default_metabolism_db_path() -> Path:
    """Per-user default path (``BRAIDWORKS_DATA_DIR`` overrides the cache dir)."""
    return _core_default_db_path("agora", FILENAME)


def _get(params: dict[str, Any]) -> Any:
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def crawl(
    get: Callable[[dict[str, Any]], Any] = _get, *, page_size: int = _PAGE_SIZE
) -> list[dict[str, Any]]:
    """Every row of both source types, page by page until VMH's count (or a short page)."""
    rows: list[dict[str, Any]] = []
    for sourcetype in SOURCE_TYPES:
        page, got, count = 1, 0, None
        while True:
            body = get({"sourcetype": sourcetype, "page": page, "page_size": page_size})
            results = body.get("results") if isinstance(body, dict) else None
            if not isinstance(results, list):
                raise InvalidResponse(
                    f"VMH fermentation page {page} of {sourcetype!r} has no results"
                )
            rows.extend(results)
            got += len(results)
            count = body.get("count")
            done = page * page_size >= count if isinstance(count, int) else False
            if done or len(results) < page_size:
                break
            page += 1
        if isinstance(count, int) and got != count:
            # e.g. VMH capping the page size below what was asked: never build a partial table
            raise InvalidResponse(f"VMH {sourcetype!r}: got {got} of {count} rows")
    return rows


def write_db(target: Path, rows: list[dict[str, Any]]) -> None:
    """The rows as one table: microbe, source type, metabolite id and name."""
    clean = sorted(
        {
            (r["microbe"], r["sourcetype"], r["metabolite"], r.get("metaboliteName"))
            for r in rows
            if isinstance(r, dict)
            and all(
                isinstance(r.get(k), str) and r[k] for k in ("microbe", "sourcetype", "metabolite")
            )
        }
    )
    if not clean:
        raise ValueError("VMH returned no carbon source or fermentation rows")
    con = sqlite3.connect(target)
    try:
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute(
            "CREATE TABLE relation (microbe TEXT NOT NULL, sourcetype TEXT NOT NULL, "
            "metabolite TEXT NOT NULL, name TEXT)"
        )
        con.executemany("INSERT INTO relation VALUES (?, ?, ?, ?)", clean)
        con.execute("CREATE INDEX ix_relation_microbe ON relation(microbe)")
        con.executemany(
            "INSERT INTO meta VALUES (?, ?)", [("schema_version", _SCHEMA), ("source", API_URL)]
        )
        con.commit()
    finally:
        con.close()


def db_is_valid(path: Path) -> bool:
    """A populated metabolism DB of this schema, built by the standard local-data path."""
    from braidworks.core.localdata import is_current

    if not path.exists():
        return False
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        schema = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        populated = con.execute("SELECT 1 FROM relation LIMIT 1").fetchone()
    except sqlite3.Error:
        return False
    finally:
        con.close()
    return schema == (_SCHEMA,) and populated is not None and is_current(path)
