"""GMrepo through the standard local-data path: crawl, keep, build, identify (#446)."""

from __future__ import annotations

from braidworks.core.localdata import read_metadata, setup
from gmrepo_weaver.local_data import GmrepoLocalData
from tests.test_acquisition_coverage import FAST_POLICY, post


def test_the_crawl_is_kept_and_the_database_is_ready(tmp_path):
    provider = GmrepoLocalData(policy=FAST_POLICY, post=post)
    done = setup(provider, path=tmp_path, auto=True, params={"profile_phenotypes": "M"})
    assert done.state == "ready"
    assert (tmp_path / "gmrepo.sqlite.inputs" / "api").is_file()
    meta = read_metadata(done.path)
    assert meta["params"]["profile_phenotypes"] == "M"
    assert meta["inputs"][0]["kind"] == "crawl"


def test_a_rebuild_from_the_same_answers_has_the_same_content_id(tmp_path):
    first = setup(GmrepoLocalData(policy=FAST_POLICY, post=post), path=tmp_path / "a", auto=True)
    again = setup(GmrepoLocalData(policy=FAST_POLICY, post=post), path=tmp_path / "b", auto=True)
    assert first.content_id == again.content_id
