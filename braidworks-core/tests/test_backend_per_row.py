"""Which backend answered each row, and why a fallback happened (#447)."""

from __future__ import annotations

from braidworks.core.braid import FallbackCondition
from braidworks.core.exceptions import BackendUnavailable
from braidworks.core.executor import LocalExecutor
from braidworks.core.registry import BraidRegistry
from braidworks.core.strand import Strand
from helpers import (
    ScriptedWeaver,
    error_result,
    name_strand_sets,
    no_match_result,
    ok_result,
    resolve_name_capability,
    single_step_braid,
)

ID = "ncbi.taxon.id"
ALL = frozenset(
    {
        FallbackCondition.NO_MATCH,
        FallbackCondition.ERROR,
        FallbackCondition.BACKEND_UNAVAILABLE,
    }
)


def _run(resolver, *names):
    reg = BraidRegistry()
    reg.register(
        ScriptedWeaver(resolver, capability=resolve_name_capability(backends=("local", "api")))
    )
    braid = single_step_braid({ID}, primary="local", fallback_backends=("api",), fallback_on=ALL)
    import asyncio

    result = asyncio.run(LocalExecutor(reg).execute(braid, name_strand_sets(*names)))
    return {ss.get("organism.name").value: ss.completion[-1] for ss in result.resolved}


def test_a_local_answer_has_no_fallback_note():
    steps = _run(lambda ss, backend, req: ok_result(req, Strand(ID, 1), backend=backend), "a")
    assert (steps["a"].backend, steps["a"].fallback) == ("local", "")


def test_a_no_match_locally_is_noted_on_the_api_answer():
    def resolver(ss, backend, req):
        if backend == "local" and ss.get("organism.name").value == "nm":
            return no_match_result(req, backend="local")
        return ok_result(req, Strand(ID, 1), backend=backend)

    steps = _run(resolver, "ok", "nm")
    assert steps["ok"].fallback == ""
    assert (steps["nm"].backend, steps["nm"].fallback) == ("api", "local: no match")


def test_an_unavailable_or_failing_local_backend_is_noted():
    def unavailable(ss, backend, req):
        if backend == "local":
            raise BackendUnavailable("local not configured")
        return ok_result(req, Strand(ID, 1), backend=backend)

    def failing(ss, backend, req):
        if backend == "local":
            return error_result(req, "boom", backend="local")
        return ok_result(req, Strand(ID, 1), backend=backend)

    assert _run(unavailable, "a")["a"].fallback == "local: unavailable"
    assert _run(failing, "a")["a"].fallback == "local: error"


def test_the_note_survives_json():
    from braidworks.core.strand import StepOutcome

    step = StepOutcome("c", "api", "ok", fallback="local: no match", weaver_id="w")
    assert StepOutcome.from_json(step.to_json()) == step
    assert "fallback" not in StepOutcome("c", "local", "ok").to_json()


def _mixed_registry():
    from dataclasses import replace

    from tests.test_api import DOWN_CAP, UP_CAP, ClosingWeaver, _down, _up

    def up(ss, backend, requested):
        # "P2" is not in the local copy: the api answers it
        if backend == "local" and ss.get("protein.query").value == "P2":
            return no_match_result(requested, backend="local")
        return replace(_up(ss, backend, requested), backend_used=backend)

    reg = BraidRegistry()
    reg.register(
        ClosingWeaver(
            up, capability=replace(UP_CAP, backends=("local", "api")), weaver_id="uniprot"
        )
    )
    reg.register(ClosingWeaver(_down, capability=DOWN_CAP, weaver_id="pdbe"))
    return reg


def test_rows_say_which_backend_answered_and_why():
    import braidworks as bw

    with bw.Session(registry=_mixed_registry()) as s:
        result = s.get(["P1", "P2"], have="protein.query", want=["protein.name"])
    by_input = {row["input"]: row for row in result.rows}
    assert by_input["P1"]["sources"] == "uniprot: local"
    assert by_input["P2"]["sources"] == "uniprot: api (local: no match)"
    assert result.backends == {"uniprot": {"local": 1, "api": 1}}
    assert "sources" in result.to_csv().splitlines()[0]


def test_report_crate_and_cli_say_the_run_was_mixed(capsys, monkeypatch, tmp_path):
    import io
    import json
    import zipfile

    import braidworks as bw
    from braidworks.core import cli

    with bw.Session(registry=_mixed_registry()) as s:
        result = s.get(["P1", "P2"], have="protein.query", want=["protein.name"])
    html = result.to_report()
    assert "uniprot answered 1 input from api, 1 input from local, so this run mixes" in html
    crate = zipfile.ZipFile(io.BytesIO(result.to_crate()))
    graph = json.loads(crate.read("ro-crate-metadata.json"))["@graph"]
    described = " ".join(e.get("description", "") for e in graph if e.get("name") == "uniprot")
    assert "Fell back here because: local: no match (1)" in described

    monkeypatch.setattr(
        cli, "build_registry_from_entry_points", lambda only=None: _mixed_registry()
    )
    assert cli.main(["get", "P1", "P2", "--have", "protein.query", "--want", "protein.name"]) == 0
    assert "answered by uniprot: 1 api, 1 local" in capsys.readouterr().err


def test_a_cached_answer_does_not_carry_an_old_runs_reason():
    import asyncio

    from braidworks.core.cache import InMemoryStrandCache

    def resolver(ss, backend, req):
        if backend == "local":
            return no_match_result(req, backend="local")
        return ok_result(req, Strand(ID, 1), backend=backend)

    reg = BraidRegistry()
    reg.register(
        ScriptedWeaver(resolver, capability=resolve_name_capability(backends=("local", "api")))
    )
    cache = InMemoryStrandCache()
    first = single_step_braid({ID}, primary="local", fallback_backends=("api",), fallback_on=ALL)
    api_only = single_step_braid({ID}, primary="api")
    asyncio.run(LocalExecutor(reg, cache=cache).execute(first, name_strand_sets("a")))
    again = asyncio.run(LocalExecutor(reg, cache=cache).execute(api_only, name_strand_sets("a")))
    step = again.resolved[0].completion[-1]
    assert (step.backend, step.fallback) == ("api", "")  # local was never asked this time


def test_answered_counts_only_values_not_empty_lookups():
    import braidworks as bw

    with bw.Session(registry=_mixed_registry()) as s:
        result = s.get(["P1", "MISS"], have="protein.query", want=["protein.name"])
    assert result.backends == {"uniprot": {"local": 1}}  # MISS found nothing anywhere
