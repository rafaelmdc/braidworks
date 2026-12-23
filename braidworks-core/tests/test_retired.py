"""A source or one of its backends can be retired: routes avoid it, doctor says why (#461)."""

from __future__ import annotations

import pytest
from braidworks.core import (
    BackendDispatchWeaver,
    Braider,
    BraidRegistry,
    Capability,
    LookupRecord,
    NoPathError,
    NoPlanError,
    OutputGroup,
    Retirement,
    WeaverManifest,
)
from braidworks.core.diagnose import backend_readiness

OUT = frozenset({"thing.name"})
CAP = Capability(
    id="describe_thing",
    consumes=frozenset({"thing.id"}),
    produces=OUT,
    output_groups=(OutputGroup(id="core", outputs=OUT),),
    backends=("api", "local"),
)
GONE_API = Retirement(
    since="2027-01-31", reason="the provider shut its API down", backends=("api",)
)
GONE_ALL = Retirement(since="2027-01-31", reason="the provider closed", replacement="other")


class _Backend:
    def __init__(self, name):
        self.name = name

    def is_configured(self):
        return True

    def fingerprint(self):
        return f"{self.name}-v1"

    async def fetch(self, capability_id, queries, **_):
        return [LookupRecord(q, True, {"thing.name": self.name}) for q in queries]


def _registry(*retired):
    manifest = WeaverManifest(
        weaver_id="toy", version="1", capabilities=(CAP,), retired=tuple(retired)
    )

    class Toy(BackendDispatchWeaver):
        MANIFEST = manifest

    registry = BraidRegistry()
    registry.register(Toy({"api": _Backend("api"), "local": _Backend("local")}))
    return registry


def _route(registry):
    braid = Braider(registry).plan(available_types=frozenset({"thing.id"}), target_types=OUT)
    return [(s.weaver_id, s.primary_backend) for s in braid.steps]


def test_a_retired_backend_is_left_out_of_routes_and_the_other_still_works():
    assert _route(_registry()) in ([("toy", "api")], [("toy", "local")])
    assert _route(_registry(GONE_API)) == [("toy", "local")]


def test_a_retired_source_has_no_route_but_stays_declared():
    registry = _registry(GONE_ALL)
    with pytest.raises((NoPathError, NoPlanError)):
        _route(registry)
    assert registry.get_declared_manifest("toy").capability("describe_thing") is not None
    assert registry.get_manifest("toy").retired == (GONE_ALL,)


def test_doctor_does_not_ask_to_set_up_what_is_retired():
    assert backend_readiness(_registry(GONE_API), "toy") == (["local"], [])


def test_retirements_round_trip_as_plain_data():
    manifest = WeaverManifest(
        weaver_id="toy", version="1", capabilities=(CAP,), retired=(GONE_API,)
    )
    assert WeaverManifest.from_json(manifest.to_json()) == manifest
    assert "retired" not in WeaverManifest(weaver_id="t", version="1").to_json()
    assert GONE_API.covers("api") and not GONE_API.covers("local") and GONE_ALL.covers("local")


def _doctor(monkeypatch, capsys, registry):
    from braidworks.core import cli
    from braidworks.core.discovery import DiscoveryReport

    monkeypatch.setattr(cli, "discover_registry", lambda **_: DiscoveryReport(registry, ()))
    code = cli.main(["doctor", "--offline"])
    return code, capsys.readouterr().out


def test_doctor_says_when_and_why_a_backend_retired(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    code, out = _doctor(monkeypatch, capsys, _registry(GONE_API))
    assert code == 0
    assert "ready (local)" in out
    assert "api retired since 2027-01-31: the provider shut its API down" in out


def test_doctor_names_the_replacement_of_a_retired_source(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    _, out = _doctor(monkeypatch, capsys, _registry(GONE_ALL))
    assert "† toy" in out
    assert "retired since 2027-01-31: the provider closed; use other instead" in out


def test_a_capability_for_every_backend_survives_a_partial_retirement():
    from dataclasses import replace

    every = replace(CAP, backends=())
    manifest = WeaverManifest(weaver_id="t", version="1", capabilities=(every,), retired=(GONE_API,))
    assert manifest.without_retired().capabilities == (every,)
    whole = WeaverManifest(weaver_id="t", version="1", capabilities=(every,), retired=(GONE_ALL,))
    assert whole.without_retired().capabilities == ()
