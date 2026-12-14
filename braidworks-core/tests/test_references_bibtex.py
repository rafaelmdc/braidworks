from braidworks.core import Provenance
from braidworks.core.references import Reference, references_bibtex


def test_entry_from_provenance_is_used_verbatim():
    ref = Reference(
        "reactome",
        "https://reactome.org",
        "CC-BY-4.0",
        "https://doi.org/10.1093/nar/gkab1028",
        "Reactome",
        "attribution_required",
        bibtex="@article{reactome,\n  title = {The reactome pathway knowledgebase 2022},\n}",
    )
    text = references_bibtex([ref], braidworks_version="0.40.0", accessed="2026-12-11")
    assert "@article{reactome," in text
    assert text.index("@article{reactome") < text.index("@misc{braidworks")


def test_fallback_misc_escapes_and_keeps_doi():
    ref = Reference(
        "wikidata",
        "https://www.wikidata.org/",
        "CC0-1.0",
        "Wikidata, the free knowledge base. https://www.wikidata.org/",
        "Wikimedia & friends_100%",
        "cite_requested",
    )
    text = references_bibtex([ref], braidworks_version="0.40.0", accessed="2026-12-11")
    assert "@misc{wikidata," in text
    assert r"Wikimedia \& friends\_100\%" in text
    assert "Accessed 2026-12-11}" in text


def test_fallback_keeps_a_citation_that_is_not_a_doi_link():
    ref = Reference("w", "", "CC0-1.0", "Smith J. Some paper. 2020.", "W", "cite_requested")
    text = references_bibtex([ref], braidworks_version="1", accessed="d")
    assert "note = {Smith J. Some paper. 2020. Accessed d}" in text
    assert "doi =" not in text


def test_braidworks_entry_is_misc():
    text = references_bibtex([], braidworks_version="0.40.0", accessed="d")
    assert text.startswith("@misc{braidworks,")
    assert "@software" not in text


def test_fallback_misc_puts_a_doi_in_the_doi_field():
    ref = Reference("x", "", "CC-BY-4.0", "https://doi.org/10.1/abc", "X", "attribution_required")
    assert "doi = {10.1/abc}" in references_bibtex([ref], braidworks_version="1", accessed="d")


def test_bibtex_round_trips_through_json():
    p = Provenance(citation="c", bibtex="@misc{x,}")
    assert Provenance.from_json(p.to_json()) == p
    assert "bibtex" not in Provenance(citation="c").to_json()


def test_reference_bibtex_round_trips_and_ends_with_newline():
    ref = Reference("a", "", "", "", "", "", bibtex="@misc{a,}")
    assert Reference.from_json(ref.to_json()) == ref
    assert "bibtex" not in Reference("a", "", "", "", "", "").to_json()
    text = references_bibtex([ref], braidworks_version="1", accessed="d")
    assert text.endswith("}\n")
    assert "@misc{a,}\n\n@misc{braidworks," in text
