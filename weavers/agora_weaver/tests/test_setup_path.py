"""`braidworks setup agora` writes the file the source reads (#446)."""

from agora_weaver import setup
from agora_weaver.local_data import REACTIONS


def test_setup_and_the_backend_agree_on_the_file(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    assert REACTIONS.default_path() == setup.default_db_path()
