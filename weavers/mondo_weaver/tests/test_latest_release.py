"""The newest upstream release, read cheaply (#458)."""

from __future__ import annotations

import httpx
import pytest
from mondo_weaver.local_data import OBO_URL, local_data


def _latest(handler):
    provider = local_data()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return provider.latest_release(provider.datasets()[0], client)


def test_the_release_is_the_obo_data_version():
    def handler(request):
        assert str(request.url) == OBO_URL
        return httpx.Response(200, text="format-version: 1.2\ndata-version: releases/2026-12-01\n")

    assert _latest(handler).release == "releases/2026-12-01"  # as a build records it


def test_a_file_without_a_version_is_an_error():
    with pytest.raises(ValueError, match="data-version"):
        _latest(lambda request: httpx.Response(200, text="[Term]\n" * 100))
