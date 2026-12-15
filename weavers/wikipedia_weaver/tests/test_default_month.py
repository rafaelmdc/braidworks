"""The default database is the newest month built (#446)."""

from wikipedia_weaver.local_data import PAGEVIEWS
from wikipedia_weaver.setup import default_db_path


def test_default_is_the_newest_built_month(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    assert default_db_path() == PAGEVIEWS.default_path()  # nothing built yet
    for month in ("202510", "202511"):
        path = PAGEVIEWS.default_path({"month": month})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    assert default_db_path().name == "wikipedia_pageviews-202511.sqlite"
