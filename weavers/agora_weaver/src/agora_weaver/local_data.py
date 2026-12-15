"""AGORA2's local data, declared for Braidworks' one local-data architecture (#446).

The reactions database is built from the AGORA2 SBML archive (a file) and the VMH
reactions API (a crawl, kept as a canonical JSON file). Per-model SBML files fetched
during runs are a cache, not a dataset; the backend's fingerprint covers them by
content. AGORA2 is licensed CC BY-NC 4.0, which must be accepted before download.
"""

from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset, canonical_json

from .setup import DEFAULT_REACTIONS_API, DEFAULT_SBML_URL

REACTIONS = LocalDataset(
    source="agora",
    name="reactions",
    description="AGORA2 reaction repertoires per reconstruction, with VMH reaction annotations.",
    licence="CC-BY-NC-4.0",
    licence_acceptance=True,
    namespace="agora",
    filename="agora2_reactions.sqlite",  # the name the backend reads
    inputs=(
        DataInput("sbml", kind="file", url=DEFAULT_SBML_URL, description="AGORA2 SBML archive"),
        DataInput("vmh", kind="crawl", description="VMH reaction annotations, from its API"),
    ),
    size_bytes=1_500_000_000,
    download_bytes=2_200_000_000,
    content_exclude=("meta",),  # archive digest and sources: the recipe, not the data
)


class AgoraLocalData:
    """The ``braidworks.local_data`` provider for AGORA2's reactions database."""

    def __init__(self, reactions_api: str = DEFAULT_REACTIONS_API) -> None:
        self._reactions_api = reactions_api

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (REACTIONS,)

    def download(self, url: str, dest: Path, report: Any) -> None:
        from . import setup

        setup._download(url, dest, label="Downloading AGORA2 SBML archive")

    def fetch(self, dataset, data_input, params: dict[str, Any], dest: Path, report: Any) -> None:
        from .setup import _fetch_reaction_crosswalk

        rows = [list(row) for row in _fetch_reaction_crosswalk(self._reactions_api)]
        dest.write_bytes(canonical_json(rows))

    def build(
        self, dataset, inputs: dict[str, Path], params: dict[str, Any], out: Path, report: Any
    ) -> BuildInfo:
        from . import dataset as agora
        from .setup import _md5_file

        rows = [tuple(row) for row in json.loads(inputs["vmh"].read_text(encoding="utf-8"))]
        agora.build_reaction_db(
            inputs["sbml"],
            iter(rows),
            out,
            content_hash=_md5_file(inputs["sbml"]),
            annotation_source=self._reactions_api,
            sbml_source=DEFAULT_SBML_URL,
            stamp=False,  # setup() stamps once, with the inputs
        )
        return BuildInfo(release=agora.CROSSWALK_RELEASE)


def local_data() -> AgoraLocalData:
    """Entry point (``braidworks.local_data``)."""
    return AgoraLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-agora")
    except metadata.PackageNotFoundError:
        return ""
