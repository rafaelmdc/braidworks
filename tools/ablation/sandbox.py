"""The bubblewrap sandbox every ablation process runs in (#398).

Inside, a process sees read-only system directories, the `claude` and `uv` binaries,
an empty home, and only the directories it is given. It keeps the network (sources
and package indexes are on it) but cannot see this repository, the known answers or
the experimenter's home.
"""

from __future__ import annotations

import shutil
from pathlib import Path

TOOLS = "/opt/tools"


def tool_path(name: str) -> Path:
    found = shutil.which(name)
    if not found:
        raise SystemExit(f"`{name}` is not on PATH")
    return Path(found).resolve()


def command(
    argv: list[str],
    *,
    rw: dict[str, Path] | None = None,
    ro: dict[str, Path] | None = None,
    cwd: str = "/work",
    tools: tuple[str, ...] = ("uv",),
) -> list[str]:
    """The bwrap command line that runs ``argv`` with the given binds (sandbox path → host path)."""
    cmd = [
        "bwrap",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64",
        "--symlink", "usr/sbin", "/sbin",
        "--ro-bind", "/etc", "/etc",
        "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--tmpfs", "/home",
        "--dir", "/home/agent",
        "--setenv", "HOME", "/home/agent",
        "--setenv", "PATH", f"{TOOLS}:/usr/bin",
        "--setenv", "UV_CACHE_DIR", "/home/agent/.cache/uv",
        "--unshare-all",
        "--share-net",
        "--die-with-parent",
    ]  # fmt: skip
    for name in tools:
        cmd += ["--ro-bind", str(tool_path(name)), f"{TOOLS}/{name}"]
    for inside, host in (ro or {}).items():
        cmd += ["--ro-bind", str(host), inside]
    for inside, host in (rw or {}).items():
        cmd += ["--bind", str(host), inside]
    return [*cmd, "--chdir", cwd, *argv]
