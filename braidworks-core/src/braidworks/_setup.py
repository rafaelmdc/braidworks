"""``bw.setup`` / ``bw.setup_status``: local data from Python (#446)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from braidworks.core import localdata


def _source(name: str) -> localdata.LocalDataSource:
    found = localdata.sources()
    if name not in found:
        known = ", ".join(found) or "none installed"
        raise ValueError(f"no local data for {name!r}; sources with local data: {known}")
    return found[name]


def setup(
    source: str,
    dataset: str | None = None,
    *,
    params: Mapping[str, Any] | None = None,
    path: str | Path | None = None,
    refresh: bool = False,
    accept_licence: bool = False,
    files: Mapping[str, str | Path] | None = None,
    snapshot: str | None = None,
) -> localdata.DatasetStatus:
    """Download and build a source's local data, the same way for every source.

    ``bw.setup("ncbi")`` builds NCBI Taxonomy into the default data folder
    (``BRAIDWORKS_DATA_DIR`` or the user cache). Calling it is consent to download.
    ``files={"taxdump": "taxdump.tar.gz"}`` builds from a file you already have.
    ``path`` is a folder to build into instead of the data folder. Returns the
    dataset's status; a dataset already built is returned at once unless
    ``refresh=True``. ``snapshot="10.5281/zenodo.N"`` (or a link or folder) installs a
    pre-built copy instead of building it.
    """
    provider = _source(source)
    return localdata.setup(
        provider,
        dataset,
        params=params,
        path=Path(path) if path else None,
        refresh=refresh,
        auto=True,
        accept_licence=accept_licence,
        files={k: Path(v) for k, v in (files or {}).items()},
        snapshot=snapshot,
    )


def setup_status(source: str | None = None) -> list[dict[str, Any]]:
    """Each local dataset's state (missing, ready, invalid) as plain data."""
    out = []
    for name, provider in localdata.sources().items():
        if source and name != source:
            continue
        for dataset in provider.datasets():
            out.append(localdata.status_of(dataset, dataset.default_path()).to_json())
    return out
