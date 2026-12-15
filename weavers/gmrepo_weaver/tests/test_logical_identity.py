"""Repeated acquisition rows cannot inflate stored counts or change source identity."""

import sqlite3

import pytest
from gmrepo_weaver import fixture
from gmrepo_weaver.setup import db_is_valid, write_db


def _write(path, *, duplicated=False, reversed_rows=False):
    def rows(values):
        values = list(reversed(values)) if reversed_rows else list(values)
        return values + values if duplicated else values

    write_db(
        path,
        overview=rows(fixture._OVERVIEW),
        associations=rows(fixture._ASSOCIATIONS),
        phenotypes=rows(fixture._PHENOTYPES),
        sample_profiles=rows(fixture._SAMPLE_PROFILES),
    )
    from braidworks.core.localdata import stamp
    from gmrepo_weaver.local_data import GMREPO

    return stamp(path, GMREPO, release="test")["content_id"]


def test_duplicate_rows_and_permutations_have_same_logical_content(tmp_path):
    hashes = []
    content_ids = []  # Braidworks' content id agrees with GMrepo's own logical hash (#446)
    for index, (duplicated, reversed_rows) in enumerate(
        [(False, False), (True, False), (True, True)]
    ):
        path = tmp_path / f"{index}.sqlite"
        content_ids.append(_write(path, duplicated=duplicated, reversed_rows=reversed_rows))
        assert db_is_valid(path)
        with sqlite3.connect(path) as connection:
            hashes.append(
                connection.execute("SELECT value FROM meta WHERE key='content_sha256'").fetchone()[
                    0
                ]
            )
            assert connection.execute("SELECT COUNT(*) FROM association").fetchone()[0] == len(
                fixture._ASSOCIATIONS
            )
            assert connection.execute("SELECT COUNT(*) FROM sample_profile").fetchone()[0] == len(
                fixture._SAMPLE_PROFILES
            )
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO sample_profile SELECT * FROM sample_profile LIMIT 1"
                )
    assert len(set(hashes)) == 1
    assert len(set(content_ids)) == 1


def test_conflicting_identity_rejected_before_database_created(tmp_path):
    path = tmp_path / "conflict.sqlite"
    row = fixture._ASSOCIATIONS[0]
    with pytest.raises(ValueError, match="Conflicting GMrepo"):
        write_db(path, overview=[], phenotypes=[], associations=[row, {**row, "samples": 999}])
    assert not path.exists()


def test_rows_differing_only_in_name_punctuation_collapse(tmp_path):
    # GMrepo lists some taxa twice: "Ruminococcus sp. OA3" and "Ruminococcus sp OA3",
    # with identical measurements (#406). Keep one row, with NCBI's spelling.
    row = {**fixture._OVERVIEW[0], "name": "Ruminococcus sp. OA3"}
    path = tmp_path / "names.sqlite"
    for order in ([row, {**row, "name": "Ruminococcus sp OA3"}],
                  [{**row, "name": "Ruminococcus sp OA3"}, row]):  # fmt: skip
        path.unlink(missing_ok=True)
        write_db(path, overview=order, phenotypes=[], associations=[])
        with sqlite3.connect(path) as connection:
            names = connection.execute("SELECT name FROM overview").fetchall()
        assert names == [("Ruminococcus sp. OA3",)]


def test_legacy_schema_requires_rebuild(tmp_path):
    path = tmp_path / "legacy.sqlite"
    _write(path)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    assert not db_is_valid(path)
