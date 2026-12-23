"""A run can be written as an RO-Crate (Process Run Crate) that a validator accepts (#443)."""

from __future__ import annotations

import re

import io
import json
import zipfile
from dataclasses import replace

import braidworks as bw
import pytest
from braidworks.core import Provenance, TypeStandard, cli
from braidworks.core.registry import BraidRegistry
from braidworks.core.ro_crate import PROCESS_RUN_CRATE, RO_CRATE
from tests.test_api import DOWN_CAP, UP_CAP, ClosingWeaver, _down, _up

WANT = ["protein.name", "structure.pdb.ids"]


def _registry() -> BraidRegistry:
    reg = BraidRegistry()
    up = ClosingWeaver(_up, capability=UP_CAP, weaver_id="uniprot")
    up._manifest = replace(
        up.MANIFEST,
        provenance=Provenance(
            source_url="https://www.uniprot.org",
            license="CC-BY-4.0",
            citation="https://doi.org/10.1093/nar/gkac1052",
            attribution="UniProt Consortium",
        ),
    )
    down = ClosingWeaver(_down, capability=DOWN_CAP, weaver_id="pdbe")
    down._manifest = replace(
        down.MANIFEST,
        provenance=Provenance(source_url="https://www.ebi.ac.uk/pdbe", license="CC0-1.0"),
        type_standards={"structure.pdb.ids": TypeStandard(prefix="pdb")},
    )
    reg.register(up)
    reg.register(down)
    return reg


@pytest.fixture
def result():
    with bw.Session(registry=_registry()) as s:
        yield s.get(["P1", "P2"], have="protein.query", want=WANT)


def _unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {name: z.read(name) for name in z.namelist()}


def _graph(files: dict[str, bytes]) -> dict[str, dict]:
    meta = json.loads(files["ro-crate-metadata.json"])
    assert meta["@context"] == f"{RO_CRATE}/context"
    return {entity["@id"]: entity for entity in meta["@graph"]}


def _ids(value) -> list[str]:
    return [v["@id"] for v in (value if isinstance(value, list) else [value])]


def test_crate_holds_the_parts_and_writes_curies(result):
    files = _unzip(result.to_crate())
    assert set(files) == {
        "ro-crate-metadata.json",
        "results.csv",
        "results.sources.csv",
        "results.bib",
    }
    assert "pdb:ACC_P1-1" in files["results.csv"].decode()


def test_crate_describes_the_run(result):
    graph = _graph(_unzip(result.to_crate()))
    assert graph["ro-crate-metadata.json"]["conformsTo"] == {"@id": RO_CRATE}
    root = graph["./"]
    assert root["conformsTo"] == {"@id": PROCESS_RUN_CRATE}
    assert set(_ids(root["hasPart"])) >= {"results.csv", "results.sources.csv", "results.bib"}
    action = graph[_ids(root["mentions"])[0]]
    assert action["@type"] == "CreateAction"
    assert action["startTime"].startswith(result.raw.started_at.rstrip("Z"))
    assert action["endTime"].startswith(result.raw.finished_at.rstrip("Z"))
    assert "results.csv" in _ids(action["result"])
    tools = [graph[i] for i in _ids(action["instrument"])]
    assert any(t["name"] == "braidworks-core" and t["version"] for t in tools)


def test_crate_names_each_source_with_version_licence_and_citation(result):
    graph = _graph(_unzip(result.to_crate()))
    sources = {
        e["name"]: e for e in graph.values() if e.get("@type") == "Dataset" and e["@id"] != "./"
    }
    assert set(sources) == {"uniprot", "pdbe"}
    uniprot = sources["uniprot"]
    assert uniprot["url"] == "https://www.uniprot.org"
    assert uniprot["version"]
    assert uniprot["license"] == {"@id": "https://spdx.org/licenses/CC-BY-4.0"}
    assert uniprot["citation"] == {"@id": "https://doi.org/10.1093/nar/gkac1052"}
    assert graph["https://spdx.org/licenses/CC-BY-4.0"]["@type"] == "CreativeWork"


def test_save_writes_a_crate_zip(result, tmp_path):
    [written] = result.save(tmp_path / "run.zip", crate=True)
    assert written.name == "run.zip"
    assert "ro-crate-metadata.json" in _unzip(written.read_bytes())


def test_crate_can_carry_an_excel_table(result):
    files = _unzip(result.to_crate(fmt="xlsx"))
    assert "results.xlsx" in files and "results.csv" not in files
    assert "results.xlsx" in _ids(_graph(files)["./"]["hasPart"])


def test_cli_writes_a_crate(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "build_registry_from_entry_points", lambda only=None: _registry())
    out = tmp_path / "run.zip"
    argv = ["get", "P1", "--have", "protein.query", "--want", ",".join(WANT)]
    assert cli.main([*argv, "--out", str(out), "--crate"]) == 0
    assert "ro-crate-metadata.json" in _unzip(out.read_bytes())


_NETWORK = re.compile(
    r"Connection (aborted|refused|reset)|RemoteDisconnected|timed out|Max retries"
)


def test_crate_passes_the_ro_crate_validator(result, tmp_path):
    services = pytest.importorskip("rocrate_validator.services")
    (tmp_path / "run.zip").write_bytes(result.to_crate())
    for severity in ("REQUIRED", "RECOMMENDED"):
        settings = services.ValidationSettings(
            rocrate_uri=str(tmp_path / "run.zip"),
            profile_identifier="process-run-crate-0.6",
            requirement_severity=severity,
            skip_availability_check=True,
        )
        report = services.validate(settings)
        issues = [
            f"{i.check.identifier}: {i.message}"
            for i in report.get_issues()
            # who ran it and who publishes it are the user's to say; Braidworks can't know
            if "publisher" not in str(i.message) and "agent" not in str(i.message)
        ]
        # A check that downloads a remote file can fail on the network alone; that says
        # nothing about the crate. Any other issue still fails the test.
        offline = [i for i in issues if _NETWORK.search(i)]
        if offline and offline == issues:
            pytest.skip(f"the validator could not reach a remote file: {offline[0][:120]}")
        assert issues == [], severity


def test_a_public_domain_source_links_the_public_domain_mark():
    from braidworks.core.ro_crate import _license_entity

    assert (
        _license_entity("Public Domain")["@id"]
        == "https://creativecommons.org/publicdomain/mark/1.0/"
    )
    assert _license_entity("Open")["@id"] == "#license-Open"


def test_two_data_versions_of_one_source_both_appear(result, monkeypatch):
    from braidworks.core import ro_crate
    from braidworks.core.references import UsedSource

    twice = [UsedSource("uniprot", "api", "v1"), UsedSource("uniprot", "api", "v2")]
    monkeypatch.setattr(ro_crate, "used_sources", lambda raw, route: twice)
    graph = _graph(_unzip(result.to_crate()))
    versions = sorted(e["version"] for e in graph.values() if e.get("name") == "uniprot")
    assert versions == ["v1", "v2"]
    action = next(e for e in graph.values() if e.get("@type") == "CreateAction")
    tools = _ids(action["instrument"])
    assert len(tools) == len(set(tools))


def test_a_run_where_every_row_failed_is_marked_failed(result):
    result.rows = [{**row, "status": "error"} for row in result.rows]
    graph = _graph(_unzip(result.to_crate()))
    action = next(e for e in graph.values() if e.get("@type") == "CreateAction")
    assert action["actionStatus"] == "http://schema.org/FailedActionStatus"


def test_save_as_crate_needs_a_zip_and_a_table_format(result, tmp_path):
    with pytest.raises(ValueError, match=".zip"):
        result.save(tmp_path / "run.xlsx", crate=True)
    with pytest.raises(ValueError):
        result.save(tmp_path / "run.zip", crate=True, fmt="json")


def test_doi_ends_cleanly_and_unknown_version_gets_no_pypi_link():
    from braidworks.core.ro_crate import _citation_entity, _software

    cited = _citation_entity("x", 'See "https://doi.org/10.1093/nar/gkac1052".')
    assert cited["@id"] == "https://doi.org/10.1093/nar/gkac1052"
    assert cited["name"] == "Publication to cite"
    assert _software("braidworks-core", "unknown")["@id"] == "#software-braidworks-core"
