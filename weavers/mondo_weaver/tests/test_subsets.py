"""describe_disease's subsets (#476): whether a disease is rare, and every MONDO subset it
belongs to (rare, nord_rare, clingen, obsoletion_candidate, …), from the subset tags in
the OBO release already read. Tag forms as in mondo.obo v2026-12-01."""

from braidworks.core.localdata import stamp
from mondo_weaver.backends.local import MondoLocalBackend
from mondo_weaver.local_data import MONDO
from mondo_weaver.setup import _parse_obo, db_is_valid, write_db

OBO = """data-version: test-subset-release
[Term]
id: MONDO:0007915
name: systemic lupus erythematosus
xref: MESH:D008180 {source="MONDO:equivalentTo"}
subset: clingen {source="MONDO:CLINGEN"}
[Term]
id: MONDO:0009061
name: cystic fibrosis
xref: MESH:D003550 {source="MONDO:equivalentTo"}
subset: rare
subset: nord_rare {source="MONDO:NORD"}
subset: otar {source="MONDO:OTAR"}
"""


async def _describe(tmp_path, ids):
    version, terms = _parse_obo(iter(OBO.splitlines()))
    path = tmp_path / "subsets.sqlite"
    write_db(path, data_version=version, terms=terms)
    stamp(path, MONDO, release="test")
    assert db_is_valid(path)
    return await MondoLocalBackend(path).fetch(
        "describe_disease",
        [{"disease.mondo.id": i} for i in ids],
        requested_outputs=frozenset(),
        groups_to_compute=frozenset({"subsets"}),
    )


async def test_a_rare_disease_says_so_with_its_subsets(tmp_path):
    lupus, cf = await _describe(tmp_path, ["MONDO:0007915", "MONDO:0009061"])
    assert cf.values["disease.mondo.rare"] is True
    assert cf.values["disease.ontology.subsets"] == ["nord_rare", "otar", "rare"]
    assert lupus.values["disease.mondo.rare"] is False
    assert lupus.values["disease.ontology.subsets"] == ["clingen"]
