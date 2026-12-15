"""A database built with `ncbi-weaver build-db` is a valid local dataset (#446)."""

from __future__ import annotations

import argparse

from braidworks.core.localdata import read_metadata
from ncbi_weaver import fixture
from ncbi_weaver.setup import db_is_valid
from taxonomy_tools.build_ncbi_taxonomy import run


def test_build_db_output_is_stamped_and_valid(tmp_path):
    fixture.build_fixture_db(tmp_path)  # leaves mini_taxdump.tar.gz in tmp_path
    db = tmp_path / "built.sqlite"
    args = argparse.Namespace(
        dump=str(tmp_path / "mini_taxdump.tar.gz"),
        db=str(db),
        download=False,
        download_url="",
        report_json=None,
    )
    run(args)
    meta = read_metadata(db)
    assert meta["source"] == "ncbi" and meta["inputs"][0]["name"] == "taxdump"
    assert db_is_valid(db)


def test_the_build_version_depends_only_on_the_dump():
    from taxonomy_resolver.build import _build_taxonomy_version

    one = _build_taxonomy_version("2026-12-01T10:00:00Z", "ab" * 32)
    two = _build_taxonomy_version("2026-12-15T23:00:00Z", "ab" * 32)
    assert one == two == "ncbi-taxonomy-abababababab"
