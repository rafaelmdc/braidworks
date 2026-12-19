"""GTDB's local data, declared for Braidworks' one local-data architecture (#446).

Three datasets, all tied to one GTDB release: the NCBI→GTDB crosswalk (SQLite, built
from the release's two metadata tables) and the two reference trees (Newick files,
with their metadata in a sidecar). Official releases are checked against GTDB's
published checksums.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from importlib import metadata
from itertools import chain
from pathlib import Path
from typing import Any

from braidworks.core.capability import Parameter
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset
from braidworks.core.releases import LatestRelease

from .releases import DEFAULT_RELEASE, LATEST_VERSION_URL, release_sources, verify_resource

_RELEASE = Parameter(
    "release", "string", default=DEFAULT_RELEASE, description="the GTDB release, e.g. R232"
)
_OFFICIAL = Parameter(
    "official",
    "bool",
    default=True,
    description="check the inputs against the release's published checksums",
)

CROSSWALK = LocalDataset(
    source="gtdb",
    name="crosswalk",
    description="NCBI taxon id to GTDB species, from one GTDB release's metadata tables.",
    licence="CC-BY-SA-4.0",
    namespace="gtdb",
    filename="gtdb_crosswalk-{release}.sqlite",
    inputs=(
        DataInput("bac120", kind="file", description="bac120 metadata table"),
        DataInput("ar53", kind="file", description="ar53 metadata table"),
    ),
    params=(_RELEASE, _OFFICIAL),
    size_bytes=80_000_000,
    download_bytes=250_000_000,
    content_exclude=("meta",),  # download URLs and checksums: the recipe, not the data
)


def _tree(label: str) -> LocalDataset:
    return LocalDataset(
        source="gtdb",
        name=f"{label}_tree",
        description=f"GTDB {label} reference tree (Newick) for one release.",
        licence="CC-BY-SA-4.0",
        namespace="gtdb",
        filename=f"{{release}}/{label}.tree",
        inputs=(DataInput("tree", kind="file", description=f"{label} reference tree"),),
        params=(_RELEASE,),
        size_bytes=30_000_000,
        download_bytes=30_000_000,
        artifact="file",
    )


BAC120_TREE = _tree("bac120")
AR53_TREE = _tree("ar53")


class GtdbLocalData:
    """The ``braidworks.local_data`` provider for GTDB.

    ``bundle`` replaces the release descriptor GTDB publishes (tests, mirrors).
    """

    def __init__(self, bundle: dict | None = None) -> None:
        self._bundle = bundle

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (CROSSWALK, BAC120_TREE, AR53_TREE)

    def latest_release(self, dataset: LocalDataset, client: Any) -> LatestRelease:
        """GTDB's current release, from its VERSION file. This package builds the
        release it names by default, so a newer one needs a change here."""
        response = client.get(LATEST_VERSION_URL)
        response.raise_for_status()
        match = re.match(r"[vr]?(\d+)", response.text.strip(), re.IGNORECASE)
        if not match:
            raise ValueError("GTDB's VERSION file names no release")
        return LatestRelease(f"R{match[1]}", pinned=DEFAULT_RELEASE)

    def _descriptor(self, release: str) -> dict:
        if self._bundle:
            return json.loads(json.dumps(self._bundle))
        from . import setup  # looked up at call time, so a replaced descriptor applies

        return setup.release_bundle(release)

    def download(self, url: str, dest: Path, report: Any) -> None:
        from . import setup

        setup._download(url, dest, label="Downloading GTDB data")

    def input_url(
        self, dataset: LocalDataset, data_input: DataInput, params: dict[str, Any]
    ) -> str:
        key = data_input.name if dataset is CROSSWALK else dataset.name
        if self._bundle:
            return self._bundle["resources"][key]["url"]
        return release_sources(params["release"])[key]

    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: Any,
    ) -> BuildInfo:
        if dataset is CROSSWALK:
            return self._build_crosswalk(inputs, params, out)
        from .tree import parse_newick

        descriptor = self._descriptor(params["release"])
        verify_resource(inputs["tree"], descriptor["resources"][dataset.name])
        parse_newick(inputs["tree"].read_text())
        shutil.copyfile(inputs["tree"], out)
        return BuildInfo(release=descriptor["release"])

    def _build_crosswalk(
        self, inputs: dict[str, Path], params: dict[str, Any], out: Path
    ) -> BuildInfo:
        from . import taxonomy
        from .setup import _iter_metadata_rows

        if params["official"]:
            bundle = self._descriptor(params["release"])
            for label in ("bac120", "ar53"):
                bundle["resources"][label] = verify_resource(
                    inputs[label], bundle["resources"][label]
                )
        else:
            resources = {label: {"sha256": _sha256(inputs[label])} for label in ("bac120", "ar53")}
            digest = hashlib.sha256(json.dumps(resources, sort_keys=True).encode()).hexdigest()
            bundle = {
                "kind": "custom-content",
                "declared_release": params["release"],
                "resources": resources,
                "release": "custom-content-sha256:" + digest,
            }
        taxonomy.build_crosswalk_db(
            chain.from_iterable(_iter_metadata_rows(inputs[label]) for label in ("bac120", "ar53")),
            out,
            release=bundle["release"],
            stamp=False,  # setup() stamps once, with the inputs
        )
        with sqlite3.connect(out) as con:
            con.execute(
                "INSERT OR REPLACE INTO meta VALUES ('source_bundle', ?)",
                (json.dumps(bundle, sort_keys=True),),
            )
        return BuildInfo(release=bundle["release"])


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local_data() -> GtdbLocalData:
    """Entry point (``braidworks.local_data``)."""
    return GtdbLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-gtdb")
    except metadata.PackageNotFoundError:
        return ""
