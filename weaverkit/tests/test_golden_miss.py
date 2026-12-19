"""A golden marked ``miss = true`` is a negative control: the source must answer no match."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from braidworks.core import WeaveStatus
from weaverkit.conformance import run_golden
from weaverkit.spec import GoldenSpec, SpecError


def test_a_miss_golden_needs_no_expect():
    golden = GoldenSpec.from_dict({"capability": "c", "input": {"a.id": "X0X0X0"}, "miss": True})
    assert golden.miss and golden.expect == {}
    with pytest.raises(SpecError, match="miss"):
        GoldenSpec.from_dict({"capability": "c", "input": {}, "expect": {"x": 1}, "miss": True})
    with pytest.raises(SpecError, match="expect"):
        GoldenSpec.from_dict({"capability": "c", "input": {}})


class _Weaver:
    def __init__(self, status):
        self.status = status

    async def execute(self, capability, strand_set, *, requested_outputs, backend):
        return SimpleNamespace(status=self.status, strands=(), errors=("boom",))


def _spec():
    cap = SimpleNamespace(produces=frozenset({"x"}), totals={})
    return SimpleNamespace(capability=lambda _id: cap)


async def test_a_miss_golden_passes_only_on_no_match():
    golden = GoldenSpec.from_dict({"capability": "c", "input": {"a.id": "X"}, "miss": True})
    assert await run_golden(_Weaver(WeaveStatus.NO_MATCH), _spec(), golden, backend="api") == []
    (problem,) = await run_golden(_Weaver(WeaveStatus.OK), _spec(), golden, backend="api")
    assert "expected no match" in problem
    (problem,) = await run_golden(_Weaver(WeaveStatus.ERROR), _spec(), golden, backend="api")
    assert "expected no match" in problem and "error" in problem
