"""Builders for gtdb_weaver — how the weaver is assembled from its backends.

Two-builder convention (see weaverkit/docs/decisions.md C/D):

- ``build_gtdb_weaver()`` — the ZERO-CONFIG *introspection* builder that
  ``weaverkit verify`` calls. It wires every declared backend present (possibly
  unconfigured), so the manifest is complete and fingerprint/golden checks can run.
  It never raises for missing data.
- a CONFIGURED builder (you write it, usually domain-named) — takes real config
  (db paths, API keys, injected clients) and may raise if nothing is usable. See
  ``ncbi_weaver``'s ``build_ncbi_weaver`` for a worked example; a commented
  skeleton is at the bottom of this file.
"""

from __future__ import annotations

import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
from braidworks.core import BackendConfigurationError, BaseWeaver
from braidworks.core.lifecycle import reject_unknown_options

from gtdb_weaver import taxonomy
from gtdb_weaver.backends.api import BASE_URL as _API_BASE_URL
from gtdb_weaver.backends.api import GtdbApiBackend
from gtdb_weaver.backends.local import GtdbLocalBackend
from gtdb_weaver.releases import DEFAULT_RELEASE
from gtdb_weaver.setup import (
    auto_consented,
    db_is_valid,
    default_db_path,
    default_tree_paths,
    ensure_gtdb_db,
    ensure_gtdb_trees,
)
from gtdb_weaver.weaver import GtdbWeaver


def build_gtdb_weaver(
    *,
    db_path: str | Path | None = None,
    auto_setup: bool = False,
    refresh: bool = False,
    release: str | None = None,
    enable_tree_placement: bool = False,
    tree_paths: list[str | Path] | None = None,
    enable_api: bool = False,
    api_base_url: str | None = None,
    api_client: httpx.AsyncClient | None = None,
    api_max_concurrency: int = 4,
    **_config: Any,
) -> BaseWeaver:
    """Build a GtdbWeaver, wiring the local and/or api backends from config.

    The local backend is configured when ``db_path`` is given or ``auto_setup`` is set;
    its crosswalk DB is ensured (consent-gated, see ``setup.ensure_gtdb_db``). Tree
    placement additionally needs the Newick reference trees: pass ``tree_paths`` to point
    at existing trees, or ``enable_tree_placement=True`` to ensure (download) the default
    ones. The api backend is configured when ``enable_api`` is set or a client is injected.
    With **no** backend-selecting argument, returns the zero-config **introspection**
    weaver — both backends declared, the keyless api usable and local present-but-
    unconfigured (its default DB path, not built) — which is what ``weaverkit verify`` and
    entry-point discovery call as ``build_gtdb_weaver()``.
    """
    reject_unknown_options(_config)
    backends: dict[str, Any] = {}
    if (
        db_path is not None
        or auto_setup
        or refresh
        or release is not None
        or enable_tree_placement
        or tree_paths is not None
    ):
        resolved = _ensure_local_db(
            db_path, auto_setup=auto_setup, refresh=refresh, release=release
        )
        trees = _resolve_tree_paths(
            tree_paths,
            enable_tree_placement=enable_tree_placement,
            auto_setup=auto_setup,
            db_path=resolved,
        )
        backends["local"] = GtdbLocalBackend(resolved, tree_paths=trees)
    if enable_api or api_client is not None or api_base_url is not None or api_max_concurrency != 4:
        backends["api"] = GtdbApiBackend(
            base_url=api_base_url or _API_BASE_URL,
            client=api_client,
            max_concurrency=api_max_concurrency,
        )
    if not backends:
        # Zero-config introspection form: every declared backend present-but-possibly-
        # unconfigured (local at its default path without building; the api needs no data).
        backends["local"] = GtdbLocalBackend()
        backends["api"] = GtdbApiBackend()
    return GtdbWeaver(backends)


def _interactive() -> bool:
    """Whether we may prompt the user (both stdin and stdout are a TTY)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _prompt_for_setup(target: Path) -> bool:
    """Announce the one-time crosswalk build and confirm; default is No."""
    print(
        "The local GTDB backend needs a crosswalk database that is not present yet.\n"
        "  source: GTDB bac120 + ar53 metadata (~283 MB for R232 download)\n"
        "  builds: a small SQLite crosswalk\n"
        f"  target: {target}",
        file=sys.stderr,
    )
    return input("Build it now? [y/N] ").strip().lower() in {"y", "yes"}


def _ensure_local_db(
    db_path: str | Path | None, *, auto_setup: bool, refresh: bool, release: str | None = None
) -> Path:
    """Resolve (and if needed acquire) the crosswalk DB path per the consent rules."""
    target = (
        Path(db_path)
        if db_path is not None
        else default_db_path("R" + (release or DEFAULT_RELEASE).lstrip("RrvV"))
    )
    if (
        db_is_valid(target)
        and not refresh
        and (release is None or taxonomy.db_release(target) == "R" + release.lstrip("RrvV"))
    ):
        return target
    consented = auto_consented(auto_setup)
    if not consented and _interactive():
        consented = _prompt_for_setup(target)
    return ensure_gtdb_db(target, auto=consented, refresh=refresh, release=release)


def _resolve_tree_paths(
    tree_paths: list[str | Path] | None,
    *,
    enable_tree_placement: bool,
    auto_setup: bool,
    db_path: Path,
) -> list[str | Path]:
    """Reference-tree paths for the local backend, or [] when tree placement is off.

    Explicit ``tree_paths`` win. Otherwise, with ``enable_tree_placement`` the default
    trees are ensured (downloaded under ``auto_setup`` consent). If neither is set but the
    default trees already exist on disk, use them; else return [] (placement simply
    misses — the crosswalk lookups still work).
    """
    if tree_paths is not None:
        return tree_paths
    release = taxonomy.db_release(db_path)
    if not release or not release.startswith("R"):
        if enable_tree_placement:
            raise BackendConfigurationError(
                "custom/legacy GTDB crosswalk needs explicit tree_paths with matching source provenance"
            )
        return []
    import json

    with closing(taxonomy.open_ro(db_path)) as con:
        row = con.execute("SELECT value FROM meta WHERE key='source_bundle'").fetchone()
    if not row:
        if enable_tree_placement:
            raise BackendConfigurationError(
                "GTDB crosswalk lacks a verified release bundle; rebuild before automatic tree acquisition"
            )
        return []
    bundle = json.loads(row[0])
    if bundle.get("kind") != "official-release":
        if enable_tree_placement:
            raise BackendConfigurationError(
                "custom GTDB crosswalk needs explicit matching tree_paths"
            )
        return []
    if enable_tree_placement:
        return list(
            ensure_gtdb_trees(auto=auto_consented(auto_setup), release=release, bundle=bundle)
        )
    return [p for p in default_tree_paths(release) if p.exists()]


def build_gtdb_weaver_fixture() -> BaseWeaver:
    """Fixture-backed weaver for ``verify --strict`` — no network.

    Wires the *local* backend against the bundled fixture crosswalk (the goldens'
    ``golden_backend``) and the *api* backend against a canned ``httpx.MockTransport``,
    so both backends' contract/golden tests run offline and reproducibly.
    """
    from gtdb_weaver.fixture import fixture_db_path, fixture_tree_path, mock_client

    return GtdbWeaver(
        {
            "local": GtdbLocalBackend(fixture_db_path(), tree_paths=[fixture_tree_path()]),
            "api": GtdbApiBackend(client=mock_client()),
        }
    )


def build_gtdb_weaver_configured(**config: Any) -> BaseWeaver:
    """Configured builder — wires backends from real config; raises if none is usable."""
    if (
        not any(
            config.get(key) is not None and config.get(key) is not False
            for key in ("db_path", "release", "tree_paths", "api_base_url", "api_client")
        )
        and config.get("api_max_concurrency", 4) == 4
        and not any(
            config.get(key)
            for key in ("auto_setup", "refresh", "enable_tree_placement", "enable_api")
        )
    ):
        reject_unknown_options(
            {
                key: value
                for key, value in config.items()
                if key
                not in {
                    "auto_setup",
                    "refresh",
                    "enable_tree_placement",
                    "enable_api",
                    "api_max_concurrency",
                }
            }
        )
        raise BackendConfigurationError("Configured GTDB builder requires explicit source settings")
    weaver = build_gtdb_weaver(**config)
    if not any(backend.is_configured() for backend in weaver._backends.values()):
        raise BackendConfigurationError(
            "configure at least one backend (db_path/auto_setup/enable_api)"
        )
    return weaver
