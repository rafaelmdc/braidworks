"""The executor records how long each step took, so a report can show it (#445)."""

from __future__ import annotations

import braidworks as bw
from braidworks.core.executor import ExecutionResult
from tests.test_api import _registry

WANT = ["protein.name", "structure.pdb.ids"]


def test_each_step_has_a_time_that_survives_json():
    with bw.Session(registry=_registry()) as s:
        result = s.get(["P1", "P2"], have="protein.query", want=WANT)
    seconds = result.raw.step_seconds
    assert set(seconds) == {"uniprot.resolve_protein", "pdbe.list_structures"}
    assert all(value >= 0 for value in seconds.values())
    again = ExecutionResult.from_json(result.raw.to_json())
    assert again.step_seconds == seconds
