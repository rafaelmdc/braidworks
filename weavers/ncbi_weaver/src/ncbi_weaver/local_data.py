"""NCBI Taxonomy's local data, declared for Braidworks' one local-data architecture (#446).

Core does the fetching, locking, publishing, ids and status; this module says what the
dataset is and how a taxdump becomes the SQLite database.
"""

from __future__ import annotations

import tarfile
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core import BackendConfigurationError
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset
from braidworks.core.releases import LatestRelease

TAXDUMP_URL = "https://ftp.ncbi.nlm.nih.gov/pub/taxonomy/taxdump.tar.gz"

TAXONOMY = LocalDataset(
    source="ncbi",
    name="taxonomy",
    description="NCBI Taxonomy: every taxon, its names and its lineage, from NCBI's taxdump.",
    licence="Public Domain",
    namespace="taxonomy",
    filename="ncbi_taxonomy.sqlite",
    inputs=(
        DataInput(
            "taxdump",
            kind="file",
            url=TAXDUMP_URL,
            description="taxdump.tar.gz",
            checksum_url=TAXDUMP_URL + ".md5",
        ),
    ),
    size_bytes=1_300_000_000,
    download_bytes=70_000_000,
    # build bookkeeping (build time, builder version) and the user's review history
    # change without the taxonomy changing
    content_exclude=("metadata", "reviewed_mappings", "review_schema"),
)


def dump_date(archive: Path) -> str:
    """The NCBI dump's date: the newest file date inside the archive (UTC)."""
    with tarfile.open(archive) as tar:
        newest = max((member.mtime for member in tar.getmembers()), default=0)
    return datetime.fromtimestamp(newest, UTC).date().isoformat() if newest else "unknown"


class NcbiLocalData:
    """The ``braidworks.local_data`` provider for NCBI Taxonomy."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (TAXONOMY,)

    def latest_release(self, dataset: LocalDataset, client: Any) -> LatestRelease:
        """The dump's own date, from its headers. NCBI republishes it daily, so a copy
        counts as behind only after a month."""
        response = client.head(TAXDUMP_URL)
        response.raise_for_status()
        modified = parsedate_to_datetime(response.headers["last-modified"])
        return LatestRelease(modified.astimezone(UTC).date().isoformat(), stale_after_days=30)

    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: Any,
    ) -> BuildInfo:
        from taxonomy_resolver.build import build_taxonomy_database

        archive = inputs["taxdump"]
        summary = build_taxonomy_database(archive, out, progress_callback=report)
        if not all(summary.validation_checks.values()):
            raise BackendConfigurationError(
                f"built taxonomy DB failed validation: {summary.validation_checks}"
            )
        return BuildInfo(release=dump_date(archive))


def local_data() -> NcbiLocalData:
    """Entry point (``braidworks.local_data``): light, imports no backend code."""
    return NcbiLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-ncbi")
    except metadata.PackageNotFoundError:
        return ""
