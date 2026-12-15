"""One shared way for a backend to answer a batch: each distinct input once (#449)."""

from __future__ import annotations

from braidworks.core.backend_support import Answer, answer_each


def test_each_distinct_input_is_looked_up_once_in_order():
    calls = []

    def lookup(key):
        calls.append(key)
        return Answer(values={"name": f"n{key}"})

    queries = [{"id": 1}, {"id": 2}, {"id": 1}]
    records = answer_each(queries, key=lambda q: q["id"], lookup=lookup)
    assert calls == [1, 2]
    assert [r.values["name"] for r in records] == ["n1", "n2", "n1"]
    assert [r.query for r in records] == queries
    assert all(r.found for r in records)


def test_none_is_a_miss_and_an_exception_is_an_error_for_that_input_only():
    def lookup(key):
        if key == "missing":
            return None
        if key == "broken":
            raise ValueError("row unreadable")
        return Answer(values={"x": 1}, warnings=("partial coverage",))

    found, missing, broken = answer_each(
        [{"k": "ok"}, {"k": "missing"}, {"k": "broken"}], key=lambda q: q["k"], lookup=lookup
    )
    assert found.found and found.warnings == ("partial coverage",)
    assert not missing.found and missing.error is None
    assert not broken.found and "row unreadable" in broken.error
