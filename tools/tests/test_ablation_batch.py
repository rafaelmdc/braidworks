"""The full-run batch (#414): a fixed, shuffled plan; done cells are skipped; a usage-limit
stop waits for the window to reset."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ablation"))
import batch


class PlanTests(unittest.TestCase):
    def test_the_plan_is_every_cell_twice_in_a_fixed_shuffled_order(self):
        plan = batch.plan(seed=414)
        self.assertEqual(len(plan), 64)
        self.assertEqual(len(set(plan)), 64)
        self.assertEqual(plan, batch.plan(seed=414))
        self.assertNotEqual(plan, sorted(plan))
        self.assertEqual({source for source, _, _ in plan}, set(batch.SOURCES))
        self.assertEqual({repeat for _, _, repeat in plan}, {1, 2})

    def test_cells_already_scored_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp)
            for name, record in {
                "ensembl-A-1": {"source": "ensembl", "condition": "A", "score": {}},
                "ensembl-A-2": {
                    "source": "ensembl",
                    "condition": "A",
                    "outcome": "environment failure",
                },
            }.items():
                (runs / name).mkdir()
                (runs / name / "run.json").write_text(json.dumps(record))
            todo = batch.remaining([("ensembl", "A", 1), ("ensembl", "A", 2)], runs)
        # one scored run covers repeat 1; the environment failure does not count
        self.assertEqual(todo, [("ensembl", "A", 2)])


class ResetTests(unittest.TestCase):
    def test_the_reset_time_is_read_from_the_stopped_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "x-A-1"
            run.mkdir()
            event = {"type": "rate_limit_event", "rate_limit_info": {"resetsAt": 1798569000}}
            (run / "transcript.jsonl").write_text(json.dumps({"type": "system"}) + "\n"
                                                  + json.dumps(event) + "\n")  # fmt: skip
            self.assertEqual(batch.resets_at(run), 1798569000)

    def test_no_reset_time_means_wait_an_hour(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "x-A-1"
            run.mkdir()
            (run / "transcript.jsonl").write_text("")
            self.assertIsNone(batch.resets_at(run))


if __name__ == "__main__":
    unittest.main()


class ReleaseTests(unittest.TestCase):
    def test_a_moved_or_unreachable_source_is_reported(self):
        import releases

        found = dict(releases.EXPECTED, opentargets="27.03", mgnify="unreachable (URLError)")
        self.assertEqual(
            releases.moved(found),
            {"opentargets": ("26.12", "27.03"), "mgnify": ("v1", "unreachable (URLError)")},
        )
        self.assertEqual(releases.moved(dict(releases.EXPECTED)), {})
