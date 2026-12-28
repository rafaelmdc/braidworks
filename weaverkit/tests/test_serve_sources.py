"""The browser lists, adds and removes published sources (#488); never on a server
reachable from other machines."""

from __future__ import annotations

import pytest
from braidworks.core import sources as manage
from test_serve_parameters import client_for
from test_serve_parameters import recording_registry as _recording_fixture

recording_registry = _recording_fixture


@pytest.fixture
def fake(monkeypatch):
    versions = {"braidworks-uniprot": "1.0"}
    calls = []

    def run(command):
        calls.append(command)
        name = command[-1]
        if "install" in command:
            versions[name] = "1.0"
        else:
            versions.pop(name, None)
        return 0

    monkeypatch.setattr(manage, "_installed_versions", lambda: dict(versions))
    monkeypatch.setattr(manage, "_run", run)
    monkeypatch.setattr(manage, "reload", lambda: None)
    return calls


def test_the_page_lists_installed_and_available_sources(monkeypatch, recording_registry, fake):
    registry, _ = recording_registry
    listing = client_for(monkeypatch, registry).get("/api/sources").json()
    rows = {r["name"]: r for r in listing["sources"]}
    assert listing["manage_allowed"] is True
    assert rows["uniprot"]["version"] == "1.0" and rows["agora"]["version"] == ""
    assert rows["agora"]["needs_acceptance"] and "CC-BY-NC-4.0" in rows["agora"]["terms"]


def test_add_and_remove(monkeypatch, recording_registry, fake):
    registry, _ = recording_registry
    client = client_for(monkeypatch, registry)
    added = client.post("/api/sources/add", json={"name": "gmrepo"}).json()
    assert added["state"] == "added" and fake[-1][-1] == "braidworks-gmrepo"
    assert "braidworks setup gmrepo" in added["warning"]
    removed = client.post("/api/sources/remove", json={"name": "gmrepo"}).json()
    assert removed["state"] == "removed"


def test_a_restricted_licence_is_refused_until_accepted(monkeypatch, recording_registry, fake):
    registry, _ = recording_registry
    client = client_for(monkeypatch, registry)
    refused = client.post("/api/sources/add", json={"name": "agora"})
    assert refused.status_code == 400 and refused.json()["needs_acceptance"] and fake == []
    accepted = client.post("/api/sources/add", json={"name": "agora", "accept_licence": True})
    assert accepted.json()["state"] == "added"


def test_unknown_names_are_refused(monkeypatch, recording_registry, fake):
    registry, _ = recording_registry
    refused = client_for(monkeypatch, registry).post("/api/sources/add", json={"name": "pip"})
    assert refused.status_code == 400 and "not a published source" in refused.json()["error"]


def test_a_server_reachable_from_other_machines_changes_nothing(
    monkeypatch, recording_registry, fake
):
    from fastapi.testclient import TestClient

    from weaverkit import serve

    registry, _ = recording_registry
    monkeypatch.setattr(serve, "discover_registry", lambda: type("R", (), {"registry": registry})())
    client = TestClient(serve.create_app(allow_setup=False))
    assert client.get("/api/sources").json()["manage_allowed"] is False
    refused = client.post("/api/sources/add", json={"name": "gmrepo"})
    assert refused.status_code == 403 and "braidworks sources add gmrepo" in refused.json()["error"]
    assert fake == []


def test_the_sources_view_has_the_published_sources_panel(monkeypatch, recording_registry, fake):
    registry, _ = recording_registry
    html = client_for(monkeypatch, registry).get("/sources").text
    assert 'id="srcmanage"' in html and 'fetch("/api/sources")' in html
    assert "loadSources();" in html


# --- P1.19 review: only this machine's own pages may change the installation -------


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.example:8765"},  # DNS rebinding: a page on another name
        {"host": "127.0.0.1:8765", "origin": "http://evil.example"},  # another site's page
    ],
)
def test_changes_from_elsewhere_are_refused(monkeypatch, recording_registry, fake, headers):
    registry, _ = recording_registry
    client = client_for(monkeypatch, registry)
    for path, body in [("/api/sources/add", {"name": "gmrepo"}),
                       ("/api/local-data/setup", {"source": "gmrepo"})]:  # fmt: skip
        refused = client.post(path, json=body, headers=headers)
        assert refused.status_code == 403, path
        assert "this machine" in refused.json()["error"]
    assert fake == []


def test_the_pages_own_origin_is_allowed(monkeypatch, recording_registry, fake):
    registry, _ = recording_registry
    client = client_for(monkeypatch, registry)
    ok = client.post("/api/sources/add", json={"name": "gmrepo"},
                     headers={"host": "localhost:8765", "origin": "http://localhost:8765"})  # fmt: skip
    assert ok.status_code == 200 and ok.json()["state"] == "added"
