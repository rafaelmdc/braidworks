"""A local-only run never reaches the network, even when local data is missing (#447)."""

from __future__ import annotations

import socket

import braidworks as bw
import pytest
from braidworks.core import BraidRegistry
from ncbi_weaver.factory import build_ncbi_weaver


class NetworkUsed(AssertionError):
    pass


@pytest.fixture
def no_network(monkeypatch):
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args)
        raise NetworkUsed("a local-only run tried to use the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    return calls


def _registry(tmp_path, monkeypatch) -> BraidRegistry:
    # a user who never set up local data: the default data folder is empty
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    registry = BraidRegistry()
    registry.register(build_ncbi_weaver(enable_api=True))
    return registry


def test_local_only_without_local_data_fails_without_going_online(
    tmp_path, monkeypatch, no_network
):
    from braidworks.core.exceptions import NoPlanError

    with (
        bw.Session(registry=_registry(tmp_path, monkeypatch), backend="local_only") as s,
        pytest.raises(NoPlanError, match="not enabled: local.*braidworks setup ncbi"),
    ):
        s.get(["Escherichia coli"], have="organism.name", want=["ncbi.taxon.id"])
    assert no_network == []


def test_the_network_guard_would_catch_a_live_call(tmp_path, monkeypatch, no_network):
    # local_first falls back to the API when local data is missing: the guard sees it
    with (
        bw.Session(registry=_registry(tmp_path, monkeypatch), backend="local_first") as s,
        pytest.raises(NetworkUsed),
    ):
        s.get(["Escherichia coli"], have="organism.name", want=["ncbi.taxon.id"])
    assert no_network != []


def test_local_only_with_local_data_answers_offline(tmp_path, no_network):
    from ncbi_weaver.fixture import build_fixture_db

    db = build_fixture_db(tmp_path)
    registry = BraidRegistry()
    registry.register(build_ncbi_weaver(db_path=db, enable_api=True))
    with bw.Session(registry=registry, backend="local_only") as s:
        result = s.get(
            ["Faecalibacterium prausnitzii"], have="organism.name", want=["ncbi.taxon.id"]
        )
    assert no_network == []
    assert result.rows[0]["status"] == "resolved"
    assert result.rows[0]["sources"] == "ncbi: local"
