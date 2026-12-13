"""Which sources a run used, their versions, and when it ran (#439)."""

from __future__ import annotations

from braidworks.core import Provenance, WeaverManifest
from braidworks.core.braid import Braid, CapabilityInvocation
from braidworks.core.executor import ExecutionResult, LocalExecutor
from braidworks.core.references import UsedSource, used_sources
from braidworks.core.registry import BraidRegistry
from braidworks.core.strand import StepOutcome, Strand, StrandSet
from helpers import (
    ScriptedWeaver,
    error_result,
    name_strand_sets,
    ok_result,
    simple_capability,
)

NAME, TAXID, TRAIT = "organism.name", "ncbi.taxon.id", "microbe.trait.x"


def _with_provenance(weaver: ScriptedWeaver, wid: str) -> ScriptedWeaver:
    m = weaver.MANIFEST
    weaver._manifest = WeaverManifest(
        weaver_id=wid,
        version=m.version,
        capabilities=m.capabilities,
        provenance=Provenance(source_url=f"https://{wid}", license="CC0-1.0", attribution=wid),
    )
    return weaver


def _step(wid: str, cap: str, src: str, dst: str) -> CapabilityInvocation:
    return CapabilityInvocation(
        weaver_id=wid,
        capability_id=cap,
        input_types=frozenset({src}),
        output_types=frozenset({dst}),
        primary_backend="local",
    )


def _two_step(second_errors: bool):
    """Weaver a: name -> taxid (answers). Weaver b: taxid -> trait (answers or errors)."""
    a = _with_provenance(
        ScriptedWeaver(
            lambda ss, b, r: ok_result(r, Strand(TAXID, 562)),
            capability=simple_capability("a.resolve", {NAME}, {TAXID}),
            weaver_id="a",
            dataset="a-release-7",
        ),
        "a",
    )
    b = _with_provenance(
        ScriptedWeaver(
            (lambda ss, bk, r: error_result(r, "HTTP 500"))
            if second_errors
            else (lambda ss, bk, r: ok_result(r, Strand(TRAIT, "x"))),
            capability=simple_capability("b.describe", {TAXID}, {TRAIT}),
            weaver_id="b",
            dataset="b-2026-12-01",
        ),
        "b",
    )
    reg = BraidRegistry()
    reg.register(a)
    reg.register(b)
    braid = Braid(
        steps=(_step("a", "a.resolve", NAME, TAXID), _step("b", "b.describe", TAXID, TRAIT)),
        from_types=frozenset({NAME}),
        to_types=frozenset({TRAIT}),
    )
    return reg, braid


def _outcomes(result: ExecutionResult) -> list[StepOutcome]:
    sets = list(result.resolved) + [ss for ss, _ in result.unresolved]
    sets += [e.strand_set for e in result.errors]
    return [o for ss in sets for o in ss.completion]


async def test_completion_records_carry_the_backend_fingerprint():
    reg, braid = _two_step(second_errors=False)
    result = await LocalExecutor(reg).execute(braid, name_strand_sets("E. coli"))
    answered = [o for o in _outcomes(result) if o.backend]
    assert answered
    expected = {"a.resolve": "a-release-7", "b.describe": "b-2026-12-01"}
    assert {o.capability_id: o.fingerprint for o in answered} == expected


async def test_references_list_only_sources_that_answered():
    reg, braid = _two_step(second_errors=True)
    result = await LocalExecutor(reg).execute(braid, name_strand_sets("E. coli"))
    assert [r.weaver_id for r in result.references] == ["a"]


async def test_references_list_every_source_that_answered():
    reg, braid = _two_step(second_errors=False)
    result = await LocalExecutor(reg).execute(braid, name_strand_sets("E. coli"))
    assert [r.weaver_id for r in result.references] == ["a", "b"]


def test_no_match_counts_as_used_and_already_present_does_not():
    braid = Braid(
        steps=(
            _step("a", "a.cap", NAME, TAXID),
            _step("b", "b.cap", TAXID, TRAIT),
            _step("c", "c.cap", TRAIT, "y"),
        ),
        from_types=frozenset({NAME}),
        to_types=frozenset({"y"}),
    )
    ss = StrandSet.from_strands("e", [Strand(NAME, "x")])
    ss.completion = [
        StepOutcome("a.cap", "api", "ok", fingerprint="fa"),
        StepOutcome("b.cap", "local", "no_match", fingerprint="fb"),
        StepOutcome("c.cap", "", "ok"),
    ]
    result = ExecutionResult(resolved=[ss])
    assert used_sources(result, [braid]) == [
        UsedSource("a", "api", "fa"),
        UsedSource("b", "local", "fb"),
    ]


def test_an_errored_source_is_not_used():
    braid = Braid(
        steps=(_step("a", "a.cap", NAME, TAXID),),
        from_types=frozenset({NAME}),
        to_types=frozenset({TAXID}),
    )
    ss = StrandSet.from_strands("e", [Strand(NAME, "x")])
    ss.completion = [StepOutcome("a.cap", "api", "error", fingerprint="fa")]
    assert used_sources(ExecutionResult(resolved=[ss]), [braid]) == []


def test_old_records_and_results_still_load():
    assert StepOutcome.from_json({"capability_id": "c", "status": "ok"}).fingerprint is None
    assert "fingerprint" not in StepOutcome("c", "", "ok").to_json()
    old = ExecutionResult().to_json()
    old.pop("started_at", None)
    old.pop("finished_at", None)
    loaded = ExecutionResult.from_json(old)
    assert loaded.started_at is None and loaded.finished_at is None


async def test_run_records_start_and_finish():
    reg, braid = _two_step(second_errors=False)
    ex = LocalExecutor(reg)
    state = ex.start_state(braid, name_strand_sets("E. coli"))
    first = await ex.continue_state(state)
    started, finished = first.started_at, first.finished_at
    assert started and finished and started <= finished
    assert started.endswith("Z") and finished.endswith("Z")
    again = await ex.continue_state(state)  # a resume of a finished state
    assert again.started_at == started
    assert again.finished_at >= finished
    data = ExecutionResult.from_json(again.to_json())
    assert (data.started_at, data.finished_at) == (again.started_at, again.finished_at)


def test_used_sources_come_from_the_records_not_the_capability_name():
    # Two weavers can share a capability id; each record names its own weaver (#439).
    braid = Braid(
        steps=(_step("a", "describe", NAME, TAXID), _step("b", "describe", TAXID, TRAIT)),
        from_types=frozenset({NAME}),
        to_types=frozenset({TRAIT}),
    )
    ss = StrandSet.from_strands("e", [Strand(NAME, "x")])
    ss.completion = [
        StepOutcome("describe", "api", "ok", fingerprint="fa", weaver_id="a"),
        StepOutcome("describe", "local", "ok", fingerprint="fb", weaver_id="b"),
    ]
    assert used_sources(ExecutionResult(resolved=[ss]), [braid]) == [
        UsedSource("a", "api", "fa"),
        UsedSource("b", "local", "fb"),
    ]
    # a source reached only by a reroute is found without its braid
    assert used_sources(ExecutionResult(resolved=[ss]), []) == [
        UsedSource("a", "api", "fa"),
        UsedSource("b", "local", "fb"),
    ]


async def test_records_name_their_weaver():
    reg, braid = _two_step(second_errors=False)
    result = await LocalExecutor(reg).execute(braid, name_strand_sets("E. coli"))
    answered = [o for o in _outcomes(result) if o.backend]
    assert {(o.capability_id, o.weaver_id) for o in answered} == {
        ("a.resolve", "a"),
        ("b.describe", "b"),
    }
