"""gmrepo.list_taxa (#474): a phenotype -> the taxa found in its gut metagenomes, with
prevalence and abundance, read back from the crawled associations. GMrepo's own
getAssociatedSpeciesByMeshID / getAssociatedGeneraByMeshID answer an empty body (checked
2026-12-27), so the same associations are read the other way round."""

from gmrepo_weaver.backends.local import GmrepoLocalBackend
from gmrepo_weaver.fixture import _ASSOCIATIONS, _OVERVIEW, _PHENOTYPES, _SAMPLE_PROFILES
from gmrepo_weaver.setup import write_db


def _backend(tmp_path):
    path = tmp_path / "taxa.sqlite"
    write_db(
        path, overview=_OVERVIEW, associations=_ASSOCIATIONS, phenotypes=_PHENOTYPES,
        sample_profiles=_SAMPLE_PROFILES, acquisition={"profiles": {}, "taxa": {}},
    )  # fmt: skip
    return GmrepoLocalBackend(path)


async def _fetch(tmp_path, meshes, params=None, backend=None):
    return await (backend or _backend(tmp_path)).fetch(
        "gmrepo.list_taxa", [{"disease.mesh.id": m} for m in meshes],
        requested_outputs=frozenset(), groups_to_compute=frozenset(), params=params,
    )  # fmt: skip


async def test_a_phenotypes_taxa_most_prevalent_first(tmp_path):
    uc, crohn, missing = await _fetch(tmp_path, ["D003093", "D003424", "D000000"])
    assert list(uc.values["ncbi.taxon.id"]) == [816, 216851]
    first = uc.values["microbe.abundance.taxon_listing"]["records"][0]
    assert first == {
        "ncbi_taxon_id": 816, "name": "Bacteroides", "rank": "genus", "samples": 493,
        "prevalence_percentage": 91.3, "abundance_mean": 8.02, "abundance_median": 7.41,
        "abundance_sd": 5.11,
    }  # fmt: skip
    assert list(crohn.values["ncbi.taxon.id"]) == [216851]
    assert missing.found is False


async def test_rank_parameter_keeps_one_rank(tmp_path):
    backend = _backend(tmp_path)
    (uc,) = await _fetch(tmp_path, ["D003093"], {"rank": "species"}, backend)
    assert uc.found is False
    (uc,) = await _fetch(tmp_path, ["D003093"], {"rank": "genus"}, backend)
    assert list(uc.values["ncbi.taxon.id"]) == [816, 216851]
