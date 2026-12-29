"""The R client's basilisk environment pins the release this repository builds (#441):
a bumped meta-package or core without the R pins would ship an R client that installs
an older engine."""

from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _version(path: str) -> str:
    return tomllib.loads((ROOT / path).read_text())["project"]["version"]


class RClientPinTests(unittest.TestCase):
    def test_basilisk_pins_match_the_repository(self):
        text = (ROOT / "r/braidworks/R/basilisk.R").read_text()
        pins = dict(re.findall(r'"([a-z-]+)==([0-9.]+)"', text))
        self.assertEqual(pins.get("braidworks"), _version("braidworks-meta/pyproject.toml"))
        self.assertEqual(pins.get("braidworks-core"), _version("braidworks-core/pyproject.toml"))


if __name__ == "__main__":
    unittest.main()
