"""A package must load with the oldest core it claims to support (#459)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_core_floors as floors

CORE = floors.ROOT / "braidworks-core" / "src"


def _package(root: Path, body: str) -> Path:
    (root / "toy_pkg").mkdir()
    (root / "toy_pkg" / "__init__.py").write_text("")
    (root / "toy_pkg" / "inner.py").write_text(body)
    return root


class CoreFloorTests(unittest.TestCase):
    def test_the_floor_is_read_with_or_without_extras(self):
        for requirement in ("braidworks-core>=0.59.0", "braidworks-core[mcp] >= 0.59.0"):
            self.assertEqual(
                floors.floor_of({"project": {"dependencies": ["httpx>=0.27", requirement]}}),
                "0.59.0",
            )
        self.assertIsNone(floors.floor_of({"project": {}}))

    def test_every_source_is_checked(self):
        names = {name for name, _, _ in floors.packages()}
        self.assertTrue({"ncbi_weaver", "uniprot_weaver", "weaverkit"} <= names)

    def test_using_something_the_core_lacks_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = _package(Path(tmp), "from braidworks.core import NotThere\n")
            self.assertIn("NotThere", floors.problem_with("toy_pkg", src, CORE))

    def test_a_package_the_core_supports_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = _package(Path(tmp), "from braidworks.core import ApiBackend\n")
            self.assertEqual(floors.problem_with("toy_pkg", src, CORE), "")


if __name__ == "__main__":
    unittest.main()
