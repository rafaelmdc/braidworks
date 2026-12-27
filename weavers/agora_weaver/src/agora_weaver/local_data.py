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

from .metabolism import FILENAME as METABOLISM_FILENAME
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


METABOLISM = LocalDataset(
    source="agora",
    name="metabolism",
    description="AGORA2 microbes' carbon sources and fermentation products, from VMH.",
    licence="CC-BY-NC-4.0",
    licence_acceptance=True,
    namespace="agora",
    filename=METABOLISM_FILENAME,
    inputs=(
        DataInput("api", kind="crawl", description="VMH's carbon source and fermentation table"),
    ),
    size_bytes=2_000_000,
    download_bytes=2_000_000,
    content_exclude=("meta",),
)


class AgoraLocalData:
    """The ``braidworks.local_data`` provider for AGORA2's reactions database."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (REACTIONS, METABOLISM)

    def fetch(self, dataset, data_input, params: dict[str, Any], dest: Path, report: Any) -> None:
        from braidworks.core.localdata import canonical_json

        from .metabolism import crawl

        report("fetch", "VMH carbon sources and fermentation", 0, None, False)
        rows = crawl()
        report("fetch", "VMH carbon sources and fermentation", 0, None, True)
        dest.write_bytes(canonical_json(rows))

    def download(self, url: str, dest: Path, report: Any) -> None:
        download(url, dest, label="Downloading AGORA2 SBML archive")

    def build(
        self, dataset, inputs: dict[str, Path], params: dict[str, Any], out: Path, report: Any
    ) -> BuildInfo:
        if dataset.name == "metabolism":
            import json

            from .metabolism import write_db

            write_db(out, json.loads(inputs["api"].read_text(encoding="utf-8")))
            return BuildInfo(release="api crawl")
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
