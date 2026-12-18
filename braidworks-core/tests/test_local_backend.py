"""LocalBackend: the one way to write a backend that reads a local copy of a source."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from braidworks.core import (
    BackendConfigurationError,
    Batch,
    InvalidResponse,
    LocalBackend,
    LookupRecord,
    UnsupportedCapability,
    handles,
)
from braidworks.core.localdata import local_fingerprint, write_metadata


def _db(tmp_path: Path, content_id: str | None = "cid-1") -> Path:
    path = tmp_path / "toy.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    con.execute("CREATE TABLE things (id TEXT PRIMARY KEY, name TEXT)")
    con.executemany("INSERT INTO things VALUES (?, ?)", [("a", "Alpha"), ("b", "Beta")])
    con.commit()
    con.close()
    if content_id:
        write_metadata(path, {"content_id": content_id})
    return path


class Toy(LocalBackend):
    source = "toy"
    fingerprint_key = "things"

    def data_is_valid(self, path: Path) -> bool:
        return path.is_file()

    @handles("describe_thing")
    def describe(self, batch: Batch, con: sqlite3.Connection) -> list[LookupRecord]:
        def lookup(key: str) -> dict | None:
            if key == "bad":
                raise InvalidResponse("bad row")
            row = con.execute("SELECT name FROM things WHERE id = ?", (key,)).fetchone()
            return {"thing.name": row[0]} if row else None

        return self.each(batch, "thing.id", lookup)


async def _fetch(backend, capability="describe_thing", ids=("a",)):
    return await backend.fetch(
        capability,
        [{"thing.id": i} for i in ids],
        requested_outputs=frozenset(),
        groups_to_compute=frozenset(),
    )


async def test_a_handler_answers_one_record_per_query_in_order(tmp_path):
    records = await _fetch(Toy(_db(tmp_path)), ids=["b", "a", "x", "a", "", "bad"])
    assert [r.found for r in records] == [True, True, False, True, False, False]
    assert records[0].values == {"thing.name": "Beta"}
    assert records[5].error and "bad row" in records[5].error
    records[1].values["thing.name"] = "changed"
    assert records[3].values == {"thing.name": "Alpha"}  # duplicates are detached


async def test_handlers_run_off_the_event_loop(tmp_path):
    seen = []

    class Watch(Toy):
        @handles("describe_thing")
        def describe(self, batch, con):
            seen.append(asyncio.get_event_loop_policy() is not None)
            try:
                asyncio.get_running_loop()
                seen.append("in loop")
            except RuntimeError:
                seen.append("in thread")
            return [LookupRecord(q) for q in batch.queries]

    await _fetch(Watch(_db(tmp_path)))
    assert "in thread" in seen


async def test_the_fingerprint_is_the_content_id(tmp_path):
    backend = Toy(_db(tmp_path))
    assert backend.is_configured()
    assert backend.fingerprint() == local_fingerprint({"things": "cid-1"})


async def test_extras_join_the_fingerprint(tmp_path):
    class Trees(Toy):
        def fingerprint_extras(self):
            return {"tree:x": "sha"}

    assert Trees(_db(tmp_path)).fingerprint() == local_fingerprint(
        {"things": "cid-1", "tree:x": "sha"}
    )


async def test_data_without_a_content_id_asks_for_a_rebuild(tmp_path):
    with pytest.raises(BackendConfigurationError, match="braidworks setup toy --refresh"):
        Toy(_db(tmp_path, content_id=None)).fingerprint()


async def test_missing_data_is_not_configured(tmp_path):
    backend = Toy(tmp_path / "absent.sqlite")
    assert not backend.is_configured()


async def test_an_unknown_capability_is_refused(tmp_path):
    with pytest.raises(UnsupportedCapability):
        await _fetch(Toy(_db(tmp_path)), capability="list_things")


@pytest.mark.parametrize("name", ["fetch", "is_configured", "fingerprint", "session", "each"])
def test_overriding_the_owned_methods_fails_when_the_class_is_defined(name):
    with pytest.raises(TypeError, match=name):
        type("Bad", (Toy,), {name: lambda self: None})


def test_a_local_handler_must_not_be_async():
    with pytest.raises(TypeError, match="sync"):

        class Bad(Toy):
            @handles("list_things")
            async def listing(self, batch, con):
                return []


def test_source_and_fingerprint_key_are_required_to_construct(tmp_path):
    class NoKey(Toy):
        fingerprint_key = ""

    with pytest.raises(BackendConfigurationError, match="fingerprint_key"):
        NoKey(_db(tmp_path))


async def test_a_handler_returning_the_wrong_number_of_records_is_a_bug(tmp_path):
    class Short(Toy):
        @handles("describe_thing")
        def describe(self, batch, con):
            return []

    with pytest.raises(RuntimeError, match="one record per query"):
        await _fetch(Short(_db(tmp_path)))


async def test_each_takes_a_key_built_from_several_inputs(tmp_path):
    class Either(Toy):
        @handles("describe_thing")
        def describe(self, batch, con):
            def key(query):
                return query.get("thing.id") or query.get("thing.alias") or ""

            return self.each(batch, key, lambda k: {"thing.key": k})

    records = await Either(_db(tmp_path)).fetch(
        "describe_thing",
        [{"thing.id": "a"}, {"thing.alias": "b"}, {}],
        requested_outputs=frozenset(),
        groups_to_compute=frozenset(),
    )
    assert [r.values.get("thing.key") for r in records] == ["a", "b", None]


# --- data that is bundled, optional, or not a built SQLite -----------------------------


async def test_bundled_data_is_always_configured_with_its_release_as_identity():
    class Bundled(LocalBackend):
        source = "toy"
        fingerprint_key = "toy"
        bundled_release = "toy-1.2"

        @handles("describe_thing")
        def describe(self, batch, con):
            assert con is None  # nothing to open
            return [LookupRecord(q, True, {"thing.name": "x"}) for q in batch.queries]

    backend = Bundled()
    assert backend.is_configured() and backend.fingerprint() == "toy-local-toy-1.2"
    (record,) = await _fetch(backend)
    assert record.found


async def test_optional_data_is_configured_without_it_and_hands_no_session(tmp_path):
    seen = []

    class Optional(Toy):
        data_optional = True

        def source_identity(self):
            return "toy-identity-without-data"

        @handles("describe_thing")
        def describe(self, batch, con):
            seen.append(con)
            return [LookupRecord(q) for q in batch.queries]

    backend = Optional(tmp_path / "absent.sqlite")
    assert backend.is_configured() and backend.fingerprint() == "toy-identity-without-data"
    await _fetch(backend)
    assert seen == [None]


async def test_a_backend_without_a_database_gets_no_session(tmp_path):
    archive = tmp_path / "models.tar"
    archive.write_bytes(b"x")

    class Archive(LocalBackend):
        source = "toy"
        fingerprint_key = "archive"

        def __init__(self, paths):
            self._paths = paths
            super().__init__(None)

        def data_is_valid(self, path):
            return bool(self._paths) and all(p.is_file() for p in self._paths)

        def source_identity(self):
            return "archive:" + ",".join(p.name for p in self._paths)

        @handles("describe_thing")
        def describe(self, batch, con):
            assert con is None
            return [LookupRecord(q) for q in batch.queries]

    backend = Archive([archive])
    assert backend.is_configured() and backend.fingerprint() == "archive:models.tar"
    await _fetch(backend)
    assert not Archive([tmp_path / "absent.tar"]).is_configured()


async def test_each_builds_resolved_records_for_a_resolver_backend(tmp_path):
    from braidworks.core import MatchStatus, ResolverRecord

    class Names(Toy):
        kind = "resolver"

    found, missing = await _fetch(Names(_db(tmp_path)), ids=["a", "x"])
    assert isinstance(found, ResolverRecord) and found.status is MatchStatus.RESOLVED
    assert found.values == {"thing.name": "Alpha"}
    assert isinstance(missing, ResolverRecord) and missing.status is MatchStatus.NO_MATCH
