"""FAPROTAX's local data: bundled with the package, always ready (#446)."""

from __future__ import annotations

import re
from importlib.resources import files
from typing import Any

from braidworks.core.localdata import LocalDataset
from braidworks.core.releases import LatestRelease

DOWNLOAD_PAGE = (
    "https://pages.uoregon.edu/slouca/LoucaLab/archive/FAPROTAX/lib/php/index.php?section=Download"
)

FAPROTAX = LocalDataset(
    source="faprotax",
    name="faprotax",
    description="FAPROTAX functional annotation rules, shipped inside the package.",
    licence="Open",
    namespace="",
    filename=str(files("faprotax_weaver") / "data" / "FAPROTAX.txt"),
    bundled=True,
    release="1.2.12",
)


class FaprotaxLocalData:
    """The ``braidworks.local_data`` provider for FAPROTAX: nothing to set up."""

    def datasets(self) -> tuple[LocalDataset, ...]:
        return (FAPROTAX,)

    def latest_release(self, dataset: LocalDataset, client: Any) -> LatestRelease:
        """The highest version on FAPROTAX's download page. The data ships in this
        package, so a newer one needs a change here."""
        response = client.get(DOWNLOAD_PAGE)
        response.raise_for_status()
        versions = re.findall(r"FAPROTAX_(\d+(?:\.\d+)+)", response.text)
        if not versions:
            raise ValueError("FAPROTAX's download page names no version")
        newest = max(versions, key=lambda v: tuple(int(n) for n in v.split(".")))
        return LatestRelease(newest, pinned=dataset.release)

    def build(self, *args, **kwargs):  # pragma: no cover - bundled data is never built
        raise NotImplementedError("FAPROTAX's data ships with the package")


def local_data() -> FaprotaxLocalData:
    """Entry point (``braidworks.local_data``)."""
    return FaprotaxLocalData()
