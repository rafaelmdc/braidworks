"""The source catalogue (#488): every published source, built from the weaver specs,
with the core set read from the braidworks meta-package. Core ships it; only catalogue
entries can be added."""

from __future__ import annotations

import json
from pathlib import Path

from weaverkit.catalogue import CATALOGUE_PATH, build_catalogue

ROOT = Path(__file__).resolve().parents[2]


def test_every_source_has_one_entry_and_the_example_none():
    entries = {e["name"]: e for e in build_catalogue(ROOT)}
    assert "example" not in entries
    assert {"ncbi", "uniprot", "agora", "gmrepo"} <= set(entries)
    agora = entries["agora"]
    assert agora["package"] == "braidworks-agora" and agora["licence"] == "CC-BY-NC-4.0"
    assert agora["core"] is False and agora["local_data"] is True
    assert entries["uniprot"]["core"] is True and entries["uniprot"]["local_data"] is False
    assert entries["uniprot"]["title"] and entries["uniprot"]["attribution"]


def test_the_core_set_is_the_meta_packages_dependencies():
    entries = build_catalogue(ROOT)
    assert {e["name"] for e in entries if not e["core"]} == {"agora", "gmrepo"}


def test_the_committed_catalogue_is_current():
    committed = json.loads((ROOT / CATALOGUE_PATH).read_text(encoding="utf-8"))
    assert committed == {"sources": build_catalogue(ROOT)}, "run `make index`"
