"""GMrepo's local data, declared for Braidworks' one local-data architecture (#446).

GMrepo has no dump: its API is crawled. ``fetch`` runs the crawl and writes what it
got to one canonical JSON file (the crawl input core hashes and keeps); ``build``
writes the SQLite database from it. Options that change the data are params; how fast
the crawl runs is not.
"""

from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.capability import Parameter
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset, canonical_json

GMREPO = LocalDataset(
    source="gmrepo",
    name="gmrepo",
    description="GMrepo: microbe abundance and prevalence across human gut phenotypes, from its API.",
    licence="Open",
    namespace="gmrepo",
    filename="gmrepo.sqlite",
    inputs=(DataInput("api", kind="crawl", description="the GMrepo API tables (and profiles)"),),
    params=(
        Parameter(
            "profile_phenotypes",
            "string",
            default="",
            description="MeSH ids whose per-run profiles to crawl, comma-separated",
        ),
        Parameter("profile_max_runs", "int", default=200, description="runs per phenotype"),
        Parameter(
            "profile_filters", "string", default="", description="run filters, as a JSON object"
        ),
    ),
    size_bytes=50_000_000,
    download_bytes=20_000_000,
    # the random build id and the crawl's request log vary between identical crawls;
    # everything else in meta (the acquisition record) changes answers and counts
    content_exclude=("meta[build_id]", "meta[acquisition_requests]"),
)


def phenotypes_of(params: dict[str, Any]) -> list[str]:
    return [p.strip() for p in str(params["profile_phenotypes"]).split(",") if p.strip()]


def filters_of(params: dict[str, Any]) -> dict | None:
    text = str(params["profile_filters"]).strip()
    return json.loads(text) if text else None


class GmrepoLocalData:
    """The ``braidworks.local_data`` provider for GMrepo.

    ``policy`` sets how the crawl runs (workers, rate, retries); ``post`` replaces the
    API call (tests).
    """

    def __init__(self, policy: Any = None, post: Any = None, progress: Any = None) -> None:
        self._policy = policy
        self._post = post
        self._progress = progress

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (GMREPO,)

    def fetch(self, dataset, data_input, params: dict[str, Any], dest: Path, report: Any) -> None:
        from . import setup

        crawl = setup._crawl(
            post=self._post or setup._post,
            progress=self._progress,  # GMrepo reports its own crawl progress shape
            profile_phenotypes=phenotypes_of(params) or None,
            profile_max_runs=params["profile_max_runs"],
            profile_filters=filters_of(params),
            acquisition_policy=self._policy,
        )
        dest.write_bytes(canonical_json(crawl))

    def build(
        self, dataset, inputs: dict[str, Path], params: dict[str, Any], out: Path, report: Any
    ) -> BuildInfo:
        from .setup import write_db

        crawl = json.loads(inputs["api"].read_text(encoding="utf-8"))
        write_db(out, **crawl)
        return BuildInfo(release="api crawl")


def local_data() -> GmrepoLocalData:
    """Entry point (``braidworks.local_data``)."""
    return GmrepoLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-gmrepo")
    except metadata.PackageNotFoundError:
        return ""
