"""Fault injection for the silent-failure benchmark (#433)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import benchmark_silent
import silent_inject

URL = "https://reactome.org/ContentService/data/mapping/UniProt/P04637/pathways"
ROWS = [{"stId": "R-HSA-1", "displayName": "a"}, {"stId": "R-HSA-2", "displayName": "b"}]


def apply(fault, body, url=URL, status=200):
    status, _, content = silent_inject.apply_fault(
        {"target": "/data/mapping/", **fault}, url, status, {}, json.dumps(body).encode()
    )
    return status, json.loads(content) if status == 200 else content


class ApplyFault(unittest.TestCase):
    def test_other_urls_are_untouched(self):
        body = json.dumps(ROWS).encode()
        out = silent_inject.apply_fault(
            {"target": "/data/mapping/", "type": "error"}, "https://x/other", 200, {}, body
        )
        self.assertEqual(out, (200, {}, body))

    def test_drop_rename_unwrap(self):
        self.assertEqual(
            apply({"type": "drop", "paths": ["*.stId"]}, ROWS)[1][0], {"displayName": "a"}
        )
        renamed = apply({"type": "rename", "paths": ["*.stId"], "to": "stableId"}, ROWS)[1]
        self.assertEqual(renamed[1], {"stableId": "R-HSA-2", "displayName": "b"})
        entry = {"proteinDescription": {"recommendedName": {"fullName": {"value": "p53"}}}}
        unwrapped = apply(
            {
                "type": "unwrap",
                "key": "value",
                "paths": ["proteinDescription.recommendedName.fullName"],
            },
            entry,
        )[1]
        self.assertEqual(unwrapped["proteinDescription"]["recommendedName"]["fullName"], "p53")

    def test_a_path_absent_from_the_response_is_skipped(self):
        self.assertEqual(apply({"type": "drop", "paths": ["rows.*.x"]}, ROWS)[1], ROWS)

    def test_empty_keeps_the_envelope(self):
        self.assertEqual(apply({"type": "empty"}, ROWS)[1], [])
        page = {"numberOfHits": 3, "results": [1, 2, 3], "pageInfo": {}}
        self.assertEqual(apply({"type": "empty"}, page)[1], {"results": []})

    def test_only_later_pages_fail(self):
        fault = {"type": "later_pages_fail", "param": "page", "first": 1}
        self.assertEqual(apply(fault, ROWS, url=URL + "?page=1")[0], 200)
        self.assertEqual(apply(fault, ROWS, url=URL + "?page=2")[0], 500)
        self.assertEqual(apply(fault, ROWS, url=URL)[0], 200)


class Keys(unittest.TestCase):
    def test_query_and_comma_list_order_do_not_matter(self):
        a = silent_inject._key("GET", "https://H/terms/GO:2,GO:1?b=2&a=1", None)
        b = silent_inject._key("GET", "https://h/terms/GO:1,GO:2?a=1&b=2", None)
        self.assertEqual(a, b)


class Classify(unittest.TestCase):
    def run_(self, value, signals=(), raised=None):
        return {"applicable": True, "value": value, "signals": list(signals), "raised": raised}

    def test_outcomes(self):
        truth = ["a", "b", "c"]
        classify = benchmark_silent.classify
        self.assertEqual(classify(self.run_(truth), truth, None), "unaffected")
        self.assertEqual(classify(self.run_(["a"]), truth, None), "silent")
        self.assertEqual(classify(self.run_([]), truth, None), "silent")
        self.assertEqual(classify(self.run_(["a", "z"]), truth, None), "wrong")
        self.assertEqual(classify(self.run_(None, raised="HTTPError"), truth, None), "reported")

    def test_a_signal_given_every_time_does_not_count(self):
        baseline = self.run_(25, ["page: 25 of 1043"])
        classify = benchmark_silent.classify
        self.assertEqual(classify(self.run_(0, ["page: 25 of 1043"]), 1043, baseline), "silent")
        self.assertEqual(
            classify(self.run_(25, ["page: 25 of 1043"]), 1043, baseline), "unaffected"
        )
        self.assertEqual(classify(self.run_(0, ["status: error"]), 1043, baseline), "reported")


if __name__ == "__main__":
    unittest.main()


class MutateFaultTests(unittest.TestCase):
    """#530: a seeded random mutation of the n-th response a target matches."""

    def setUp(self):
        silent_inject.STATE["faulted"] = 0
        silent_inject.STATE["seen"] = {}

    def _call(self, fault, url="https://x/api/a"):
        body = json.dumps({"results": [{"id": 1}, {"id": 2}]}).encode()
        return silent_inject.apply_fault(
            fault, url, 200, {"content-type": "application/json"}, body
        )

    def test_only_the_chosen_occurrence_is_mutated_the_same_way_every_time(self):
        fault = {"type": "mutate", "kind": "status", "seed": 4, "nth": 1, "target": "x/api"}
        first, second = self._call(fault), self._call(fault)
        self.assertEqual(first[0], 200)
        self.assertNotEqual(second[0], 200)
        silent_inject.STATE["seen"] = {}
        self._call(fault)
        self.assertEqual(self._call(fault)[0], second[0])  # same seed, same mutation
        self.assertEqual(silent_inject.STATE["faulted"], 2)
