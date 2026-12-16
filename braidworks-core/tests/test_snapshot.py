"""Pre-built, dated snapshots of local data (#450): pack a build, install it elsewhere."""

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
from dataclasses import replace

import pytest
from braidworks.core import snapshot
from braidworks.core.exceptions import BackendConfigurationError
from braidworks.core.localdata import read_metadata, setup, verify
from tests.test_localdata import ToySource, _setup


class NoBuild(ToySource):
    """Installing a snapshot must never fetch or build."""

    def fetch(self, *a, **k):
        raise AssertionError("a snapshot install fetched")

    def build(self, *a, **k):
        raise AssertionError("a snapshot install built")


def _packed(tmp_path):
    src = ToySource()
    built = _setup(src, tmp_path / "built")
    out = tmp_path / "deposit"
    manifest = snapshot.pack([(src.dataset, built.path)], out)
    return src, built, out, manifest


def test_pack_writes_the_file_its_checksum_and_the_ids(tmp_path):
    _src, built, out, manifest = _packed(tmp_path)
    [entry] = manifest["datasets"]
    meta = read_metadata(built.path)
    assert (entry["source"], entry["dataset"]) == ("toy", "toy")
    assert entry["content_id"] == meta["content_id"]
    assert entry["release"] == "2026-12" and entry["licence"] == "CC0-1.0"
    assert entry["params"] == {"flavour": "plain"}
    packed = out / entry["file"]
    assert snapshot.sha256_of(packed) == entry["sha256"]
    assert json.loads((out / snapshot.MANIFEST).read_text()) == manifest


def test_a_licence_that_does_not_allow_redistribution_is_not_packed(tmp_path):
    src = ToySource()
    built = _setup(src, tmp_path / "built")
    for licence in ("Open", "CC-BY-NC-4.0", "Proprietary"):
        with pytest.raises(BackendConfigurationError, match="redistribut"):
            snapshot.pack([(replace(src.dataset, licence=licence), built.path)], tmp_path / "x")


def test_setup_from_a_snapshot_installs_without_building(tmp_path):
    _src, _built, out, manifest = _packed(tmp_path)
    src = NoBuild()
    status = setup(src, "toy", path=tmp_path / "here", auto=True, snapshot=str(out))
    assert status.state == "ready"
    assert read_metadata(status.path)["content_id"] == manifest["datasets"][0]["content_id"]
    assert verify(status.path, src.dataset)
    # installing the same snapshot again reuses it
    again = setup(src, "toy", path=tmp_path / "here", auto=True, snapshot=str(out))
    assert again.path == status.path


def test_a_damaged_download_is_refused_and_nothing_is_published(tmp_path):
    _src, _built, out, manifest = _packed(tmp_path)
    packed = out / manifest["datasets"][0]["file"]
    packed.write_bytes(packed.read_bytes()[:-8] + b"tampered")
    with pytest.raises(BackendConfigurationError, match="checksum"):
        setup(NoBuild(), "toy", path=tmp_path / "here", auto=True, snapshot=str(out))
    assert not any((tmp_path / "here").glob("*.sqlite"))


def test_rows_that_do_not_match_the_content_id_are_refused(tmp_path):
    _src, built, out, manifest = _packed(tmp_path)
    # a re-packed file whose rows were edited, with a manifest checksum to match
    edited = tmp_path / "edited.sqlite"
    shutil.copyfile(built.path, edited)
    con = sqlite3.connect(edited)
    con.execute("UPDATE items SET label = 'changed'")
    con.commit()
    con.close()
    entry = manifest["datasets"][0]
    with gzip.open(out / entry["file"], "wb") as handle:
        handle.write(edited.read_bytes())
    entry["sha256"] = snapshot.sha256_of(out / entry["file"])
    (out / snapshot.MANIFEST).write_text(json.dumps(manifest))
    with pytest.raises(BackendConfigurationError, match="content id"):
        setup(NoBuild(), "toy", path=tmp_path / "here", auto=True, snapshot=str(out))


def test_a_snapshot_without_the_dataset_or_params_says_so(tmp_path):
    _src, _built, out, _manifest = _packed(tmp_path)
    with pytest.raises(BackendConfigurationError, match="flavour"):
        setup(
            NoBuild(), "toy", path=tmp_path / "h", auto=True, snapshot=str(out),
            params={"flavour": "salty"},
        )  # fmt: skip


def test_zenodo_dois_and_record_links_resolve_to_the_record(monkeypatch):
    seen = []

    def fake_json(url):
        seen.append(url)
        return {
            "files": [
                {"key": snapshot.MANIFEST, "links": {"self": "https://z/m"}},
                {"key": "toy.sqlite.gz", "links": {"self": "https://z/f"}},
            ]
        }

    monkeypatch.setattr(snapshot, "_get_json", fake_json)
    for ref in (
        "10.5281/zenodo.123",
        "doi:10.5281/zenodo.123",
        "https://doi.org/10.5281/zenodo.123",
        "https://zenodo.org/records/123",
    ):
        files = snapshot.locate(ref)
        assert files == {snapshot.MANIFEST: "https://z/m", "toy.sqlite.gz": "https://z/f"}
    assert set(seen) == {"https://zenodo.org/api/records/123"}
    with pytest.raises(BackendConfigurationError, match="Zenodo"):
        snapshot.locate("10.1000/not-zenodo")


class TreeFile(ToySource):
    """A file artifact (a tree), with its metadata in a sidecar."""

    def __init__(self):
        super().__init__()
        self.dataset = replace(
            self.dataset, filename="toy.tree", artifact="file", params=(), content_exclude=()
        )

    def build(self, dataset, inputs, params, out, report):
        out.write_text("((a,b),c);")
        from braidworks.core.localdata import BuildInfo

        return BuildInfo(release="R1")


class TreeNoBuild(TreeFile):
    def fetch(self, *a, **k):
        raise AssertionError("fetched")

    def build(self, *a, **k):
        raise AssertionError("built")


def test_a_file_artifact_round_trips_with_its_metadata(tmp_path):
    src = TreeFile()
    built = _setup(src, tmp_path / "built")
    out = tmp_path / "deposit"
    snapshot.pack([(src.dataset, built.path)], out)
    status = setup(TreeNoBuild(), "toy", path=tmp_path / "here", auto=True, snapshot=str(out))
    assert status.state == "ready" and status.path.read_text() == "((a,b),c);"
    assert read_metadata(status.path)["release"] == "R1"


def test_the_cli_packs_then_installs_a_snapshot(tmp_path, monkeypatch, capsys):
    from braidworks.core import localdata
    from braidworks.core.cli import main

    built, other = ToySource(), NoBuild()
    monkeypatch.setattr(localdata, "sources", lambda: {"toy": built})
    assert main(["setup", "toy", "--path", str(tmp_path / "a"), "--yes"]) == 0
    assert main(["setup", "toy", "--path", str(tmp_path / "a"), "--pack", str(tmp_path / "d")]) == 0
    assert (tmp_path / "d" / snapshot.MANIFEST).is_file()
    monkeypatch.setattr(localdata, "sources", lambda: {"toy": other})
    code = main(
        ["setup", "toy", "--path", str(tmp_path / "b"), "--snapshot", str(tmp_path / "d"), "--yes"]
    )
    assert code == 0 and "ready" in capsys.readouterr().out
    assert (
        localdata.status_of(other.dataset, other.dataset.path_in(tmp_path / "b")).state == "ready"
    )


def test_packing_data_that_is_not_built_fails_clearly(tmp_path, monkeypatch, capsys):
    from braidworks.core import localdata
    from braidworks.core.cli import main

    monkeypatch.setattr(localdata, "sources", lambda: {"toy": ToySource()})
    code = main(["setup", "toy", "--path", str(tmp_path / "a"), "--pack", str(tmp_path / "d")])
    assert code == 1 and "not set up" in capsys.readouterr().err
