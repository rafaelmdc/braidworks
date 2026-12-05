"""Shell exports preserve actual values, lineage and coverage from a saved result."""

import csv
import io
import json
import sys

import pytest
from braidworks.core import cli
from braidworks.core.executor import ExecutionError, ExecutionResult, ReviewQueueItem
from braidworks.core.result import WeaveResult, WeaveStatus
from braidworks.core.strand import Strand, StrandSet

FIELD = "structure.pdb.ids"


def _entity(name, row, strand=None):
    entity = StrandSet.from_strands(name, [strand] if strand is not None else [])
    entity.source_row = row
    return entity


@pytest.fixture
def result_file(tmp_path):
    partial = _entity("TP53", 1, Strand(FIELD, ["9r2q", "9u4d"], total=321, complete=False))
    child = _entity("TP53", 2, Strand(FIELD, ["a; b", "9r2q"]))
    child.parent_id = "TP53-root"
    unknown = _entity("BRCA1", 3, Strand(FIELD, ["8rs8"], complete=False))
    empty = _entity("empty", 4, Strand(FIELD, []))
    missing = _entity("missing", 5)
    error = _entity("error", 6)
    review = _entity("review", 7)
    ambiguity = WeaveResult("resolve", "1.0", "api", frozenset(), WeaveStatus.AMBIGUOUS)
    raw = ExecutionResult(
        review_queue=[ReviewQueueItem(review, ambiguity, ())],
        resolved=[partial, child, unknown, empty, missing],
        errors=[ExecutionError(error, "RemoteError", "source failed")],
    )
    path = tmp_path / "proteins.json"
    path.write_text(json.dumps({"want": [FIELD], "result": raw.to_json()}))
    return path


def test_table_preserves_data_coverage_and_outcomes(result_file, capsys):
    assert cli.main(["table", FIELD, str(result_file)]) == 0
    captured = capsys.readouterr()
    assert not captured.err
    rows = list(csv.DictReader(io.StringIO(captured.out), delimiter="\t"))
    assert [row[FIELD] for row in rows] == ["9r2q", "9u4d", "a; b", "9r2q", "8rs8", "", "", "", ""]
    assert rows[0]["total"] == "321" and rows[0]["complete"] == "false"
    assert rows[2]["row"] == "2" and rows[2]["parent"] == "TP53-root"
    assert rows[4]["total"] == "" and rows[4]["complete"] == "false"
    assert rows[5]["missing"] == "false" and rows[5]["total"] == "0"
    assert rows[6]["missing"] == "true" and rows[6]["status"] == "resolved"
    assert rows[7]["missing"] == "true" and rows[7]["status"] == "error"
    assert rows[8]["missing"] == "true" and rows[8]["status"] == "review"


def test_table_reads_stdin_and_emits_only_values(result_file, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(result_file.read_text()))
    assert cli.main(["table", FIELD, "--format", "lines"]) == 0
    assert capsys.readouterr().out.splitlines() == ["9r2q", "9u4d", "a; b", "9r2q", "8rs8"]


def test_table_rejects_an_unrequested_field(result_file, capsys):
    assert cli.main(["table", "go.term", str(result_file)]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert "was not requested" in captured.err


def test_table_csv_preserves_delimiters_and_lines_rejects_multiline_values(tmp_path, capsys):
    value = 'a, b\tc\n"d"'
    raw = ExecutionResult(resolved=[_entity("TP53", 1, Strand(FIELD, [value]))])
    path = tmp_path / "proteins.json"
    path.write_text(json.dumps({"want": [FIELD], "result": raw.to_json()}))
    assert cli.main(["table", FIELD, str(path), "--format", "csv"]) == 0
    assert next(csv.DictReader(io.StringIO(capsys.readouterr().out)))[FIELD] == value
    assert cli.main(["table", FIELD, str(path), "--format", "lines"]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert "single-line scalar values" in captured.err
