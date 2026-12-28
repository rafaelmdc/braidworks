"""The fuzz benchmark's outcome rules (#530)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import benchmark_fuzz as bf

OK = {"status": "resolved", "missing": [], "values": 7157}


class InputOutcomeTests(unittest.TestCase):
    def test_outcomes(self):
        self.assertEqual(bf._input_outcome(OK, OK, False), "same")
        self.assertEqual(bf._input_outcome(OK, None, True), "crash")
        self.assertEqual(bf._input_outcome(OK, None, False), "dropped")
        self.assertEqual(bf._input_outcome(OK, {**OK, "values": 1}, False), "different")
        self.assertEqual(bf._input_outcome(OK, {**OK, "status": "review"}, False), "review")
        self.assertEqual(bf._input_outcome(OK, {**OK, "status": "error"}, False), "error")
        unresolved = {"status": "unresolved", "missing": ["x"], "values": None}
        self.assertEqual(bf._input_outcome(OK, unresolved, False), "unresolved")
        # resolved where the clean input was not: an answer nobody asked for
        self.assertEqual(bf._input_outcome(unresolved, OK, False), "different")


class ResponseOutcomeTests(unittest.TestCase):
    BASE: ClassVar[dict] = {"signals": ["warning: usual"], "values": {"f": ["a", "b"]}}

    def run_(self, **changes):
        run = {"crashed": False, "unrecorded": [], "faulted": 1, "signals": ["warning: usual"],
               "values": {"f": ["a", "b"]}}  # fmt: skip
        return bf._response_outcome(self.BASE, {**run, **changes})

    def test_outcomes(self):
        self.assertEqual(self.run_(), "unaffected")
        self.assertEqual(self.run_(crashed=True), "crash")
        self.assertEqual(self.run_(unrecorded=["GET x"]), "invalid")
        self.assertEqual(self.run_(faulted=0), "not exercised")
        self.assertEqual(self.run_(signals=["warning: usual", "error: x"]), "reported")
        self.assertEqual(self.run_(values={"f": ["a"]}), "silent")
        self.assertEqual(self.run_(values={"f": None}), "silent")
        self.assertEqual(self.run_(values={"f": ["a", "z"]}), "wrong")


if __name__ == "__main__":
    unittest.main()
