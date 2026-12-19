"""Baseline shapes: merged over samples, and diffed without false alarms (#456)."""

from __future__ import annotations

from braidworks.core.observe import shape_of
from weaverkit.watch.shapes import baseline_shape, diff_shapes


def _diff(baseline_values, observed_values):
    baseline = baseline_shape([shape_of(v) for v in baseline_values])
    observed = baseline_shape([shape_of(v) for v in observed_values])
    return sorted((c.kind, c.path) for c in diff_shapes(baseline, observed))


def test_required_means_present_in_every_sample():
    shape = baseline_shape([shape_of({"a": 1, "b": 2}), shape_of({"a": 3})])
    assert shape["required"] == ["a"]


def test_the_same_structure_with_other_values_is_no_change():
    assert _diff([{"name": "p53", "len": 393}], [{"name": "BRCA1", "len": 1863}]) == []


def test_a_removed_field_is_breaking():
    assert _diff([{"name": "x", "rank": "species"}], [{"name": "x"}]) == [("removed", "rank")]


def test_an_optional_field_going_missing_is_not_a_change():
    # rank appeared in only one of the baseline samples: it was never required
    assert _diff([{"name": "x", "rank": "s"}, {"name": "y"}], [{"name": "z"}]) == []


def test_a_retyped_field_is_breaking():
    assert _diff([{"len": 393}], [{"len": "393"}]) == [("retyped", "len")]


def test_an_added_field_is_additive():
    assert _diff([{"name": "x"}], [{"name": "x", "extra": True}]) == [("added", "extra")]


def test_null_becoming_a_value_is_additive_not_retyped():
    assert _diff([{"site": None}], [{"site": "PDBe"}]) == [("widened", "site")]


def test_an_empty_list_in_the_baseline_knows_nothing_about_its_items():
    assert _diff([{"hits": []}], [{"hits": [{"id": 1}]}]) == []


def test_changes_inside_lists_and_maps_have_paths():
    assert _diff([{"rows": [{"id": 1, "name": "a"}]}], [{"rows": [{"id": 1}]}]) == [
        ("removed", "rows[].name")
    ]
    assert _diff([{"P04637": {"n": 1}}], [{"Q9Y6K9": {"n": "1"}}]) == [("retyped", "{*}.n")]


def test_an_object_turning_into_a_list_is_breaking():
    assert _diff([{"result": {"id": 1}}], [{"result": [{"id": 1}]}]) == [("retyped", "result")]
