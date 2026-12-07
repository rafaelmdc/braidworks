"""Ablation workspaces (#394): each condition is rebuilt from the script, exactly."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "ablation"))
import make_workspace as mw
import shim

ROOT = HERE.parent
FIXTURE = ROOT / "weaverkit" / "tests" / "fixtures" / "valid.weaver.spec.toml"


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.tmp = Path(self.scratch.name)

    def build(self, condition, source="chembl"):
        dest = self.tmp / f"{condition}-{source}"
        mw.make_workspace(condition, source, dest)
        return dest

    def files(self, dest):
        return {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}

    def test_every_task_file_is_complete(self):
        for path in sorted((HERE / "ablation" / "tasks").glob("*.toml")):
            with self.subTest(source=path.stem):
                task = tomllib.loads(path.read_text())
                self.assertIn(task["role"], {"pilot", "experiment"})
                self.assertIn(task["kind"], {"lookup", "resolver"})
                self.assertIn(task["access"], {"api", "dump"})
                self.assertTrue(task["inputs"] and task["outputs"])
                for key in task.get("new_keys", {}):
                    self.assertIn(key, task["inputs"])

    def test_condition_a_has_only_core_and_the_task(self):
        dest = self.build("A")
        self.assertEqual(
            self.files(dest), {"CLAUDE.md", "TASK.md", "pyproject.toml", "MANIFEST.json"}
        )
        self.assertNotIn("weaverkit", (dest / "pyproject.toml").read_text())
        self.assertNotIn("weaverkit", (dest / "CLAUDE.md").read_text())

    def test_condition_b_scaffolds_without_checks(self):
        dest = self.build("B")
        self.assertIn("bin/weaverkit", self.files(dest))
        text = (dest / "CLAUDE.md").read_text()
        self.assertIn("./bin/weaverkit new", text)
        self.assertNotRegex(text, re.compile("verify|conformance", re.IGNORECASE))
        self.assertFalse((dest / "docs").exists())

    def test_condition_c_adds_the_checks_and_guides(self):
        dest = self.build("C")
        self.assertTrue({"docs/implementing-backends.md", "docs/PITFALLS.md"} <= self.files(dest))
        text = (dest / "CLAUDE.md").read_text()
        self.assertIn("uv run weaverkit verify", text)
        self.assertNotIn("bin/weaverkit", self.files(dest))
        self.assertNotIn("test_e2e_live", text)

    def test_condition_d_adds_real_data_rules(self):
        text = (self.build("D") / "CLAUDE.md").read_text()
        self.assertIn("source_sample", text)
        self.assertIn("BRAIDWORKS_RUN_LIVE=1", text)

    def test_new_keys_are_named_in_the_task(self):
        text = (self.build("A") / "TASK.md").read_text()
        self.assertIn("## New keys", text)
        self.assertIn("`drug.name`", text)
        self.assertNotIn("## New keys", (self.build("A", "bgee") / "TASK.md").read_text())

    def test_manifest_hashes_every_file(self):
        dest = self.build("C")
        manifest = json.loads((dest / "MANIFEST.json").read_text())
        self.assertEqual(set(manifest["files"]), self.files(dest) - {"MANIFEST.json"})
        for name, digest in manifest["files"].items():
            self.assertEqual(hashlib.sha256((dest / name).read_bytes()).hexdigest(), digest)

    def test_the_same_inputs_give_the_same_workspace(self):
        first = json.loads((self.build("D") / "MANIFEST.json").read_text())["files"]
        again = self.tmp / "again"
        second = mw.make_workspace("D", "chembl", again)["files"]
        self.assertEqual(first, second)

    def test_a_workspace_never_reuses_a_directory(self):
        dest = self.tmp / "used"
        dest.mkdir()
        (dest / "old.txt").write_text("x")
        with self.assertRaises(SystemExit):
            mw.make_workspace("A", "chembl", dest)

    def test_no_known_answer_values_reach_a_workspace(self):
        # The task text names keys only; spot-check answer values that must never appear.
        dest = self.build("D")
        text = "".join((dest / name).read_text() for name in ("CLAUDE.md", "TASK.md"))
        for value in ("CHEMBL25", "CHEMBL112", "ACETAMINOPHEN"):
            self.assertNotIn(value, text)


class ShimTests(unittest.TestCase):
    def test_only_new_is_allowed(self):
        self.assertEqual(shim.main(["verify", "--spec", "x"]), 2)

    def test_a_pruned_scaffold_has_no_checks_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "weaver.spec.toml"
            spec.write_text(FIXTURE.read_text().replace('["local"]', '["api"]'))
            dest = Path(tmp) / "weaver"
            subprocess.run(
                [
                    sys.executable,
                    str(HERE / "ablation" / "shim.py"),
                    "new",
                    "--spec",
                    str(spec),
                    "--dest",
                    str(dest),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            names = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
            for removed in shim.REMOVED_FILES:
                self.assertNotIn(removed, names)
            for name in ("Makefile", "README.md"):
                self.assertNotRegex(
                    (dest / name).read_text(), re.compile("verify|conformance", re.IGNORECASE)
                )
            self.assertIn("test:", (dest / "Makefile").read_text())


if __name__ == "__main__":
    unittest.main()
