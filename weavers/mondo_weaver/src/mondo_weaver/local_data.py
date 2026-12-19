"""MONDO's local data, declared for Braidworks' one local-data architecture (#446)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.capability import Parameter
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset
from braidworks.core.releases import LatestRelease

OBO_URL = "https://purl.obolibrary.org/obo/mondo.obo"

MONDO = LocalDataset(
    source="mondo",
    name="mondo",
    description="MONDO Disease Ontology: terms, synonyms, hierarchy and cross-references.",
    licence="CC-BY-4.0",
    namespace="mondo",
    filename="mondo.sqlite",
    inputs=(
        DataInput("obo", kind="file", url=OBO_URL, description="mondo.obo, the OBO release"),
        DataInput(
            "sssom",
            kind="file",
            optional=True,
            description="a release-matched MONDO SSSOM mapping file (supply with --from sssom=FILE)",
        ),
    ),
    params=(
        Parameter(
            "expected_version", "string", default="", description="require this data-version"
        ),
        Parameter(
            "mapping_release", "string", default="", description="the SSSOM file's release date"
        ),
    ),
    size_bytes=60_000_000,
    download_bytes=55_000_000,
    content_exclude=("meta",),  # acquisition time and local paths
)


class MondoLocalData:
    """The ``braidworks.local_data`` provider for MONDO."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (MONDO,)

    def latest_release(self, dataset: LocalDataset, client: Any) -> LatestRelease:
        """The ``data-version`` on the first lines of the current OBO file."""
        with client.stream("GET", OBO_URL) as response:
            response.raise_for_status()
            for number, line in enumerate(response.iter_lines()):
                if line.startswith("data-version:"):
                    return LatestRelease(line.split(":", 1)[1].strip())
                if number > 50:
                    break
        raise ValueError("mondo.obo names no data-version")

    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: Any,
    ) -> BuildInfo:
        from .setup import _parse_obo, _release_date, parse_sssom, write_db

        obo = inputs["obo"]
        with obo.open(encoding="utf-8") as stream:
            data_version, terms = _parse_obo(iter(stream))
        if params["expected_version"] and data_version != params["expected_version"]:
            raise ValueError(
                f"MONDO data-version mismatch: requested {params['expected_version']!r}, "
                f"observed {data_version!r}"
            )
        mappings, mapping_source = None, None
        if "sssom" in inputs:
            if not params["mapping_release"]:
                raise ValueError("an SSSOM file needs --param mapping_release=YYYY-MM-DD")
            _release_date(params["mapping_release"])
            with inputs["sssom"].open(encoding="utf-8") as stream:
                mappings, found = parse_sssom(iter(stream))
            mapping_source = {
                "release": params["mapping_release"],
                "sha256": _sha256(inputs["sssom"]),
                "path": "supplied",
                "metadata": found,
                "kind": "caller-supplied-release-matched-sssom",
            }
        write_db(
            out,
            mappings=mappings,
            mapping_source=mapping_source,
            data_version=data_version,
            terms=terms,
            source={
                "kind": "obo",
                "sha256": _sha256(obo),
                "url": OBO_URL,
                "acquired_at": datetime.now(UTC).isoformat(),
            },
        )
        return BuildInfo(release=data_version or "unknown")


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local_data() -> MondoLocalData:
    """Entry point (``braidworks.local_data``)."""
    return MondoLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-mondo")
    except metadata.PackageNotFoundError:
        return ""
