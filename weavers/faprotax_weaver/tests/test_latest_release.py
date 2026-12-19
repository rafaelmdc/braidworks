"""The newest upstream release, read cheaply (#458)."""

from __future__ import annotations

import httpx
import pytest
from faprotax_weaver.local_data import DOWNLOAD_PAGE, FAPROTAX, local_data


def _latest(handler):
    provider = local_data()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return provider.latest_release(provider.datasets()[0], client)


def test_the_highest_version_on_the_page_wins_by_number():
    def handler(request):
        assert str(request.url) == DOWNLOAD_PAGE
        return httpx.Response(200, text="FAPROTAX_1.2.9.zip FAPROTAX_1.2.13.zip FAPROTAX_1.2.2.zip")

    latest = _latest(handler)
    assert (latest.release, latest.pinned) == ("1.2.13", FAPROTAX.release)


def test_a_page_without_versions_is_an_error():
    with pytest.raises(ValueError, match="version"):
        _latest(lambda request: httpx.Response(200, text="moved"))
