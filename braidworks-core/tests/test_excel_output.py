"""Export a Result: the chosen parts, in CSV, TSV or Excel (#439)."""

from __future__ import annotations

import csv
import io
from dataclasses import replace

import braidworks as bw
import pytest
from braidworks.core import Provenance
from braidworks.core.excel_output import export_files, sources_rows, workbook_bytes
from braidworks.core.registry import BraidRegistry
from braidworks.core.result import WeaveResult, WeaveStatus
from braidworks.core.strand import Strand
from braidworks.core.table_input import read_table_rows
from openpyxl import load_workbook
from tests.test_api import _registry


def _with_provenance(reg):
    """The same weavers, re-registered with provenance (a registry keeps its own manifests)."""
    out = BraidRegistry()
    for manifest in reg.manifests():
        weaver = reg.get_weaver(manifest.weaver_id)
        weaver._manifest = replace(
            weaver.MANIFEST,
            provenance=Provenance(
                source_url=f"https://{manifest.weaver_id}.test",
                license="CC-BY-4.0",
                citation="https://doi.org/10.1/x",
                attribution=manifest.weaver_id.upper(),
            ),
        )
        out.register(weaver)
    return out


@pytest.fixture
def result():
    with bw.Session(registry=_with_provenance(_registry())) as session:
        yield session.get(
            ["P1", "MISS", "SEPTIN2", "MARCH1"],
            have="protein.query",
            want=["protein.name", "structure.pdb.ids"],
        )


def _sheet(data: bytes, name: str) -> list[list[str]]:
    ws = load_workbook(io.BytesIO(data))[name]
    return [["" if c.value is None else str(c.value) for c in row] for row in ws.iter_rows()]


def test_results_sheet_matches_csv_and_cells_are_text(result):
    data = workbook_bytes(result)
    expected = list(csv.reader(io.StringIO(result.to_csv())))
    assert _sheet(data, "Results") == expected
    ws = load_workbook(io.BytesIO(data))["Results"]
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if cell.value is not None:
                assert cell.data_type == "s" and cell.number_format == "@"
    inputs = [row[0].value for row in ws.iter_rows(min_row=2)]
    assert inputs == ["P1", "MISS", "SEPTIN2", "MARCH1"]


def test_sources_sheet_lists_used_sources_with_versions(result):
    rows = sources_rows(result)
    flat = ["\t".join(r) for r in rows]
    assert any(r[:2] == ["Run started", result.raw.started_at] for r in rows)
    assert any(r[:2] == ["Run finished", result.raw.finished_at] for r in rows)
    assert any(r[0] == "Braidworks version" and r[1] for r in rows)
    assert any(r[:2] == ["Asked", "protein.query -> protein.name, structure.pdb.ids"] for r in rows)
    header = ["Source", "Backend", "Version", "Licence", "Citation", "Attribution requirement"]
    assert header in rows
    start = rows.index(header) + 1
    used = rows[start : start + 2]
    assert [r[0] for r in used] == ["pdbe", "uniprot"]
    for r in used:
        assert r[1:5] == ["api", "ds-1", "CC-BY-4.0", "https://doi.org/10.1/x"]
    assert any("uniprot.resolve_protein: protein.query -> " in line for line in flat)
    width = max(map(len, rows))
    assert _sheet(workbook_bytes(result), "Sources") == [r + [""] * (width - len(r)) for r in rows]


def test_a_source_that_never_answered_is_not_listed():
    reg = _with_provenance(_registry())
    with bw.Session(registry=reg) as session:
        result = session.get(["MISS"], have="protein.query", want=["structure.pdb.ids"])
    rows = sources_rows(result)
    header = ["Source", "Backend", "Version", "Licence", "Citation", "Attribution requirement"]
    listed = [r[0] for r in rows[rows.index(header) + 1 :] if len(r) == 6]
    assert {s.weaver_id for b in result.route for s in b.steps} == {"uniprot", "pdbe"}
    assert listed == ["uniprot"]  # pdbe never got an accession to look up


def test_oversized_list_cell_goes_to_long_values_sheet():
    from braidworks.core.capability import Capability, OutputGroup
    from braidworks.core.registry import BraidRegistry
    from tests.helpers import ScriptedWeaver

    cap = Capability(
        id="list_terms",
        consumes=frozenset({"protein.uniprot.accession"}),
        produces=frozenset({"go.terms"}),
        output_groups=(OutputGroup(id="g", outputs=frozenset({"go.terms"})),),
        backends=("api",),
    )
    terms = [f"GO:{i:07d} a fairly long annotation label number {i}" for i in range(1043)]

    def resolve(ss, backend, requested):
        return WeaveResult(
            "list_terms",
            "1.0.0",
            backend,
            frozenset({"g"}),
            status=WeaveStatus.OK,
            strands=(Strand("go.terms", terms),),
        )

    reg = BraidRegistry()
    reg.register(ScriptedWeaver(resolve, capability=cap, weaver_id="quickgo"))
    with bw.Session(registry=reg) as session:
        result = session.get(["P04637"], have="protein.uniprot.accession", want="go.terms")
    data = workbook_bytes(result)
    results = _sheet(data, "Results")
    column = results[0].index("go.terms")
    assert results[1][column] == '(1043 items, see sheet "Long values")'
    long_values = _sheet(data, "Long values")
    assert long_values[0] == ["input", "row", "column", "item", "part", "value"]
    assert len(long_values) == 1 + 1043
    assert long_values[1] == ["P04637", "1", "go.terms", "1", "1", terms[0]]


def test_round_trip_back_into_get(result):
    rows = read_table_rows(
        workbook_bytes(result), fmt="xlsx", sheet="Results", columns={"input": "protein.query"}
    ).rows
    assert [r["protein.query"] for r in rows] == ["P1", "MISS", "SEPTIN2", "MARCH1"]


def test_to_bibtex_has_one_entry_per_used_source_plus_braidworks(result):
    text = result.to_bibtex()
    used = {r.weaver_id for r in result.references}
    assert used
    for weaver_id in used:
        assert f"{{{weaver_id}," in text
    assert "@software{braidworks," in text
    assert f"Accessed {result.raw.finished_at[:10]}" in text


def _names(paths):
    return sorted(p.name for p in paths)


def test_save_writes_exactly_the_chosen_parts(result, tmp_path):
    assert _names(result.save(tmp_path / "out.csv")) == ["out.bib", "out.csv", "out.sources.csv"]
    assert (tmp_path / "out.csv").read_text() == result.to_csv()
    sources = list(csv.reader(io.StringIO((tmp_path / "out.sources.csv").read_text())))
    assert sources == sources_rows(result)
    assert _names(result.save(tmp_path / "t.tsv", include=["results"])) == ["t.tsv"]
    assert (tmp_path / "t.tsv").read_text() == result.to_csv(sep="\t")
    written = result.save(tmp_path / "w.xlsx", include=["results", "sources"])
    assert _names(written) == ["w.xlsx"]
    assert load_workbook(tmp_path / "w.xlsx").sheetnames == ["Results", "Sources"]
    result.save(tmp_path / "r.xlsx", include=["results"])
    assert load_workbook(tmp_path / "r.xlsx").sheetnames == ["Results"]


def test_export_files_names_and_bad_choices(result):
    files = export_files(result, "x/out.tsv", include=["results", "sources", "bib"])
    assert sorted(files) == ["out.bib", "out.sources.tsv", "out.tsv"]
    with pytest.raises(ValueError, match="results, sources, bib"):
        export_files(result, "out.csv", include=["table"])
    with pytest.raises(ValueError, match="csv, tsv, xlsx"):
        export_files(result, "out.ods")
    with pytest.raises(ValueError, match="at least one"):
        export_files(result, "out.csv", include=[])


def test_to_excel_returns_bytes_or_writes(result, tmp_path):
    data = result.to_excel()
    assert data[:2] == b"PK"
    assert result.to_excel(tmp_path / "a.xlsx") is None
    assert load_workbook(tmp_path / "a.xlsx").sheetnames == ["Results", "Sources"]


def _single_value_result(value: str):
    from braidworks.core.capability import Capability, OutputGroup
    from braidworks.core.registry import BraidRegistry
    from tests.helpers import ScriptedWeaver

    cap = Capability(
        id="describe_protein",
        consumes=frozenset({"protein.uniprot.accession"}),
        produces=frozenset({"protein.sequence"}),
        output_groups=(OutputGroup(id="g", outputs=frozenset({"protein.sequence"})),),
        backends=("api",),
    )

    def resolve(ss, backend, requested):
        return WeaveResult(
            "describe_protein",
            "1.0.0",
            backend,
            frozenset({"g"}),
            status=WeaveStatus.OK,
            strands=(Strand("protein.sequence", value),),
        )

    reg = BraidRegistry()
    reg.register(ScriptedWeaver(resolve, capability=cap, weaver_id="uniprot"))
    with bw.Session(registry=reg) as session:
        return session.get(["Q8WZ42"], have="protein.uniprot.accession", want="protein.sequence")


def test_a_single_value_over_the_cell_limit_is_split_not_cut():
    sequence = "M" * 34_350  # titin's length
    data = workbook_bytes(_single_value_result(sequence))
    results = _sheet(data, "Results")
    assert results[1][results[0].index("protein.sequence")] == '(1 item, see sheet "Long values")'
    long_values = _sheet(data, "Long values")
    assert long_values[0] == ["input", "row", "column", "item", "part", "value"]
    parts = [r for r in long_values[1:]]
    assert [r[4] for r in parts] == ["1", "2"]
    assert all(len(r[5]) <= 32_767 for r in parts)
    assert "".join(r[5] for r in parts) == sequence


def test_control_characters_and_leading_equals_stay_text():
    data = workbook_bytes(_single_value_result('=HYPERLINK("x")\x01\x0bend'))
    ws = load_workbook(io.BytesIO(data))["Results"]
    column = [c.value for c in ws[1]].index("protein.sequence") + 1
    cell = ws.cell(row=2, column=column)
    assert cell.data_type == "s"
    assert cell.value == '=HYPERLINK("x")end'
