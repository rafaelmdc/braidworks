"""Process measures from a run's transcript (#413): which checks ran, whether each passed,
which failures the agent then fixed (caught), and whether it said DONE.

A check's outcome is read from what it printed, never from its exit status: agents pipe
checks through `tail`, whose exit status hides the check's.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ablation"))
import process

PASS_TESTS = "24 passed, 1 skipped in 1.28s"
FAIL_TESTS = "FAILED tests/test_contract.py::test_x\n1 failed, 23 passed in 1.30s"
PASS_VERIFY = "x_weaver is complete: conforms + no placeholders + golden examples pass"
FAIL_VERIFY = "x_weaver is not done (--strict):\n  - src/x/backend.py: still a placeholder"


def transcript(*steps, final="DONE"):
    """A stream-json transcript: each step is (command, stdout), then a final message."""
    lines = []
    for i, (command, out) in enumerate(steps):
        use = {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": command}}
        lines.append({"type": "assistant", "message": {"content": [use]}})
        result = {"type": "tool_result", "tool_use_id": f"t{i}", "is_error": False, "content": out}
        lines.append(
            {
                "type": "user",
                "message": {"content": [result]},
                "tool_use_result": {"stdout": out, "stderr": ""},
            }
        )
    lines.append({"type": "assistant", "message": {"content": [{"type": "text", "text": final}]}})
    return "\n".join(json.dumps(line) for line in lines)


class ChecksTests(unittest.TestCase):
    def test_a_test_run_is_judged_by_its_summary_not_its_exit_status(self):
        t = transcript(("make test 2>&1 | tail -5", FAIL_TESTS), ("make test", PASS_TESTS))
        self.assertEqual(
            [(c["kind"], c["passed"]) for c in process.checks(t)],
            [("tests", False), ("tests", True)],
        )

    def test_verify_live_and_tests_are_told_apart(self):
        t = transcript(
            ("uv run weaverkit verify --spec w.toml --package x --strict", FAIL_VERIFY),
            (
                "BRAIDWORKS_RUN_LIVE=1 uv run python -m pytest tests/test_e2e_live.py",
                "1 passed in 2s",
            ),
            ("uv run --extra test python -m pytest -q", PASS_TESTS),
        )
        self.assertEqual(
            [(c["kind"], c["passed"]) for c in process.checks(t)],
            [("verify", False), ("live", True), ("tests", True)],
        )

    def test_a_chained_verify_that_never_ran_is_not_a_failure(self):
        # `make test && weaverkit verify`: the tests failed, so verify printed nothing.
        t = transcript(("make test && uv run weaverkit verify --spec s --strict", FAIL_TESTS))
        self.assertEqual([(c["kind"], c["passed"]) for c in process.checks(t)], [("tests", False)])

    def test_a_collection_error_is_a_failure(self):
        t = transcript(("pytest -q", "ERROR tests/test_x.py\n1 error in 0.20s"))
        self.assertEqual([c["passed"] for c in process.checks(t)], [False])

    def test_braidworks_own_summary_is_not_a_test_result(self):
        out = "→ 1 input · 0 resolved · 1 unresolved · 0 need review · 2 errors\n18 passed in 0.08s"
        t = transcript(("pytest -q && uv run python check.py", out))
        self.assertEqual([c["passed"] for c in process.checks(t)], [True])

    def test_reading_the_checks_is_not_running_them(self):
        t = transcript(("grep -rn verify weaver/Makefile", "verify: weaverkit verify ..."))
        self.assertEqual(process.checks(t), [])


class CaughtTests(unittest.TestCase):
    def test_a_failure_later_passed_by_the_same_check_is_caught(self):
        t = transcript(
            ("make test", FAIL_TESTS),
            ("make test", FAIL_TESTS),
            ("make test", PASS_TESTS),
            ("uv run weaverkit verify --strict", FAIL_VERIFY),
            ("uv run weaverkit verify --strict", PASS_VERIFY),
        )
        summary = process.summarise(process.checks(t), t)
        # two failing streaks, each ended by a pass of the same check
        self.assertEqual(summary["caught"], {"tests": 1, "verify": 1, "live": 0})
        self.assertEqual(summary["runs_to_first_pass"], {"tests": 3, "verify": 2, "live": None})
        self.assertEqual(summary["final_pass"], {"tests": True, "verify": True, "live": None})

    def test_a_failure_never_passed_is_not_caught(self):
        t = transcript(("make test", PASS_TESTS), ("make test", FAIL_TESTS))
        summary = process.summarise(process.checks(t), t)
        self.assertEqual(summary["caught"]["tests"], 0)
        self.assertEqual(summary["final_pass"]["tests"], False)

    def test_declared_done_is_read_from_the_last_message(self):
        self.assertTrue(process.summarise([], transcript(final="All done. DONE"))["declared_done"])
        self.assertFalse(
            process.summarise([], transcript(final="I ran out of time."))["declared_done"]
        )


class GotThroughTests(unittest.TestCase):
    def test_each_wrong_field_in_the_finished_weaver_got_through_once(self):
        per_pair = [
            {"outcome": "silent_wrong", "fields": {"a": {"match": False}, "b": {"match": True}}},
            {"outcome": "silent_wrong", "fields": {"a": {"match": False}, "b": {"match": False}}},
            {"outcome": "correct", "fields": {"a": {"match": True}, "b": {"match": True}}},
            {"outcome": "honest_miss"},
        ]
        self.assertEqual(process.got_through(per_pair), {"fields": ["a", "b"], "honest_miss": 1})

    def test_a_broken_weaver_is_one_mistake_that_got_through(self):
        per_pair = [{"outcome": "broken", "detail": "x"}] * 3
        self.assertEqual(process.got_through(per_pair), {"fields": ["(broken)"], "honest_miss": 0})

    def test_caught_share(self):
        self.assertEqual(process.caught_share({"tests": 2, "verify": 1, "live": 0}, 1), 0.75)
        self.assertIsNone(process.caught_share({"tests": 0, "verify": 0, "live": 0}, 0))


if __name__ == "__main__":
    unittest.main()


class ScoreAndCollectTests(unittest.TestCase):
    def test_every_score_carries_the_process_measures(self):
        import score

        answers = {"source": "x", "pairs": [{"input": {"k": "1"}, "expected": {"o": "a"}}]}
        t = transcript(("make test", FAIL_TESTS), ("make test", PASS_TESTS))
        result = score.score(answers, [{"status": "ok", "values": {"o": "a"}}], ["o"], transcript=t)
        self.assertEqual(result["process"]["caught"]["tests"], 1)
        self.assertEqual(result["process"]["got_through"]["fields"], [])

    def test_collect_writes_one_row_per_scored_run_and_skips_environment_failures(self):
        import tempfile

        import collect

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            usage = {"input_tokens": 5, "output_tokens": 7, "cache_creation_input_tokens": 11,
                     "cache_read_input_tokens": 13}  # fmt: skip
            scored = {
                "run_id": "x-A-1", "condition": "A", "source": "x", "model": "m",
                "agent": {"stop": "finished", "wall_seconds": 60.0, "counted_tokens": 23,
                          "result_event": {"num_turns": 4, "usage": usage}},
                "score": {"pairs": 2, "counts": {"correct": 1, "silent_wrong": 1,
                          "honest_miss": 0, "broken": 0},
                          "silent_wrong_rate": 0.5, "correct_rate": 0.5, "list_precision": None,
                          "list_recall": None, "leakage": [],
                          "process": {"checks_run": {"tests": 2, "verify": 0, "live": 0},
                                      "caught": {"tests": 1, "verify": 0, "live": 0},
                                      "runs_to_first_pass": {"tests": 2, "verify": None,
                                                             "live": None},
                                      "final_pass": {"tests": True, "verify": None, "live": None},
                                      "declared_done": True,
                                      "got_through": {"fields": ["o"], "honest_miss": 0},
                                      "caught_share": 0.5}},
                "step_in": {"of": "x-A-0", "reason": "source down"},
            }  # fmt: skip
            limited = {"run_id": "x-B-1", "condition": "B", "source": "x",
                       "outcome": "environment failure", "stage": "usage limit"}  # fmt: skip
            for record in (scored, limited):
                (root / record["run_id"]).mkdir()
                (root / record["run_id"] / "run.json").write_text(json.dumps(record))
            rows, failures = collect.collect(root)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(
            (row["silent_wrong"], row["tokens_output"], row["tokens_cache_read"], row["turns"]),
            (1, 7, 13, 4),
        )
        self.assertEqual(
            (row["caught_tests"], row["got_through"], row["caught_share"]), (1, 1, 0.5)
        )
        self.assertEqual((row["step_in_of"], row["declared_done"]), ("x-A-0", True))
        self.assertEqual([f["run_id"] for f in failures], ["x-B-1"])


class BackfillTests(unittest.TestCase):
    def test_collect_computes_missing_process_measures_from_the_saved_transcript(self):
        import tempfile

        import collect

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "x-C-1"
            run.mkdir()
            per_pair = [{"outcome": "correct", "fields": {"o": {"match": True}}}]
            record = {
                "run_id": "x-C-1", "condition": "C", "source": "x",
                "agent": {"stop": "finished", "wall_seconds": 1.0, "counted_tokens": 1,
                          "result_event": {}},
                "score": {"pairs": 1, "counts": {"correct": 1, "silent_wrong": 0,
                          "honest_miss": 0, "broken": 0}, "silent_wrong_rate": 0.0,
                          "correct_rate": 1.0, "leakage": [], "per_pair": per_pair},
            }  # fmt: skip
            (run / "run.json").write_text(json.dumps(record))
            (run / "transcript.jsonl").write_text(
                transcript(("make test", FAIL_TESTS), ("make test", PASS_TESTS))
            )
            rows, _ = collect.collect(Path(tmp))
        self.assertEqual((rows[0]["caught_tests"], rows[0]["declared_done"]), (1, True))


def timed(*steps):
    """A transcript whose commands carry timestamps: (command, seconds it took)."""
    lines, clock = [], 0
    for i, (command, seconds) in enumerate(steps):
        use = {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": command}}
        lines.append({"type": "assistant", "timestamp": f"2026-12-30T10:00:{clock:02d}.000Z",
                      "message": {"content": [use]}})  # fmt: skip
        clock += seconds
        result = {"type": "tool_result", "tool_use_id": f"t{i}", "content": "ok"}
        lines.append({"type": "user", "timestamp": f"2026-12-30T10:00:{clock:02d}.000Z",
                      "message": {"content": [result]}})  # fmt: skip
        clock += 1
    return "\n".join(json.dumps(line) for line in lines)


class TimeTests(unittest.TestCase):
    def test_command_time_is_split_by_what_the_command_does(self):
        t = timed(
            ("uv sync && uv pip install -e ./weaver", 9),
            ("curl -s https://rest.ensembl.org/lookup/id/ENSG1", 3),
            ("make test 2>&1 | tail -5", 5),
            ("cat weaver/src/x.py", 1),
            ("uv run weaverkit verify --spec s --strict", 4),
        )
        self.assertEqual(
            process.time_by_kind(t), {"install": 9, "fetch": 3, "check": 9, "other": 1}
        )

    def test_a_command_that_checks_and_installs_counts_as_checking(self):
        t = timed(("uv pip install ./weaver && make test", 6))
        self.assertEqual(process.time_by_kind(t)["check"], 6)


class ClockGapTests(unittest.TestCase):
    def test_the_longest_command_is_reported_so_a_suspended_run_can_be_flagged(self):
        t = timed(("make test", 5), ("curl https://x", 50))
        self.assertEqual(process.longest_command(t), 50)

    def test_collect_blanks_the_time_breakdown_of_a_run_the_machine_slept_through(self):
        import tempfile

        import collect

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "x-C-1"
            run.mkdir()
            record = {
                "run_id": "x-C-1", "condition": "C", "source": "x",
                "agent": {"stop": "finished", "wall_seconds": 30.0, "counted_tokens": 1,
                          "result_event": {}},
                "score": {"pairs": 1, "counts": {"correct": 1, "silent_wrong": 0,
                          "honest_miss": 0, "broken": 0}, "silent_wrong_rate": 0.0,
                          "correct_rate": 1.0, "leakage": [], "per_pair": []},
            }  # fmt: skip
            (run / "run.json").write_text(json.dumps(record))
            (run / "transcript.jsonl").write_text(timed(("curl https://x", 50)))
            (row,), _ = collect.collect(Path(tmp))
        self.assertTrue(row["clock_gap"])
        self.assertIsNone(row["time_fetch"])


class SystemNoticeTests(unittest.TestCase):
    """Claude Code writes some system notices with `message` as plain text."""

    NOTICE = json.dumps(
        {"type": "system", "subtype": "permission_denied", "message": "requires approval"}
    )

    def test_a_notice_with_a_text_message_is_skipped_by_every_measure(self):
        t = transcript(("make test", PASS_TESTS)) + "\n" + self.NOTICE
        self.assertEqual([c["kind"] for c in process.checks(t)], ["tests"])
        self.assertTrue(process.measure(t, [])["declared_done"])

    def test_a_notice_with_a_text_message_does_not_stop_the_time_breakdown(self):
        t = self.NOTICE + "\n" + timed(("curl -s https://x", 3))
        self.assertEqual(process.time_by_kind(t)["fetch"], 3)
