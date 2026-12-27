"""P1.18 review: list_taxa must not present a list as complete when the crawl lost taxa."""

from braidworks import Listing
from gmrepo_weaver.backends.local import GmrepoLocalBackend
from gmrepo_weaver.fixture import _ASSOCIATIONS, _OVERVIEW, _PHENOTYPES, _SAMPLE_PROFILES
from gmrepo_weaver.setup import write_db


async def test_list_taxa_is_partial_when_a_taxon_acquisition_failed(tmp_path):
    path = tmp_path / "partial.sqlite"
    write_db(
        path, overview=_OVERVIEW, associations=_ASSOCIATIONS, phenotypes=_PHENOTYPES,
        sample_profiles=_SAMPLE_PROFILES,
        acquisition={"profiles": {}, "taxa": {"1234": {"status": "failed", "error": "timeout"}}},
    )  # fmt: skip
    (uc,) = await GmrepoLocalBackend(path).fetch(
        "gmrepo.list_taxa", [{"disease.mesh.id": "D003093"}],
        requested_outputs=frozenset(), groups_to_compute=frozenset(),
    )  # fmt: skip
    ids = uc.values["ncbi.taxon.id"]
    assert isinstance(ids, Listing) and ids.complete is False and ids.total is None
    assert list(ids) == [816, 216851]
    assert any("1 taxon" in w for w in uc.warnings)
