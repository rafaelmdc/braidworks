"""The browser sets up local data the same way `braidworks setup` does (#448)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from braidworks.core import localdata
from braidworks.core.localdata import BuildInfo, DataInput, LocalDataset
from test_serve_parameters import client_for
from test_serve_parameters import recording_registry as _recording_fixture

recording_registry = _recording_fixture


class Toy:
    def __init__(self, *, licence_acceptance=False, reference=False):
        inputs = (DataInput("records", kind="crawl"),)
        if reference:
            inputs = (DataInput("archive", reference=True),)
        self.dataset = LocalDataset(
            source="toy", name="toy", description="A toy table.", licence="CC0-1.0",
            namespace="toy", filename="toy.sqlite", inputs=inputs,
            licence_acceptance=licence_acceptance, size_bytes=1000, download_bytes=10,
        )  # fmt: skip

    def datasets(self):
        return (self.dataset,)

    def fetch(self, dataset, data_input, params, dest: Path, report) -> None:
        report("fetch", "records", 0, None, False)
        dest.write_text(json.dumps([[1, "a"]]))

    def build(self, dataset, inputs, params, out: Path, report) -> BuildInfo:
        con = sqlite3.connect(out)
        con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT)")
        con.executemany(
            "INSERT INTO items VALUES (?, ?)", json.loads(inputs["records"].read_text())
        )
        con.commit()
        con.close()
        return BuildInfo(release="1")


@pytest.fixture
def toy(monkeypatch, tmp_path):
    monkeypatch.setenv("BRAIDWORKS_DATA_DIR", str(tmp_path))
    source = Toy()
    monkeypatch.setattr(localdata, "sources", lambda: {"toy": source})
    return source


def _wait(client, job):
    for _ in range(200):
        state = client.get(f"/api/local-data/job?id={job}").json()
        if state["state"] != "running":
            return state
        time.sleep(0.02)
    raise AssertionError("setup did not finish")


def test_list_then_set_up_then_ready(monkeypatch, recording_registry, toy):
    client = client_for(monkeypatch, recording_registry[0])
    [row] = client.get("/api/local-data").json()["datasets"]
    assert (row["source"], row["state"], row["can_set_up"]) == ("toy", "missing", True)
    assert row["download_bytes"] == 10 and row["licence"] == "CC0-1.0"
    started = client.post("/api/local-data/setup", json={"source": "toy", "dataset": "toy"})
    done = _wait(client, started.json()["job"])
    assert done["state"] == "done" and done["status"]["state"] == "ready"
    assert any(event["stage"] == "fetch" for event in done["events"])
    [row] = client.get("/api/local-data").json()["datasets"]
    assert row["state"] == "ready"


def test_a_licence_that_needs_acceptance_is_refused_until_accepted(
    monkeypatch, recording_registry, toy
):
    toy.dataset = Toy(licence_acceptance=True).dataset
    client = client_for(monkeypatch, recording_registry[0])
    started = client.post("/api/local-data/setup", json={"source": "toy", "dataset": "toy"})
    failed = _wait(client, started.json()["job"])
    assert failed["state"] == "failed" and "accept" in failed["error"]
    started = client.post(
        "/api/local-data/setup", json={"source": "toy", "dataset": "toy", "accept_licence": True}
    )
    assert _wait(client, started.json()["job"])["state"] == "done"


def test_datasets_that_need_your_files_show_the_command(monkeypatch, recording_registry, toy):
    toy.dataset = Toy(reference=True).dataset
    client = client_for(monkeypatch, recording_registry[0])
    [row] = client.get("/api/local-data").json()["datasets"]
    assert row["can_set_up"] is False and "braidworks setup toy" in row["command"]
    refused = client.post("/api/local-data/setup", json={"source": "toy", "dataset": "toy"})
    assert refused.status_code == 400


def test_an_unknown_source_or_job_is_a_clear_error(monkeypatch, recording_registry, toy):
    client = client_for(monkeypatch, recording_registry[0])
    assert client.post("/api/local-data/setup", json={"source": "nope"}).status_code == 404
    assert client.get("/api/local-data/job?id=nope").status_code == 404


def test_a_server_open_to_the_network_shows_local_data_but_does_not_set_it_up(
    monkeypatch, recording_registry, toy
):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from weaverkit import serve

    monkeypatch.setattr(
        serve, "discover_registry", lambda: SimpleNamespace(registry=recording_registry[0])
    )
    client = TestClient(serve.create_app(allow_setup=False))
    listing = client.get("/api/local-data").json()
    assert listing["setup_allowed"] is False and listing["datasets"]
    refused = client.post("/api/local-data/setup", json={"source": "toy", "dataset": "toy"})
    assert refused.status_code == 403 and "braidworks setup toy" in refused.json()["error"]
