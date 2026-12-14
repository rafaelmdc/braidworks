"""Every identifier key names a real prefix and Biolink class, in the Biolink form (#442)."""

from __future__ import annotations

import json
from pathlib import Path

import biolink_model
import bioregistry
import pytest
from biolink_model.datamodel import model as biolink
from weaverkit.keys import KEY_STANDARDS, OUTPUT_KEYS, SHARED_KEYS

_ID_ENDINGS = (".id", ".ids", ".accession", ".group", "_id")
_IDENTIFIERS = {k: s for k, s in KEY_STANDARDS.items() if s.kind == "identifier"}


def _biolink_prefixes() -> dict[str, str]:
    """Bioregistry prefix -> the Biolink model's spelling of it."""
    path = Path(next(iter(biolink_model.__path__))) / "prefixmaps" / "biolink-model-prefix-map.json"
    out: dict[str, str] = {}
    for written in json.loads(path.read_text()):
        normalized = bioregistry.normalize_prefix(written)
        if normalized:
            out.setdefault(normalized, written)
    return out


BIOLINK = _biolink_prefixes()


def test_every_shared_key_and_identifier_output_has_a_standard():
    assert sorted(set(SHARED_KEYS) - set(KEY_STANDARDS)) == []
    outputs = [k for k in OUTPUT_KEYS if k.endswith(_ID_ENDINGS)]
    assert sorted(set(outputs) - set(KEY_STANDARDS)) == []
    assert sorted(set(KEY_STANDARDS) - set(SHARED_KEYS) - set(OUTPUT_KEYS)) == []


def test_kinds_and_reasons_are_consistent():
    for key, s in KEY_STANDARDS.items():
        assert s.kind in {"identifier", "text", "value"}, key
        if s.kind != "identifier":
            assert not (s.prefix or s.category or s.reason), key
        else:
            assert bool(s.prefix) != bool(s.reason), f"{key}: a prefix or a reason, not both"


@pytest.mark.parametrize("key", sorted(k for k, s in _IDENTIFIERS.items() if s.prefix))
def test_prefix_is_registered_current_and_in_biolink_form(key):
    prefix = KEY_STANDARDS[key].prefix
    normalized = bioregistry.normalize_prefix(prefix)
    assert normalized, f"{key}: Bioregistry does not know {prefix!r}"
    assert not bioregistry.is_deprecated(normalized), f"{key}: {prefix!r} is deprecated"
    expected = BIOLINK.get(normalized) or bioregistry.get_preferred_prefix(normalized) or normalized
    assert prefix == expected, f"{key}: write {expected!r}, not {prefix!r}"


@pytest.mark.parametrize("key", sorted(k for k, s in KEY_STANDARDS.items() if s.category))
def test_category_is_a_biolink_class(key):
    category = KEY_STANDARDS[key].category
    assert category.startswith("biolink:"), key
    assert isinstance(getattr(biolink, category.removeprefix("biolink:"), None), type), key


def test_key_index_shows_each_keys_standard():
    from weaverkit.index import build_key_rows, render_keys_md

    text = render_keys_md(build_key_rows([]))
    assert "| Standard |" in text
    assert "`NCBITaxon` · `biolink:OrganismTaxon`" in text
    assert "| `organism.name` |" in text


def test_drugbank_ids_are_drugs():
    assert KEY_STANDARDS["drugbank.id"].category == "biolink:Drug"
