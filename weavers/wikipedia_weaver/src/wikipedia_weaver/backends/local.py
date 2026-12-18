"""The local backend for wikipedia_weaver — a pageviews SQLite built from a dump.

Answers ``describe_pageviews`` (``wikipedia.title`` -> ``wikipedia.pageviews``) from a
local ``title -> views`` table (see ``setup.py`` for the dump->SQLite build). Unlike
the api backend this is O(1) per title with no network, so it scales to the
million-title scopes the fame ranking must cover.

One owned read-only connection per batch; the sync
SELECTs run off the event loop via ``asyncio.to_thread``. Construction is cheap and
never raises — ``is_configured()`` reports whether the DB is present and built.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from braidworks.core import Batch, LocalBackend, LookupRecord, handles

from ..measurement import InvalidScope, measurement, month_window, title_provenance
from ..setup import db_is_valid


class WikipediaLocalBackend(LocalBackend):
    """local backend — Wikipedia pageviews from a SQLite built off a monthly dump."""

    source = "wikipedia"
    fingerprint_key = "pageviews"
    identity_table = "metadata"

    def __init__(self, db_path: str | Path) -> None:
        # Backbone contract: construct cheap, never raise for a missing DB. The hard
        # "you asked for local but it's absent" error lives in the configured builder, so
        # a zero-config introspection build can wire an unconfigured backend.
        super().__init__(Path(db_path))

    def data_is_valid(self, path: Path) -> bool:
        return db_is_valid(path)

    @handles("describe_pageviews")
    def describe_pageviews(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        titles = [str(q.get("wikipedia.title", "")).strip() for q in batch.queries]
        records = self._lookup(con, titles, batch.params)
        if "series" in batch.groups:
            for record in records:
                if record.found:
                    record.values["wikipedia.pageviews.series"] = [
                        {
                            "month": record.values["wikipedia.pageviews.measurement"][
                                "start_month"
                            ],
                            "views": record.values["wikipedia.pageviews"],
                        }
                    ]
                    record.values["wikipedia.pageviews.title"] = title_provenance(
                        record.query["wikipedia.title"]
                    )
        return records

    def _lookup(self, con, titles: list[str], params: dict[str, Any]) -> list[LookupRecord]:
        dump_month = con.execute("SELECT value FROM metadata WHERE key='dump_month'").fetchone()[0]
        parser_complete = json.loads(
            con.execute("SELECT value FROM metadata WHERE key='parser_coverage'").fetchone()[0]
        )["complete"]
        try:
            months = month_window(params.get("months", 1), params.get("end_month", dump_month))
            agent = params.get("agent", "user")
            if months != [dump_month] or agent != "user":
                raise InvalidScope(f"local supports only month={dump_month}, months=1, agent=user")
        except InvalidScope as exc:
            return [LookupRecord(query={"wikipedia.title": t}, error=str(exc)) for t in titles]
        out: list[LookupRecord] = []
        for title in titles:
            query = {"wikipedia.title": title}
            if not title:
                out.append(LookupRecord(query=query, found=False))
                continue
            row = con.execute("SELECT views FROM pageviews WHERE title = ?", (title,)).fetchone()
            if row is None:
                # No row for this article in the dump month → no pageview data.
                out.append(
                    LookupRecord(
                        query=query,
                        found=False,
                        error=None
                        if parser_complete
                        else "incomplete dump parsing cannot establish article absence",
                    )
                )
            else:
                out.append(
                    LookupRecord(
                        query=query,
                        found=True,
                        values={
                            "wikipedia.pageviews": int(row[0]),
                            "wikipedia.pageviews.measurement": measurement(
                                months, agent, 1, complete=parser_complete
                            ),
                        },
                        warnings=(
                            (
                                f"Pageviews: monthly dump {dump_month}, user, all-access; "
                                f"dump parser complete={str(parser_complete).lower()}."
                            ),
                        ),
                    )
                )
        return out
