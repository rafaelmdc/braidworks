"""The api backend for wikipedia_weaver — the Wikimedia REST pageviews API.

For each English Wikipedia article title, sums monthly pageviews over a trailing
window (default 12 months) into a single popularity count. The pageviews endpoint
is per-article (no batch form), so each request asks for one title; ApiBackend sends
them together within the source's limit.

The HTTP client is injectable (``client=``) so tests drive it with an
``httpx.MockTransport`` offline (see ``fixture.py``).

Guide: weaverkit/docs/implementing-backends.md
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx
from braidworks.core import ApiBackend, Batch, InvalidResponse, LookupRecord, handles
from braidworks.core.source_identity import remote_fingerprint

from wikipedia_weaver.measurement import InvalidScope, measurement, month_window, title_provenance
from wikipedia_weaver.vocab import REQUEST_POLICIES

BASE_URL = "https://wikimedia.org/api/rest_v1/"
_USER_AGENT = "Braidworks (https://github.com/rafaelmdc/braidworks)"
_WINDOW_MONTHS = 12


def _window(now: datetime) -> tuple[str, str]:
    """(start, end) timestamps (YYYYMMDD00) for the trailing window of whole months."""
    months = month_window(_WINDOW_MONTHS, now=now)
    return months[0] + "0100", months[-1] + "0100"


def _pageviews(body: Any, *, months: list[str], title: str, agent: str) -> tuple[int | None, int]:
    if not isinstance(body, dict) or not isinstance(body.get("items"), list):
        raise InvalidResponse("pageviews response must contain an items list")
    if not body["items"]:
        return None, 0
    total = 0
    seen: set[str] = set()
    for item in body["items"]:
        if not isinstance(item, dict):
            raise InvalidResponse("pageviews item must be an object")
        views = item.get("views")
        if isinstance(views, bool) or not isinstance(views, int) or views < 0:
            raise InvalidResponse("pageviews views must be a non-negative integer")
        timestamp = item.get("timestamp")
        if not isinstance(timestamp, str) or timestamp not in {month + "0100" for month in months}:
            raise InvalidResponse("pageviews timestamp is outside the requested monthly bins")
        if timestamp in seen:
            raise InvalidResponse("duplicate monthly pageviews bin")
        seen.add(timestamp)
        expected = {
            "project": "en.wikipedia",
            "access": "all-access",
            "agent": agent,
            "granularity": "monthly",
        }
        if any(item.get(key) != value for key, value in expected.items()):
            raise InvalidResponse("pageviews response measurement differs from request")
        if str(item.get("article", "")).replace(" ", "_") != title.replace(" ", "_"):
            raise InvalidResponse("pageviews response article differs from request")
        total += views
    return total, len(seen)


class WikipediaApiBackend(ApiBackend):
    """api backend — calls the keyless Wikimedia pageviews API."""

    source = "wikipedia"
    request_policy = REQUEST_POLICIES["api"]  # from [backend.api] in the spec
    default_base_url = BASE_URL

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        client: httpx.AsyncClient | None = None,
        months: int = 12,
        end_month: str | None = None,
        agent: str = "all-agents",
        max_concurrency: int | None = None,
    ) -> None:
        super().__init__(base_url=base_url, client=client, max_in_flight=max_concurrency)
        month_window(months, end_month)
        if agent not in {"all-agents", "user", "spider", "automated"}:
            raise ValueError("unsupported pageviews agent")
        self._months, self._end_month, self._agent = months, end_month, agent

    def fingerprint(self) -> str:
        # Pageviews accrue monthly; bucket the cache by the window-end month.
        months = month_window(self._months, self._end_month)
        return remote_fingerprint(
            "wikipedia_weaver-api",
            self._base_url,
            contract=f"enwiki-pageviews-{months[0]}-{months[-1]}-{self._agent}",
        )

    @handles("describe_pageviews")
    async def describe_pageviews(self, batch: Batch) -> list[LookupRecord]:
        options = batch.params
        try:
            months = month_window(
                options.get("months", self._months), options.get("end_month", self._end_month)
            )
            agent = options.get("agent", self._agent)
            if agent not in {"all-agents", "user", "spider", "automated"}:
                raise InvalidScope("unsupported pageviews agent")
        except InvalidScope as exc:
            return [batch.error(q, f"pageviews scope: {exc}") for q in batch.queries]
        start, end = months[0] + "0100", months[-1] + "0100"

        async def request(titles: list[str]) -> dict[str, Any]:
            (title,) = titles  # one article per request: the endpoint has no batch form
            path = (
                f"/metrics/pageviews/per-article/en.wikipedia/all-access/{agent}/"
                f"{quote(title, safe='')}/monthly/{start}/{end}"
            )
            resp = await self.http.get(path, headers={"User-Agent": _USER_AGENT})
            resp.raise_for_status()
            body = resp.json()
            total, observed = _pageviews(body, months=months, title=title, agent=agent)
            return {title: (body, total, observed)}

        def build(query: dict[str, Any], payload: Any) -> LookupRecord:
            body, total, observed = payload
            title = str(query.get("wikipedia.title") or "").strip()
            if total is None:
                return LookupRecord(
                    query=query,
                    error=f"No monthly bins acquired for {months[0]}..{months[-1]}; "
                    "measurement completeness is not established.",
                )
            values = {
                "wikipedia.pageviews": total,
                "wikipedia.pageviews.measurement": measurement(
                    months, agent, observed, complete=observed == len(months)
                ),
            }
            if "series" in batch.groups:
                values["wikipedia.pageviews.series"] = [
                    {"month": item["timestamp"][:6], "views": item["views"]}
                    for item in sorted(body["items"], key=lambda item: item["timestamp"])
                ]
                values["wikipedia.pageviews.title"] = title_provenance(title)
            return LookupRecord(
                query=query,
                found=True,
                values=values,
                warnings=(
                    (
                        f"Pageviews: {months[0]}..{months[-1]}, {agent}, all-access; "
                        f"observed {observed}/{len(months)} monthly bins."
                    ),
                ),
            )

        titles = batch.keys("wikipedia.title")
        found = await self.lookup(titles, request, source="pageviews")
        return batch.records(titles, found, build)
