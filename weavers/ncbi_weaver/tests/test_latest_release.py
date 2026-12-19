"""The newest upstream release, read cheaply (#458)."""

from __future__ import annotations

import httpx
import pytest
from ncbi_weaver.local_data import TAXDUMP_URL, local_data


def _latest(handler):
    provider = local_data()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return provider.latest_release(provider.datasets()[0], client)


def test_the_dump_date_comes_from_its_headers_without_a_download():
    def handler(request):
        assert (request.method, str(request.url)) == ("HEAD", TAXDUMP_URL)
        return httpx.Response(200, headers={"last-modified": "Sat, 19 Dec 2026 20:30:17 GMT"})

    latest = _latest(handler)
    assert latest.release == "2026-12-19"
    assert latest.stale_after_days == 30  # NCBI republishes daily


def test_a_failed_request_raises_rather_than_naming_a_release():
    with pytest.raises(httpx.HTTPStatusError):
        _latest(lambda request: httpx.Response(503))
