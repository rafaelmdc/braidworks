"""AGORA2's local data, declared for Braidworks' one local-data architecture (#446).

The reactions database, with each reaction's annotations, is built from the AGORA2 SBML
archive alone. Per-model SBML files fetched during runs are a cache, not a dataset; the backend's fingerprint covers them by
content. AGORA2 is licensed CC BY-NC 4.0, which must be accepted before download.
"""

from __future__ import annotations

from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset
from braidworks.core.localdb import download, md5_file

from .setup import DEFAULT_SBML_URL

REACTIONS = LocalDataset(
    source="agora",
    name="reactions",
    description="AGORA2 reaction repertoires per reconstruction, with their annotations.",
    licence="CC-BY-NC-4.0",
    licence_acceptance=True,
    namespace="agora",
    filename="agora2_reactions.sqlite",  # the name the backend reads
    inputs=(
        DataInput("sbml", kind="file", url=DEFAULT_SBML_URL, description="AGORA2 SBML archive"),
    ),
    size_bytes=1_500_000_000,
    download_bytes=2_200_000_000,
    content_exclude=("meta",),  # archive digest and sources: the recipe, not the data
)


class AgoraLocalData:
    """The ``braidworks.local_data`` provider for AGORA2's reactions database."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (REACTIONS,)

    def download(self, url: str, dest: Path, report: Any) -> None:
        download(url, dest, label="Downloading AGORA2 SBML archive")

    def build(
        self, dataset, inputs: dict[str, Path], params: dict[str, Any], out: Path, report: Any
    ) -> BuildInfo:
        from . import dataset as agora

        agora.build_reaction_db(
            inputs["sbml"],
            None,  # the models carry their reactions' annotations
            out,
            content_hash=md5_file(inputs["sbml"]),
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
