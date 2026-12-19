"""A pytest plugin: record the live tests' upstream answers for ``weaverkit watch``.

Active only when ``BRAIDWORKS_OBSERVE_DIR`` is set (the weekly live job sets it), and
only around tests in ``test_e2e_live.py`` modules: the offline tests running in the same
process answer from mocks, which must never become baselines (#456).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _braidworks_observe_live(request: pytest.FixtureRequest) -> Iterator[None]:
    folder = os.environ.get("BRAIDWORKS_OBSERVE_DIR")
    module = getattr(request.node, "module", None)
    if not folder or module is None or not module.__name__.endswith("test_e2e_live"):
        yield
        return
    from braidworks.core.observe import observe

    with observe(folder):
        yield
