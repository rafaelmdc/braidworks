"""A release-named file holds that release (#446)."""

from gtdb_weaver.setup import default_db_path, default_tree_paths


def test_default_paths_follow_the_release(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    assert default_db_path("R220").name == "gtdb_crosswalk-R220.sqlite"
    assert {p.parent.name for p in default_tree_paths("R220")} == {"R220"}
