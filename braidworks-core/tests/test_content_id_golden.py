"""The content id is a published definition: snapshots and runs record it (#452).

A faster implementation must produce the same id for the same rows."""

import sqlite3

from braidworks.core.localdata import sqlite_content_id


def make(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (id INTEGER, label TEXT, x REAL, blob BLOB, misc)")
    rows = [
        (1, "plain", 1.5, b"\x00\xff", None),
        (2, "Ünïcödé 名前", float("nan"), None, 7),
        (3, None, float("inf"), b"", "text in an untyped column"),
        (None, "", -0.0, None, 2.25),
        (5, 'quote " and \\ slash', 1e300, b"abc", b"\x01"),
    ]
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?)", rows)
    con.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    con.executemany("INSERT INTO meta VALUES (?, ?)", [("built", "now"), ("release", "R1")])
    con.commit()
    con.close()


def _reference_id(path, exclude):
    """The definition, row by row, as it was written before the faster loop (#452)."""
    import hashlib

    from braidworks.core import localdata

    digest = hashlib.sha256(f"braidworks-content:{localdata.ID_VERSION}\n".encode())
    con = sqlite3.connect(path)
    rows_out = localdata._row_exclusions(exclude)
    for table in localdata._content_tables(con, exclude):
        columns = [row[1] for row in con.execute(f'PRAGMA table_info("{table}")')]
        select = ", ".join(f'"{c}"' for c in columns)
        order = ", ".join(f'typeof("{c}"), "{c}" COLLATE BINARY' for c in columns)
        digest.update(localdata.canonical_json({"table": table, "columns": columns}) + b"\n")
        skip = rows_out.get(table, set())
        for row in con.execute(f'SELECT {select} FROM "{table}" ORDER BY {order}'):
            if skip and row[0] in skip:
                continue
            digest.update(localdata.canonical_json([localdata._cell(v) for v in row]) + b"\n")
    con.close()
    return digest.hexdigest()


def test_the_content_id_hashes_exactly_what_the_definition_says(tmp_path):
    # Compared with the definition in the same environment: how SQLite stores edge
    # values (-0.0, infinity) can differ between SQLite versions, so a fixed hash of a
    # table written here would test the local SQLite, not this code.
    path = tmp_path / "golden.sqlite"
    make(path)
    assert sqlite_content_id(path, ("meta[built]",)) == _reference_id(path, ("meta[built]",))
    assert sqlite_content_id(path) == _reference_id(path, ())


def test_many_tables_hash_in_a_fixed_order_whatever_finishes_first(tmp_path):
    import hashlib

    from braidworks.core import localdata

    path = tmp_path / "many.sqlite"
    con = sqlite3.connect(path)
    for i in range(7):
        con.execute(f"CREATE TABLE t{i} (a INTEGER, b TEXT)")
        con.executemany(f"INSERT INTO t{i} VALUES (?, ?)", [(j, f"r{j}") for j in range(2500 * i)])
    con.commit()
    con.close()
    # the definition, written out: one sha256 over tables in name order, rows sorted
    digest = hashlib.sha256(f"braidworks-content:{localdata.ID_VERSION}\n".encode())
    con = sqlite3.connect(path)
    for i in range(7):
        digest.update(localdata.canonical_json({"table": f"t{i}", "columns": ["a", "b"]}) + b"\n")
        for row in con.execute(
            f'SELECT "a", "b" FROM t{i} ORDER BY typeof("a"), "a" COLLATE BINARY, '
            'typeof("b"), "b" COLLATE BINARY'
        ):
            digest.update(localdata.canonical_json(list(row)) + b"\n")
    con.close()
    assert sqlite_content_id(path) == digest.hexdigest()
