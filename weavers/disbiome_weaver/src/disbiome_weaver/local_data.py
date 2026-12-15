"""Disbiome's local data, declared for Braidworks' one local-data architecture (#446).

Disbiome has no dump file: its keyless API serves four tables. ``fetch`` writes them
to one canonical JSON file (the crawl input core hashes and keeps), and ``build`` turns
that file into the SQLite database.
"""

from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset, canonical_json

TABLES = ("experiment", "disease", "organism", "publication")

DISBIOME = LocalDataset(
    source="disbiome",
    name="disbiome",
    description="Disbiome: published changes in microbe abundance in disease, from its API.",
    licence="Open",
    namespace="disbiome",
    filename="disbiome.sqlite",
    inputs=(DataInput("api", kind="crawl", description="the four Disbiome API tables"),),
    size_bytes=30_000_000,
    download_bytes=8_000_000,
    content_exclude=("meta",),  # build id and time change without the data changing
)


class DisbiomeLocalData:
    """The ``braidworks.local_data`` provider for Disbiome."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (DISBIOME,)

    def fetch(
        self,
        dataset: LocalDataset,
        data_input: DataInput,
        params: dict[str, Any],
        dest: Path,
        report: Any,
    ) -> None:
        from .setup import _fetch

        tables = {}
        for endpoint in TABLES:
            report("fetch", endpoint, 0, None, False)
            tables[endpoint] = _fetch(endpoint)
            report("fetch", endpoint, 0, None, True)
        dest.write_bytes(canonical_json(tables))

    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: Any,
    ) -> BuildInfo:
        from .setup import write_db

        tables = json.loads(inputs["api"].read_text(encoding="utf-8"))
        write_db(
            out,
            experiments=tables["experiment"],
            diseases=tables["disease"],
            organisms=tables["organism"],
            publications=tables["publication"],
        )
        # Disbiome publishes no release numbers: the crawl's own hash names it.
        return BuildInfo(release="api crawl")


def local_data() -> DisbiomeLocalData:
    """Entry point (``braidworks.local_data``)."""
    return DisbiomeLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-disbiome")
    except metadata.PackageNotFoundError:
        return ""
