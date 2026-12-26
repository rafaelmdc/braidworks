"""Drift log: one result per source from a Live E2E log (#436)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live_log

P = "live\tUNKNOWN STEP\t2026-12-07T18:19:47.1197745Z "
ROOT = "/home/runner/work/braidworks/braidworks"
# Shape of `gh run view --log` for the Live E2E job (abridged from run 47889197918).
LOG = "\n".join(
    [
        f"{P}make[1]: Entering directory '{ROOT}/weavers/agora_weaver'",
        f"{P}58 passed in 2.85s",
        f"{P}make[1]: Leaving directory '{ROOT}/weavers/agora_weaver'",
        f"{P}make[1]: Entering directory '{ROOT}/weavers/bacdive_weaver'",
        (
            f"{P}SKIPPED [1] tests/test_e2e_live.py:20: upstream BacDive unreachable "
            "(green-light if expected: ReadTimeout)"
        ),
        f"{P}71 passed, 1 skipped in 85.54s (0:01:25)",
        f"{P}make[1]: Leaving directory '{ROOT}/weavers/bacdive_weaver'",
        f"{P}make[1]: Entering directory '{ROOT}/weavers/gtdb_weaver'",
        f"{P}E       AssertionError: an organism failed to place on the tree",
        f"{P}1 failed, 95 passed in 73.33s (0:01:13)",
        f"{P}make[1]: Leaving directory '{ROOT}/weavers/gtdb_weaver'",
    ]
)


class ParseTests(unittest.TestCase):
    def test_one_result_per_source(self):
        rows = {r["source"]: r for r in live_log.parse(LOG, ["agora", "bacdive", "gtdb", "ncbi"])}
        self.assertEqual(rows["agora"]["result"], "passed")
        self.assertEqual(rows["agora"]["passed"], 58)
        self.assertEqual(rows["bacdive"]["result"], "unavailable")
        self.assertEqual(rows["bacdive"]["skipped"], 1)
        self.assertEqual(rows["gtdb"]["result"], "failed")
        self.assertIn("failed to place on the tree", rows["gtdb"]["detail"])
        self.assertEqual(rows["ncbi"]["result"], "not run")


class LogTests(unittest.TestCase):
    def test_rerecording_a_run_replaces_its_rows_and_summary_counts_fix_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "live-runs.tsv"
            fail = LOG
            fixed = LOG.replace("1 failed, 95 passed", "96 passed").replace("E       ", "")
            live_log.write_rows([], path)
            for run_id, day, text in (("1", "2026-11-09", fail), ("2", "2026-11-16", fixed)):
                rows = [r for r in live_log.read_log(path) if r["run_id"] != run_id]
                rows += [{"run_date": day, "run_id": run_id, "commit": "abc", **r}
                         for r in live_log.parse(text, ["gtdb"])]  # fmt: skip
                live_log.write_rows(rows, path)
            live_log.write_rows(live_log.read_log(path), path)  # idempotent
            rows = live_log.read_log(path)
            self.assertEqual([r["result"] for r in rows], ["failed", "passed"])
            table = live_log.summary(rows)
            self.assertIn("| gtdb | 2 | 1 | 1 | 0 | 0 | 1 | 7 |", table)


if __name__ == "__main__":
    unittest.main()


class WatchVerdictTests(unittest.TestCase):
    """The upstream watch's verdicts land in the same rows (#456)."""

    def test_verdicts_and_finding_keys_fill_the_run_rows(self):
        import json

        watch = {
            "verdicts": [
                {"source": "bacdive", "backend": "api", "verdict": "healthy", "row": 10,
                 "findings": []},
                {"source": "gtdb", "backend": "api", "verdict": "broke", "row": 2,
                 "findings": [
                     {"detector": "known-answer", "kind": "answer-failed", "path": ""},
                     {"detector": "shape", "kind": "removed", "path": "rows[].name"},
                     {"detector": "shape", "kind": "removed", "path": "rows[].rank"},
                 ]},
            ]
        }  # fmt: skip
        with tempfile.TemporaryDirectory() as tmp:
            log, report = Path(tmp) / "live-runs.tsv", Path(tmp) / "watch.json"
            report.write_text(json.dumps(watch))
            live_log.add_run(LOG, "9", "2026-12-21", "abc1234", log)
            live_log.add_verdicts(report, "9", log)
            rows = {r["source"]: r for r in live_log.read_log(log)}
        self.assertEqual(rows["gtdb"]["verdict"], "broke")
        self.assertEqual(rows["gtdb"]["finding_keys"], "known-answer:answer-failed shape:removed")
        self.assertEqual(rows["bacdive"]["verdict"], "healthy")
        self.assertEqual(rows["agora"]["verdict"], "")  # no API backend: no verdict


class SubtestCountTests(unittest.TestCase):
    def test_a_summary_with_subtests_is_read(self):
        # NCBI's suite uses subtests: two-word counts broke the pattern, so it read 0 passed
        line = "296 passed, 1 skipped, 10 subtests passed in 189.02s (0:03:09)"
        log = "\n".join([
            f"{P}make[1]: Entering directory '{ROOT}/weavers/ncbi_weaver'",
            f"{P}{line}",
            f"{P}make[1]: Leaving directory '{ROOT}/weavers/ncbi_weaver'",
        ])  # fmt: skip
        (row,) = live_log.parse(log, ["ncbi"])
        self.assertEqual((row["result"], row["passed"], row["skipped"]), ("passed", 296, 1))
