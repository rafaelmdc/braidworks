"""Staging every package at once: each must be exactly its tagged release."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stage_release import stage_all

PACKAGES = (
    ("braidworks-core", "braidworks-core"),
    ("weaverkit", "weaverkit"),
    ("braidworks-meta", "braidworks"),
    ("weavers/ncbi_weaver", "braidworks-ncbi"),
    ("weavers/example_weaver", "braidworks-example"),
)


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class StageAllTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name) / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "test@example.invalid")
        git(self.root, "config", "user.name", "test")
        for directory, name in PACKAGES:
            project = self.root / directory
            project.mkdir(parents=True)
            (project / "pyproject.toml").write_text(f'[project]\nname="{name}"\nversion="1.2.3"\n')
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "init")
        for _, name in PACKAGES:
            git(self.root, "tag", f"{name}-v1.2.3")
        self.artifacts = Path(self.scratch.name) / "artifacts"
        self.artifacts.mkdir()
        for _, name in PACKAGES:
            stem = f"{name.replace('-', '_')}-1.2.3"
            for suffix in ("-py3-none-any.whl", ".tar.gz"):
                (self.artifacts / f"{stem}{suffix}").write_text(stem)
        self.destination = Path(self.scratch.name) / "staged"

    def staged_names(self):
        return sorted(p.name for p in self.destination.iterdir())

    def test_stages_every_package_except_the_teaching_example(self):
        files = stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertEqual(len(files), 8)
        self.assertNotIn("braidworks_example-1.2.3.tar.gz", self.staged_names())
        self.assertIn("braidworks-1.2.3-py3-none-any.whl", self.staged_names())

    def test_rehearsal_skips_the_tag_checks(self):
        git(self.root, "tag", "-d", "weaverkit-v1.2.3")
        files = stage_all(self.root, self.artifacts, self.destination)
        self.assertEqual(len(files), 8)

    def test_publishing_requires_main(self):
        with self.assertRaisesRegex(ValueError, "refs/heads/main"):
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/feature")
        self.assertFalse(self.destination.exists())

    def test_missing_tag_is_rejected(self):
        git(self.root, "tag", "-d", "weaverkit-v1.2.3")
        with self.assertRaisesRegex(ValueError, "weaverkit-v1.2.3 is missing"):
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertFalse(self.destination.exists())

    def test_docs_and_tests_may_change_after_the_tag(self):
        package = self.root / "weavers/ncbi_weaver"
        (package / "tests").mkdir()
        (package / "tests/test_x.py").write_text("x = 1\n")
        (package / "CHANGELOG.md").write_text("# Changelog\n")
        (package / "README.md").write_text("# ncbi\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "docs and tests only")
        files = stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertEqual(len(files), 8)

    def test_test_and_lint_settings_may_change_after_the_tag(self):
        # [tool.pytest] and [tool.ruff] never reach an installed package.
        config = self.root / "weavers/ncbi_weaver/pyproject.toml"
        config.write_text(
            config.read_text()
            + '[tool.pytest.ini_options]\nasyncio_default_fixture_loop_scope = "function"\n'
            + "[tool.ruff]\nline-length = 100\n"
        )
        git(self.root, "commit", "-qam", "test settings only")
        files = stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertEqual(len(files), 8)

    def test_a_dependency_change_since_its_tag_is_rejected(self):
        config = self.root / "weavers/ncbi_weaver/pyproject.toml"
        config.write_text(
            config.read_text().replace(
                'version="1.2.3"\n', 'version="1.2.3"\ndependencies=["httpx>=1"]\n'
            )
        )
        git(self.root, "commit", "-qam", "new dependency without a version bump")
        with self.assertRaisesRegex(ValueError, "braidworks-ncbi code changed since"):
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")

    def test_code_changed_since_its_tag_is_rejected(self):
        (self.root / "weavers/ncbi_weaver/src").mkdir()
        (self.root / "weavers/ncbi_weaver/src/extra.py").write_text("x = 1\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "change without a version bump")
        with self.assertRaisesRegex(
            ValueError, "braidworks-ncbi code changed since braidworks-ncbi-v1.2.3"
        ):
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertFalse(self.destination.exists())

    def test_all_problems_are_reported_together(self):
        git(self.root, "tag", "-d", "weaverkit-v1.2.3")
        git(self.root, "tag", "-d", "braidworks-v1.2.3")
        with self.assertRaises(ValueError) as caught:
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertIn("weaverkit-v1.2.3", str(caught.exception))
        self.assertIn("braidworks-v1.2.3", str(caught.exception))

    def test_version_bump_without_its_tag_is_rejected(self):
        project = self.root / "weaverkit/pyproject.toml"
        project.write_text('[project]\nname="weaverkit"\nversion="1.2.4"\n')
        (self.artifacts / "weaverkit-1.2.4-py3-none-any.whl").write_text("x")
        (self.artifacts / "weaverkit-1.2.4.tar.gz").write_text("x")
        git(self.root, "commit", "-qam", "bump")
        with self.assertRaisesRegex(ValueError, "weaverkit-v1.2.4 is missing"):
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")

    def test_missing_artifact_does_not_create_output(self):
        (self.artifacts / "weaverkit-1.2.3.tar.gz").unlink()
        with self.assertRaises(FileNotFoundError):
            stage_all(self.root, self.artifacts, self.destination, ref="refs/heads/main")
        self.assertFalse(self.destination.exists())


if __name__ == "__main__":
    unittest.main()
