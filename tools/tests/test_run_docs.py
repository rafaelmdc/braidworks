"""The docs' code blocks are run, and a block that stops working is reported (#460)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gen_readme_example as example
import run_docs


def _fence(lang: str, code: str) -> str:
    return f"```{lang}\n{code}\n```\n"


def _run(text: str, *, live: bool = False) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        page = Path(tmp) / "page.md"
        page.write_text(text, encoding="utf-8")
        return run_docs.run_page(page, Path(tmp) / "data", live=live)


class ReadingTests(unittest.TestCase):
    def test_install_lines_are_left_out_and_other_languages_ignored(self):
        text = _fence("bash", "git clone x\ncd braidworks\nuv sync --all-extras\necho hi")
        (block,) = run_docs.blocks(text + _fence("text", "not code"))
        self.assertEqual(block.code, "echo hi\n")

    def test_python_after_a_live_block_is_live_too(self):
        text = (
            _fence("python", "x = 1") + _fence("python", 'r = bw.get("P1")') + _fence("python", "r")
        )
        self.assertEqual([b.live for b in run_docs.blocks(text)], [False, True, True])

    def test_a_skip_needs_a_reason_and_a_typo_is_an_error(self):
        for comment in ("<!-- run: skip -->", "<!-- run: skip: -->", "<!-- run: skp: x -->"):
            with self.assertRaises(run_docs.DocsError):
                run_docs.blocks(comment + "\n" + _fence("bash", "false"))

    def test_a_comment_applies_to_the_next_block_only(self):
        text = "<!-- run: skip: why -->\n" + _fence("bash", "a") + _fence("bash", "b")
        self.assertEqual([b.skip for b in run_docs.blocks(text)], ["why", ""])


class RunningTests(unittest.TestCase):
    def test_a_page_shares_its_folder_and_its_python_variables(self):
        text = (
            "<!-- run: first\nprintf 'a\\n' > in.txt\n-->\n"
            + _fence("python", 'text = open("in.txt").read()')
            + _fence("python", 'open("out.txt", "w").write(text * 2)\ntext')
            + _fence("bash", 'test "$(wc -l < out.txt)" -eq 2')
        )
        self.assertEqual(_run(text), [])

    def test_a_saved_block_can_be_used_by_a_later_one(self):
        text = "<!-- run: save hi.py -->\n" + _fence("python", "print('hi')")
        self.assertEqual(_run(text + _fence("bash", "uv run python hi.py | grep hi")), [])

    def test_a_failing_block_is_reported_with_its_line(self):
        (problem,) = _run("Title\n\n" + _fence("bash", "echo no >&2; exit 3"))
        self.assertIn("page.md:3 (bash): exit 3", problem)
        self.assertIn("no", problem)
        (problem,) = _run(_fence("python", "1 / 0"))
        self.assertIn("ZeroDivisionError", problem)

    def test_an_early_command_failing_fails_the_block(self):
        self.assertEqual(len(_run(_fence("bash", "false\ntrue"))), 1)
        self.assertEqual(len(_run(_fence("bash", "false | true"))), 1)


class OfflineCheckTests(unittest.TestCase):
    GET = "uv run braidworks get P04637 --have protein.query "

    def test_a_good_query_passes_without_running(self):
        self.assertEqual(
            _run(_fence("bash", self.GET + "\\\n  --want structure.pdb.ids > x.tsv")), []
        )

    def test_a_renamed_option_is_caught(self):
        (problem,) = _run(_fence("bash", self.GET + "--want protein.name --formt tsv"))
        self.assertIn("--formt", problem)

    def test_a_field_nothing_provides_is_caught_in_both_languages(self):
        (problem,) = _run(_fence("bash", self.GET + "--want protein.nam"))
        self.assertIn("no route", problem)
        (problem,) = _run(
            _fence("python", 'bw.get("P1", have="protein.query", want=["protein.nam"])')
        )
        self.assertIn("no route", problem)

    def test_python_that_does_not_compile_is_caught(self):
        (problem,) = _run(_fence("python", "bw.get("))
        self.assertIn("does not compile", problem)


class _Items(list):
    total = 321


def _result(status: str = "resolved"):
    row = {"input": "TP53", "status": status, "missing": []}
    return SimpleNamespace(rows=[{**row, **{f: _Items(["first", "b"]) for f in example.COLUMNS}}])


class ReadmeExampleTests(unittest.TestCase):
    def test_the_table_gives_the_first_item_and_the_full_size(self):
        text = example.section(_result(), date(2026, 12, 5))
        self.assertIn("on 5 December 2026", text)
        self.assertIn("| TP53 | `first`<br>321 structures |", text)

    def test_an_incomplete_run_never_reaches_the_readme(self):
        with self.assertRaises(ValueError):
            example.table(_result("error"))

    def test_the_readme_asks_for_the_fields_in_the_table(self):
        readme = example.README.read_text(encoding="utf-8")
        for field in example.COLUMNS:
            self.assertIn(f'"{field}"', example.example_code(readme))
        self.assertEqual(len(example.rows(example.current(readme))), 4)


class OfflineNetworkTests(unittest.TestCase):
    def test_offline_doctor_and_setup_list_ask_nobody(self):
        import subprocess

        # `command braidworks ARGS` would run the real program; print ARGS instead
        script = run_docs._PRELUDE + 'command() { shift; echo "$@"; }\n'
        cases = (
            ("braidworks setup --list", "setup --list --offline"),
            ("braidworks doctor", "doctor --offline"),
            ("braidworks setup ncbi", "setup ncbi --yes"),
        )
        for line, want in cases:
            done = subprocess.run(
                ["bash", "-c", script + line], capture_output=True, text=True, check=True,
                env={"PATH": "/usr/bin:/bin", "DOCS_OFFLINE": "1"},
            )  # fmt: skip
            self.assertEqual(done.stdout.strip(), want)


if __name__ == "__main__":
    unittest.main()
