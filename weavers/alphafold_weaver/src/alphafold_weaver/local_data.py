"""AlphaFold's local data: register archives you already have (#446).

AlphaFold DB archives are large files you download yourself. ``braidworks setup
alphafold --param organism=NAME --from archive=FILE`` checks the archive and records
where it is and what it holds (its header identity) in a small manifest in the data
folder, without copying it. The source then uses every registered archive by default.
"""

from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.capability import Parameter
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset, canonical_json

ARCHIVE = LocalDataset(
    source="alphafold",
    name="archive",
    description="A registered AlphaFold DB archive (your own file, used where it is).",
    licence="CC-BY-4.0",
    namespace="alphafold",
    filename="archives/{organism}.json",
    inputs=(
        DataInput(
            "archive",
            kind="file",
            reference=True,
            description="an AlphaFold DB archive you downloaded (supply with --from archive=FILE)",
        ),
    ),
    params=(
        Parameter(
            "organism", "string", default="", description="a name for this archive, e.g. human"
        ),
    ),
    artifact="file",
    backends=("archive",),  # AlphaFold's local backend is called "archive"
)


class AlphafoldLocalData:
    """The ``braidworks.local_data`` provider for AlphaFold archives."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (ARCHIVE,)

    def build(
        self, dataset, inputs: dict[str, Path], params: dict[str, Any], out: Path, report: Any
    ) -> BuildInfo:
        from .backends.archive import AlphafoldArchiveBackend

        if not params["organism"]:
            raise ValueError("name the archive: --param organism=NAME")
        archive = Path(inputs["archive"]).resolve()
        backend = AlphafoldArchiveBackend([str(archive)])
        backend.fingerprint()  # reads and checks the archive's header and index
        sources = [dict(source) for source in backend._sources]
        out.write_bytes(canonical_json({"archive_path": str(archive), "sources": sources}))
        return BuildInfo(release="registered archive")


def registered_archives() -> list[str]:
    """Paths of every archive registered in the data folder, in name order."""
    folder = ARCHIVE.default_path({"organism": "x"}).parent
    paths = []
    for manifest in sorted(folder.glob("*.json")):
        try:
            path = json.loads(manifest.read_text(encoding="utf-8"))["archive_path"]
        except (OSError, ValueError, KeyError):
            continue
        if Path(path).is_file():
            paths.append(path)
    return paths


def local_data() -> AlphafoldLocalData:
    """Entry point (``braidworks.local_data``)."""
    return AlphafoldLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-alphafold")
    except metadata.PackageNotFoundError:
        return ""
