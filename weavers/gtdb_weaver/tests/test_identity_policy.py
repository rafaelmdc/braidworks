"""Source identities and contradictory classifications remain visible."""

import httpx
import pytest
from braidworks.core import MatchStatus, ResolverRecord, Strand, StrandSet, WeaveStatus
from gtdb_weaver import taxonomy
from gtdb_weaver.backends.api import GtdbApiBackend, _best_row
from gtdb_weaver.backends.local import GtdbLocalBackend
from gtdb_weaver.weaver import GtdbWeaver


async def _local(path, taxid, capability="describe_gtdb_taxonomy"):
    return (
        await GtdbLocalBackend(db_path=path).fetch(
            capability,
            [{"ncbi.taxon.id": taxid}],
            requested_outputs=frozenset(),
            groups_to_compute=frozenset(),
        )
    )[0]


async def test_crosswalk_preserves_conflicts_and_never_selects_one_taxonomy(tmp_path):
    # An even split has no answer: both species go to review, in a stable order.
    rows = [
        (1, "d__Bacteria;s__Species alpha", True, "GCF_B"),
        (1, "d__Bacteria;s__Species beta", True, "GCF_A"),
    ]
    seen = []
    for index, permuted in enumerate((rows, list(reversed(rows)), rows + rows)):
        path = tmp_path / f"{index}.sqlite"
        taxonomy.build_crosswalk_db(permuted, path, release="R1")
        with taxonomy.open_ro(path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM classification").fetchone()[0] == 2
        record = await _local(path, 1)
        assert isinstance(record, ResolverRecord)
        assert record.status is MatchStatus.AMBIGUOUS and record.requires_review
        seen.append([(c.values["gtdb.taxon.id"], c.score) for c in record.candidates])
    assert seen[0] == seen[1] == seen[2]
    assert seen[0] == [("s__Species alpha", 0.5), ("s__Species beta", 0.5)]


def _genomes(taxid, taxonomy_str, n, start=0):
    return [(taxid, taxonomy_str, False, f"GCA_{taxid}_{start + i}") for i in range(n)]


async def test_a_few_stray_genomes_do_not_hide_the_species(tmp_path):
    # 95 of 100 genomes in one species: that species, with the strays named.
    rows = _genomes(7, "d__Bacteria;s__Species alpha", 95) + _genomes(
        7, "d__Bacteria;s__Stray one", 5, 100
    )
    path = tmp_path / "strays.sqlite"
    taxonomy.build_crosswalk_db(rows, path, release="R1")
    record = await _local(path, 7)
    assert record.found and record.values["gtdb.taxon.id"] == "s__Species alpha"
    assert record.warnings == (
        "5 of 100 genomes with this id are classified elsewhere in GTDB: s__Stray one (5)",
    )


async def test_a_split_species_goes_to_review_with_every_species(tmp_path):
    # 94 / 6 is below the 95% share: a person chooses, seeing each species' share.
    rows = _genomes(8, "d__Bacteria;s__Species alpha", 94) + _genomes(
        8, "d__Bacteria;s__Species beta", 6, 100
    )
    path = tmp_path / "split.sqlite"
    taxonomy.build_crosswalk_db(rows, path, release="R1")
    record = await _local(path, 8)
    assert isinstance(record, ResolverRecord) and record.status is MatchStatus.AMBIGUOUS
    assert [(c.values["gtdb.taxon.id"], c.score) for c in record.candidates] == [
        ("s__Species alpha", 0.94),
        ("s__Species beta", 0.06),
    ]


async def test_the_weaver_reports_a_split_as_review(tmp_path):
    rows = _genomes(8, "d__Bacteria;s__Species alpha", 60) + _genomes(
        8, "d__Bacteria;s__Species beta", 40, 100
    )
    path = tmp_path / "weaver.sqlite"
    taxonomy.build_crosswalk_db(rows, path, release="R1")
    weaver = GtdbWeaver({"local": GtdbLocalBackend(db_path=path)})
    result = (
        await weaver.execute_batch(
            "describe_gtdb_taxonomy",
            [StrandSet.from_strands("q", [Strand("ncbi.taxon.id", "8")])],
            requested_outputs=frozenset({"gtdb.taxon.id"}),
            backend="local",
        )
    )[0]
    assert result.status is WeaveStatus.AMBIGUOUS and result.requires_review
    assert [
        {s.type_id: s.value for s in c.strands}["gtdb.taxon.id"] for c in result.candidates
    ] == ["s__Species alpha", "s__Species beta"]


def test_api_unrelated_hits_are_not_matches_and_representative_ties_are_stable():
    rows = [
        {
            "gtdbTaxonomy": "d__Bacteria;s__Species alpha",
            "isGtdbSpeciesRep": True,
            "accession": accession,
        }
        for accession in ("GCF_B", "GCF_A")
    ]
    assert _best_row(rows, "Unrelated species") is None
    assert _best_row(rows, "Species alpha")["accession"] == "GCF_A"
    assert _best_row(list(reversed(rows)), "Species alpha")["accession"] == "GCF_A"
    conflict = {**rows[0], "gtdbTaxonomy": "d__Archaea;s__Species alpha"}
    with pytest.raises(taxonomy.AmbiguousClassification):
        _best_row(rows + [conflict], "Species alpha")


async def test_api_conflicting_lineages_are_error_values():
    rows = [{"gtdbTaxonomy": f"d__{domain};s__Species alpha"} for domain in ["Bacteria", "Archaea"]]
    async with httpx.AsyncClient(
        base_url="https://source",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"rows": rows}),
        ),
    ) as client:
        records = await GtdbApiBackend(client=client).fetch(
            "describe_gtdb_taxonomy",
            [{"organism.scientific_name": "Species alpha"}],
            requested_outputs=frozenset(),
            groups_to_compute=frozenset(),
        )
    assert records[0].error and not records[0].found


async def test_api_finds_a_species_past_the_first_search_page():
    # A large genus fills the search page with other species' genomes; the species is
    # then found through its exact taxon and representative genome (#406).
    others = [{"gtdbTaxonomy": "d__Bacteria;s__Alistipes communis", "accession": "GCF_X"}]
    target = {
        "gtdbTaxonomy": "d__Bacteria;g__Alistipes;s__Alistipes finegoldii",
        "accession": "GCF_000265365.1",
        "isGtdbSpeciesRep": True,
    }

    def handler(request):
        if request.url.path == "/taxon/s__Alistipes finegoldii/genomes":
            return httpx.Response(200, json=["GCF_000265365.1"])
        if request.url.params.get("search") == "GCF_000265365.1":
            return httpx.Response(200, json={"rows": [target]})
        return httpx.Response(200, json={"rows": others})

    async with httpx.AsyncClient(
        base_url="https://source", transport=httpx.MockTransport(handler)
    ) as client:
        records = await GtdbApiBackend(client=client).fetch(
            "describe_gtdb_taxonomy",
            [{"organism.scientific_name": "Alistipes finegoldii"}],
            requested_outputs=frozenset(),
            groups_to_compute=frozenset(),
        )
    assert records[0].found
    assert records[0].values["gtdb.taxon.id"] == "s__Alistipes finegoldii"
