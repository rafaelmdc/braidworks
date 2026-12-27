"""describe_taxon's xrefs (#477): a taxon's ids in other databases, from the claims
wbgetentities already returns, keyed by Bioregistry prefix (P685 ncbitaxon, P846 gbif,
P3151 inaturalist.taxon, P830 eolife, P815 itis)."""

from wikidata_weaver.entities import entity_records


def _claim(prop, value, rank="normal"):
    return {"mainsnak": {"snaktype": "value", "property": prop,
                         "datavalue": {"value": value, "type": "string"}}, "rank": rank}  # fmt: skip


ENTITY = {
    "id": "Q3738296",
    "labels": {"en": {"language": "en", "value": "Faecalibacterium prausnitzii"}},
    "descriptions": {},
    "sitelinks": {},
    "claims": {
        "P225": [_claim("P225", "Faecalibacterium prausnitzii")],
        "P685": [_claim("P685", "853")],
        "P846": [_claim("P846", "5420078"), _claim("P846", "999", rank="deprecated")],
        "P3151": [_claim("P3151", "457862")],
        "P830": [_claim("P830", "974447")],
        "P627": [_claim("P627", "12345")],  # IUCN: no Bioregistry prefix, left out
        "P815": [{"mainsnak": {"snaktype": "novalue", "property": "P815"}, "rank": "normal"}],
    },
}


def test_ids_in_other_databases_by_bioregistry_prefix():
    record = entity_records({"entities": {"Q3738296": ENTITY}}, ["Q3738296"], "en")["Q3738296"]
    assert record.values["wikidata.taxon.xrefs"] == {
        "eolife": ["974447"],
        "gbif": ["5420078"],
        "inaturalist.taxon": ["457862"],
        "ncbitaxon": ["853"],
    }
