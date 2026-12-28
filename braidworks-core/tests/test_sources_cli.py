"""`braidworks sources list | add | remove` (#488)."""

from __future__ import annotations

import json

from braidworks.core import cli
from braidworks.core import sources as manage


def _fake(monkeypatch, installed=("uniprot",)):
    versions = {f"braidworks-{n}": "1.0" for n in installed}
    monkeypatch.setattr(manage, "_installed_versions", lambda: dict(versions))
    calls = []
    monkeypatch.setattr(manage, "_run", lambda command: calls.append(command) or 0)
    monkeypatch.setattr(manage, "reload", lambda: None)
    return calls


def test_list_shows_installed_and_available(monkeypatch, capsys):
    _fake(monkeypatch)
    assert cli.main(["sources", "list"]) == 0
    out = capsys.readouterr().out
    assert "uniprot" in out and "installed" in out
    assert "agora" in out and "add-on" in out and "CC-BY-NC-4.0" in out


def test_list_as_json(monkeypatch, capsys):
    _fake(monkeypatch)
    assert cli.main(["sources", "list", "--format", "json"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["uniprot"]["version"] == "1.0" and rows["agora"]["needs_acceptance"]


def test_add_shows_the_terms_and_needs_acceptance_for_a_restricted_licence(monkeypatch, capsys):
    calls = _fake(monkeypatch)
    assert cli.main(["sources", "add", "agora"]) == 2
    assert "CC-BY-NC-4.0" in capsys.readouterr().err and calls == []
    assert cli.main(["sources", "add", "agora", "--accept-licence"]) == 0
    out = capsys.readouterr().out
    assert "added agora" in out and "braidworks setup agora" in out
    assert calls[0][-1] == "braidworks-agora"


def test_add_an_unknown_name_fails_with_a_suggestion(monkeypatch, capsys):
    _fake(monkeypatch)
    assert cli.main(["sources", "add", "gmrep"]) == 2
    assert "gmrepo" in capsys.readouterr().err


def test_remove(monkeypatch, capsys):
    calls = _fake(monkeypatch)
    assert cli.main(["sources", "remove", "uniprot"]) == 0
    assert "removed uniprot" in capsys.readouterr().out and calls[0][-1] == "braidworks-uniprot"


def test_add_needs_a_name_and_tolerates_spaces(monkeypatch, capsys):
    _fake(monkeypatch)
    assert cli.main(["sources", "add"]) == 2
    assert "name the source" in capsys.readouterr().err
    assert cli.main(["sources", "add", " Agora "]) == 2
    assert "CC-BY-NC-4.0" in capsys.readouterr().err
