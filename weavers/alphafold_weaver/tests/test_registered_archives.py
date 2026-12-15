"""AlphaFold archives are registered where they are and used by default (#446)."""

from __future__ import annotations

import pytest
from alphafold_weaver.factory import build_alphafold_weaver
from alphafold_weaver.local_data import AlphafoldLocalData
from braidworks.core.localdata import setup, status
from tests.test_archive import archive, names


def test_registering_an_archive_keeps_it_in_place_and_uses_it(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path / "data"))
    path = archive(tmp_path / "human.tar", names())
    done = setup(
        AlphafoldLocalData(),
        params={"organism": "human"},
        files={"archive": path},
        auto=True,
    )
    assert done.state == "ready"
    assert not any((tmp_path / "data").rglob("*.tar"))  # not copied
    weaver = build_alphafold_weaver()
    assert weaver._backends["archive"].is_configured()
    assert status(AlphafoldLocalData(), params={"organism": "human"}).state == "ready"


def test_an_archive_needs_a_name(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path / "data"))
    path = archive(tmp_path / "x.tar", names())
    with pytest.raises(ValueError, match="organism"):
        setup(AlphafoldLocalData(), files={"archive": path}, auto=True)
