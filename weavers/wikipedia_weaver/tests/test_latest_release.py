"""The newest upstream release, read cheaply (#458)."""

from __future__ import annotations

import httpx
import pytest
from wikipedia_weaver.local_data import latest_complete_month, local_data


def _latest(handler):
    provider = local_data()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return provider.latest_release(provider.datasets()[0], client)


def test_the_newest_published_month_is_found():
    assert _latest(lambda request: httpx.Response(200)).release == latest_complete_month()


def test_a_month_still_being_prepared_falls_back_to_the_one_before():
    asked = []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(404 if len(asked) == 1 else 200)

    release = _latest(handler).release
    assert len(asked) == 2 and release < latest_complete_month()
    assert f"pageviews-{release}-user" in asked[1]


def test_an_outage_is_not_read_as_a_missing_month():
    with pytest.raises(httpx.HTTPStatusError):
        _latest(lambda request: httpx.Response(503))
