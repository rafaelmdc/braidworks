"""bw.Session(max_in_flight=...) lowers every source's limit for its lookups (#550)."""

import braidworks as bw
import pytest
from braidworks.core import request_policy
from braidworks.core.registry import BraidRegistry
from braidworks.core.strand import Strand
from helpers import ScriptedWeaver, ok_result

ID = "ncbi.taxon.id"


def _registry(seen):
    def resolve(ss, backend, requested):
        seen.append(request_policy._cap.get())
        return ok_result(requested, Strand(ID, "1"))

    registry = BraidRegistry()
    registry.register(ScriptedWeaver(resolve))
    return registry


def test_the_sessions_cap_reaches_the_sources_lookups():
    seen = []
    with bw.Session(registry=_registry(seen), max_in_flight=2) as session:
        session.get(["E. coli"], have="organism.name", want=ID)
    assert seen and set(seen) == {2}


def test_no_cap_by_default_and_a_bad_cap_is_refused():
    seen = []
    with bw.Session(registry=_registry(seen)) as session:
        session.get(["E. coli"], have="organism.name", want=ID)
    assert set(seen) == {None}
    with pytest.raises(ValueError):
        bw.Session(max_in_flight=0)


def test_the_cli_passes_max_in_flight_to_the_session():
    from braidworks.core.cli import _session, build_parser

    args = build_parser().parse_args(
        ["get", "x", "--have", "a", "--want", "b", "--max-in-flight", "3"]
    )
    assert _session(args, BraidRegistry())._max_in_flight == 3
    args = build_parser().parse_args(["get", "x", "--have", "a", "--want", "b"])
    assert _session(args, BraidRegistry())._max_in_flight is None
