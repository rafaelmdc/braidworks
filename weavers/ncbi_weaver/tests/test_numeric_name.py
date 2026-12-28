"""#530 review: a number given as an organism name (a stray strain number in a name
column) must not silently resolve to the taxon with that id; it goes to review."""

from braidworks.core import MatchStatus
from ncbi_weaver import vocab
from ncbi_weaver.intermediate import TaxonMatch, TaxonMatchStatus
from ncbi_weaver.records import answer


class _ApiLike:
    """Resolves any name the way NCBI's API does a number: as the taxon with that id."""

    async def resolve(self, capability_id, values, need_lineage=False):
        return [
            TaxonMatch(
                query=v,
                status=TaxonMatchStatus.RESOLVED,
                taxid=42 if v == "42" else 853,
                scientific_name="Cystobacter" if v == "42" else v,
                rank="genus",
                match_type="exact",
            )
            for v in values
        ]


async def _answer(*names):
    queries = [{vocab.ORGANISM_NAME: n} for n in names]
    return await answer(_ApiLike(), vocab.RESOLVE_NAME, queries, groups=frozenset(), params=None)


async def test_a_number_as_a_name_goes_to_review_with_a_note():
    (record,) = await _answer("42")
    assert record.status is not MatchStatus.RESOLVED and record.requires_review
    assert any("is a number" in w for w in record.warnings)
    assert record.candidates and record.candidates[0].values[vocab.TAXON_ID] == 42


async def test_a_real_name_still_resolves():
    (record,) = await _answer("Faecalibacterium prausnitzii")
    assert record.status is MatchStatus.RESOLVED and not record.requires_review
