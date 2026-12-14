"""A package may depend on braidworks-core with extras, as long as it is a floor only."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_artifacts


def _config(requirement: str) -> dict:
    return {"project": {"name": "braidworks-x", "dependencies": [requirement]}}


class CoreFloorTests(unittest.TestCase):
    def test_a_floor_with_extras_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "src").mkdir()
            check_artifacts.check_core_requirement(
                Path(tmp), _config("braidworks-core[excel]>=0.40.0")
            )

    def test_a_ceiling_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "src").mkdir()
            with self.assertRaises(AssertionError):
                check_artifacts.check_core_requirement(
                    Path(tmp), _config("braidworks-core[excel]>=0.40.0,<1")
                )


if __name__ == "__main__":
    unittest.main()
