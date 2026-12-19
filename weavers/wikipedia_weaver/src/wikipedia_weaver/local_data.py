"""Wikipedia pageviews' local data, declared for Braidworks' local-data path (#446).

One database per month, named by the month, so every month you build stays
identifiable and checkable.
"""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from braidworks.core.capability import Parameter
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset
from braidworks.core.releases import LatestRelease


def latest_complete_month(now: datetime | None = None) -> str:
    """The last whole month before today, as YYYYMM."""
    now = now or datetime.now(UTC)
    year, month = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
    return f"{year:04d}{month:02d}"


PAGEVIEWS = LocalDataset(
    source="wikipedia",
    name="pageviews",
    description="English Wikipedia page views for one month, from Wikimedia's monthly dump.",
    licence="CC0-1.0",
    namespace="wikipedia",
    filename="wikipedia_pageviews-{month}.sqlite",
    inputs=(
        DataInput(
            "dump",
            kind="file",
            description="pageviews-YYYYMM-user.bz2 (or supply it with --from dump=FILE)",
        ),
    ),
    params=(
        Parameter(
            "month",
            "string",
            default=latest_complete_month(),
            description="the month to build, YYYYMM (default: the latest complete month)",
        ),
    ),
    size_bytes=450_000_000,
    download_bytes=3_000_000_000,
    content_exclude=("metadata",),
)


class WikipediaLocalData:
    """The ``braidworks.local_data`` provider for Wikipedia pageviews."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (PAGEVIEWS,)

    def latest_release(self, dataset: LocalDataset, client: Any) -> LatestRelease:
        """The newest month whose dump is published: last month's, or the one before
        while Wikimedia is still preparing it."""
        month = latest_complete_month()
        first = datetime(int(month[:4]), int(month[4:]), 1, tzinfo=UTC)
        for candidate in (month, latest_complete_month(first)):
            url = self.input_url(dataset, dataset.inputs[0], {"month": candidate})
            response = client.head(url)
            if response.status_code != 404:
                response.raise_for_status()
                return LatestRelease(candidate)
        raise ValueError("no recent pageview dump found")

    def input_url(
        self, dataset: LocalDataset, data_input: DataInput, params: dict[str, Any]
    ) -> str:
        from .setup import DUMP_URL_TEMPLATE, _validate_month

        month = params["month"]
        _validate_month(month)
        return DUMP_URL_TEMPLATE.format(year=int(month[:4]), month=int(month[4:]))

    def build(
        self,
        dataset: LocalDataset,
        inputs: dict[str, Path],
        params: dict[str, Any],
        out: Path,
        report: Any,
    ) -> BuildInfo:
        from .setup import build_pageviews_db

        with inputs["dump"].open("rb") as dump:
            build_pageviews_db(
                out, source=dump, month=params["month"], source_url="dump", stamp=False
            )
        return BuildInfo(release=params["month"])


def local_data() -> WikipediaLocalData:
    """Entry point (``braidworks.local_data``)."""
    return WikipediaLocalData()


def builder_version() -> str:
    try:
        return metadata.version("braidworks-wikipedia")
    except metadata.PackageNotFoundError:
        return ""
