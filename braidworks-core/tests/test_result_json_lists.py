"""Result.to_json says which wanted fields are lists, and each row's list totals (#441
review): a client that only sees JSON (the R package) cannot tell an all-empty list
field from a single value, nor know "2 of 5"."""

from __future__ import annotations

from braidworks.core import (
    BackendBase,
    BackendDispatchWeaver,
    Capability,
    Listing,
    LookupRecord,
    OutputGroup,
    WeaverManifest,
    map_lookup,
)

CAP = Capability(
    id="list_things",
    consumes=frozenset({"organism.name"}),
    produces=frozenset({"thing.ids"}),
    output_groups=(OutputGroup(id="core", outputs=frozenset({"thing.ids"})),),
    backends=("local",),
    lists=frozenset({"thing.ids"}),
)


class _Backend(BackendBase):
    name = "local"

    def is_configured(self):
        return True

    def fingerprint(self):
        return "stub-v1"

    async def fetch(self, capability_id, queries, **kwargs):
        return [
            LookupRecord(query=q, found=True, values={"thing.ids": Listing(["a", "b"], total=5)})
            if q["organism.name"] == "some" else LookupRecord(query=q, found=False)
            for q in queries
        ]  # fmt: skip


class _Weaver(BackendDispatchWeaver):
    MAPPER = staticmethod(map_lookup)

    def __init__(self):
        super().__init__({"local": _Backend()})
        self.MANIFEST = WeaverManifest(weaver_id="things", version="1.0.0", capabilities=(CAP,))


def _json(names):
    import braidworks as bw
    from braidworks.core import BraidRegistry

    registry = BraidRegistry()
    registry.register(_Weaver())
    with bw.Session(registry=registry) as s:
        return s.get(names, have="organism.name", want=["thing.ids"]).to_json()


def test_the_json_names_the_list_fields_even_when_every_row_is_empty():
    assert _json(["none"])["list_fields"] == ["thing.ids"]


def test_the_json_carries_each_rows_list_total():
    out = _json(["some", "none"])
    assert out["list_fields"] == ["thing.ids"]
    assert out["list_totals"] == [{"thing.ids": 5}, {"thing.ids": None}]
