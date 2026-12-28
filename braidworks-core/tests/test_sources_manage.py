"""Adding and removing published sources from inside Braidworks (#488)."""

from __future__ import annotations

import braidworks as bw
import pytest
from braidworks.core import sources as manage


class FakeRunner:
    def __init__(self):
        self.commands = []

    def __call__(self, command):
        self.commands.append(command)
        return 0


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A pip environment where uniprot is installed and nothing else."""
    (tmp_path / "pyvenv.cfg").write_text("home = /usr/bin\n")
    installed = {"braidworks-uniprot": "0.2.22"}
    monkeypatch.setattr(manage, "_installed_versions", lambda: dict(installed))
    monkeypatch.setattr(manage.sys, "prefix", str(tmp_path))
    reloads = []
    monkeypatch.setattr(manage, "reload", lambda: reloads.append(1))
    return installed, reloads


def test_the_catalogue_lists_published_sources_with_their_terms():
    entries = {e.name: e for e in manage.catalogue()}
    assert entries["agora"].package == "braidworks-agora" and not entries["agora"].core
    assert entries["uniprot"].core


def test_installed_and_available_split_the_catalogue(env):
    assert [s.name for s in manage.installed()] == ["uniprot"]
    assert "uniprot" not in {s.name for s in manage.available()}
    assert "agora" in {s.name for s in manage.available()}


def test_only_a_catalogue_entry_can_be_added(env):
    with pytest.raises(ValueError, match="not a published source.*gmrepo"):
        manage.add("gmrep", runner=FakeRunner())


def test_a_restricted_licence_must_be_accepted_first(env):
    run = FakeRunner()
    with pytest.raises(manage.LicenceNotAccepted, match="CC-BY-NC-4.0"):
        manage.add("agora", runner=run)
    assert run.commands == []
    manage.add("agora", accept_licence=True, runner=run)
    assert run.commands[0][-1] == "braidworks-agora"


def test_pip_is_used_unless_uv_made_the_environment(env, tmp_path, monkeypatch):
    run = FakeRunner()
    manage.add("gmrepo", runner=run)
    assert run.commands[0][1:4] == ["-m", "pip", "install"]
    (tmp_path / "pyvenv.cfg").write_text("home = /usr/bin\nuv = 0.9.0\n")
    monkeypatch.setattr(manage.shutil, "which", lambda name: "/usr/bin/uv")
    manage.add("gmrepo", runner=run)
    assert run.commands[1][:3] == ["/usr/bin/uv", "pip", "install"]
    assert "--python" in run.commands[1]


def test_adding_reloads_discovery_and_adding_twice_does_nothing(env):
    _, reloads = env
    run = FakeRunner()
    manage.add("gmrepo", runner=run)
    assert reloads == [1]
    assert manage.add("uniprot", runner=run).state == "already installed"
    assert len(run.commands) == 1


def test_removing_a_core_source_warns_and_a_missing_one_fails(env):
    run = FakeRunner()
    with pytest.raises(ValueError, match="not installed"):
        manage.remove("agora", runner=run)
    done = manage.remove("uniprot", runner=run)
    assert run.commands[0][-1] == "braidworks-uniprot" and "-y" in run.commands[0]
    assert "core set" in done.warning


def test_a_failed_install_is_reported_not_reloaded(env):
    _, reloads = env
    with pytest.raises(RuntimeError, match="exit status 1"):
        manage.add("gmrepo", runner=lambda command: 1)
    assert reloads == []


def test_bw_sources_still_lists_and_now_manages():
    assert callable(bw.sources)
    assert isinstance(bw.sources(), list)
    for name in ("installed", "available", "add", "remove", "catalogue"):
        assert callable(getattr(bw.sources, name))


# --- P1.19 review -------------------------------------------------------------------


def test_a_uv_environment_without_uv_on_path_uses_UV_or_says_what_to_install(
    env, tmp_path, monkeypatch
):
    (tmp_path / "pyvenv.cfg").write_text("home = /usr/bin\nuv = 0.9.0\n")
    monkeypatch.setattr(manage.shutil, "which", lambda name: None)
    monkeypatch.setenv("UV", "/opt/uv/bin/uv")
    run = FakeRunner()
    manage.add("gmrepo", runner=run)
    assert run.commands[0][:3] == ["/opt/uv/bin/uv", "pip", "install"]
    monkeypatch.delenv("UV")
    with pytest.raises(RuntimeError, match="install uv"):
        manage.add("disbiome", runner=run)


def test_only_sources_that_need_setup_say_so(env):
    entries = {e.name: e for e in manage.catalogue()}
    assert entries["gmrepo"].needs_setup and entries["mondo"].needs_setup
    assert not entries["faprotax"].needs_setup  # its rules ship with the package
    assert not entries["ncbi"].needs_setup  # answers from its API without setup
    assert manage.add("faprotax", runner=FakeRunner()).warning == ""
    assert "braidworks setup gmrepo" in manage.add("gmrepo", runner=FakeRunner()).warning


def test_another_package_using_a_catalogue_name_is_not_that_source(env):
    installed, _ = env
    installed["some-fork"] = "9.9"  # a fork registering the entry point "agora"
    assert "agora" not in {s.name for s in manage.installed()}


def test_reload_finds_a_newly_installed_package_without_mocks(tmp_path, monkeypatch):
    import importlib.metadata
    import sys

    monkeypatch.setattr(manage, "_reload_hooks", [])
    seen = []
    manage.on_reload(lambda: seen.append(1))
    dist = tmp_path / "braidworks_fakeprobe-1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: braidworks-fakeprobe\nVersion: 1.0\n"
    )
    (dist / "entry_points.txt").write_text("[braidworks.weavers]\nfakeprobe = json:loads\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    manage.reload()
    assert "braidworks-fakeprobe" in manage._installed_versions()
    assert seen == [1]
    assert importlib.metadata.version("braidworks-fakeprobe") == "1.0" and sys.path[0] == str(
        tmp_path
    )
