"""Inputs as people and spreadsheets give them (#530): invisible characters never change
an answer, and every item of a list comes back as a row of its own."""

from __future__ import annotations

from braidworks._session import _input_rows, _strand_sets


def test_invisible_characters_and_odd_spaces_are_removed():
    rows, _ = _input_rows(
        ["NUBPL\ufeff", "\u200dMARCH5", "AP\u2060TX", "Escherichia\u00a0coli", "\u200b TP53 \t"],
        "protein.query",
    )
    assert [r["protein.query"] for r in rows] == [
        "NUBPL", "MARCH5", "APTX", "Escherichia coli", "TP53",
    ]  # fmt: skip


def test_every_list_item_keeps_its_place_as_a_row():
    values = ["P04637", None, "", "   ", 42, 3.5, True, ["x"]]
    rows, _ = _input_rows(values, "protein.uniprot.accession")
    assert len(rows) == len(values)
    got = [r["protein.uniprot.accession"] for r in rows]
    assert got[:4] == ["P04637", "", "", ""] and got[4:7] == ["42", "3.5", "True"]
    assert [s.source_row for s in _strand_sets(rows)] == list(range(1, len(values) + 1))


def test_table_cells_are_cleaned_the_same_way():
    rows, _ = _input_rows(
        [{"protein.query": "TP53\u200b", "organism.name": " Homo\u00a0sapiens"}], None
    )
    assert rows == [{"protein.query": "TP53", "organism.name": "Homo sapiens"}]


def test_seeded_messy_lists_always_keep_one_row_per_item():
    """A small seeded fuzz run in CI (#530): whatever a list holds, every item comes back
    as a row in its place, and cleaning twice changes nothing."""
    import random

    from braidworks._session import _text

    rng = random.Random(530)
    pool = ["P04637", "TP53", "Escherichia coli", "\u200b", "\u00a0", "\ufeff", "\t", " ",
            "\u0430", "\u03a1", "2-Sep", "", "\n", "\u2060", "é"]  # fmt: skip
    oddities = [None, 42, 3.5, True, float("nan"), "", "   "]
    for _ in range(200):
        values = [
            rng.choice(oddities)
            if rng.random() < 0.2
            else "".join(rng.choice(pool) for _ in range(rng.randrange(1, 5)))
            for _ in range(rng.randrange(1, 12))
        ]
        rows, _ = _input_rows(values, "protein.query")
        assert len(rows) == len(values)
        assert [s.source_row for s in _strand_sets(rows)] == list(range(1, len(values) + 1))
        for row in rows:
            text = row["protein.query"]
            assert _text(text) == text and text == text.strip()
            assert not any(c in text for c in "\u200b\ufeff\u2060\u00a0\t\n")


def test_a_blank_table_row_keeps_its_place_and_blank_cells_look_alike():
    rows, _ = _input_rows({"organism.name": ["E coli", None, "", "\u200b", "B sub"]}, None)
    assert [s.source_row for s in _strand_sets(rows)] == [1, 2, 3, 4, 5]
    # a cell of only invisible text is blank too; a blank row keeps its place, empty
    assert rows[1] == rows[2] == rows[3] == {"organism.name": ""}
    rows, _ = _input_rows([{"protein.query": "TP53"}, {"protein.query": None}], None)
    assert [s.source_row for s in _strand_sets(rows)] == [1, 2]


async def test_a_blank_row_comes_back_unresolved_not_missing():
    import braidworks as bw
    from braidworks.core import BraidRegistry
    from tests.test_runtime import _StubBackend, _Weaver

    registry = BraidRegistry()
    registry.register(_Weaver({"local": _StubBackend()}))
    with bw.Session(registry=registry) as s:
        result = s.get({"organism.name": ["E. coli", None]}, want=["ncbi.taxon.id"])
    assert [r["status"] for r in result.rows] == ["resolved", "unresolved"]
    assert [r["row"] for r in result.rows] == [1, 2]


def test_pandas_missing_values_are_blank():
    pd = __import__("pytest").importorskip("pandas")
    rows, _ = _input_rows(["P04637", pd.NA, pd.NaT], "protein.uniprot.accession")
    assert [r["protein.uniprot.accession"] for r in rows] == ["P04637", "", ""]
