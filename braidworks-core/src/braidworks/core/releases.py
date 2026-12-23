"""Is a newer upstream release out than the local copy? (#458)

A source with local data may implement ``latest_release(dataset, client)``, returning the
newest release upstream as a :class:`LatestRelease`, named the way its build names the
release it made. It must be cheap: a header, a version file, the first lines of a file;
never the data itself. ``braidworks doctor``, ``braidworks setup --list`` and
``weaverkit watch`` ask through :func:`check_releases`.

A check never raises: a source that cannot be reached is ``unknown``, not outdated.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx

from braidworks.core.localdata import DatasetStatus, LocalDataset, input_address

CURRENT = "current"
NEWER = "newer"
UNKNOWN = "unknown"  # could not be read, or the two names cannot be compared
UNPUBLISHED = "unpublished"  # the source publishes no releases
OK = "ok"  # a download is at its address
GONE = "gone"  # a download is no longer there

_TIMEOUT = httpx.Timeout(10.0)
_HEADERS = {"User-Agent": "braidworks"}
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


@dataclass(frozen=True)
class LatestRelease:
    """The newest release upstream.

    ``pinned``: the release this package builds or ships by default, when it names one
    (a newer release then needs a change to the package, not just a rebuild).
    ``stale_after_days``: for a source that republishes constantly, how far behind a
    dated copy may be before a newer release is worth mentioning.
    """

    release: str
    pinned: str = ""
    stale_after_days: int = 0


@dataclass(frozen=True)
class ReleaseCheck:
    source: str
    dataset: str
    state: str  # current | newer | unknown | unpublished
    latest: str = ""
    pinned: str = ""
    pinned_state: str = ""  # the pinned release against the latest, when there is one
    detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ReleaseCheck:
        return cls(**data)


def _date(text: str) -> date | None:
    match = _DATE.search(text)
    try:
        return date(*map(int, match.groups())) if match else None
    except ValueError:
        return None


def _numbers(text: str) -> tuple[str, tuple[int, ...]]:
    """A release's fixed text and its numbers: ``R232`` -> ``("r", (232,))``."""
    return re.sub(r"[\d.]+", "", text).lower(), tuple(int(n) for n in re.findall(r"\d+", text))


def compare(have: str, latest: LatestRelease) -> str:
    """Whether ``latest`` is newer than ``have``: by date when both hold one, else by
    number when they are otherwise named alike, else ``unknown``."""
    if not have or not latest.release:
        return UNKNOWN
    if have == latest.release:
        return CURRENT
    mine, theirs = _date(have), _date(latest.release)
    if mine and theirs:
        return NEWER if (theirs - mine).days > latest.stale_after_days else CURRENT
    (my_text, my_numbers), (text, numbers) = _numbers(have), _numbers(latest.release)
    if my_text != text or not my_numbers or not numbers:
        return UNKNOWN
    return NEWER if numbers > my_numbers else CURRENT


def _check(
    provider: Any, dataset: LocalDataset, status: DatasetStatus, client: httpx.Client
) -> ReleaseCheck:
    hook = getattr(provider, "latest_release", None)
    if hook is None:
        return ReleaseCheck(dataset.source, dataset.name, UNPUBLISHED)
    try:
        latest = hook(dataset, client)
    except Exception as exc:  # noqa: BLE001 - a check must never break doctor or setup
        return ReleaseCheck(dataset.source, dataset.name, UNKNOWN, detail=type(exc).__name__)
    return ReleaseCheck(
        dataset.source,
        dataset.name,
        compare(status.release, latest) if status.state == "ready" else UNKNOWN,
        latest=latest.release,
        pinned=latest.pinned,
        pinned_state=compare(latest.pinned, latest) if latest.pinned else "",
    )


def check_releases(
    items: Sequence[tuple[Any, LocalDataset, DatasetStatus]],
) -> list[ReleaseCheck]:
    """Each dataset's check, in order; the sources are asked at the same time."""
    if not items:
        return []
    with (
        httpx.Client(timeout=_TIMEOUT, headers=_HEADERS, follow_redirects=True) as client,
        ThreadPoolExecutor(max_workers=min(8, len(items))) as pool,
    ):
        return list(pool.map(lambda item: _check(*item, client), items))


@dataclass(frozen=True)
class DownloadCheck:
    """Whether one file a source's setup downloads is still at its address (#572)."""

    source: str
    dataset: str
    input: str
    state: str  # ok | gone | unknown
    detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DownloadCheck:
        return cls(**data)


def check_downloads(
    provider: Any, *, transport: httpx.BaseTransport | None = None
) -> list[DownloadCheck]:
    """Ask for each file ``provider``'s datasets download, with their default options, and
    stop before the content. A file is ``gone`` when its address says so (404, 410) or
    answers with a web page; an outage or a refusal is ``unknown``. Crawled APIs and files
    the user supplies have no address to check."""
    checks = []
    with httpx.Client(
        timeout=_TIMEOUT, headers=_HEADERS, follow_redirects=True, transport=transport
    ) as client:
        for dataset in provider.datasets():
            params = dataset.effective_params()
            for item in dataset.inputs:
                if item.kind != "file":
                    continue
                try:
                    url = input_address(provider, dataset, item, params)
                    if not url:
                        continue
                    state, detail = _download_state(client, url)
                    if state == GONE and detail == "status 404" and _dated(provider, item):
                        # the default (this month's) file may not be published yet
                        state, detail = UNKNOWN, "status 404 for the newest default"
                except Exception as exc:  # noqa: BLE001 - a check reports, it never raises
                    state, detail = UNKNOWN, type(exc).__name__
                checks.append(DownloadCheck(dataset.source, dataset.name, item.name, state, detail))
    return checks


def _dated(provider: Any, item: Any) -> bool:
    """Whether a download's address depends on its options (a month, a release)."""
    return "{" in (item.url or "") or getattr(provider, "input_url", None) is not None


def _download_state(client: httpx.Client, url: str) -> tuple[str, str]:
    with client.stream("GET", url) as response:
        if response.status_code in (404, 410):
            return GONE, f"status {response.status_code}"
        if response.status_code >= 400:
            return UNKNOWN, f"status {response.status_code}"
        if response.headers.get("content-type", "").lower().startswith("text/html"):
            return GONE, "a web page instead of the file"
    return OK, ""


def age(built_at: str, now: datetime | None = None) -> str:
    """How long ago ``built_at`` (ISO) was: ``today``, ``1 day ago``, ``45 days ago``."""
    try:
        built = datetime.fromisoformat(built_at)
    except ValueError:
        return ""
    if built.tzinfo is None:
        built = built.replace(tzinfo=UTC)
    days = ((now or datetime.now(UTC)) - built).days
    if days < 1:
        return "today"
    return f"{days} day{'' if days == 1 else 's'} ago"
