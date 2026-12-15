"""A run's recorded version of local data depends on the data, not the file (#446)."""

from __future__ import annotations

import copy

from braidworks.core.localdata import DataInput, setup
from disbiome_weaver import fixture
from disbiome_weaver.backends.local import DisbiomeLocalBackend
from disbiome_weaver.local_data import DisbiomeLocalData

TABLES = {
    "experiment": fixture._EXPERIMENTS,
    "disease": fixture._DISEASES,
    "organism": fixture._ORGANISMS,
    "publication": fixture._PUBLICATIONS,
}


class Canned(DisbiomeLocalData):
    """Disbiome's real build, fed canned API tables instead of the network."""

    def __init__(self, tables):
        self.tables = tables

    def fetch(self, dataset, data_input: DataInput, params, dest, report) -> None:
        from braidworks.core.localdata import canonical_json

        dest.write_bytes(canonical_json(self.tables))


def _build(path, tables):
    setup(Canned(tables), path=path, auto=True)
    return DisbiomeLocalBackend(path).fingerprint()


def test_a_rebuild_of_the_same_data_keeps_the_fingerprint(tmp_path):
    first = _build(tmp_path / "a" / "disbiome.sqlite", TABLES)
    again = _build(tmp_path / "b" / "disbiome.sqlite", TABLES)
    assert first == again and first.startswith("local:")


def test_different_data_changes_the_fingerprint(tmp_path):
    changed = copy.deepcopy(TABLES)
    changed["disease"][0]["name"] = changed["disease"][0]["name"] + " (renamed)"
    assert _build(tmp_path / "a.sqlite", TABLES) != _build(tmp_path / "b.sqlite", changed)


def test_the_crawl_is_kept_next_to_the_data(tmp_path):
    path = tmp_path / "disbiome.sqlite"
    setup(Canned(TABLES), path=path, auto=True)
    assert (tmp_path / "disbiome.sqlite.inputs" / "api").is_file()
