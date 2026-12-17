"""copy_json: a fast deep copy for plain JSON data (#454)."""

from copy import deepcopy

from braidworks.core.cache_codec import copy_json


def test_copy_json_equals_deepcopy_and_shares_no_containers():
    data = {"a": [1, 2.5, {"b": None, "c": [True, "x"]}], "t": (1, [2]), "e": {}}
    copied = copy_json(data)
    assert copied == deepcopy(data)
    copied["a"][2]["c"].append("y")
    copied["t"][1].append(3)
    assert data == {"a": [1, 2.5, {"b": None, "c": [True, "x"]}], "t": (1, [2]), "e": {}}
    assert copied["e"] is not data["e"]


def test_copy_json_falls_back_to_deepcopy_for_other_objects():
    class Box:
        def __init__(self):
            self.items = [1]

    box = Box()
    copied = copy_json({"box": box})["box"]
    assert copied is not box and copied.items == [1] and copied.items is not box.items
