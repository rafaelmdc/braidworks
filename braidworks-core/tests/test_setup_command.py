"""`braidworks setup` and `bw.setup`: one way to get local data for every source (#446)."""

from __future__ import annotations

import json
import sqlite3

import braidworks as bw
import pytest
from braidworks.core import cli, localdata
from tests.test_localdata import ToySource


@pytest.fixture
def toy(monkeypatch, tmp_path):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    source = ToySource()
    monkeypatch.setattr(localdata, "sources", lambda: {"toy": source})
    return source


def test_list_shows_missing_then_ready(toy, capsys):
    assert cli.main(["setup", "--list"]) == 0
    out = capsys.readouterr().out
    assert "toy/toy" in out and "missing" in out
    assert cli.main(["setup", "toy", "--yes"]) == 0
    capsys.readouterr()
    assert cli.main(["setup", "--list", "--format", "json"]) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert row["state"] == "ready" and row["release"] == "2026-12"


def test_setup_asks_unless_yes_and_refuses_without_a_terminal(toy, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["setup", "toy"]) == 2
    assert "--yes" in capsys.readouterr().err
    assert toy.fetches == 0


def test_verify_catches_an_edited_dataset(toy, capsys, tmp_path):
    cli.main(["setup", "toy", "--yes"])
    assert cli.main(["setup", "--verify"]) == 0
    path = tmp_path / "toy" / "toy-plain.sqlite"
    con = sqlite3.connect(path)
    con.execute("UPDATE items SET label = 'x'")
    con.commit()
    con.close()
    capsys.readouterr()
    assert cli.main(["setup", "--verify"]) == 1
    assert "CHANGED SINCE BUILD" in capsys.readouterr().out


def test_params_choose_the_file(toy, tmp_path):
    assert cli.main(["setup", "toy", "--yes", "--param", "flavour=salty"]) == 0
    assert (tmp_path / "toy" / "toy-salty.sqlite").is_file()


def test_an_unknown_source_is_named(toy, capsys):
    assert cli.main(["setup", "nope", "--yes"]) == 2
    assert "sources with local data: toy" in capsys.readouterr().err


def test_python_setup_and_status(toy):
    done = bw.setup("toy")
    assert done.state == "ready"
    [row] = bw.setup_status()
    assert row["state"] == "ready" and row["content_id"] == done.content_id
    with pytest.raises(ValueError, match="sources with local data: toy"):
        bw.setup("nope")


def test_all_skips_only_datasets_that_need_your_files():
    from braidworks.core.cli import needs_your_files
    from braidworks.core.localdata import DataInput, LocalDataset

    def ds(*inputs):
        return LocalDataset("s", "d", "", "", "n", "f", inputs=inputs)

    class Plain:
        pass

    class WithUrl:
        def input_url(self, *a):
            return "https://x"

    assert not needs_your_files(Plain(), ds(DataInput("a", url="https://x")))
    assert not needs_your_files(
        Plain(), ds(DataInput("a", url="https://x"), DataInput("b", optional=True))
    )
    assert not needs_your_files(WithUrl(), ds(DataInput("a")))
    assert not needs_your_files(Plain(), ds(DataInput("a", kind="crawl")))
    assert needs_your_files(Plain(), ds(DataInput("a", reference=True)))
    assert needs_your_files(Plain(), ds(DataInput("a")))
