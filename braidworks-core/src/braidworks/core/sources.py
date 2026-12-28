"""Add and remove published sources from inside Braidworks (#488).

The catalogue (``sources.json``, built by ``make index`` and shipped with core) lists every
published source: its PyPI package, licence and attribution, whether it needs local data,
and whether the ``braidworks`` meta-package installs it (the core set) or it is an add-on.
Only catalogue entries can be added, so a typo cannot install an unrelated package.

Installing uses uv when uv made the environment and pip otherwise, in the running
interpreter's environment. A restricted licence (e.g. CC BY-NC) must be accepted before
an add. After a change, discovery reloads, so an added source is usable at once.
"""

from __future__ import annotations

import difflib
import importlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from importlib import resources
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

from .discovery import ENTRY_POINT_GROUP
from .licenses import ATTRIBUTION_REQUIRED, RESTRICTED, citation_requirement

Runner = Callable[[Sequence[str]], int]


@dataclass(frozen=True)
class Source:
    """One published source, as the catalogue lists it."""

    name: str
    package: str
    title: str
    licence: str
    attribution: str = ""
    citation: str = ""
    source_url: str = ""
    local_data: bool = False  # can answer from a local copy
    needs_setup: bool = False  # answers nothing useful until `braidworks setup <name>`
    core: bool = False
    version: str = ""  # the installed version; empty when not installed

    @property
    def needs_acceptance(self) -> bool:
        """Whether the licence restricts use, so it must be accepted before adding."""
        return citation_requirement(self.licence) == RESTRICTED

    @property
    def terms(self) -> str:
        """The licence and attribution rule, as shown before adding."""
        rule = citation_requirement(self.licence)
        text = f"{self.name}: licence {self.licence}"
        if rule == RESTRICTED:
            text += " (restricted: check the terms before use, e.g. noncommercial only)"
        elif rule == ATTRIBUTION_REQUIRED:
            text += " (attribution required)"
        if self.attribution:
            text += f". Credit: {self.attribution}"
        return text

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "needs_acceptance": self.needs_acceptance}


@dataclass(frozen=True)
class Change:
    """What an add or remove did."""

    source: str
    state: str  # "added" | "removed" | "already installed"
    command: tuple[str, ...] = ()
    warning: str = ""

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "command": list(self.command)}


class LicenceNotAccepted(PermissionError):
    """A source with restricted terms was added without accepting them."""


def catalogue() -> list[Source]:
    """Every published source Braidworks knows about, by name."""
    text = resources.files("braidworks.core").joinpath("sources.json").read_text("utf-8")
    versions = _installed_versions()
    # Installed means the catalogue's own package is installed: another package that
    # registers the same entry-point name is not this source.
    return [
        Source(**entry, version=versions.get(entry["package"].lower(), ""))
        for entry in json.loads(text)["sources"]
    ]


def _installed_versions() -> dict[str, str]:
    """Each installed package that provides a weaver, by name, with its version."""
    found = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.dist is not None:
            found[ep.dist.name.lower()] = ep.dist.version
    return found


def installed() -> list[Source]:
    """Catalogue sources that are installed."""
    return [s for s in catalogue() if s.version]


def available() -> list[Source]:
    """Catalogue sources that are not installed yet."""
    return [s for s in catalogue() if not s.version]


def _entry(name: str) -> Source:
    entries = {s.name: s for s in catalogue()}
    key = name.strip().lower()
    if key not in entries:
        close = difflib.get_close_matches(key, entries, n=3)
        hint = f"; did you mean {', '.join(close)}?" if close else ""
        raise ValueError(f"{name!r} is not a published source{hint} Run `braidworks sources list`.")
    return entries[key]


def _command(action: str, package: str) -> list[str]:
    """The installer for the running environment: uv when uv made it, else pip."""
    cfg = Path(sys.prefix) / "pyvenv.cfg"
    made_by_uv = cfg.is_file() and any(
        line.split("=")[0].strip() == "uv" for line in cfg.read_text().splitlines()
    )
    if made_by_uv:  # uv environments have no pip
        uv = shutil.which("uv") or os.environ.get("UV")
        if not uv:
            raise RuntimeError(
                "this environment was made by uv, which is not on PATH: install uv "
                "(https://docs.astral.sh/uv/) or add it to PATH, then try again"
            )
        return [uv, "pip", action, "--python", sys.executable, package]
    yes = ["-y"] if action == "uninstall" else []
    return [sys.executable, "-m", "pip", action, *yes, package]


def _run(command: Sequence[str]) -> int:
    return subprocess.run(list(command), check=False).returncode


def _execute(command: list[str], runner: Runner | None) -> None:
    status = (runner or _run)(command)
    if status != 0:
        raise RuntimeError(f"{' '.join(command)} failed with exit status {status}")


def add(name: str, *, accept_licence: bool = False, runner: Runner | None = None) -> Change:
    """Install a published source into this environment and make it usable at once."""
    source = _entry(name)
    if source.version:
        return Change(source.name, "already installed")
    if source.needs_acceptance and not accept_licence:
        raise LicenceNotAccepted(
            f"{source.terms}. Accept it to add: accept_licence=True, or "
            f"`braidworks sources add {source.name} --accept-licence`."
        )
    command = _command("install", source.package)
    _execute(command, runner)
    reload()
    note = (
        f"run `braidworks setup {source.name}` to build its local data"
        if source.needs_setup
        else ""
    )
    return Change(source.name, "added", tuple(command), note)


def remove(name: str, *, runner: Runner | None = None) -> Change:
    """Uninstall an installed source from this environment."""
    source = _entry(name)
    if not source.version:
        raise ValueError(f"{source.name} is not installed")
    command = _command("uninstall", source.package)
    _execute(command, runner)
    reload()
    warning = (
        f"{source.name} is in the core set that `pip install braidworks` installs; "
        "reinstalling braidworks brings it back"
        if source.core
        else ""
    )
    return Change(source.name, "removed", tuple(command), warning)


_reload_hooks: list[Callable[[], None]] = []


def on_reload(hook: Callable[[], None]) -> None:
    """Run ``hook`` after sources change (the default session registers its reset)."""
    _reload_hooks.append(hook)


def reload() -> None:
    """Forget cached package metadata and anything built from it."""
    importlib.invalidate_caches()
    for hook in _reload_hooks:
        hook()
