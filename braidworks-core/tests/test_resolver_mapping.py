"""What a resolver source can say, and one mapper for weavers that mix kinds (#552).

Found by moving NCBI onto the shared path: a resolver record could not carry warnings,
a flagged answer showed the reviewer nothing to accept, and a weaver mixing resolver
and lookup capabilities had to write its own mapper switch (Wikidata did).
"""

from __future__ import annotations

from braidworks.core import (
    Candidate,
    Capability,
    LookupRecord,
    MatchStatus,
    OutputGroup,
    ResolverRecord,
    WeaveStatus,
    map_record,
)

ALL = frozenset({"thing.id", "thing.name.canonical"})
CAP = Capability(
    id="resolve_thing",
    consumes=frozenset({"thing.name"}),
    produces=ALL,
    output_groups=(OutputGroup(id="core", outputs=ALL),),
    backends=("api",),
)


def _map(record):
    return map_record(
        record,
        capability=CAP,
        requested_outputs=ALL,
        backend="api",
        weaver_version="1.0.0",
        weaver_id="toy",
    )


def test_resolver_warnings_reach_the_result():
    result = _map(
        ResolverRecord(
            query={"thing.name": "x"},
            status=MatchStatus.RESOLVED,
            values={"thing.id": 1},
            warnings=("lineage is partial",),
        )
    )
    assert result.status is WeaveStatus.OK
    assert "lineage is partial" in result.warnings


def test_a_flagged_fuzzy_answer_shows_the_reviewer_what_accepting_means():
    result = _map(
        ResolverRecord(
            query={"thing.name": "Astragalus rubefllus"},
            status=MatchStatus.FUZZY_UNIQUE,
            values={"thing.id": 7, "thing.name.canonical": "Astragalus rubellus"},
            score=91,
        )
    )
    assert result.requires_review
    (offered,) = result.candidates
    assert {s.type_id: s.value for s in offered.strands} == {
        "thing.id": 7,
        "thing.name.canonical": "Astragalus rubellus",
    }


def test_a_flagged_answer_with_its_own_candidates_shows_those():
    result = _map(
        ResolverRecord(
            query={"thing.name": "x"},
            status=MatchStatus.RESOLVED,
            values={"thing.id": 1},
            requires_review=True,
            candidates=[Candidate(values={"thing.id": 1}), Candidate(values={"thing.id": 2})],
        )
    )
    assert [c.strands[0].value for c in result.candidates] == [1, 2]


def test_a_confident_answer_has_no_candidates():
    result = _map(
        ResolverRecord(
            query={"thing.name": "x"}, status=MatchStatus.RESOLVED, values={"thing.id": 1}
        )
    )
    assert result.candidates == () and not result.requires_review


def test_map_record_maps_lookup_records_as_lookups():
    result = _map(LookupRecord(query={"thing.name": "x"}, found=True, values={"thing.id": 3}))
    assert result.status is WeaveStatus.OK and result.strands[0].value == 3


def test_the_dispatch_weaver_maps_by_record_kind_by_default():
    from braidworks.core import BackendDispatchWeaver

    assert BackendDispatchWeaver.MAPPER is map_record or (
        getattr(BackendDispatchWeaver.MAPPER, "__func__", None) is map_record
    )
