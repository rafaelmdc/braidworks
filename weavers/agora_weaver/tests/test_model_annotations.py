"""Reaction annotations come from the models themselves, so one archive is enough (#572)."""

from __future__ import annotations

import io
import zipfile

from agora_weaver import dataset

# HEX1's annotation and a subsystem group, as in the AGORA2 archive's E. coli K-12 model.
_MODEL = """<?xml version="1.0" encoding="UTF-8"?>
<sbml xmlns="http://www.sbml.org/sbml/level3/version1/core" level="3" version="1"
  xmlns:groups="http://www.sbml.org/sbml/level3/version1/groups/version1">
 <model id="m">
  <listOfSpecies><species id="M_a" name="regorafenib-N-{odd}-glucuronide"/></listOfSpecies>
  <listOfReactions>
   <reaction id="R_HEX1"><annotation>
    <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
      xmlns:bqbiol="http://biomodels.net/biology-qualifiers/">
     <rdf:Description rdf:about="#R_HEX1"><bqbiol:is><rdf:Bag>
      <rdf:li rdf:resource="http://identifiers.org/ec-code/2.7.1.1, 2.7.1.2"/>
      <rdf:li rdf:resource="http://identifiers.org/kegg.reaction/R00299"/>
      <rdf:li rdf:resource="http://identifiers.org/rhea/17828"/>
      <rdf:li rdf:resource="http://identifiers.org/seed.reactions/rxn00216"/>
     </rdf:Bag></bqbiol:is></rdf:Description></rdf:RDF></annotation></reaction>
   <reaction id="R_EX_glc__40__e__41__"/>
  </listOfReactions>
  <groups:listOfGroups>
   <groups:group groups:id="g1" groups:name="Glycolysis/gluconeogenesis"><groups:listOfMembers>
     <groups:member groups:idRef="R_HEX1"/></groups:listOfMembers></groups:group>
   <groups:group groups:id="g2"><groups:listOfMembers>
     <groups:member groups:idRef="R_EX_glc__40__e__41__"/></groups:listOfMembers></groups:group>
  </groups:listOfGroups>
 </model>
</sbml>"""
_GOOD = _MODEL.replace("{odd}", "β").encode()
_BAD_BYTE = _MODEL.encode().replace(b"{odd}", b"\xdf")  # as the archive has it: not UTF-8


def test_a_model_gives_its_reactions_and_their_annotations():
    reactions = dataset.read_model(io.BytesIO(_GOOD))
    assert list(reactions) == ["HEX1", "EX_glc(e)"]
    assert reactions["HEX1"] == (
        "Glycolysis/gluconeogenesis",
        "2.7.1.1, 2.7.1.2",
        "R00299",
        "17828",
    )
    assert reactions["EX_glc(e)"] == (None, None, None, None)  # an unnamed group says nothing


def test_one_badly_encoded_name_does_not_lose_the_model():
    assert list(dataset.read_model(io.BytesIO(_BAD_BYTE))) == ["HEX1", "EX_glc(e)"]
    assert list(dataset.iter_sbml_reactions(io.BytesIO(_BAD_BYTE))) == ["HEX1", "EX_glc(e)"]


def test_the_database_is_built_from_the_archive_alone(tmp_path):
    archive = tmp_path / "models.zip"
    # Most models agree; one carries another KEGG id, and one has no annotation at all.
    odd = _GOOD.replace(b"R00299", b"R99999")
    bare = b'<sbml><model id="b"><reaction id="R_HEX1"/></model></sbml>'
    with zipfile.ZipFile(archive, "w") as zf:
        for name, body in (("odd", odd), ("a", _GOOD), ("b", _BAD_BYTE), ("bare", bare)):
            zf.writestr(f"{name}.xml", body)
    db = tmp_path / "agora.sqlite"
    assert dataset.build_reaction_db(archive, None, db, content_hash="x") == 7
    with dataset.open_ro(db) as con:
        info = {row[0]: row[1:] for row in con.execute("SELECT * FROM rxn_info")}
        status = dict(con.execute("SELECT reconstruction, status FROM model_coverage"))
        meta = dict(con.execute("SELECT key, value FROM meta"))
    assert info["HEX1"] == ("Glycolysis/gluconeogenesis", "2.7.1.1, 2.7.1.2", "R00299", "17828")
    assert set(status.values()) == {"processed"}
    assert meta["annotation_source"] == "the SBML models"


def test_setup_needs_only_the_archive(tmp_path):
    from agora_weaver.local_data import local_data
    from braidworks.core.localdata import setup

    # AGORA also has a small metabolism dataset (#479); the reactions one needs only the archive.
    dataset_ = next(d for d in local_data().datasets() if d.name == "reactions")
    assert [i.name for i in dataset_.inputs] == ["sbml"]
    archive = tmp_path / "models.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.xml", _GOOD)
    done = setup(
        local_data(),
        name="reactions",
        path=tmp_path / "data",
        files={"sbml": archive},
        accept_licence=True,
        auto=True,
        builder_version="test",
    )
    assert done.state == "ready"
    with dataset.open_ro(done.path) as con:
        assert con.execute("SELECT kegg FROM rxn_info WHERE abbreviation = 'HEX1'").fetchone() == (
            "R00299",
        )
