"""The newest upstream release, read cheaply (#458)."""

from __future__ import annotations

import httpx
import pytest
from gtdb_weaver.local_data import _RELEASE, LATEST_VERSION_URL, local_data


def _latest(handler):
    provider = local_data()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return provider.latest_release(provider.datasets()[0], client)


def test_the_release_is_named_as_builds_name_it_and_carries_the_pinned_one():
    def handler(request):
        assert str(request.url) == LATEST_VERSION_URL
        return httpx.Response(200, text="v240\n\n\nReleased Apr 15, 2027\n")

    latest = _latest(handler)
    assert (latest.release, latest.pinned) == ("R240", _RELEASE.default)


def test_an_unexpected_page_is_an_error():
    with pytest.raises(ValueError, match="VERSION"):
        _latest(lambda request: httpx.Response(200, text="<html>moved</html>"))
