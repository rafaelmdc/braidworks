"""Within one batch a taxon's lineage is read once (#452): homonym-heavy batches fetched
the same lineage about five times."""

from taxonomy_resolver import lineage


def test_a_batch_reads_each_lineage_once_and_hands_out_fresh_entries(monkeypatch):
    calls = []

    def fake_fetch(db, taxid):
        calls.append(taxid)
        return [(1, "no rank", "root"), (taxid, "species", "x")]

    monkeypatch.setattr(lineage, "fetch_lineage_entries", fake_fetch)
    with lineage.batch_lineage_cache():
        first = lineage.get_lineage_for_taxid("db", 562)
        first[0].name = "changed by a caller"
        second = lineage.get_lineage_for_taxid("db", 562)
        lineage.get_lineage_for_taxid("db", 1280)
    assert calls == [562, 1280]
    assert second[0].name == "root" and second is not first
    lineage.get_lineage_for_taxid("db", 562)  # outside a batch: read again
    assert calls == [562, 1280, 562]
