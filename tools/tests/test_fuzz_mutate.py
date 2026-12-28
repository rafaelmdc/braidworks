"""Seeded mutations for the fuzz benchmark (#530): messy inputs and broken upstream
responses, reproducible from a seed."""

from __future__ import annotations

import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fuzz_mutate as fm


class TextMutationTests(unittest.TestCase):
    def test_every_kind_changes_the_value_and_is_reproducible(self):
        for kind in fm.TEXT_KINDS:
            with self.subTest(kind=kind):
                a = fm.mutate_text("Escherichia coli", kind, random.Random(7))
                b = fm.mutate_text("Escherichia coli", kind, random.Random(7))
                self.assertEqual(a, b)
                self.assertNotEqual(a, "Escherichia coli")

    def test_kinds_do_what_they_say(self):
        r = lambda: random.Random(1)
        self.assertEqual(fm.mutate_text("TP53", "case", r()).upper(), "TP53")
        self.assertEqual(fm.mutate_text("TP53", "whitespace", r()).strip(), "TP53")
        self.assertEqual(
            fm.mutate_text("TP53", "invisible", r()).translate(fm.INVISIBLE_STRIP), "TP53"
        )
        self.assertTrue(any(ord(c) > 127 for c in fm.mutate_text("coli", "lookalike", r())))
        self.assertTrue("TP53".startswith(fm.mutate_text("TP53", "truncate", r())))
        self.assertNotIsInstance(fm.mutate_text("TP53", "wrong_type", r()), str)
        self.assertEqual(fm.mutate_text("SEPT2", "excel", r()), "2-Sep")


class ResponseMutationTests(unittest.TestCase):
    BODY = json.dumps({"results": [{"id": "P1", "name": "a"}, {"id": "P2", "name": "b"}],
                       "total": 2})  # fmt: skip

    def _apply(self, kind, seed=3):
        return fm.mutate_response(200, "application/json", self.BODY, kind, random.Random(seed))

    def test_every_kind_changes_the_response_and_is_reproducible(self):
        for kind in fm.RESPONSE_KINDS:
            with self.subTest(kind=kind):
                self.assertEqual(self._apply(kind), self._apply(kind))
                self.assertNotEqual(self._apply(kind), (200, "application/json", self.BODY))

    def test_json_kinds_keep_valid_json_and_the_rest_do_not(self):
        for kind in ("drop", "rename", "retype", "truncate_list", "nest", "null"):
            with self.subTest(kind=kind):
                status, _, body = self._apply(kind)
                self.assertEqual(status, 200)
                json.loads(body)
        self.assertRaises(json.JSONDecodeError, json.loads, self._apply("malformed")[2])
        self.assertNotEqual(self._apply("content_type")[1], "application/json")
        self.assertNotEqual(self._apply("status")[0], 200)

    def test_a_list_is_shortened_not_emptied_when_it_has_two_or_more(self):
        body = json.loads(self._apply("truncate_list")[2])
        self.assertEqual(len(body["results"]), 1)


if __name__ == "__main__":
    unittest.main()
