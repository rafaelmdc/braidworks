"""One local-data architecture: honest ids, standard metadata, status, verify (#446)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from braidworks.core.capability import Parameter
from braidworks.core.exceptions import BackendConfigurationError
from braidworks.core.localdata import (
    BuildInfo,
    DataInput,
    LocalDataset,
    local_fingerprint,
    read_metadata,
    setup,
    status,
    verify,
)

ROWS = [(1, "alpha"), (2, "beta")]


class ToySource:
    """A source built from a crawl: fetch writes a snapshot, build turns it into SQLite."""

    def __init__(self, rows=ROWS, *, extra_row=None, licence_acceptance=False):
        self.rows = list(rows)
        self.extra_row = extra_row
        self.fetches = 0
        self.dataset = LocalDataset(
            source="toy",
            name="toy",
            description="A toy table.",
            licence="CC0-1.0",
            namespace="toy",
            filename="toy-{flavour}.sqlite",
            inputs=(DataInput("records", kind="crawl"),),
            params=(Parameter("flavour", "string", enum=("plain", "salty"), default="plain"),),
            content_exclude=("build_log",),
            licence_acceptance=licence_acceptance,
        )

    def datasets(self):
        return (self.dataset,)

    def fetch(self, dataset, data_input, params, dest: Path, report) -> None:
        self.fetches += 1
        dest.write_text(json.dumps(self.rows))

    def build(self, dataset, inputs, params, out: Path, report) -> BuildInfo:
        rows = [tuple(r) for r in json.loads(inputs["records"].read_text())]
        if self.extra_row:
            rows.append(self.extra_row)  # a builder change: same inputs, different output
        con = sqlite3.connect(out)
        con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
        con.executemany("INSERT INTO items VALUES (?, ?)", rows)
        con.execute("CREATE TABLE build_log (at TEXT)")  # volatile: excluded from content
        con.execute("INSERT INTO build_log VALUES (datetime('now'))")
        con.commit()
        con.close()
        return BuildInfo(release="2026-12")


def _setup(src, path, **kw):
    return setup(src, "toy", path=path, auto=True, **kw)


def test_two_builds_of_the_same_data_get_the_same_ids(tmp_path):
    a = _setup(ToySource(), tmp_path / "a" / "toy.sqlite")
    b = _setup(ToySource(), tmp_path / "b" / "toy.sqlite")
    assert a.state == b.state == "ready"
    assert (a.content_id, a.recipe_id) == (b.content_id, b.recipe_id)
    assert a.release == "2026-12"


def test_a_changed_row_changes_both_ids(tmp_path):
    a = _setup(ToySource(), tmp_path / "a.sqlite")
    b = _setup(ToySource(rows=[(1, "alpha"), (2, "BETA")]), tmp_path / "b.sqlite")
    assert a.content_id != b.content_id
    assert a.recipe_id != b.recipe_id  # the crawled input differs too


def test_a_builder_change_with_the_same_inputs_changes_the_content_id(tmp_path):
    a = _setup(ToySource(), tmp_path / "a.sqlite")
    b = _setup(ToySource(extra_row=(3, "gamma")), tmp_path / "b.sqlite")
    assert a.recipe_id == b.recipe_id  # same recipe...
    assert a.content_id != b.content_id  # ...different data


def test_editing_after_the_build_fails_verify(tmp_path):
    path = tmp_path / "toy.sqlite"
    _setup(ToySource(), path)
    assert verify(path, ToySource().dataset) is True
    con = sqlite3.connect(path)
    con.execute("UPDATE items SET label = 'edited' WHERE id = 1")
    con.commit()
    con.close()
    assert verify(path, ToySource().dataset) is False


def test_metadata_records_inputs_params_and_release(tmp_path):
    path = tmp_path / "toy.sqlite"
    _setup(ToySource(), path, params={"flavour": "salty"})
    meta = read_metadata(path)
    assert meta["source"] == "toy" and meta["dataset"] == "toy"
    assert meta["params"] == {"flavour": "salty"}
    assert meta["inputs"][0]["name"] == "records" and len(meta["inputs"][0]["sha256"]) == 64
    assert "licence_accepted_at" not in meta


def test_status_reads_missing_ready_and_legacy_invalid(tmp_path):
    src = ToySource()
    assert status(src, "toy", path=tmp_path / "none.sqlite").state == "missing"
    legacy = tmp_path / "legacy.sqlite"
    sqlite3.connect(legacy).execute("CREATE TABLE items (id INTEGER)").connection.close()
    old = status(src, "toy", path=legacy)
    assert old.state == "invalid" and "braidworks setup toy" in old.detail


def test_setup_is_idempotent_and_refresh_rebuilds(tmp_path):
    src = ToySource()
    path = tmp_path / "toy.sqlite"
    _setup(src, path)
    _setup(src, path)
    assert src.fetches == 1
    _setup(src, path, refresh=True)
    assert src.fetches == 2


def test_default_path_follows_the_params(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    done = setup(ToySource(), "toy", params={"flavour": "salty"}, auto=True)
    assert done.path == tmp_path / "toy" / "toy-salty.sqlite"


def test_a_licence_that_needs_acceptance_is_refused_then_recorded(tmp_path):
    src = ToySource(licence_acceptance=True)
    with pytest.raises(BackendConfigurationError, match="accept"):
        _setup(src, tmp_path / "toy.sqlite")
    done = _setup(src, tmp_path / "toy.sqlite", accept_licence=True)
    meta = read_metadata(done.path)
    assert meta["licence"] == "CC0-1.0" and meta["licence_accepted_at"]


def test_the_fingerprint_depends_only_on_content():
    assert local_fingerprint({"toy": "abc"}) == local_fingerprint({"toy": "abc"})
    assert local_fingerprint({"toy": "abc"}) != local_fingerprint({"toy": "abd"})
    assert local_fingerprint({"a": "1", "b": "2"}) == local_fingerprint({"b": "2", "a": "1"})
    assert local_fingerprint({"toy": "abc"}).startswith("local:")


def test_declarations_are_plain_data():
    data = ToySource().dataset.to_json()
    assert json.loads(json.dumps(data))["params"][0]["name"] == "flavour"
    assert LocalDataset.from_json(data) == ToySource().dataset
